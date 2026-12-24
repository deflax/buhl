"""Track-local capture controls for loop sources."""

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, Static

from vcpi.presentation.terminal_text import terminal_literal


class LoopRecorderControls(Vertical):
    class Apply(Message):
        def __init__(self, payload: dict[str, object]):
            super().__init__()
            self.payload = payload

    DEFAULT_CSS = """
    LoopRecorderControls { height: auto; margin-top: 1; }
    LoopRecorderControls #loop-blocker { color: $warning; }
    LoopRecorderControls #loop-boost { height: 1; }
    LoopRecorderControls #loop-boost-value { width: 23; }
    LoopRecorderControls .loop-boost-step { min-width: 5; width: 7; margin-right: 1; }
    """

    def __init__(self):
        super().__init__()
        self.display = False
        self._target: dict[str, Any] | None = None
        self._capture = Static(id="loop-capture", markup=False)
        self._level = Static(id="loop-level", markup=False)
        self._blocker = Static(id="loop-blocker", markup=False)
        self._result = Static(id="loop-result", markup=False)
        self.record_button = Button("Rec", id="loop-record", classes="panel-action", disabled=True)
        self.record_button.display = False
        self._boost = Static(id="loop-boost-value", markup=False)
        self._down = Button("−1 dB", id="loop-boost-down", classes="panel-action loop-boost-step", disabled=True)
        self._up = Button("+1 dB", id="loop-boost-up", classes="panel-action loop-boost-step", disabled=True)

    def compose(self) -> ComposeResult:
        yield self._capture
        yield self._level
        yield self._blocker
        yield self._result
        yield Horizontal(self._boost, self._down, self._up, id="loop-boost")

    def show_target(self, target: dict[str, Any] | None) -> None:
        if target == self._target:
            return
        self._target = target
        self.display = self.record_button.display = target is not None
        if target is None:
            return
        self._capture.update(Text.assemble(
            ("Capture input", "bold"), " · ", terminal_literal(target["capture_status"]),
            " · ", terminal_literal(target["capture"]), overflow="fold",
        ))
        self._show_level(target["peak_dbfs"], target["input_live"])
        boost = target["boost_db"]
        self._boost.update(Text.assemble(("Rec In Boost  ", "bold"), f"{boost:+d} dB" if boost else "0 dB"))
        self._down.disabled = not target["boost_editable"] or boost == 0
        self._up.disabled = not target["boost_editable"] or boost == target["boost_max_db"]
        self._blocker.display = bool(target["blocker"])
        self._blocker.update(terminal_literal(target["blocker"] or ""))
        result = target["result"]
        self._result.display = result is not None
        self._result.update(terminal_literal(result or ""))
        self.record_button.disabled = target["action"] is None
        self.record_button.label = "Stop Recording" if target["action"] == "stop" else "Rec"

    def _show_level(self, db: float | None, live: bool) -> None:
        bars = sum(db >= threshold for threshold in range(-60, 0, 10)) if db is not None else 0
        over = db is not None and db >= 0
        theme = self.app.current_theme
        reading = f"{db:+.1f} dBFS" if db is not None else "No signal" if live else "Unavailable"
        self._level.update(Text.assemble(
            ("Rec In  ", "bold"), ("█" * bars, theme.error if over else theme.success),
            ("·" * (6 - bars) + "  ", "dim"), reading, ("  OVER" if over else "", theme.error),
        ))

    @staticmethod
    def _payload(target: dict[str, Any], action: str) -> dict[str, object]:
        return {
            "action": action, "track": target["track"], "generation": target["generation"],
            "capture": target["capture"],
        }

    def record_request(self) -> dict[str, object] | None:
        target = self._target
        if target is not None and target["action"] is not None:
            return self._payload(target, target["action"])
        return None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        target = self._target
        if target is not None and event.button in (self._down, self._up) and not event.button.disabled:
            boost = target["boost_db"] + (1 if event.button is self._up else -1)
            self.post_message(self.Apply({**self._payload(target, "boost"), "boost_db": boost}))
