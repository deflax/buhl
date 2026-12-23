"""Track-local capture controls for loop sources in Params."""

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Button, Static

from vcpi.presentation.terminal_text import terminal_literal


class LoopRecorderControls(Vertical):
    class Record(Message):
        def __init__(self, payload: dict[str, object]):
            super().__init__()
            self.payload = payload

    DEFAULT_CSS = """
    LoopRecorderControls { height: auto; margin: 1 0; }
    LoopRecorderControls #loop-blocker { color: $warning; }
    LoopRecorderControls #loop-record { width: 20; }
    """

    def __init__(self):
        super().__init__()
        self.display = False
        self._target: dict[str, Any] | None = None
        self._capture = Static(id="loop-capture", markup=False)
        self._blocker = Static(id="loop-blocker", markup=False)
        self._result = Static(id="loop-result", markup=False)
        self._record = Button("Record", id="loop-record", classes="panel-action", disabled=True)

    def compose(self) -> ComposeResult:
        yield self._capture
        yield self._blocker
        yield self._result
        yield self._record

    def show_target(self, target: dict[str, Any] | None) -> None:
        if target == self._target:
            return
        self._target = target
        if target is None:
            return
        self._capture.update(Text.assemble(
            ("Capture input", "bold"), " · ", terminal_literal(target["capture_status"]),
            " · ", terminal_literal(target["capture"]), overflow="fold",
        ))
        self._blocker.display = bool(target["blocker"])
        self._blocker.update(terminal_literal(target["blocker"] or ""))
        result = target["result"]
        self._result.display = result is not None
        self._result.update(terminal_literal(result or ""))
        self._record.disabled = target["action"] is None
        self._record.label = "Stop Recording" if target["action"] == "stop" else "Record"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        target = self._target
        if event.button is self._record and target is not None and target["action"] is not None:
            payload = {key: target[key] for key in ("track", "generation", "capture")}
            self.post_message(self.Record({"action": target["action"], **payload}))
