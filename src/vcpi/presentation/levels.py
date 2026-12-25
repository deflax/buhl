"""Decibel scale shared by the terminal and dashboard mixers."""

from math import log10


LEVEL_FLOOR_DB = -60


def amplitude_db(amplitude: float) -> float | None:
    return 20 * log10(amplitude) if amplitude > 0 else None


def db_position(db: float | None) -> float:
    """Map silence and the meter floor to zero, and unity to one."""
    return 0.0 if db is None else max(0.0, min(1.0, 1.0 - db / LEVEL_FLOOR_DB))


def fader_gain(position: float) -> float:
    """Return linear gain, with true silence at the bottom of the fader."""
    if position <= 0:
        return 0.0
    return 10 ** (LEVEL_FLOOR_DB * (1.0 - min(1.0, position)) / 20)
