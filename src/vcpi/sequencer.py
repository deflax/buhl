"""Play named patterns on the host's shared musical timeline."""
from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING

from vcpi.patterns import LaunchLibrary, PatternPlayer, Phrase
from vcpi.sessions.phrase_takes import PhraseTakeStore

if TYPE_CHECKING:
    from vcpi.host import VcpiCore

logger = logging.getLogger(__name__)
_NOTE_NAMES = {
    "c": 0, "c#": 1, "db": 1, "d": 2, "d#": 3, "eb": 3,
    "e": 4, "fb": 4, "e#": 5, "f": 5, "f#": 6, "gb": 6,
    "g": 7, "g#": 8, "ab": 8, "a": 9, "a#": 10, "bb": 10,
    "b": 11, "cb": -1, "b#": 12,
}
_NOTE_RE = re.compile(r"^([A-Ga-g][#b]?)(-1|\d)?$")
_MIDI_TO_NAME = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name_to_midi(name: str, default_octave: int = 4) -> int:
    """Convert a note name such as C, Db3 or F#6 to a MIDI note number."""
    match = _NOTE_RE.fullmatch(name.strip()) if isinstance(name, str) else None
    if not match:
        raise ValueError(f"invalid note name: {name!r}")
    octave = int(match.group(2)) if match.group(2) is not None else default_octave
    midi = (octave + 1) * 12 + _NOTE_NAMES[match.group(1).lower()]
    if not 0 <= midi <= 127:
        raise ValueError(f"MIDI note {midi} out of range for {name!r}")
    return midi


def midi_to_note_name(midi: int) -> str:
    return f"{_MIDI_TO_NAME[midi % 12]}{midi // 12 - 1}"


class Sequencer:
    POLL_SECONDS = 0.01

    def __init__(self, host: VcpiCore):
        self._host = host
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Condition()
        self._stop_revision = 0
        self._clock_revision = 0
        self._launcher_revision = 0
        self._patterns = PatternPlayer(host.engine, host.timeline.BAR)
        self._take_store: PhraseTakeStore | None = None

    def detach_track(self, track_index):
        from vcpi import deps
        with self._lock:
            self._patterns.detach(track_index, deps.mido)

    def start(self):
        """Wake or start the worker without changing musical transport."""
        with self._lock:
            if not self._running:
                self._running = True
                self._thread = threading.Thread(target=self._run, name="vcpi-sequencer", daemon=True)
                self._thread.start()
            self._lock.notify()

    def stop(self):
        """Shut down the worker and release its held notes."""
        from vcpi import deps
        with self._lock:
            self._running = False
            self._lock.notify()
            thread, self._thread = self._thread, None
        if thread is not None:
            thread.join()
        with self._lock:
            self._patterns.reset(deps.mido)

    def _tick(self, sample, mido):
        """Schedule one timeline sample; return the next wait."""
        with self._lock:
            if sample.stop_revision < self._stop_revision or sample.revision < self._clock_revision:
                return self.POLL_SECONDS
            audio_running = self._host.engine.running
            stopped = not sample.running or not audio_running or sample.stop_revision != self._stop_revision
            self._stop_revision = sample.stop_revision
            self._clock_revision = sample.revision
            next_beat = self._patterns.tick(sample, mido, audio_running, stopped)
            return min(self.POLL_SECONDS, max(0.0001, (next_beat - sample.beat) * 60 / sample.bpm))

    def _run(self):
        from vcpi import deps
        try:
            if deps.mido is None:
                raise RuntimeError("mido not available, sequencer cannot run")
            with self._lock:
                while self._running:
                    delay = (self._tick(self._host.timeline.snapshot(), deps.mido)
                             if self._patterns.active or self._patterns.pending is not None else None)
                    self._lock.wait(delay)
        except Exception:
            logger.exception("[SEQ] playback failed")
        finally:
            with self._lock:
                self._running = False
                self._patterns.silence(deps.mido)

    def set_phrase(self, track, name, length, notes, *, revision=None):
        with self._lock:
            self._check_launcher_revision(revision)
            self._patterns.set_phrase(track, name, length, notes, self._host.timeline.snapshot())
            self._launcher_revision += 1

    def poll_recording(self) -> None:
        self._host.midi.phrase_recorder.poll(self._save_take)

    def _save_take(self, track: int, length: int, notes: list[tuple[int, int, int, int]]) -> str:
        # All definition writes are serialized on the daemon thread. Leave the
        # playback lock free while writing the raw take to disk.
        if self._take_store is None:
            self._take_store = PhraseTakeStore(self._host.session_path)
        library = self._patterns.library
        phrase = Phrase.build(length, notes)
        name = self._take_store.save(library, track, phrase)
        with self._lock:
            library.phrases.setdefault(track, {})[name] = phrase
            self._launcher_revision += 1
        return name

    def set_pattern(self, name, assignments, *, revision=None):
        with self._lock:
            self._check_launcher_revision(revision)
            self._patterns.library.set_pattern(name, assignments)
            self._launcher_revision += 1

    def _check_launcher_revision(self, revision):
        if revision is not None and revision != self._launcher_revision:
            raise ValueError("The library changed. Reload before saving.")

    def launcher_editor_view(self):
        with self._lock:
            return {"revision": self._launcher_revision, "library": self._patterns.library.snapshot()}

    def launcher_editor_update(self, seen_revision: int | None):
        with self._lock:
            return self.launcher_editor_view() if seen_revision != self._launcher_revision else None

    def queue_pattern(self, name):
        with self._lock:
            self._patterns.queue(name, self._host.timeline.snapshot())
        self.start()

    def cancel_pattern(self):
        with self._lock:
            return self._patterns.cancel()

    def launcher_view(self):
        with self._lock:
            sample = self._host.timeline.cached_snapshot
            state = ("transport stopped" if not sample.running else
                     "audio stopped" if not self._host.engine.running else
                     "running" if self._running and self._patterns.active else "idle")
            return {**self._patterns.view(), "state": state}

    def launcher_snapshot(self):
        with self._lock:
            return self._patterns.library.snapshot()

    def phrase_definitions(self, track: int) -> dict[str, Phrase]:
        with self._lock:
            return self._patterns.library.phrases.get(track, {}).copy()

    def listed_phrases(self) -> dict[int, tuple[str, ...]]:
        with self._lock:
            return {track: tuple(phrases) for track, phrases in self._patterns.library.phrases.items()}

    def pattern_definitions(self) -> dict[str, tuple[tuple[int, str | None], ...]]:
        with self._lock:
            return self._patterns.library.patterns.copy()

    def checkpoint_launcher(self):
        with self._lock:
            library = self._patterns.library
            return library.take_set, library.snapshot()

    def playback_view(self):
        with self._lock:
            return {"launcher": self.launcher_view(),
                    "patterns": list(self._patterns.library.patterns),
                    "tracks": [track.name if track is not None else None for track in self._host.engine.tracks]}

    def restore(self, library: LaunchLibrary) -> None:
        """Replace definitions without arming or launching them."""
        from vcpi import deps
        with self._lock:
            self._patterns.reset(deps.mido)
            self._patterns.library = library
            self._launcher_revision += 1
