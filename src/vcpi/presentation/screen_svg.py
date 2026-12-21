"""Native SVG drawing surface for the smart-screen dashboard layout."""

from __future__ import annotations

import re
from base64 import b64encode
from functools import lru_cache
from html import escape

from PIL import ImageFont

_Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
_Box = tuple[int, int, int, int]
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_TEXT_ANCHOR = {"l": "start", "m": "middle", "r": "end"}


@lru_cache(maxsize=1)
def _font_style(data: bytes) -> bytes:
    # Pillow's load_default(size) supplies its bundled Aileron Regular TrueType subset.
    return (b"<style>@font-face{font-family:Dashboard;src:url(data:font/ttf;base64,"
            + b64encode(data) + b") format('truetype')}</style>")


class SvgTile:
    def __init__(self, size: tuple[int, int], colour: str):
        self.size = size
        self.width, self.height = size
        self.pixelated = False
        self._parts = [f'<rect width="{self.width}" height="{self.height}" fill="{escape(colour)}"/>']

    def paste(self, other: SvgTile, position: tuple[int, int]) -> None:
        x, y = position
        # A viewport clips its contents even if another pasted viewport starts off its left edge.
        rendering = ' shape-rendering="crispEdges"' if other.pixelated else ""
        self._parts.append(f'<svg x="{x}" y="{y}" width="{other.width}" height="{other.height}" '
                           f'overflow="hidden"{rendering}>')
        self._parts.extend(other._parts)
        self._parts.append('</svg>')

    def text(self, position: tuple[int, int], text: str, fill: str, *, font: _Font, anchor: str) -> None:
        x, y = position
        if isinstance(font, ImageFont.FreeTypeFont):
            size = font.size
            if anchor[1] == "m":
                # Pillow's middle is halfway between ascender and descender, not SVG's x-height middle.
                ascent, descent = font.getmetrics()
                y += (ascent - descent + 1) // 2
        else:
            size = font.getbbox("M")[3]
            y += size  # Pillow bitmap fonts draw from the top of the cell.
        text = escape(_XML_INVALID.sub("\ufffd", text), quote=False)
        self._parts.append(f'<text x="{x}" y="{y}" text-anchor="{_TEXT_ANCHOR[anchor[0]]}" '
                           f'font-size="{size}" fill="{escape(fill)}">{text}</text>')

    def line(self, box: _Box, fill: str, width: int = 1) -> None:
        x, y, end_x, end_y = box
        # Dashboard rules are horizontal/vertical; Pillow includes both endpoint pixels.
        if y == end_y:
            self.rectangle((min(x, end_x), y - width // 2, max(x, end_x), y + (width - 1) // 2), fill)
        elif x == end_x:
            self.rectangle((x - width // 2, min(y, end_y), x + (width - 1) // 2, max(y, end_y)), fill)
        else:
            self._parts.append(f'<line x1="{x + .5}" y1="{y + .5}" x2="{end_x + .5}" y2="{end_y + .5}" '
                               f'stroke="{escape(fill)}" stroke-width="{width}" stroke-linecap="square"/>')

    def rectangle(self, box: _Box, fill: str) -> None:
        x, y, right, bottom = box
        self._parts.append(f'<rect x="{x}" y="{y}" width="{right - x + 1}" height="{bottom - y + 1}" '
                           f'fill="{escape(fill)}"/>')

    def rounded_rectangle(self, box: _Box, radius: int, fill: str, outline: str | None = None) -> None:
        x, y, right, bottom = box
        inset = .5 if outline else 0  # Keep the one-pixel stroke inside Pillow's inclusive bounds.
        stroke = f' stroke="{escape(outline)}"' if outline else ''
        self._parts.append(f'<rect x="{x + inset}" y="{y + inset}" width="{right - x + 1 - 2 * inset}" '
                           f'height="{bottom - y + 1 - 2 * inset}" rx="{radius}" fill="{escape(fill)}"{stroke}/>')

    def ellipse(self, box: _Box, fill: str) -> None:
        x, y, right, bottom = box
        rx, ry = (right - x + 1) / 2, (bottom - y + 1) / 2
        self._parts.append(f'<ellipse cx="{x + rx}" cy="{y + ry}" rx="{rx}" ry="{ry}" fill="{escape(fill)}"/>')

    def to_svg(self, font: _Font) -> bytes:
        root = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
                'font-family="Dashboard,sans-serif" xml:space="preserve">')
        data = getattr(font, "font_bytes", None)
        return b''.join((root.encode(), _font_style(data) if data else b'', ''.join(self._parts).encode(), b'</svg>'))
