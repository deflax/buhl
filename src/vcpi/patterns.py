"""Reusable MIDI phrases and bar-quantized launches on the host timeline."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
import math
import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from vcpi.models import NUM_TRACKS

if TYPE_CHECKING:
    from vcpi.audio.client import RemoteAudioEngine
    from vcpi.timeline import TimelineSnapshot

TICKS_PER_BEAT = 960
MAX_PHRASE_TICKS = 256 * TICKS_PER_BEAT
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}")
_TRACK_NUMBERS = {str(n): n for n in range(1, NUM_TRACKS + 1)}
_EPSILON = 1e-6  # Round-off tolerance in ticks, not a scheduling window.


def beat_ticks(value: str) -> int:
    """Parse a beat position or duration without rounding to the event grid."""
    try:
        ticks = Fraction(value) * TICKS_PER_BEAT
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"Invalid beat value: {value}.") from error
    if ticks.denominator != 1:
        raise ValueError(f"Beat value {value} isn't on the 1/{TICKS_PER_BEAT}-beat grid.")
    return int(ticks)


def beat_text(ticks: int) -> str:
    return str(Fraction(ticks, TICKS_PER_BEAT))


def _name(value: object) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value) or value == "off":
        raise ValueError("Use a name of 1–32 letters, digits, hyphens or underscores (not 'off').")
    return value


def _int(value: object, minimum: int, maximum: int, label: str) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be {minimum}–{maximum}.")
    return value


@dataclass(frozen=True, order=True)
class PhraseNote:
    start: int
    pitch: int
    length: int
    velocity: int


@dataclass(frozen=True)
class Phrase:
    length: int
    notes: tuple[PhraseNote, ...]

    @classmethod
    def build(cls, length: int, notes: Sequence[Sequence[int]]) -> Phrase:
        length = _int(length, 1, MAX_PHRASE_TICKS, "Phrase length in ticks")
        if not isinstance(notes, (list, tuple)):
            raise ValueError("Expected a list of phrase notes.")
        events: list[PhraseNote] = []
        for note in notes:
            if not isinstance(note, (list, tuple)) or len(note) != 4:
                raise ValueError("Expected note start, pitch, length and velocity.")
            start, pitch, duration, velocity = note
            start = _int(start, 0, length - 1, "Note start in ticks")
            pitch = _int(pitch, 0, 127, "MIDI pitch")
            duration = _int(duration, 1, length - start, "Note length in ticks")
            velocity = _int(velocity, 1, 127, "Velocity")
            events.append(PhraseNote(start, pitch, duration, velocity))
        events.sort()
        ends: dict[int, int] = {}
        for note in events:
            if ends.get(note.pitch, 0) > note.start:
                raise ValueError(f"Overlapping notes at MIDI pitch {note.pitch}.")
            ends[note.pitch] = note.start + note.length
        return cls(length, tuple(events))

    def saved(self) -> dict:
        return {"length": self.length, "notes": [
            [n.start, n.pitch, n.length, n.velocity] for n in self.notes
        ]}


@dataclass
class LaunchLibrary:
    phrases: dict[int, dict[str, Phrase]] = field(default_factory=dict)
    patterns: dict[str, tuple[tuple[int, str | None], ...]] = field(default_factory=dict)
    take_set: str = field(default_factory=lambda: uuid4().hex)

    def set_phrase(self, track: int, name: str, length: int, notes: Sequence[Sequence[int]]) -> Phrase:
        track = _int(track, 1, NUM_TRACKS, "Track")
        name = _name(name)
        phrase = Phrase.build(length, notes)
        self.phrases.setdefault(track, {})[name] = phrase
        return phrase

    def set_pattern(self, name: str, assignments: Iterable[tuple[int, str | None]]) -> None:
        name = _name(name)
        tracks: dict[int, str | None] = {}
        for track, phrase in assignments:
            track = _int(track, 1, NUM_TRACKS, "Track")
            if track in tracks:
                raise ValueError(f"Track {track} is assigned twice.")
            if phrase is not None and _name(phrase) not in self.phrases.get(track, ()):
                raise ValueError(f"Unknown phrase: {phrase} on track {track}.")
            tracks[track] = phrase
        if not tracks:
            raise ValueError("A pattern needs at least one track assignment.")
        self.patterns[name] = tuple(sorted(tracks.items()))

    def snapshot(self):
        return {
            "phrases": {str(track): {name: phrase.saved() for name, phrase in phrases.items()}
                        for track, phrases in self.phrases.items()},
            "patterns": {name: {str(t): p for t, p in tracks}
                         for name, tracks in self.patterns.items()},
        }

    @classmethod
    def from_saved(cls, data: Any) -> LaunchLibrary:
        if (not isinstance(data, dict) or data.keys() != {"phrases", "patterns"}
                or not all(isinstance(value, dict) for value in data.values())):
            raise ValueError("Expected launcher phrases and patterns.")
        library = cls()
        for track, phrases in data["phrases"].items():
            if track not in _TRACK_NUMBERS or not isinstance(phrases, dict):
                raise ValueError("Invalid phrase tracks.")
            for name, phrase in phrases.items():
                if not isinstance(phrase, dict) or phrase.keys() != {"length", "notes"}:
                    raise ValueError(f"Invalid phrase: {name}.")
                library.set_phrase(_TRACK_NUMBERS[track], name, phrase["length"], phrase["notes"])
        for name, tracks in data["patterns"].items():
            if not isinstance(tracks, dict) or not tracks.keys() <= _TRACK_NUMBERS.keys():
                raise ValueError(f"Invalid pattern tracks: {name}.")
            library.set_pattern(name, ((_TRACK_NUMBERS[t], p) for t, p in tracks.items()))
        return library


def _bar_after(beat: float, bar: float) -> float:
    return (math.floor(beat / bar) + 1) * bar


@dataclass
class _Boundary:
    beat: float
    revision: int

    def reached(self, sample: TimelineSnapshot, bar: float) -> bool:
        if sample.revision > self.revision:
            self.beat = _bar_after(sample.revision_beat, bar)
            self.revision = sample.revision
        return sample.running and sample.beat + 1e-9 >= self.beat


@dataclass
class _Launch:
    name: str
    boundary: _Boundary
    targets: tuple[tuple[int, str | None, int], ...]


@dataclass
class _Voice:
    name: str
    phrase: Phrase
    generation: int
    anchor: float
    revision: int
    reset_revision: int
    cursor: float = -1
    held: dict[int, float] = field(default_factory=dict)


class PatternPlayer:
    """Schedule phrases and apply changes at shared bar boundaries."""

    def __init__(self, engine: RemoteAudioEngine, bar: float) -> None:
        self.engine = engine
        self.bar = bar
        self.library = LaunchLibrary()
        self.active: dict[int, _Voice] = {}
        self.edits: dict[int, _Boundary] = {}
        self.pending: _Launch | None = None
        self.notice: str | None = None

    def _boundary(self, sample: TimelineSnapshot) -> _Boundary:
        return _Boundary(_bar_after(sample.beat, self.bar), sample.revision)

    def set_phrase(self, track: int, name: str, length: int, notes: Sequence[Sequence[int]],
                   sample: TimelineSnapshot) -> None:
        old = self.library.phrases.get(track, {}).get(name)
        phrase = self.library.set_phrase(track, name, length, notes)
        index = track - 1
        if old != phrase and (voice := self.active.get(index)) is not None and voice.name == name:
            self.edits[index] = self._boundary(sample)

    def _generation(self, index: int) -> int | None:
        track = self.engine.tracks[index] if index < len(self.engine.tracks) else None
        return track.generation if track is not None and track.source_type in ("vcv", "pd") else None

    def queue(self, name: str, sample: TimelineSnapshot) -> None:
        assignments = self.library.patterns.get(name)
        if assignments is None:
            raise ValueError(f"Unknown pattern: {name}.")
        targets: list[tuple[int, str | None, int]] = []
        for track, phrase in assignments:
            generation = self._generation(track - 1)
            if generation is None:
                raise ValueError(f"Track {track} must have a VCV or Pd source.")
            targets.append((track - 1, phrase, generation))
        self.pending = _Launch(name, self._boundary(sample), tuple(targets))
        self.notice = None

    def cancel(self) -> bool:
        if self.pending is None:
            return False
        self.pending = None
        self.notice = None
        return True

    def _release(self, index: int, voice: _Voice, mido: Any, now: float = math.inf) -> None:
        for pitch, end in tuple(voice.held.items()):
            if end <= now:
                del voice.held[pitch]
                self.engine.enqueue_midi(index, mido.Message("note_off", note=pitch),
                                         generation=voice.generation)

    def _retire(self, index: int, mido: Any) -> None:
        voice = self.active.pop(index, None)
        self.edits.pop(index, None)
        if voice is not None:
            self._release(index, voice, mido)

    def detach(self, index: int, mido: Any) -> None:
        self._retire(index, mido)
        if self.pending and any(track == index for track, _, _ in self.pending.targets):
            self.notice = f"Launch {self.pending.name} cancelled: track {index + 1} was cut."
            self.pending = None

    def silence(self, mido: Any) -> None:
        for index, voice in self.active.items():
            self._release(index, voice, mido)

    def reset(self, mido: Any) -> None:
        self.silence(mido)
        self.active.clear()
        self.edits.clear()
        self.pending = None
        self.notice = None

    def view(self):
        return {
            "active": {index + 1: voice.name for index, voice in sorted(self.active.items())},
            "queued": ({"name": self.pending.name, "bar": round(self.pending.boundary.beat / self.bar) + 1}
                       if self.pending else None),
            "notice": self.notice,
        }

    def tick(self, sample: TimelineSnapshot, mido: Any, audio_running: bool, stopped: bool) -> float:
        if not (self.pending or self.edits or self.active):
            return math.inf
        if stopped:
            self.silence(mido)
        pending = self.pending
        if ((pending and sample.revision < pending.boundary.revision)
                or any(sample.revision < edit.revision for edit in self.edits.values())):
            return math.inf
        ready = pending is not None and pending.boundary.reached(sample, self.bar)
        if pending and ready and not audio_running:
            pending.boundary = self._boundary(sample)
        if pending and ready and audio_running:
            self.pending = None
            changed = next((i for i, _, g in pending.targets if self._generation(i) != g), None)
            if changed is None:
                for index, name, generation in pending.targets:
                    self._retire(index, mido)
                    if name is not None:
                        self.active[index] = _Voice(name, self.library.phrases[index + 1][name], generation,
                                                    pending.boundary.beat, sample.revision, sample.reset_revision)
                self.notice = f"Launched {pending.name}."
            else:
                self.notice = f"Launch {pending.name} cancelled: track {changed + 1} changed."
        due = {index: edit.beat for index, edit in self.edits.items() if edit.reached(sample, self.bar)}
        for index in due:
            del self.edits[index]
        if not sample.running:
            return math.inf
        next_beat = min((edit.beat for edit in self.edits.values()), default=math.inf)
        if self.pending and audio_running:
            next_beat = min(next_beat, self.pending.boundary.beat)
        for index, voice in tuple(self.active.items()):
            if self._generation(index) != voice.generation:
                self._retire(index, mido)
                continue
            if voice.revision != sample.revision:
                self._release(index, voice, mido)
                if voice.reset_revision != sample.reset_revision:
                    voice.anchor = math.floor(sample.beat / self.bar) * self.bar
                    voice.cursor = -1
                    voice.reset_revision = sample.reset_revision
                else:
                    if sample.beat < voice.anchor:
                        # Keep the loop's phase even if the new clock jumps behind its original launch.
                        period = voice.phrase.length / TICKS_PER_BEAT
                        voice.anchor += math.floor((sample.beat - voice.anchor) / period) * period
                    voice.cursor = (sample.beat - voice.anchor) * TICKS_PER_BEAT + _EPSILON
                voice.revision = sample.revision
            if index in due and voice.phrase != (phrase := self.library.phrases[index + 1][voice.name]):
                self._release(index, voice, mido)
                voice.phrase = phrase
                voice.anchor = due[index]
                voice.cursor = -1
            next_beat = min(next_beat, self._tick_voice(index, voice, sample.beat, mido, audio_running))
        return next_beat

    def _tick_voice(self, index: int, voice: _Voice, beat: float, mido: Any, audio_running: bool) -> float:
        now = (beat - voice.anchor) * TICKS_PER_BEAT + _EPSILON
        if now < 0:
            return voice.anchor
        self._release(index, voice, mido, now)
        phrase = voice.phrase
        position = max(now, voice.cursor)
        base = math.floor(position / phrase.length) * phrase.length
        end = bisect_right(phrase.notes, position - base, key=lambda n: n.start)
        if audio_running and now > voice.cursor:
            first = bisect_right(phrase.notes, voice.cursor - base, hi=end, key=lambda n: n.start)
            for i in range(first, end):
                note = phrase.notes[i]
                gate = base + note.start + note.length
                if gate > now:
                    self.engine.enqueue_midi(index, mido.Message("note_on", note=note.pitch, velocity=note.velocity),
                                             generation=voice.generation)
                    voice.held[note.pitch] = gate
        voice.cursor = position
        start = phrase.notes[end].start if end < len(phrase.notes) else phrase.length
        next_tick = min(base + start, min(voice.held.values(), default=math.inf))
        return voice.anchor + next_tick / TICKS_PER_BEAT
