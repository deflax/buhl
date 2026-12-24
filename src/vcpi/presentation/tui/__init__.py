"""Terminal panels and navigation shared with the command prompt."""

VIOLACEA_VIOLET = "#8404D9"
DVAISKA_GREEN = "#00C600"
BANGFACE_YELLOW = "#FFE037"

STATUS_WARNING = "#FFFF00"
STATUS_ERROR = "#FF0000"


# Function key, number key, compact label, and group color.
PANEL_SHORTCUTS = (
    ("f1", "1", "Command", BANGFACE_YELLOW),
    ("f2", "2", "Audio", BANGFACE_YELLOW),
    ("f3", "3", "MIDI", BANGFACE_YELLOW),
    ("f4", "4", "Setup", DVAISKA_GREEN),
    ("f5", "5", "Params", DVAISKA_GREEN),
    ("f6", "6", "Mixer", DVAISKA_GREEN),
    ("f9", "7", "Clock", VIOLACEA_VIOLET),
    ("f10", "8", "Sequencer", VIOLACEA_VIOLET),
    ("f11", "9", "Signal", VIOLACEA_VIOLET),
    ("f12", "0", "Sessions", VIOLACEA_VIOLET),
)
