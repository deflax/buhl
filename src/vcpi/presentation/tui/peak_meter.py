"""Full-width terminal peak meter for track input and output."""

from rich.text import Text
from textual.widgets import Static


class PeakMeter(Static):
    DEFAULT_CSS = "PeakMeter { width: 1fr; height: 2; }"

    def __init__(self, label: str, *, steps: int, id: str | None = None, classes: str | None = None):
        super().__init__(id=id, classes=classes, markup=False)
        self._label = label
        self._steps = steps
        self._level = (0, "", "")

    def show_level(self, bars: int, *, reading: str = "", warning: str = "") -> None:
        level = bars, reading, warning
        if level != self._level:
            self._level = level
            self.refresh()

    def render(self) -> Text:
        bars, reading, warning = self._level
        width = self.content_size.width
        filled = width * bars // self._steps
        theme = self.app.current_theme
        error = theme.error or ""
        fill_style = error if warning else (theme.success or "")
        return Text.assemble(
            (self._label, "bold"), f" · {reading}" if reading else "",
            (f" {warning}" if warning else "", error), "\n",
            ("█" * filled, fill_style),
            ("·" * (width - filled), "dim"),
            no_wrap=True, overflow="crop",
        )
