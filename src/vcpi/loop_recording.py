"""Capture stereo loop takes off the render thread; publish on the daemon thread."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import time
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

import numpy as np

from vcpi.audio.backend import require_native
from vcpi.deck_bank import audio_entry, make_catalog
from vcpi.resources import repo_root

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

logger = logging.getLogger(__name__)
_STALL_SECONDS = 2


def valid_loop_tempo(bpm: float) -> bool:
    return 20 <= bpm <= 400


@dataclass(frozen=True, slots=True)
class RecordingProgress:
    track: int  # 1-based, for display
    phase: Literal["recording", "saving"]


@dataclass(frozen=True, slots=True)
class _Capture:
    index: int
    generation: int
    reader: Any
    finished: Event


class LoopRecorder:
    def __init__(self, host: "VcpiCore"):
        self._host = host
        self.directory = repo_root() / "loops"
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vcpi-loop")
        self._stop = Event()
        self._midi: SimpleQueue[int] = SimpleQueue()
        self._take: tuple[_Capture, Future[tuple[Path, float] | None]] | None = None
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
            return f"Recording track {progress.track}. Press Rec to stop."
        return f"Saving loop for track {progress.track}."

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
        path = host.outputs.loop_capture_path(index)
        if path is None:
            raise ValueError(f"Loop track {index + 1} has no active input. Assign .in and open an audio output.")
        bpm = host.timeline.bpm
        if not valid_loop_tempo(bpm):
            raise ValueError("Loop recording requires a clock tempo between 20 and 400 BPM")
        native = require_native()
        reader = native.CueBuffer(path, host.buffer_size, False)
        target = _Capture(index, track.generation, reader, Event())
        reader.begin_recording()
        self._take = target, self._worker.submit(self._record, target, bpm, self.directory)
        self._progress = RecordingProgress(index + 1, "recording")
        return self.status

    def finish(self, *, index: int | None = None):
        progress = self.progress
        if progress is None or (index is not None and progress.track != index + 1):
            raise ValueError("No recording to stop on this track.")
        if progress.phase == "recording":
            target, _ = self._take
            target.reader.end_recording()
            target.finished.set()
            self._progress = RecordingProgress(progress.track, "saving")
        return self.status

    def _record(self, target: _Capture, bpm: float, directory: Path):
        native = require_native()
        rate, block = self._host.sample_rate, self._host.buffer_size
        samples = np.empty((rate, 2), dtype=np.float32)
        position = 0
        deadline = time.monotonic() + _STALL_SECONDS
        interval = min(0.005, block / (2 * rate))
        while not self._stop.is_set():
            # Sample the stop flag before reading so an empty read racing the
            # stop press doesn't skip the final committed frames.
            finished = target.finished.is_set()
            if position == len(samples):
                samples.resize((position * 2, 2), refcheck=False)
            count = target.reader.read_recording(samples[position:])
            if count:
                position += count
                deadline = time.monotonic() + _STALL_SECONDS
            elif finished:
                break
            elif time.monotonic() >= deadline:
                raise RuntimeError("audio input stopped delivering samples")
            else:
                target.finished.wait(interval)
        else:
            return None

        if not position:
            raise ValueError("No audio was captured.")
        # Estimate how many beats the musician captured at roughly the clock
        # tempo, then fit that grid to the actual length, not the clock length.
        beats = max(1, round(position * bpm / (60 * rate)))
        recorded_bpm = beats * 60 * rate / position
        directory.mkdir(parents=True, exist_ok=True)

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = directory / f"{stamp}-track-{target.index + 1}-{uuid4().hex}.wav"
        temporary = path.with_suffix(".part")
        try:
            native.save_loop(str(temporary), samples[:position], rate, recorded_bpm)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path, recorded_bpm

    def _publish(self, target: _Capture, path: Path, bpm: float):
        track = self._host.engine.tracks[target.index]
        if track is None or track.generation != target.generation or track.source_type != "loop":
            return f"Saved {path.name} (track changed; not loaded)."
        try:
            entry = {**audio_entry(path), "loop_bpm": bpm}
            catalog = make_catalog(path.stem, [entry], loop_source=True, play=True, sync=True)
            self._host._replace_track("update_deck_catalog", target.index, catalog=catalog)
        except (RuntimeError, ValueError) as error:
            return f"Saved {path.name}, but playback could not start: {error}"
        return f"Track {target.index + 1} playing {path.name}."

    def poll(self):
        if self._take is not None and self._take[1].done():
            target, take = self._take
            self._take = None
            try:
                result = take.result()
                if result is not None:
                    self._status = self._publish(target, *result)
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
