"""Capture stereo loop takes off the render thread; publish on the daemon thread."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

import numpy as np

from vcpi.audio.backend import require_native
from vcpi.deck_bank import audio_entry, make_catalog
from vcpi.loop_analysis import prepare_loop
from vcpi.resources import repo_root

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

logger = logging.getLogger(__name__)
_STALL_SECONDS = 2
_LOOKBACK_SECONDS = 0.06
_TAIL_SECONDS = 0.15


@dataclass(frozen=True, slots=True)
class RecordingProgress:
    track: int  # 1-based, for display
    phase: Literal["recording", "saving"]


@dataclass(slots=True)
class _Capture:
    index: int
    generation: int
    reader: Any
    input_latency_ms: float | None
    stop: int | None = None


class LoopRecorder:
    def __init__(self, host: "VcpiCore"):
        self._host = host
        self.directory = repo_root() / "loops"
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vcpi-loop")
        self._stop = Event()
        self._midi: SimpleQueue[int] = SimpleQueue()
        self._take: tuple[_Capture, Future[tuple[Path, float | None, int, float] | None]] | None = None
        self._progress: RecordingProgress | None = None
        self._status = "Idle."

    def request_from_midi(self):
        # Pin focus at the button press; leave route checks and disk I/O to the daemon.
        index, _ = self._host.track_focus.snapshot()
        self._midi.put(index)

    @property
    def progress(self) -> RecordingProgress | None:
        """Latest immutable snapshot, safe for the dashboard's reader thread."""
        return self._progress

    @property
    def status(self):
        progress = self.progress
        if progress is None:
            return self._status
        if progress.phase == "recording":
            return f"Recording track {progress.track}. Press Rec to finish."
        return f"Analyzing and saving loop for track {progress.track}."

    def toggle(self, *, index: int | None = None):
        if self.progress is not None:
            return self.finish()
        if index is None:
            index, _ = self._host.track_focus.snapshot()
        return self.start(index=index)

    def start(self, *, index: int):
        if self.progress is not None:
            raise ValueError(self.status)
        host = self._host
        track = host.engine.tracks[index]
        if track is None or track.source_type != "loop":
            raise ValueError(f"Focused track {index + 1} is not a loop track.")
        capture = host.outputs.loop_capture(index)
        if capture is None:
            raise ValueError(f"Loop track {index + 1} has no active input. Assign .in and open an audio output.")
        path, input_latency_ms = capture
        native = require_native()
        reader = native.CueBuffer(path, host.buffer_size, False)
        reader.begin_recording(round(_LOOKBACK_SECONDS * host.sample_rate))
        target = _Capture(index, track.generation, reader, input_latency_ms)
        self._take = target, self._worker.submit(self._record, target, self.directory)
        self._progress = RecordingProgress(index + 1, "recording")
        return self.status

    def finish(self, *, index: int | None = None):
        progress = self.progress
        if progress is None or (index is not None and progress.track != index + 1):
            raise ValueError("No recording to stop on this track.")
        target, _ = self._take
        if progress.phase == "recording":
            target.stop = target.reader.end_recording(round(_TAIL_SECONDS * self._host.sample_rate))
            self._progress = RecordingProgress(progress.track, "saving")
        return self.status

    def _record(self, target: _Capture, directory: Path):
        native = require_native()
        rate, block = self._host.sample_rate, self._host.buffer_size
        samples = np.empty((rate, 2), dtype=np.float32)
        position = 0
        deadline = monotonic() + _STALL_SECONDS
        interval = min(0.005, block / (2 * rate))
        tail = round(_TAIL_SECONDS * rate)
        while not self._stop.is_set():
            stop = target.stop
            if stop is not None and position >= stop + tail:
                break
            if position == len(samples):
                samples.resize((position * 2, 2), refcheck=False)
            count = target.reader.read_recording(samples[position:])
            if count:
                position += count
                deadline = monotonic() + _STALL_SECONDS
            elif monotonic() >= deadline:
                raise RuntimeError("audio input stopped delivering samples")
            else:
                self._stop.wait(interval)
        else:
            return None

        take, recorded_bpm, phase = prepare_loop(samples[:position], stop, rate)
        directory.mkdir(parents=True, exist_ok=True)

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = directory / f"{stamp}-track-{target.index + 1}-{uuid4().hex}.wav"
        temporary = path.with_suffix(".part")
        try:
            native.save_loop(str(temporary), take, rate)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        beats = round(len(take) * recorded_bpm / (60 * rate)) if recorded_bpm is not None else 0
        return path, recorded_bpm, beats, phase

    def _publish(self, target: _Capture, path: Path, bpm: float | None, beats: int, phase: float):
        if bpm is None:
            return f"Saved {path.name} unquantized (no reliable beat-aligned cut); playback unchanged."
        track = self._host.engine.tracks[target.index]
        if track is None or track.generation != target.generation or track.source_type != "loop":
            return f"Saved {path.name} (track changed; not loaded)."
        if not 0.5 <= self._host.timeline.bpm / bpm <= 2:
            return f"Saved {path.name} ({bpm:.1f} BPM source), but the mix tempo is outside deck sync range."
        try:
            entry = {**audio_entry(path), "loop_bpm": bpm}
            catalog = make_catalog(path.stem, [entry], loop_source=True, play=True, sync=True, phase_offset=phase)
            self._host._replace_track("update_deck_catalog", target.index, catalog=catalog)
        except (RuntimeError, ValueError) as error:
            return f"Saved {path.name}, but playback could not start: {error}"
        count, unit = (beats // 4, "bar") if beats % 4 == 0 else (beats, "beat")
        length = f"{count} {unit}{'s' if count != 1 else ''}"
        correction = f", phase {phase:+.3f} beats" if phase else ""
        return f"Track {target.index + 1} loaded {path.name} ({length} at {bpm:.1f} BPM source{correction})."

    def poll(self):
        if self._take is not None and self._take[1].done():
            target, take = self._take
            self._take = None
            try:
                result = take.result()
                if result is not None:
                    self._status = self._publish(target, *result)
                    if target.input_latency_ms is None:
                        self._status += " Driver-reported input latency unavailable."
                    else:
                        ms = target.input_latency_ms
                        bpm = self._host.timeline.bpm
                        self._status += (f" Driver-reported input latency: {ms:.1f} ms "
                                         f"({ms * bpm / 60_000:.3f} beats at {bpm:g} BPM; reference only).")
            except Exception as error:
                self._status = f"Track {target.index + 1} recording failed: {error}"
            self._progress = None
            logger.info("[Loop] %s", self._status)
        try:
            index = self._midi.get_nowait()
        except Empty:
            return
        try:
            logger.info("[Loop] %s", self.toggle(index=index))
        except (RuntimeError, ValueError) as error:
            if self._take is None:
                self._status = str(error)
            logger.warning("[Loop] %s", error)

    def close(self):
        self._stop.set()
        self._worker.shutdown(wait=True, cancel_futures=True)
