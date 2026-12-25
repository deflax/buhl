"""Terminal panels and navigation shared with the command prompt."""

VIOLACEA_VIOLET = "#8404D9"
DVAISKA_GREEN = "#00C600"
BANGFACE_YELLOW = "#FFE037"

STATUS_ERROR = "#FF0000"


# Page ID, shared number for digit and function keys, label, and color.
PANEL_MENU = (
    ("command", "1", "Command", BANGFACE_YELLOW),
    ("clock", "2", "Clock", VIOLACEA_VIOLET),
    ("tracks", "3", "Tracks", DVAISKA_GREEN),
    ("audio", "4", "Audio", BANGFACE_YELLOW),
    ("midi", "5", "MIDI", BANGFACE_YELLOW),
    ("sequencer", "6", "Sequencer", VIOLACEA_VIOLET),
    ("signal", "7", "Signal", VIOLACEA_VIOLET),
    ("sessions", "8", "Sessions", VIOLACEA_VIOLET),
)
