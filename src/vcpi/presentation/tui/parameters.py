"""Browse tracks and edit their deck controls and plugin parameters."""

from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual import on

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui.controls import ControlPanel
from vcpi.presentation.tui.decks import DeckControls


class ParameterPanel(ControlPanel):
    heading = "Track Parameters"
    target_field = "track"
    options_field = "tracks"

    def __init__(self, request: Callable[[dict[str, object]], None]):
        deck_controls = DeckControls()
        super().__init__(request, prefix=deck_controls)
        self._deck_controls = deck_controls

    def _focus_controls(self) -> None:
        if not self._deck_controls.focus_first():
            super()._focus_controls()

    def _show_extra_controls(self, state: dict[str, Any]) -> None:
        self._deck_controls.show_deck(state["deck"])

    @on(DeckControls.Apply)
    def _apply_deck_control(self, event: DeckControls.Apply) -> None:
        if (not self._controls.disabled and self._selected() == event.payload["track"]
                and None not in self._queued_edits):
            self._enqueue_edit(None, event.payload)

    def _target_options(self, source: list[Any]) -> dict[int | str, Any]:
        return {target: name for target, name in enumerate(source, 1)}

    def _option_prompt(self, target: int | str, option: str | None) -> Text:
        return Text(terminal_literal(f"{target:02} · {option if option is not None else 'Empty'}"))

    def _target_heading(self, target: int | str, option: str | None) -> str:
        return f"Track {target:02} Parameters · {terminal_literal(option if option is not None else 'Empty track')}"

    def _empty_controls(self, option: str | None) -> str:
        return "Load a source to edit its parameters." if option is None else "No editable parameters."
