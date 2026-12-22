"""Product wordmark, color gradient, and splash accent."""

PIMPERNEL_ORANGE = "#FF6333"


# DOS Rebel (Valerie Mates, based on Ron Bliss), like the daemon banner.
LOGO = r"""
 █████                 █████      ████
░░███                 ░░███      ░░███
 ░███████   █████ ████ ░███████   ░███
 ░███░░███ ░░███ ░███  ░███░░███  ░███
 ░███ ░███  ░███ ░███  ░███ ░███  ░███
 ░███ ░███  ░███ ░███  ░███ ░███  ░███
 ████████   ░░████████ ████ █████ █████
░░░░░░░░     ░░░░░░░░ ░░░░ ░░░░░ ░░░░░
""".strip("\n")


def logo_colour(column: int, row: int, width: int, height: int) -> tuple[int, int, int]:
    """Diagonal blend with broad yellow/purple ends and a narrow green centre."""
    position = (0.8 * column / max(width - 1, 1)
                + 0.2 * row / max(height - 1, 1) - 0.1) / 0.8
    yellow, green, purple = (255, 224, 55), (0, 198, 0), (132, 4, 217)
    if position <= 0.28:
        return yellow
    if position >= 0.72:
        return purple
    if position <= 0.5:
        start, end = yellow, green
        fraction = (position - 0.28) / 0.22
    else:
        start, end = green, purple
        fraction = (position - 0.5) / 0.22
    r, g, b = (int(a + (b - a) * fraction) for a, b in zip(start, end))
    return r, g, b


def logo_cell_colour(glyph: str, column: int, row: int, width: int, height: int) -> tuple[int, int, int] | None:
    """Paint the banner's stippled shadow as a dimmer color at pixel scale."""
    if glyph == " ":
        return None
    r, g, b = logo_colour(column, row, width, height)
    if glyph == "░":
        return r // 2, g // 2, b // 2
    return r, g, b
