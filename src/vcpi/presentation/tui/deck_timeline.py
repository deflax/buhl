"""Whole-song overview of the loaded deck's cached source audio and markers."""

from functools import lru_cache
from itertools import groupby
from math import ceil
from operator import itemgetter
from typing import Any

from rich.text import Text
from textual.widgets import Static

from vcpi.presentation.logo import PIMPERNEL_ORANGE
from vcpi.presentation.tui import BANGFACE_YELLOW, DVAISKA_GREEN, VIOLACEA_VIOLET


_WAVE_ROWS = 3
_BARS = " ▁▂▃▄▅▆▇█"
_BAND_COLORS = (VIOLACEA_VIOLET, DVAISKA_GREEN, BANGFACE_YELLOW)
_CURRENT_MARKER_STYLE = f"bold {DVAISKA_GREEN}"
_PENDING_MARKER_STYLE = f"bold {BANGFACE_YELLOW}"
_PHRASE_STYLE = f"not dim {DVAISKA_GREEN}"
_CUE_STYLE = f"not dim bold {PIMPERNEL_ORANGE}"
_LOOP_STYLE = f"not dim reverse {BANGFACE_YELLOW}"


@lru_cache(maxsize=1)
def _waveform(waveform: str, width: int) -> Text:
    bins = bytes.fromhex(waveform)
    count = len(bins) // 3
    columns = []
    for x in range(width):
        left = x * count // width
        right = max(left + 1, (x + 1) * count // width)
        peak = bass = mid = treble = 0
        for offset in range(3 * left, 3 * right, 3):
            level, low, high = bins[offset], bins[offset + 1], bins[offset + 2]
            peak = max(peak, level)
            # Keep short peaks in the envelope, but let louder bins drive the section color.
            bass += level * low
            mid += level * (255 - low - high)
            treble += level * high
        height = (peak * (_WAVE_ROWS * 8) + 254) // 255
        _, color = max(zip((bass, mid, treble), _BAND_COLORS), key=itemgetter(0))
        columns.append((height, color))

    text = Text(no_wrap=True, overflow="crop")
    for row in reversed(range(_WAVE_ROWS)):
        if row != _WAVE_ROWS - 1:
            text.append("\n")
        cells = (
            (color, _BARS[min(8, height - row * 8)]) if height > row * 8 else
            ("dim", "·") if not row else (None, " ")
            for height, color in columns
        )
        for style, run in groupby(cells, key=itemgetter(0)):
            text.append("".join(glyph for _, glyph in run), style=style)
    return text


def render_timeline(timeline: dict[str, Any] | None, width: int) -> Text:
    """Render the nested timeline snapshot at the given cell width."""
    if width < 1:
        return Text()
    if timeline is None:
        return Text("Waveform unavailable."[:width], style="dim", no_wrap=True)

    def column(fraction: float) -> int:
        return max(0, min(width - 1, int(fraction * width)))

    duration = timeline["duration"]
    waveform = timeline["waveform"]
    if waveform:
        text = _waveform(waveform, width).copy()
    else:
        text = Text(no_wrap=True, overflow="crop")
        text.append("Waveform unavailable"[:width].center(width), style="dim")

    head = column(timeline["position"] / duration)
    pending = timeline["pending"]
    jump = column(pending / duration) if pending is not None else None
    cursors = [" "] * width
    cursors[head] = "◆" if head == jump else "▲"
    legend = Text("◆ now+pending" if head == jump else "▲ now", style=_CURRENT_MARKER_STYLE)
    if jump is not None and jump != head:
        cursors[jump] = "△"
        legend.append("  △ pending", style=_PENDING_MARKER_STYLE)
    cursor = Text("".join(cursors))
    cursor.stylize(_CURRENT_MARKER_STYLE, head, head + 1)
    if jump is not None and jump != head:
        cursor.stylize(_PENDING_MARKER_STYLE, jump, jump + 1)

    ruler = ["─"] * width
    loop = timeline["loop"]
    if loop is not None:
        # The held interval is half-open. Even a sub-cell loop gets a mark.
        start = column(loop[0] / duration)
        stop = max(start + 1, min(width, ceil(loop[1] / duration * width)))
        ruler[start:stop] = "━" * (stop - start)
    for phrase in timeline["phrases"]:
        ruler[column(phrase)] = "│"
    if timeline["phrases"]:
        legend.append("  │ phrase", style=_PHRASE_STYLE)
    cue = timeline["cue"]
    if cue is not None:
        cue_column = column(cue / duration)
        legend.append("  C cue+phrase" if ruler[cue_column] == "│" else "  C cue", style=_CUE_STYLE)
        ruler[cue_column] = "C"
    markers = Text("".join(ruler), style="dim")
    if loop is not None:
        # Keep the span visible even where a cue or phrase covers its glyph.
        markers.stylize(_LOOP_STYLE, start, stop)
        legend.append("  ").append("━ loop", style=_LOOP_STYLE)
    for phrase in timeline["phrases"]:
        mark = column(phrase)
        markers.stylize(_PHRASE_STYLE, mark, mark + 1)
    if cue is not None:
        markers.stylize(_CUE_STYLE, cue_column, cue_column + 1)
    legend.truncate(width, overflow="ellipsis")
    return text.append("\n").append(cursor).append("\n").append(markers).append("\n").append(legend)


class DeckTimeline(Static):
    DEFAULT_CSS = "DeckTimeline { height: auto; }"
    _timeline: dict[str, Any] | None = None

    def show_deck(self, deck: dict[str, Any] | None) -> None:
        self.display = bool(deck and deck["loaded"])
        timeline = deck["timeline"] if deck else None
        if timeline == self._timeline:
            return
        previous, self._timeline = self._timeline, timeline
        height_changed = (
            (previous is None) != (timeline is None)
            or bool(previous and previous["waveform"]) != bool(timeline and timeline["waveform"])
        )
        self.refresh(layout=height_changed)

    def render(self) -> Text:
        return render_timeline(self._timeline, self.content_size.width)
