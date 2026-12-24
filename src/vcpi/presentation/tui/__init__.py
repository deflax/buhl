"""Terminal panels and navigation shared with the command prompt."""

VIOLACEA_VIOLET = "#8404D9"
DVAISKA_GREEN = "#00C600"
BANGFACE_YELLOW = "#FFE037"

STATUS_ERROR = "#FF0000"


# Page ID (also the function key for numbered entries), number, label, and color.
PANEL_MENU = (
    ("f1", "1", "Command", BANGFACE_YELLOW),
    ("f2", "2", "Audio", BANGFACE_YELLOW),
    ("f3", "3", "MIDI", BANGFACE_YELLOW),
    ("tracks", None, "Tracks", DVAISKA_GREEN),
    ("f9", "7", "Clock", VIOLACEA_VIOLET),
    ("f10", "8", "Sequencer", VIOLACEA_VIOLET),
    ("f11", "9", "Signal", VIOLACEA_VIOLET),
    ("f12", "0", "Sessions", VIOLACEA_VIOLET),
)
