"""Capture routed MIDI notes into a private, single-pass phrase take."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import logging
import math
from threading import Lock
from typing import TYPE_CHECKING

from vcpi.models import NUM_TRACKS
from vcpi.patterns import MAX_PHRASE_TICKS, TICKS_PER_BEAT

if TYPE_CHECKING:
    from vcpi.audio.client import RemoteAudioEngine
    from vcpi.controllers.beatstep_pro import BeatStepProController
    from vcpi.controllers.midi_input import MidiInputController
    from vcpi.timeline import MusicalTimeline

logger = logging.getLogger(__name__)

# A complete take must fit back through the command socket as one phrase edit.
_MAX_NOTES = 2048
_EPSILON = 1e-6
_Note = tuple[int, int, int, int]
BEATSTEP_REC_OWNER = object()


def _validate_length(length: int) -> None:
    if type(length) is not int or not 1 <= length <= MAX_PHRASE_TICKS:
        raise ValueError(f"Phrase length must be positive and no longer than {MAX_PHRASE_TICKS // TICKS_PER_BEAT} beats.")


@dataclass
class _Take:
    owner: object
    track: int
    generation: int
    source: str
    inputs: tuple[BeatStepProController | MidiInputController, ...]
    channels: frozenset[int]
    length: int
    start: float
    revision: int
    stop_revision: int
    state: str = "armed"
    reason: str | None = None
    name: str | None = None
    notes: list[_Note] = field(default_factory=list)
    held: dict[int, tuple[object, int, int, int]] = field(default_factory=dict)
    last_end: dict[int, int] = field(default_factory=dict)
    position: int = 0


class PhraseRecorder:
    def __init__(self, engine: RemoteAudioEngine, timeline: MusicalTimeline) -> None:
        self._engine = engine
        self._timeline = timeline
        self._lock = Lock()
        self._take: _Take | None = None
        self._default_length = round(timeline.BAR * TICKS_PER_BEAT)
        self._capture_lengths: dict[int, int] = {}

    def capture_length(self, index: int) -> int:
        with self._lock:
            return self._capture_lengths.get(index, self._default_length)

    def capture_lengths(self) -> dict[int, int]:
        with self._lock:
            return self._capture_lengths.copy()

    def restore_capture_lengths(self, lengths: dict[int, int]) -> None:
        with self._lock:
            self._capture_lengths = {index: length for index, length in lengths.items()
                                     if length != self._default_length}

    def set_capture_length(self, index: int, length: int) -> None:
        if type(index) is not int or not 0 <= index < NUM_TRACKS:
            raise ValueError(f"Track must be 1–{NUM_TRACKS}.")
        _validate_length(length)
        with self._lock:
            self._remember_length(index, length)

    def _remember_length(self, index: int, length: int) -> None:
        if length == self._default_length:
            self._capture_lengths.pop(index, None)
        else:
            self._capture_lengths[index] = length

    @staticmethod
    def _channels(routes: Mapping[int, int], index: int) -> frozenset[int]:
        return frozenset(ch for ch, target in routes.items() if target == index)

    def _next_bar(self, beat: float) -> float:
        bar = self._timeline.BAR
        return (math.floor(beat / bar) + 1) * bar

    def arm(self, owner: object, index: int, length: int, *, source: str,
            inputs: tuple[BeatStepProController | MidiInputController, ...],
            routes: Mapping[int, int]) -> dict[str, object]:
        _validate_length(length)
        with self._lock:
            if self._take is not None and self._take.state in ("armed", "recording", "ready"):
                raise ValueError("A MIDI take is already open. Finish or cancel it before arming another.")
            tracks = self._engine.tracks
            track = tracks[index] if type(index) is int and 0 <= index < len(tracks) else None
            channels = self._channels(routes, index)
            if track is None or track.source_type not in ("vcv", "pd") or not channels:
                raise ValueError("Choose a VCV or Pd track routed from the selected MIDI source.")
            sample = self._timeline.snapshot()
            self._take = take = _Take(owner, index, track.generation, source, inputs, channels, length,
                                      self._next_bar(sample.beat), sample.revision, sample.stop_revision)
            self._remember_length(index, length)
            return self._view(take)

    def cancel(self, owner: str | None = None) -> None:
        with self._lock:
            if self._take is not None and (owner is None or self._take.owner == owner):
                self._take = None

    def cancel_beatstep(self) -> bool:
        """Only the physical Rec button owns this take; F6 may have its own."""
        with self._lock:
            take = self._take
            if take is None or take.owner is not BEATSTEP_REC_OWNER or take.state not in ("armed", "recording"):
                return False
            self._interrupt(take, "Cancelled with BeatStep Rec.")
            if take.state == "cancelled":
                logger.info("[SEQ] BeatStep Rec cancelled on track %d", take.track + 1)
            return True

    def routes_changed(self) -> None:
        with self._lock:
            take = self._take
            if (take is not None and take.source == "generic"
                    and self._channels(self._engine.channel_map, take.track) != take.channels):
                self._interrupt(take, "MIDI routing changed.")

    def inputs_changed(self, source: str) -> None:
        with self._lock:
            take = self._take
            if take is not None and take.source == source:
                self._interrupt(take, "MIDI input changed.")

    def _interrupt(self, take: _Take, reason: str) -> None:
        # A pass may already have ended since the editor last polled it.
        self._advance(take)
        if take.state in ("armed", "recording"):
            self._abort(take, reason)

    @staticmethod
    def _abort(take: _Take, reason: str) -> None:
        take.state, take.reason = "cancelled", reason
        take.notes.clear()
        take.held.clear()

    @staticmethod
    def _end_note(take: _Take, pitch: int, end: int) -> None:
        _, _, start, velocity = take.held.pop(pitch)
        end = min(take.length, max(start + 1, end))
        take.notes.append((start, pitch, end - start, velocity))
        take.last_end[pitch] = end

    def _advance(self, take: _Take) -> None:
        if take.state not in ("armed", "recording"):
            return
        if any(not ctrl.port_name for ctrl in take.inputs):
            self._abort(take, "MIDI input changed.")
            return
        track = self._engine.tracks[take.track]
        if track is None or track.source_type not in ("vcv", "pd") or track.generation != take.generation:
            self._abort(take, "The target track changed.")
            return
        sample = self._timeline.snapshot()
        stopped = sample.stop_revision != take.stop_revision
        if stopped and (sample.running or sample.stop_revision != take.stop_revision + 1
                        or sample.revision != take.revision):
            self._abort(take, "Transport stopped.")
            return
        if sample.revision != take.revision:
            if take.state == "recording":
                self._abort(take, "Clock position changed during recording.")
                return
            take.start = self._next_bar(sample.revision_beat)
            take.revision = sample.revision
        position = math.floor((sample.beat - take.start) * TICKS_PER_BEAT + _EPSILON)
        if stopped and position < take.length:
            self._abort(take, "Transport stopped.")
            return
        if position < 0 or (not sample.running and not stopped):
            return
        if position >= take.length:
            for pitch in tuple(take.held):
                self._end_note(take, pitch, take.length)
            take.state = "ready"
        else:
            take.state = "recording"
            take.position = max(take.position, position)

    def note(self, source: object, index: int, generation: int, channel: int, pitch: int, velocity: int) -> None:
        # Idle input does not sample the timeline or contend with editor reads.
        take = self._take
        if (take is None or take.state not in ("armed", "recording")
                or index != take.track or generation != take.generation
                or channel not in take.channels or source not in take.inputs):
            return
        with self._lock:
            if self._take is not take:
                return
            self._advance(take)
            if take.state != "recording":
                return
            previous = take.held.get(pitch)
            if not velocity:
                if previous is not None and previous[:2] == (source, channel):
                    self._end_note(take, pitch, take.position)
                return
            if previous is not None:
                if previous[2] == take.position:
                    take.held[pitch] = (source, channel, take.position, velocity)
                    return
                self._end_note(take, pitch, take.position)
            position = max(take.position, take.last_end.get(pitch, 0))
            if position < take.length:
                if len(take.notes) + len(take.held) >= _MAX_NOTES:
                    self._abort(take, f"The take exceeded {_MAX_NOTES} notes.")
                    return
                take.held[pitch] = (source, channel, position, velocity)

    def _view(self, take: _Take) -> dict[str, object]:
        return {"state": take.state, "track": take.track + 1, "reason": take.reason, "name": take.name,
                "bar": round(take.start / self._timeline.BAR) + 1,
                "count": len(take.notes), "position": take.position, "length": take.length}

    def read(self, owner: object) -> dict[str, object]:
        with self._lock:
            take = self._take
            if take is None or take.owner != owner:
                return {"state": "idle"}
            return self._view(take)

    def read_beatstep(self) -> dict[str, object]:
        return self.read(BEATSTEP_REC_OWNER)

    def poll(self, publish: Callable[[int, int, list[_Note]], str]) -> None:
        """Finalize one pass on the daemon thread, never in the MIDI callback."""
        if self._take is None:
            return
        with self._lock:
            take = self._take
            if take is None:
                return
            self._advance(take)
            if take.state != "ready":
                return
            if not take.notes:
                take.state = "empty"
                if take.owner is BEATSTEP_REC_OWNER:
                    logger.info("[SEQ] BeatStep Rec found no notes on track %d", take.track + 1)
                return
        try:
            name = publish(take.track + 1, take.length, take.notes)
        except (OSError, ValueError) as error:
            logger.warning("[SEQ] Could not save MIDI take on track %d: %s", take.track + 1, error)
            with self._lock:
                take.state = "failed"
                take.reason = f"Could not save MIDI take: {error}"
        else:
            with self._lock:
                take.state = "saved"
                take.name = name
            if take.owner is BEATSTEP_REC_OWNER:
                logger.info("[SEQ] BeatStep Rec saved %s on track %d", name, take.track + 1)
