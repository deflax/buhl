"""Queue live patterns and edit the phrase and pattern library."""

from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, Select, Static

from vcpi.patterns import TICKS_PER_BEAT, beat_text
from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui import BANGFACE_YELLOW, DVAISKA_GREEN
from vcpi.presentation.tui.launcher_editor import LauncherEditor
from vcpi.presentation.tui.panels import PanelReply, PanelScreen


def _line(text: str, style: str | None = None) -> Text:
    return Text(terminal_literal(text), style=style, no_wrap=True, overflow="ellipsis")


class SequencerPanel(PanelScreen):
    BINDINGS = [Binding("escape", "close", show=False), Binding("ctrl+r", "reload", show=False)]
    DEFAULT_CSS = """
    SequencerPanel .seq-line, SequencerPanel .seq-actions { height: 1; }
    SequencerPanel #seq-launcher { height: 3; }
    SequencerPanel #seq-pattern { width: 1fr; margin-right: 1; }
    SequencerPanel #seq-launcher Button { margin-top: 1; }
    SequencerPanel Button { min-width: 10; width: auto; }
    SequencerPanel .seq-actions Button { margin-right: 1; }
    SequencerPanel #seq-beatstep { width: 1fr; }
    """

    def __init__(self, request: Callable[[dict[str, object]], None]):
        super().__init__()
        self._request = request
        self._inflight: dict[str, object] | None = None
        self._queued: dict[str, object] | None = None
        self._launcher_view: dict[str, Any] | None = None
        self._beatstep_view: dict[str, Any] | None = None
        self._names: list[str] = []
        self._status = Static("Reading sequencer…", classes="seq-line", markup=False)
        self._launch_status = Static("Reading pattern launcher…", classes="seq-line", markup=False)
        self._playing = Static(classes="seq-line", markup=False)
        self._beatstep = Static("", id="seq-beatstep", markup=False)
        self._pattern: Select[str] = Select([], prompt="Pattern to queue", id="seq-pattern")
        self._launch = Button("Queue", id="seq-launch", classes="panel-action", disabled=True)
        self._cancel_launch = Button("Cancel launch", id="seq-cancel-launch", classes="panel-action", disabled=True)
        self._patterns_tab = Button("Patterns", id="seq-tab-patterns", classes="panel-action")
        self._phrases_tab = Button("Phrases", id="seq-tab-phrases", classes="panel-action")
        self._library_editor = LauncherEditor(self._submit, self._status.update)

    def compose_page(self) -> ComposeResult:
        with Vertical(classes="split-page"):
            yield Label("Sequencer", classes="panel-heading")
            yield Horizontal(self._patterns_tab, self._phrases_tab, self._beatstep, classes="seq-actions")
            yield Horizontal(self._pattern, self._launch, self._cancel_launch, id="seq-launcher")
            yield self._launch_status
            yield self._playing
            yield self._library_editor
            yield self._status

    def on_mount(self) -> None:
        self._patterns_tab.disabled = True
        self._library_editor.open("pattern")
        self.set_interval(0.1, self._read)

    def action_close(self) -> None:
        self.return_to_prompt()

    def prepare_departure(self) -> bool:
        if self._library_editor.capture_open:
            self._send({"record": "cancel"})
            return True
        return False

    def action_reload(self) -> None:
        if self._library_editor.capture_open:
            self._status.update("Close the MIDI recorder before reloading.")
        else:
            self._library_editor.reload()

    def _send(self, payload: dict[str, object]) -> None:
        self._inflight = payload
        self._request(payload)

    def _read(self) -> None:
        if self._inflight is None and not self.departing:
            editor = self._library_editor
            self._send({"record": "read"} if editor.capture_running else {"library_revision": editor.library_revision})

    def _submit(self, payload: dict[str, object]) -> bool:
        if self._queued is not None:
            return False
        if (self._inflight is not None and "library_revision" not in self._inflight
                and self._inflight.get("record") != "read"):
            return False
        self._status.update("Applying change…")
        if self._inflight is None:
            self._send(payload)
        else:
            self._queued = payload
        return True

    def _show_tab(self, kind: str) -> None:
        editor = self._library_editor
        if editor.kind == kind or editor.disabled:
            return
        if editor.capture_open:
            self._status.update("Close the MIDI recorder before switching editors.")
            return
        if editor.dirty:
            self._status.update("Save or reload the draft before switching editors.")
            return
        self._status.update("")
        self._patterns_tab.disabled = kind == "pattern"
        self._phrases_tab.disabled = kind == "phrase"
        editor.open(kind)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select is self._pattern:
            self._launch.disabled = not isinstance(event.value, str)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button is self._launch and isinstance(name := self._pattern.value, str):
            self._submit({"action": "launch", "value": name})
        elif event.button is self._cancel_launch:
            self._submit({"action": "cancel"})
        elif event.button is self._patterns_tab:
            self._show_tab("pattern")
        elif event.button is self._phrases_tab:
            self._show_tab("phrase")

    async def receive_reply(self, reply: PanelReply) -> None:
        request = self._inflight or {}
        data = reply.data
        if data is None:
            self._status.update(_line(reply.error, self.app.current_theme.error))
        if "record" in request and request["record"] != "read":
            if data is not None:
                self._status.update("")
            self._library_editor.record_reply(data)
        elif "editor" in request:
            self._library_editor.reply(request, data)
            if data is not None:
                self._show_names(list(data["library"]["patterns"]))
                if request["editor"] == "pattern" and isinstance(name := request.get("name"), str):
                    self._pattern.value = name
                message = ("" if request["editor"] == "read"
                           else f"Saved {request['editor']} {request['name']}. Nothing launched.")
                self._status.update(_line(message, self.app.current_theme.success))
        elif data is not None:
            if "action" in request:
                self._status.update("")
            self._library_editor.show_tracks(data["tracks"])
            self._show_names(data["patterns"])
            self._show_launcher(data["launcher"])
            if "recording" in data:
                self._library_editor.record_reply(data, command=False)
            elif "editor" in data and not self._library_editor.disabled:
                self._library_editor.refresh_library(data["editor"])
            if "beatstep_recording" in data:
                self._show_beatstep(data["beatstep_recording"])
        self._inflight = None
        if self._queued is not None:
            payload, self._queued = self._queued, None
            self._send(payload)

    def _show_names(self, names: list[str]) -> None:
        if names != self._names:
            current = self._pattern.value
            self._names = names
            self._pattern.set_options((name, name) for name in sorted(names))
            if current in names:
                self._pattern.value = current

    def _show_beatstep(self, view: dict[str, Any]) -> None:
        if view == self._beatstep_view:
            return
        self._beatstep_view = view
        state = view["state"]
        if state == "idle":
            self._beatstep.update("")
            return
        message = f"BeatStep · track {view['track']} · {state}"
        if state == "armed":
            message += f" · bar {view['bar']} · {beat_text(view['length'])} beats"
        elif state == "recording":
            elapsed = view["position"] / TICKS_PER_BEAT
            message += f" · {elapsed:.1f} / {beat_text(view['length'])} beats"
        elif state == "saved":
            message += f" {view['name']} · not launched"
        elif view.get("reason"):
            message += f" · {view['reason']}"
        self._beatstep.update(_line(message, DVAISKA_GREEN if state == "saved" else BANGFACE_YELLOW))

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
        state = view["state"]
        if state in ("transport stopped", "audio stopped"):
            self._playing.update(_line(f"{state.capitalize()} · active phrases: {tracks or 'none'}", BANGFACE_YELLOW))
        else:
            self._playing.update(_line(f"Active phrases · {tracks or 'none'}", DVAISKA_GREEN if tracks else ""))
