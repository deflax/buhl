"""Fit a constant 4/4 source grid to a performed loop, without the mix clock."""

from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

_MIN_BPM = 60
_MAX_BPM = 200
_BEATS_PER_BAR = 4
_SEAM_SECONDS = 0.005
_MATCH_SECONDS = 0.040
_MIN_PERIODIC_SUPPORT = 0.20
_PHASE_AGREEMENT_SECONDS = 0.008
_PHASE_DEADBAND_SECONDS = 0.002


class _SourceGrid(NamedTuple):
    start: int
    period: float
    beats: NDArray[np.float64]
    onsets: NDArray[np.intp]


def prepare_loop(samples: NDArray[np.float32], stop: int, rate: int
                 ) -> tuple[NDArray[np.float32], float | None, float]:
    """Return audio, the fitted BPM if usable, and a one-time phase correction."""
    grid = _find_grid(samples, stop, rate)
    if grid is not None:
        if (take := _cut_to_grid(samples, stop, rate, grid)) is not None:
            return take
    if not samples.any():
        raise ValueError("No audio was captured")
    return samples, None, 0.0


def _find_grid(samples: NDArray[np.float32], stop: int, rate: int) -> _SourceGrid | None:
    hop = round(rate * 0.005)
    windows = samples[:stop // hop * hop].reshape(-1, hop * 2)
    if len(windows) < 3:
        return None
    peaks = np.maximum(windows.max(axis=1), -windows.min(axis=1))
    rises = peaks.copy()
    rises[1:] -= peaks[:-1]
    _ = np.maximum(rises, 0, out=rises)
    threshold = max(1e-5, float(rises.max()) * 0.06)
    onset_bins: list[int] = []
    refractory = round(0.035 * rate / hop)
    for i in np.flatnonzero(rises >= threshold):
        if not onset_bins or i - onset_bins[-1] >= refractory:
            onset_bins.append(i)
        elif rises[i] > rises[onset_bins[-1]]:
            onset_bins[-1] = i
    if len(onset_bins) < 3:
        return None

    # Smooth the timing evidence by a few ms before correlation. Refine the
    # winning grid against the actual attack times, not the correlation bins.
    pulse = np.zeros_like(rises)
    weights = np.sqrt(rises[onset_bins])
    pulse[onset_bins] = weights
    pulse = np.convolve(pulse, (0.25, 0.5, 1, 0.5, 0.25)).astype(np.float32)
    pulse_energy = float(np.dot(pulse, pulse))
    low = round(60 * rate / (_MAX_BPM * hop))
    high = min(len(pulse) - 1, round(60 * rate / (_MIN_BPM * hop)))
    periods = [float(np.dot(pulse[:-lag], pulse[lag:])) for lag in range(low, high + 1)]
    candidates = [i for i, score in enumerate(periods) if score >= _MIN_PERIODIC_SUPPORT * pulse_energy
                  and (i == 0 or score >= periods[i - 1])
                  and (i == len(periods) - 1 or score > periods[i + 1])]

    attacks = np.asarray(onset_bins) * hop
    # Locate the leading edge inside each envelope bin (including the
    # preceding bin in case the strongest rise just follows the attack).
    for i, pos in enumerate(attacks):
        begin = max(0, pos - hop)
        level = np.abs(samples[begin:pos + hop]).max(axis=1)
        edge = max(float(level[0]) * 1.4, float(peaks[onset_bins[i]]) * 0.12)
        above = np.flatnonzero(level >= edge)
        if len(above):
            attacks[i] = begin + above[0]

    best = None
    strength = float(weights.sum())
    tolerance = _MATCH_SECONDS * rate
    for candidate in sorted(candidates, key=periods.__getitem__, reverse=True)[:12]:
        lag = (low + candidate) * hop
        for anchor in attacks[:12]:
            # Fit the nearby beats first. A fractional hop of error would
            # otherwise accumulate over longer takes before grid refinement.
            stop_seed = int(np.searchsorted(attacks, anchor + 12 * lag))
            fit = _fit_grid(attacks[:stop_seed], anchor, lag, tolerance * 1.5)
            if fit is None:
                continue
            fit = _fit_grid(attacks, anchor, fit[2], tolerance)
            if fit is None:
                continue
            matched, beats, period = fit
            if not 60 * rate / _MAX_BPM <= period <= 60 * rate / _MIN_BPM:
                continue
            start = int(attacks[matched[0]])
            residual = np.abs(attacks[matched] - start - beats * period)
            inside = residual <= tolerance
            support = int(np.count_nonzero(inside))
            coverage = support / max(support, (stop - start) / period)
            if support < 3 or coverage < 0.6:
                continue
            # A busy part supplies plausible onsets for many unrelated grids.
            # Prefer a pulse that actually repeats over a fit to scattered hits.
            periodicity = periods[candidate] / pulse_energy
            fit_quality = 1 - float(np.mean((residual[inside] / tolerance) ** 2))
            score = periodicity * coverage * fit_quality * float(weights[matched[inside]].sum()) / strength
            if best is None or score > best[0]:
                best = score, start, period, beats, matched, inside
    if best is None:
        return None
    _, start, period, beats, matched, inside = best
    return _SourceGrid(start, period, beats[inside], attacks[matched[inside]])


def _cut_to_grid(samples: NDArray[np.float32], stop: int, rate: int, grid: _SourceGrid
                 ) -> tuple[NDArray[np.float32], float, float] | None:
    start, period = grid.start, grid.period
    # Prefer the nearest bar boundary, including the captured tail. If that
    # boundary is beyond the available audio, use the preceding complete bar.
    beat_count = _BEATS_PER_BAR * max(1, round((stop - start) / (period * _BEATS_PER_BAR)))
    if start + round(beat_count * period) > len(samples):
        beat_count -= _BEATS_PER_BAR
    if not beat_count:
        # A half-bar still divides the shared 4/4 bar evenly.
        beat_count = 2
    end = start + round(beat_count * period)
    if end > len(samples):
        return None
    take = samples[start:end]
    seam = round(rate * _SEAM_SECONDS)
    # If capture started on the attack, use its first value rather than
    # sacrificing or fading out the entrance itself.
    lead_in = samples[start - seam:start] if start >= seam else take[0]
    blend = np.linspace(0, 1, seam, dtype=np.float32)[:, None]
    take[-seam:] += (lead_in - take[-seam:]) * blend
    take_period = len(take) / beat_count
    phase = _estimate_phase(grid, beat_count, take_period, rate)
    return take, 60 * rate / take_period, phase


def _estimate_phase(grid: _SourceGrid, beat_count: int, period: float, rate: int) -> float:
    # The first transient defines the cut, not the consensus phase. Ignore
    # it and any attacks in the portion trimmed off the end.
    later = (grid.beats > 0) & (grid.beats < beat_count)
    if np.count_nonzero(later) < 3:
        return 0.0
    errors = grid.onsets[later] - grid.start - grid.beats[later] * period
    offset = float(np.median(errors))
    agreeing = int(np.count_nonzero(np.abs(errors - offset) <= _PHASE_AGREEMENT_SECONDS * rate))
    if agreeing < 3 or 4 * agreeing < 3 * len(errors) or abs(offset) < _PHASE_DEADBAND_SECONDS * rate:
        return 0.0
    return offset / period


def _fit_grid(attacks: NDArray[np.intp], anchor: int, lag: float, tolerance: float
              ) -> tuple[NDArray[np.intp], NDArray[np.float64], float] | None:
    slots = np.rint((attacks - anchor) / lag)
    residual = np.abs(attacks - anchor - slots * lag)
    nearby = np.flatnonzero(residual <= tolerance)
    ranked = nearby[np.lexsort((residual[nearby], slots[nearby]))]
    _, firsts = np.unique(slots[ranked], return_index=True)
    matched = ranked[firsts]
    if len(matched) < 3:
        return None
    beats = slots[matched] - slots[matched[0]]
    centered = beats - beats.mean()
    period = float(centered @ attacks[matched] / (centered @ centered))
    return matched, beats, period
