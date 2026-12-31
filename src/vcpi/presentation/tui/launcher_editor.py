"""Draft editors for the live sequencer's phrase and pattern library."""

from collections.abc import Callable
from typing import Any, final

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label, OptionList, Select

from vcpi.models import NUM_TRACKS
from vcpi.patterns import TICKS_PER_BEAT, beat_text, beat_ticks
from vcpi.presentation.terminal_text import terminal_literal
from vcpi.sequencer import midi_to_note_name, note_name_to_midi

_KEEP = ""
_OFF = "off"
_EMPTY_NOTE = ("", "", "", "100")


def _button(label: str, id: str) -> Button:
    return Button(label, id=id, classes="panel-action")


@final
class LauncherEditor(Vertical):
    DEFAULT_CSS = """
    LauncherEditor { height: 1fr; }
    LauncherEditor .library-row { height: 3; }
    LauncherEditor .library-actions { height: 1; }
    LauncherEditor .library-row Input, LauncherEditor .library-row Select { width: 1fr; }
    LauncherEditor Button { margin-right: 1; }
    LauncherEditor .library-row Button { margin-top: 1; }
    LauncherEditor #seq-pattern-draft, LauncherEditor #seq-phrase-draft { height: 1fr; }
    LauncherEditor OptionList { height: 1fr; min-height: 2; }
    LauncherEditor #seq-pitches { width: 2fr; }
    """

    def __init__(self, submit: Callable[[dict[str, object]], bool], report: Callable[[str], None]):
        super().__init__(id="seq-library")
        self._submit = submit
        self._report = report
        self.kind = "pattern"
        self._view: dict[str, Any] | None = None
        self._selected = ""
        self._changed = False
        self._length_base = "4"
        self._note_base = _EMPTY_NOTE
        self._note_index: int | None = None
        self._track_names: list[str | None] = []
        self._notes: list[tuple[int, int, int, int]] = []
        self._assignments: dict[str, str | None] = {}

        self._records: Select[str] = Select([("New pattern", "")], allow_blank=False, id="seq-record")
        self._name_input = Input(placeholder="New pattern name", id="seq-name", max_length=32)
        self._save = _button("Save", "seq-save-definition")
        self._reload = _button("Reload", "seq-reload-library")
        self._tracks = OptionList(id="seq-pattern-tracks")
        self._choice: Select[str] = Select([("Keep playing", _KEEP), ("Stop sequencing", _OFF)],
                                           allow_blank=False, id="seq-assignment")
        self._pattern_form = Vertical(Label("Pick a track, then choose its action. Only VCV and Pd can launch."),
                                      self._tracks, self._choice, id="seq-pattern-draft")

        self._length = Input("4", placeholder="Loop length in beats", id="seq-length")
        self._events = OptionList(id="seq-phrase-notes")
        self._start = Input(placeholder="Start (beats)", id="seq-note-start")
        self._pitches = Input(placeholder="Pitches (C4+E4)", id="seq-pitches")
        self._duration = Input(placeholder="Length (beats)", id="seq-note-length")
        self._velocity = Input("100", placeholder="Velocity", id="seq-note-velocity")
        self._note_fields = (self._start, self._pitches, self._duration, self._velocity)
        self._apply_note = _button("Add note", "seq-apply-note")
        self._new_note = _button("New note", "seq-new-note")
        self._remove_note = _button("Remove note", "seq-remove-note")
        self._record = _button("Record MIDI", "seq-record-midi")
        self._record_target: Select[tuple[int, str]] = Select([], prompt="MIDI source", id="seq-record-track")
        self._arm = _button("Arm", "seq-record-arm")
        self._discard = _button("Discard / Back", "seq-record-discard")
        self._use = _button("Use take", "seq-record-use")
        self._record_status = Label("", id="seq-record-status", markup=False)
        self._record_form = Vertical(
            self._record_status, Horizontal(self._record_target, self._arm, classes="library-row"),
            Horizontal(self._use, self._discard, classes="library-actions"), id="seq-midi-take",
        )
        self._record_state: dict[str, Any] | None = None
        self._phrase_form = Vertical(
            Horizontal(Label("Loop beats"), self._length, classes="library-row"),
            Label("Start · Pitch · Length · Velocity (Enter on a note to edit)"),
            self._events,
            Horizontal(*self._note_fields, classes="library-row"),
            Horizontal(self._apply_note, self._new_note, self._remove_note, self._record, classes="library-actions"),
            id="seq-phrase-draft",
        )
        self._definition_controls = Horizontal(
            self._records, self._name_input, self._save, self._reload, classes="library-row",
        )

    def compose(self) -> ComposeResult:
        yield self._definition_controls
        yield self._pattern_form
        yield self._phrase_form
        yield self._record_form

    def on_mount(self) -> None:
        self._pattern_form.display = False
        self._phrase_form.display = False
        self._record_form.display = False
        self._save.disabled = True

    @property
    def dirty(self) -> bool:
        return (self._changed or self._name_input.value != self._selected
                or (self.kind == "phrase" and (self._length.value != self._length_base or self._note_dirty())))

    def _note_dirty(self) -> bool:
        return tuple(field.value for field in self._note_fields) != self._note_base

    @property
    def capture_open(self) -> bool:
        return self._record_form.display

    @property
    def capture_running(self) -> bool:
        return self._record_state is not None and self._record_state["state"] in ("armed", "recording")

    def _record_command(self, command: str, **fields: object) -> None:
        if self._submit({"record": command, **fields}):
            self.disabled = True

    def _arm_recording(self) -> None:
        target = self._record_target.value
        if not isinstance(target, tuple):
            self._report("Choose a MIDI source and VCV or Pd track first.")
            return
        try:
            length = beat_ticks(self._length.value)
        except ValueError as error:
            self._report(str(error))
            return
        track, source = target
        self._record_command("arm", track=track, length=length, source=source)

    def record_reply(self, data: dict[str, Any] | None, *, command: bool = True) -> None:
        if command:
            self.disabled = False
        if data is None or data == self._record_state:
            return
        self._record_state = data
        state = data["state"]
        if state in ("idle", "used"):
            self._record_form.display = False
            self._definition_controls.display = True
            self._phrase_form.display = True
            if state == "used":
                self._notes = [tuple(note) for note in data["notes"]]
                self._length.value = beat_text(data["length"])
                self._changed = True
                self._refresh_notes()
                self._load_note(None)
                self._report("Take in draft. Edit or Save to publish the phrase.")
            self._record.focus()
            return
        self._record_form.display = True
        self._definition_controls.display = False
        self._phrase_form.display = False
        self._arm.disabled = True
        self._record_target.disabled = state != "setup"
        self._use.disabled = state != "ready" or data["count"] == 0
        if state == "setup":
            choices = []
            for row in data["targets"]:
                track, source = row["track"], row["source"]
                label = "BeatStep" if source == "beatstep" else "Generic MIDI"
                choices.append((f"{label} · {track:02} · {terminal_literal(row['name'])}", (track, source)))
            self._record_target.set_options(choices)
            self._arm.disabled = not choices
            if choices:
                self._record_target.value = choices[0][1]
                self._record_target.focus()
                message = f"Record one pass ({self._length.value or 'unspecified'} beats). Use take replaces the draft notes."
            else:
                message = "Connect a MIDI input with a route to VCV or Pd. See F5 MIDI."
        elif state == "armed":
            message = f"Armed · track {data['track']} · starts at shared bar {data['bar']}"
        elif state == "recording":
            elapsed = data["position"] / TICKS_PER_BEAT
            message = f"Recording track {data['track']} · {elapsed:.1f} / {beat_text(data['length'])} beats"
        elif state == "ready":
            message = (f"Take ready · {data['count']} notes · Use take or discard."
                       if data["count"] else "No notes recorded. Discard to return to the draft.")
            target = self._discard if self._use.disabled else self._use
            target.focus()
        else:
            message = f"Recording cancelled · {data['reason']}"
        self._record_status.update(message)

    def open(self, kind: str) -> None:
        if self.kind != kind:
            self.kind = kind
            self._selected = ""
        if self._view is not None:
            self._populate(self._selected)
        else:
            self.reload()

    def reload(self) -> None:
        if self._submit({"editor": "read"}):
            self.disabled = True

    def show_tracks(self, names: list[str | None]) -> None:
        if names != self._track_names:
            self._track_names = names
            if self.display and self.kind == "pattern" and self._view is not None:
                self._refresh_tracks()

    def reply(self, request: dict[str, Any], data: dict[str, Any] | None) -> None:
        self.disabled = False
        if data is not None:
            self._view = data
            self._populate(request.get("name", self._selected))

    def _populate(self, selected: str) -> None:
        assert self._view is not None
        library = self._view["library"]
        entries = library[self.kind + "s"]
        self._selected = selected if selected in entries else ""
        with self.prevent(Select.Changed):
            self._records.set_options([(f"New {self.kind}", ""), *((name, name) for name in sorted(entries))])
            self._records.value = self._selected
        self._name_input.placeholder = f"New {self.kind} name"
        self._name_input.value = self._selected
        self._name_input.disabled = bool(self._selected)
        self._changed = False
        self._save.disabled = False
        self._pattern_form.display = self.kind == "pattern"
        self._phrase_form.display = self.kind == "phrase"
        if self.kind == "pattern":
            self._assignments = dict(entries.get(self._selected, {}))
            with self.prevent(Select.Changed):
                self._choice.set_options([("Keep playing", _KEEP), ("Stop sequencing", _OFF),
                                          *((f"Play {name}", name) for name in sorted(library["phrases"]))])
            self._refresh_tracks(index=0)
        else:
            entry = entries.get(self._selected)
            self._length_base = beat_text(entry["length"]) if entry else "4"
            self._length.value = self._length_base
            self._notes = [tuple(note) for note in entry["notes"]] if entry else []
            self._refresh_notes()
            self._load_note(None)

    def _track_label(self, index: int) -> Text:
        name = self._track_names[index] if index < len(self._track_names) else None
        track = str(index + 1)
        if track in self._assignments:
            phrase = self._assignments[track]
            action = f"Play {phrase}" if phrase is not None else "Stop sequencing"
        else:
            action = "Keep playing"
        return Text(f"{index + 1:02} · {terminal_literal(name or 'Empty')} → {action}")

    def _refresh_tracks(self, index: int | None = None) -> None:
        selected = self._tracks.highlighted if index is None else index
        self._tracks.clear_options().add_options(self._track_label(i) for i in range(NUM_TRACKS))
        self._tracks.highlighted = selected if selected is not None else 0
        self._sync_assignment()

    def _sync_assignment(self) -> None:
        index = self._tracks.highlighted
        if index is not None:
            value = self._assignments.get(str(index + 1), _KEEP)
            with self.prevent(Select.Changed):
                self._choice.value = value if value is not None else _OFF

    def _refresh_notes(self) -> None:
        self._events.clear_options().add_options(
            f"{beat_text(start):>6}   {midi_to_note_name(pitch):<5}   {beat_text(length):>6}   {velocity}"
            for start, pitch, length, velocity in self._notes
        )

    def _load_note(self, index: int | None) -> None:
        self._note_index = index
        if index is None:
            self._note_base = _EMPTY_NOTE
        else:
            start, pitch, length, velocity = self._notes[index]
            self._note_base = (beat_text(start), midi_to_note_name(pitch), beat_text(length), str(velocity))
        for field, value in zip(self._note_fields, self._note_base):
            field.value = value
        self._apply_note.label = "Add note" if index is None else "Update note"
        self._remove_note.disabled = index is None

    def _write_note(self) -> None:
        try:
            start = beat_ticks(self._start.value)
            length = beat_ticks(self._duration.value)
            velocity = int(self._velocity.value)
            pitches = [note_name_to_midi(note) for note in self._pitches.value.split("+")]
            if not (0 <= start and 0 < length and 1 <= velocity <= 127):
                raise ValueError("Start must be nonnegative, length positive and velocity 1–127.")
        except ValueError as error:
            self._report(str(error))
            return
        index = self._note_index
        if index is not None:
            del self._notes[index]
        self._notes.extend((start, pitch, length, velocity) for pitch in pitches)
        self._notes.sort()
        self._changed = True
        self._refresh_notes()
        self._load_note(None)
        self._start.focus()
        self._report("Note draft updated. Save to publish the phrase.")

    def _save_definition(self) -> None:
        if self._view is None:
            return
        name = self._name_input.value.strip()
        if not name or (not self._selected and name in self._view["library"][self.kind + "s"]):
            self._report("Enter a new name, or select the existing definition to edit it.")
            return
        if self.kind == "phrase":
            if self._note_dirty():
                self._report("Add or update the note before saving, or choose New note to clear the fields.")
                return
            try:
                value = {"length": beat_ticks(self._length.value), "notes": self._notes.copy()}
            except ValueError as error:
                self._report(str(error))
                return
        else:
            value = self._assignments.copy()
        if self._submit({"editor": self.kind, "name": name, "value": value, "revision": self._view["revision"]}):
            self.disabled = True

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select is self._records and isinstance(event.value, str) and event.value != self._selected:
            if self.dirty:
                with self.prevent(Select.Changed):
                    self._records.value = self._selected
                self._report("Save or reload the draft before selecting another definition.")
            else:
                self._populate(event.value)
        elif event.select is self._choice and isinstance(event.value, str):
            index = self._tracks.highlighted
            if index is not None:
                track = str(index + 1)
                previous = self._assignments.get(track, _KEEP)
                value = None if event.value == _OFF else event.value
                if previous == value:
                    return
                if event.value == _KEEP:
                    self._assignments.pop(track, None)
                else:
                    self._assignments[track] = value
                self._tracks.replace_option_prompt_at_index(index, self._track_label(index))
                self._changed = True

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list is self._tracks:
            self._sync_assignment()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list is self._tracks:
            self._choice.focus()
        elif event.option_list is self._events:
            if self._note_dirty():
                self._report("Apply the current note fields or choose New note before selecting another note.")
                return
            self._load_note(event.option_index)
            self._start.focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button is self._save:
            self._save_definition()
        elif event.button is self._reload:
            self.reload()
        elif event.button is self._apply_note:
            self._write_note()
        elif event.button is self._new_note:
            self._load_note(None)
            self._start.focus()
        elif event.button is self._record:
            if self._note_dirty():
                self._report("Apply the current note fields or choose New note first.")
            else:
                self._record_command("options")
        elif event.button is self._arm:
            self._arm_recording()
        elif event.button is self._discard:
            self._record_command("cancel")
        elif event.button is self._use:
            self._record_command("use")
        elif event.button is self._remove_note and self._note_index is not None:
            del self._notes[self._note_index]
            self._changed = True
            self._refresh_notes()
            self._load_note(None)
            self._report("Note removed from the draft. Save to publish the phrase.")
