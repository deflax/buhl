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
    LauncherEditor #seq-phrase-notes { min-height: 3; }
    LauncherEditor #seq-pitches { width: 2fr; }
    """

    def __init__(self, submit: Callable[[dict[str, object]], bool], report: Callable[[str], None]):
        super().__init__(id="seq-library")
        self._submit = submit
        self._report = report
        self.kind = "pattern"
        self._view: dict[str, Any] | None = None
        self.library_revision: int | None = None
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

        self._slot = 1
        self._phrase_track: Select[int] = Select(
            [(f"Track {slot:02}", slot) for slot in range(1, NUM_TRACKS + 1)],
            value=self._slot, allow_blank=False, id="seq-phrase-track",
        )
        self._length = Input("4", placeholder="Loop length in beats", id="seq-length")
        self._events = OptionList(id="seq-phrase-notes")
        self._events.border_title = "Notes · Start / Pitch / Length / Velocity"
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
        self._set_length = _button("Set length", "seq-record-set-length")
        self._capture_length = Input("4", placeholder="Beats to record", id="seq-record-length")
        self._back = _button("Back", "seq-record-back")
        self._record_status = Label("", id="seq-record-status", markup=False)
        self._record_form = Vertical(
            self._record_status,
            Horizontal(self._record_target, Label("Capture beats"), self._capture_length, classes="library-row"),
            Horizontal(self._arm, self._set_length, self._back, classes="library-actions"), id="seq-midi-take",
        )
        self._record_state: dict[str, Any] | None = None
        self._phrase_form = Vertical(
            Horizontal(self._phrase_track, Label("Loop beats"), self._length, classes="library-row"),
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

    def _submit_length(self, *, arm: bool) -> None:
        try:
            length = beat_ticks(self._capture_length.value)
        except ValueError as error:
            self._report(str(error))
            return
        if not arm:
            self._record_command("length", track=self._slot, length=length)
            return
        target = self._record_target.value
        if not isinstance(target, tuple):
            self._report("Choose a MIDI source and VCV or Pd track first.")
            return
        track, source = target
        self._record_command("arm", track=track, length=length, source=source)

    def record_reply(self, reply: dict[str, Any] | None, *, command: bool = True) -> None:
        if command:
            self.disabled = False
        if reply is None:
            return
        data = reply["recording"]
        if not command and data == self._record_state:
            return
        self._record_state = data
        state = data["state"]
        if state == "idle":
            self._record_form.display = False
            self._definition_controls.display = True
            self._phrase_form.display = True
            self._record.focus()
            return
        self._record_form.display = True
        self._definition_controls.display = False
        self._phrase_form.display = False
        self._arm.disabled = True
        self._record_target.disabled = self._capture_length.disabled = state != "setup"
        self._set_length.disabled = state != "setup"
        self._back.label = "Cancel" if self.capture_running else "Back"
        if state == "setup":
            self._capture_length.value = beat_text(data["length"])
            selected = self._record_target.value
            choices = []
            for row in data["targets"]:
                track, source = row["track"], row["source"]
                if track != self._slot:
                    continue
                label = "BeatStep" if source == "beatstep" else "Generic MIDI"
                choices.append((f"{label} · {track:02} · {terminal_literal(row['name'])}", (track, source)))
            self._record_target.set_options(choices)
            self._arm.disabled = not choices
            if choices:
                self._record_target.value = next((v for _, v in choices if v == selected), choices[0][1])
                self._record_target.focus()
                message = "One pass. Nonempty takes save as new phrases without changing the draft."
            else:
                message = f"No MIDI input routed to track {self._slot}. Choose a VCV or Pd track or check F5 MIDI."
                self._back.focus()
            if data.get("length_saved"):
                message = f"Track {self._slot} · capture length set to {self._capture_length.value} beats."
        elif state == "armed":
            message = f"Armed · track {data['track']} · starts at shared bar {data['bar']}"
        elif state == "recording":
            elapsed = data["position"] / TICKS_PER_BEAT
            message = f"Recording track {data['track']} · {elapsed:.1f} / {beat_text(data['length'])} beats"
        elif state == "saved":
            self._show_take(reply["editor"], data["name"])
            message = f"Saved {data['name']} on track {data['track']}. Nothing launched."
        elif state == "empty":
            message = "No notes recorded. No phrase saved."
        else:
            message = f"Recording {state} · {terminal_literal(data['reason'])}"
        if state != "setup" and state != "recording":
            self._back.focus()
        self._record_status.update(message)

    def _show_take(self, view: dict[str, Any], name: str) -> None:
        if self.dirty:
            self.refresh_library(view)
        else:
            self.library_revision = view["revision"]
            self._view = view
            self._populate(name)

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
            with self.prevent(Select.Changed):
                self._phrase_track.set_options(
                    (f"Track {slot:02}" + (f" · {terminal_literal(name)}" if name else ""), slot)
                    for slot, name in enumerate(names, 1)
                )
                self._phrase_track.value = self._slot
            if self.display and self.kind == "pattern" and self._view is not None:
                self._refresh_tracks()

    def reply(self, request: dict[str, Any], data: dict[str, Any] | None) -> None:
        self.disabled = False
        if data is not None:
            self.library_revision = data["revision"]
            self._view = data
            self._populate(request.get("name", self._selected))

    def refresh_library(self, view: dict[str, Any]) -> None:
        """Pick up external takes without resetting the draft or its optimistic save guard."""
        if self._view is None:
            self.reply({}, view)
            return
        self.library_revision = view["revision"]
        entries = self._entries(view)
        previous = self._entries()
        changed = self._selected and entries.get(self._selected) != previous[self._selected]
        if changed and self.dirty:
            self._report("This definition changed elsewhere. Reload before saving.")
            return
        self._view = view
        if changed:
            self._populate(self._selected)
        else:
            if previous.keys() != entries.keys():
                self._show_records(entries)
            if self.kind == "pattern":
                self._sync_assignment()

    def _entries(self, view: dict[str, Any] | None = None) -> dict[str, Any]:
        if view is None:
            view = self._view
        assert view is not None
        library = view["library"]
        return library["patterns"] if self.kind == "pattern" else library["phrases"].get(str(self._slot), {})

    def _show_records(self, entries: dict[str, Any]) -> None:
        with self.prevent(Select.Changed):
            self._records.set_options([(f"New {self.kind}", ""), *((name, name) for name in sorted(entries))])
            self._records.value = self._selected

    def _populate(self, selected: str) -> None:
        entries = self._entries()
        self._selected = selected if selected in entries else ""
        self._show_records(entries)
        self._name_input.placeholder = f"New {self.kind} name"
        self._name_input.value = self._selected
        self._name_input.disabled = bool(self._selected)
        self._changed = False
        self._save.disabled = False
        self._pattern_form.display = self.kind == "pattern"
        self._phrase_form.display = self.kind == "phrase" and not self.capture_open
        if self.kind == "pattern":
            self._assignments = dict(entries.get(self._selected, {}))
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
        if index is not None and self._view is not None:
            track = str(index + 1)
            phrases = self._view["library"]["phrases"].get(track, {})
            value = self._assignments.get(track, _KEEP)
            with self.prevent(Select.Changed):
                self._choice.set_options([("Keep playing", _KEEP), ("Stop sequencing", _OFF),
                                          *((f"Play {name}", name) for name in sorted(phrases))])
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
        if not name or (not self._selected and name in self._entries()):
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
        request = {"editor": self.kind, "name": name, "value": value, "revision": self._view["revision"]}
        if self.kind == "phrase":
            request["track"] = self._slot
        if self._submit(request):
            self.disabled = True

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select is self._phrase_track and isinstance(event.value, int) and event.value != self._slot:
            if self.dirty:
                with self.prevent(Select.Changed):
                    self._phrase_track.value = self._slot
                self._report("Save or reload the draft before selecting another track.")
            else:
                self._slot = event.value
                self._populate("")
        elif event.select is self._records and isinstance(event.value, str) and event.value != self._selected:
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
            self._record_command("options", track=self._slot)
        elif event.button is self._arm or event.button is self._set_length:
            self._submit_length(arm=event.button is self._arm)
        elif event.button is self._back:
            self._record_command("cancel")
        elif event.button is self._remove_note and self._note_index is not None:
            del self._notes[self._note_index]
            self._changed = True
            self._refresh_notes()
            self._load_note(None)
            self._report("Note removed from the draft. Save to publish the phrase.")
