"""Launch patterns and edit the sequencer library and step banks."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, OptionList, Static

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui import BANGFACE_YELLOW, DVAISKA_GREEN
from vcpi.presentation.tui.launcher_editor import LauncherEditor
from vcpi.presentation.tui.panels import PanelReply, PanelScreen


_STATES = {
    "empty": "Empty",
    "unlinked": "Unlinked",
    "queued": "Queued for next bar",
    "playing": "Playing",
    "transport_stopped": "Transport stopped",
    "audio_stopped": "Audio stopped",
    "target_empty": "Target track empty",
    "worker_stopped": "Sequencer worker stopped",
}
_BANK_STYLES = {"playing": f"bold {DVAISKA_GREEN}", "queued": BANGFACE_YELLOW}


def _line(text: str, style: str = "") -> Text:
    return Text(terminal_literal(text), style=style, no_wrap=True, overflow="ellipsis")


def _bank_label(number: int, row: dict[str, Any]) -> Text:
    count, track = row["count"], row["track"]
    target = f"Track {track:02}" if track is not None else "—"
    style = _BANK_STYLES.get(row["state"], "")
    return _line(f"{number:02}  {count:3} {'note' if count == 1 else 'notes':5}  → {target}", style)


@dataclass
class _Draft:
    revision: int
    text: str


class SequencerPanel(PanelScreen):
    BINDINGS = [Binding("escape", "close", show=False), Binding("ctrl+r", "reload", show=False)]
    DEFAULT_CSS = """
    SequencerPanel .seq-line, SequencerPanel .seq-actions { height: 1; }
    SequencerPanel #seq-bar, SequencerPanel #seq-editor, SequencerPanel #seq-launcher { height: 3; }
    SequencerPanel #seq-notes { width: 1fr; margin-right: 1; }
    SequencerPanel #seq-pattern { width: 1fr; margin-right: 1; }
    SequencerPanel #seq-set, SequencerPanel #seq-launcher Button { margin-top: 1; }
    SequencerPanel #seq-tracks { height: 1fr; }
    SequencerPanel Button { min-width: 10; width: auto; }
    SequencerPanel .seq-actions Button { margin-right: 1; }
    """

    def __init__(self, request: Callable[[dict[str, object]], None]):
        super().__init__()
        self._request = request
        self._inflight: dict[str, object] | None = None
        self._queued: dict[str, object] | None = None
        self._view: dict[str, Any] | None = None
        self._drafts: dict[int, _Draft] = {}
        self._synced = ""
        self._edit_when_loaded: int | None = None
        self._banks: list[dict[str, Any]] = []
        self._tracks: list[str | None] = []
        self._clear_request: dict[str, object] | None = None

        self._bank_list = OptionList(id="seq-banks", classes="split-sidebar")
        self._heading = Static(classes="seq-line", markup=False)
        self._position = Static(classes="seq-line", markup=False)
        self._steps = Static(markup=False)
        self._bar = VerticalScroll(self._steps, id="seq-bar")
        self._bar.can_focus = False
        self._notes = Input(placeholder="C4 D#4 Bb3 G", select_on_focus=True, id="seq-notes")
        self._set_notes = Button("Set Notes", id="seq-set", classes="panel-action")
        self._linked = Static(classes="seq-line", markup=False)
        self._track_list = OptionList(id="seq-tracks")
        self._link = Button("Link", id="seq-link", classes="panel-action")
        self._unlink = Button("Unlink", id="seq-unlink", classes="panel-action")
        self._clear = Button("Clear Bank", id="seq-clear", classes="panel-action", variant="warning")
        self._cancel_clear = Button("Cancel", classes="panel-action")
        self._confirm_clear = Button("Confirm Clear", classes="panel-action", variant="warning")
        self._actions = Horizontal(self._link, self._unlink, self._clear, classes="seq-actions")
        self._review = Horizontal(self._cancel_clear, self._confirm_clear, classes="seq-actions")
        self._detail = Vertical(
            self._heading, self._position, self._bar,
            Label("Notes · separate names with spaces", classes="panel-heading"),
            Horizontal(self._notes, self._set_notes, id="seq-editor"),
            self._linked, self._track_list,
            self._actions, self._review,
            classes="split-detail",
        )
        self._status = Static("Reading sequencer…", classes="seq-line", markup=False)
        self._launcher_view: dict[str, Any] | None = None
        self._launch_status = Static("Reading pattern launcher…", classes="seq-line", markup=False)
        self._playing = Static(classes="seq-line", markup=False)
        self._pattern = Input(placeholder="Pattern name", id="seq-pattern")
        self._launch = Button("Queue", id="seq-launch", classes="panel-action")
        self._cancel_launch = Button("Cancel launch", id="seq-cancel-launch", classes="panel-action")
        self._cancel_launch.disabled = True
        self._banks_tab = Button("Step banks", id="seq-tab-banks", classes="panel-action")
        self._patterns_tab = Button("Patterns", id="seq-tab-patterns", classes="panel-action")
        self._phrases_tab = Button("Phrases", id="seq-tab-phrases", classes="panel-action")
        self._bank_browser = Horizontal(self._bank_list, self._detail, classes="split-browser")
        self._library_editor = LauncherEditor(self._submit, self._status.update)

    def compose_page(self) -> ComposeResult:
        with Vertical(classes="split-page"):
            yield Label("Sequencer", classes="panel-heading")
            yield Horizontal(self._banks_tab, self._patterns_tab, self._phrases_tab, classes="seq-actions")
            yield Horizontal(self._pattern, self._launch, self._cancel_launch, id="seq-launcher")
            yield self._launch_status
            yield self._playing
            yield self._bank_browser
            yield self._library_editor
            yield self._status

    def on_mount(self) -> None:
        self._library_editor.display = False
        self._detail.display = False
        self._review.display = False
        self._bank_list.focus()
        self._send({})
        self.set_interval(0.1, self._read)

    def action_close(self) -> None:
        if self._clear_request is not None:
            self._close_review()
            return
        self.return_to_prompt()

    def prepare_departure(self) -> bool:
        if self._library_editor.capture_open:
            self._send({"record": "cancel"})
            return True
        return False

    def action_reload(self) -> None:
        if self._library_editor.display:
            if self._library_editor.capture_open:
                self._status.update("Use or discard the MIDI take before reloading.")
                return
            self._library_editor.reload()
            return
        if self._clear_request is not None:
            self._close_review()
        self._drafts.pop(self._selected(), None)
        if self._view is not None and self._view["bank"] == self._selected():
            self._show_editor(self._view)
        self._status.update("")
        self._read()

    def _selected(self) -> int:
        return (self._bank_list.highlighted or 0) + 1

    def _send(self, payload: dict[str, object]) -> None:
        self._inflight = payload
        self._request(payload)

    def _read(self) -> None:
        if self._inflight is None and not self.departing:
            payload: dict[str, object] = {"bank": self._selected()}
            if self._library_editor.capture_running:
                payload["record"] = "read"
            self._send(payload)

    def _apply(self, action: str, **fields: object) -> None:
        view = self._view
        if (view is None or view["bank"] != self._selected() or self._set_notes.disabled
                or self._clear_request is not None):
            return
        self._submit({"bank": view["bank"], "revision": view["revision"], "action": action, **fields})

    def _apply_launch(self, action, **fields):
        view = self._view
        if view is not None and self._clear_request is None:
            self._submit({"bank": view["bank"], "revision": view["revision"], "action": action, **fields})

    def _submit(self, payload: dict[str, object]) -> bool:
        if (("bank" in payload and payload["bank"] != self._selected()) or self._queued is not None
                or (self._inflight and ("action" in self._inflight or "editor" in self._inflight
                                       or self._inflight.get("record") not in (None, "read")))):
            return False
        self._status.update("Applying change…")
        if self._inflight is None:
            self._send(payload)
        else:
            self._queued = payload
        return True

    def _show_tab(self, kind: str) -> None:
        editor = self._library_editor
        if editor.display:
            if editor.kind == kind or editor.disabled:
                return
            if editor.capture_open:
                self._status.update("Use or discard the MIDI take before switching editors.")
                return
            if editor.dirty:
                self._status.update("Save or reload the draft before switching editors.")
                return
        self._status.update("")
        self._bank_browser.display = kind == "bank"
        editor.display = kind != "bank"
        if editor.display:
            editor.open(kind)
        else:
            self._bank_list.focus()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list is not self._bank_list:
            return
        if self._view is not None:
            if self._view["bank"] == self._selected():
                return
            if self._clear_request is not None:
                self._close_review(focus=False)
            self._save_draft()
            self._view = None
        self._detail.display = False
        self._status.update("Reading bank…")
        self._read()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list is self._bank_list:
            if self._view is not None and self._view["bank"] == self._selected():
                self._notes.focus()
            else:
                self._edit_when_loaded = self._selected()
        elif event.option_list is self._track_list and not self._link.disabled:
            self._link.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input is self._notes:
            self._apply("notes", value=event.value)
        elif event.input is self._pattern:
            self._apply_launch("launch", value=event.value.strip())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if self._clear_request is not None:
            payload = self._clear_request
            if event.button is self._cancel_clear:
                self._close_review()
            elif event.button is self._confirm_clear:
                self._close_review()
                self._submit(payload)
            return
        if event.button is self._set_notes:
            self._apply("notes", value=self._notes.value)
        elif event.button is self._launch:
            self._apply_launch("launch", value=self._pattern.value.strip())
        elif event.button is self._cancel_launch:
            self._apply_launch("cancel")
        elif event.button is self._banks_tab:
            self._show_tab("bank")
        elif event.button is self._patterns_tab:
            self._show_tab("pattern")
        elif event.button is self._phrases_tab:
            self._show_tab("phrase")
        elif event.button is self._link and self._track_list.highlighted is not None:
            self._apply("link", value=self._track_list.highlighted + 1)
        elif event.button is self._unlink:
            self._apply("unlink")
        elif event.button is self._clear:
            view = self._view
            if (view is not None and view["bank"] == self._selected() and self._queued is None
                    and not (self._inflight and "action" in self._inflight)):
                self._clear_request = {"bank": view["bank"], "revision": view["revision"], "action": "clear"}
                self._actions.display = False
                self._review.display = True
                self._status.update(f"Clear bank {view['bank']:02}? This removes its notes and track link.")
                self._cancel_clear.focus()

    def _close_review(self, *, focus=True) -> None:
        self._clear_request = None
        self._review.display = False
        self._actions.display = True
        self._status.update("")
        if focus and not self._clear.disabled:
            self._clear.focus()

    def _save_draft(self) -> None:
        # Read the widget directly so a poll can't race Input.Changed delivery.
        view = self._view
        if view is None:
            return
        bank = view["bank"]
        pending = self._queued or self._inflight
        submitting = pending and pending.get("bank") == bank and pending.get("action") == "notes"
        if self._notes.value == self._synced and not submitting:
            self._drafts.pop(bank, None)
        elif bank in self._drafts:
            self._drafts[bank].text = self._notes.value
        else:
            self._drafts[bank] = _Draft(view["revision"], self._notes.value)

    async def receive_reply(self, reply: PanelReply) -> None:
        request = self._inflight or {}
        data = reply.data
        if data is None:
            self._status.update(_line(reply.error, self.app.current_theme.error))
        if "record" in request and request["record"] != "read":
            if data is not None:
                self._status.update("")
            self._library_editor.record_reply(data["recording"] if data is not None else None)
        elif "editor" in request:
            self._library_editor.reply(request, data)
            if data is not None:
                if request["editor"] == "pattern":
                    self._pattern.value = request["name"]
                message = ("" if request["editor"] == "read"
                           else f"Saved {request['editor']} {request['name']}. Nothing launched.")
                self._status.update(_line(message, self.app.current_theme.success))
        elif data is not None:
            self._show_lists(data)
            self._show_launcher(data["launcher"])
            if "recording" in data:
                self._library_editor.record_reply(data["recording"], command=False)
            bank = data["bank"]
            action = request.get("action")
            if action in ("launch", "cancel"):
                self._status.update("")
                action = None
            if action or (self._view is not None and data["revision"] != self._view["revision"]):
                self._save_draft()
            if action and (draft := self._drafts.get(bank)) is not None:
                if action == "clear" or (action == "notes" and draft.text == request["value"]):
                    del self._drafts[bank]
                else:
                    # A successful local write advances the base of any further typing.
                    draft.revision = data["revision"]
            if bank == self._selected():
                self._show_bank(data, bool(action))
        self._inflight = None
        if self._queued is not None:
            payload, self._queued = self._queued, None
            self._send(payload)
        elif request.get("bank", 1) != self._selected():
            self._read()

    def _show_launcher(self, view: dict[str, Any]) -> None:
        if view == self._launcher_view:
            return
        self._launcher_view = view
        queued = view["queued"]
        self._cancel_launch.disabled = queued is None
        if queued:
            self._launch_status.update(_line(f"Queued: {queued['name']} · bar {queued['bar']}", BANGFACE_YELLOW))
        else:
            self._launch_status.update(_line(view["notice"] or "No pattern queued"))
        tracks = ", ".join(f"{track}: {name}" for track, name in view["active"].items())
        self._playing.update(_line(f"Active phrases · {tracks or 'none'}", DVAISKA_GREEN if tracks else ""))

    def _show_lists(self, data: dict[str, Any]) -> None:
        banks = data["banks"]
        if banks != self._banks:
            if not self._banks:
                self._bank_list.add_options(_bank_label(i, row) for i, row in enumerate(banks, 1))
                self._bank_list.highlighted = 0
            else:
                for i, row in enumerate(banks):
                    if self._banks[i] != row:
                        self._bank_list.replace_option_prompt_at_index(i, _bank_label(i + 1, row))
            self._banks = banks
        tracks = data["tracks"]
        if tracks != self._tracks:
            highlighted = self._track_list.highlighted or 0
            self._track_list.clear_options().add_options(
                _line(f"Track {i:02} · {name if name is not None else 'Empty'}")
                for i, name in enumerate(tracks, 1)
            )
            self._track_list.highlighted = highlighted
            self._tracks = tracks
            self._library_editor.show_tracks(tracks)

    def _show_bank(self, data: dict[str, Any], edited: bool) -> None:
        before, self._view = self._view, data
        if before is None or edited:
            self._status.update(_line(data.get("message", ""), self.app.current_theme.success))
        if before is None or edited or before["revision"] != data["revision"]:
            self._show_editor(data)
        if before is None or before["state"] != data["state"]:
            state = data["state"]
            theme = self.app.current_theme
            color = theme.success if state == "playing" else theme.warning if state not in ("empty", "unlinked") else ""
            self._heading.update(Text.assemble((f"Bank {data['bank']:02}  ·  ", "bold"), (_STATES[state], color)))
        if before is None or before["notes"] != data["notes"] or before["step"] != data["step"]:
            self._show_steps(data["notes"], data["step"])
        track = data["track"]
        if before is None or before["track"] != track:
            self._track_list.highlighted = (track or 1) - 1
        if before is None or before["track"] != track or before["tracks"] != self._tracks:
            target = "—" if track is None else f"Track {track:02} · {self._tracks[track - 1] or 'Empty'}"
            self._linked.update(_line(f"Linked: {target}", "bold"))
        if before is None:
            self._detail.display = True
            if self._edit_when_loaded == data["bank"] and self._bank_list.has_focus:
                self._notes.focus()
            self._edit_when_loaded = None

    def _show_editor(self, data: dict[str, Any]) -> None:
        draft = self._drafts.get(data["bank"])
        self._synced = " ".join(data["notes"])
        text = draft.text if draft else self._synced
        if text != self._notes.value:
            self._notes.value = text
        conflict = draft is not None and draft.revision != data["revision"]
        self._set_notes.disabled = conflict
        self._link.disabled = conflict or not data["notes"]
        self._clear.disabled = conflict or (not data["notes"] and data["track"] is None)
        self._unlink.disabled = conflict or data["track"] is None
        if conflict:
            self._status.update(_line("Bank changed elsewhere. Ctrl+R discards your draft and reloads.",
                                      self.app.current_theme.warning))

    def _show_steps(self, notes: list[str], step: int | None) -> None:
        count = len(notes)
        position = f"Step {step}/{count}" if step is not None else f"{count} step{'s' if count != 1 else ''}"
        self._position.update(f"One bar  ·  {position}")
        pattern = Text()
        for i, note in enumerate(notes, 1):
            if i > 1:
                pattern.append("\n" if (i - 1) % 8 == 0 else " ")
            pattern.append(f"{note:^4}", style="bold reverse" if i == step else "")
        self._steps.update(pattern)
        # Eight columns, three visible rows. Follow only the reported scheduler step.
        self._bar.call_after_refresh(self._bar.scroll_to, y=((step or 1) - 1) // 24 * 3, animate=False)
