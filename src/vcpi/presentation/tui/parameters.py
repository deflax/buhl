"""Browse tracks and edit their deck controls and plugin parameters."""

from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual import on
from textual.widgets import Static

from vcpi.presentation.terminal_text import terminal_literal
from vcpi.presentation.tui.controls import ControlPanel
from vcpi.presentation.tui.decks import DeckControls
from vcpi.presentation.tui.loop_recorder import LoopRecorderControls


class ParameterPanel(ControlPanel):
    heading = "Track Parameters"
    target_field = "track"
    options_field = "tracks"
    DEFAULT_CSS = """
    ParameterPanel #recording-status { color: $warning; height: auto; }
    ParameterPanel.-recorder-view #parameter-tracks,
    ParameterPanel.-deck-view .parameter-groups, ParameterPanel.-deck-view .parameter-navigation { display: none; }
    """

    def __init__(self, request: Callable[[dict[str, object]], None]):
        deck_controls = DeckControls(self._deck_view_changed)
        recording_status = Static(id="recording-status", markup=False)
        recording_status.display = False
        super().__init__(request, prefix=deck_controls, footer=recording_status)
        self._deck_controls = deck_controls
        self._recording_status = recording_status

    def _deck_view_changed(self, view: str | None) -> None:
        self.set_class(view == "recorder", "-recorder-view")
        self.set_class(view is not None, "-deck-view")
        if view is not None:
            self._controls.scroll_home(animate=False)
        else:
            self._tracks.focus()

    def action_close(self) -> None:
        if not self._deck_controls.close_view():
            super().action_close()

    def _focus_controls(self) -> None:
        if not self._deck_controls.focus_first():
            super()._focus_controls()

    def _show_extra_controls(self, state: dict[str, Any]) -> None:
        self._deck_controls.show_deck(state["deck"])
        self._deck_controls.show_recorder(state["loop"])
        status = state["recording"]
        self._recording_status.display = status is not None
        self._recording_status.update(terminal_literal(status or ""))

    @on(DeckControls.Apply)
    @on(LoopRecorderControls.Apply)
    def _apply_track_control(self, event: DeckControls.Apply | LoopRecorderControls.Apply) -> None:
        if (isinstance(event, LoopRecorderControls.Apply) and self._applying is not None
                and self._applying[1].get("action") == event.payload["action"]):
            return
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
