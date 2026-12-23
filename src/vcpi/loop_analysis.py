"""Fit a constant 4/4 source grid to a performed loop, without the mix clock."""

import numpy as np
from numpy.typing import NDArray

_MIN_BPM = 60
_MAX_BPM = 200
_BEATS_PER_BAR = 4
_SEAM_SECONDS = 0.005
_MATCH_SECONDS = 0.040
_WARP_DEADBAND_SECONDS = 0.002
_MAX_LOCAL_RATE_CHANGE = 0.12
_MIN_PERIODIC_SUPPORT = 0.20


def prepare_loop(samples: NDArray[np.float32], stop: int, rate: int) -> tuple[NDArray[np.float32], float]:
    """Fit the source pulse, align supported beats, and smooth a whole-bar take."""
    hop = round(rate * 0.005)
    windows = samples[:stop // hop * hop].reshape(-1, hop * 2)
    if len(windows) < 3:
        raise ValueError("Too little audio to detect a loop beat")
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
        raise ValueError("No steady source beat found; capture at least one bar with clear attacks")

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
            bars = round((stop - start) / (period * _BEATS_PER_BAR))
            beat_count = bars * _BEATS_PER_BAR
            end = start + round(beat_count * period)
            if not bars or abs(end - stop) > 0.55 * period:
                continue
            residual = np.abs(attacks[matched] - start - beats * period)
            inside = (beats < beat_count) & (residual <= tolerance)
            support = int(np.count_nonzero(inside))
            coverage = support / beat_count
            if support < 3 or coverage < 0.6:
                continue
            # A busy part supplies plausible onsets for many unrelated grids.
            # Prefer a pulse that actually repeats over a fit to scattered hits.
            periodicity = periods[candidate] / pulse_energy
            fit_quality = 1 - float(np.mean((residual[inside] / tolerance) ** 2))
            score = periodicity * coverage * fit_quality * float(weights[matched[inside]].sum()) / strength
            score -= 0.1 * abs(end - stop) / period
            if best is None or score > best[0]:
                best = score, start, end, beat_count, beats[inside], attacks[matched[inside]]
    if best is None:
        raise ValueError("No steady whole-bar loop found; stop near the end of the source phrase")

    _, start, end, beat_count, anchors, onsets = best
    if end > len(samples):
        raise ValueError("Capture ends before the fitted bar boundary; leave a little more tail")
    take = _align_beats(samples[start:end], beat_count, anchors, onsets - start, rate)
    seam = round(rate * _SEAM_SECONDS)
    # If capture started on the attack, use its first value rather than
    # sacrificing or fading out the entrance itself.
    lead_in = samples[start - seam:start] if start >= seam else take[0]
    blend = np.linspace(0, 1, seam, dtype=np.float32)[:, None]
    take[-seam:] += (lead_in - take[-seam:]) * blend
    return take, beat_count * 60 * rate / len(take)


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


def _align_beats(take: NDArray[np.float32], beats: int, anchors: NDArray[np.float64],
                 onsets: NDArray[np.intp], rate: int) -> NDArray[np.float32]:
    length = len(take)
    targets = np.rint(anchors * (length / beats)).astype(np.intp)
    if np.max(np.abs(onsets - targets)) <= _WARP_DEADBAND_SECONDS * rate:
        return take

    grid, source = [0], [0]
    for target, onset in zip(targets[1:], onsets[1:]):
        # A stray onset or swing accent shouldn't impose a sharp local bend.
        drift = onset - target
        if (abs(drift - (source[-1] - grid[-1])) <= _MAX_LOCAL_RATE_CHANGE * (target - grid[-1])
                and abs(drift) <= _MAX_LOCAL_RATE_CHANGE * (length - target)):
            grid.append(int(target))
            source.append(int(onset))
    if len(grid) == 1 or grid == source:
        return take
    grid.append(length)
    source.append(length)

    # Monotone cubic mapping with continuous rate at the anchors. Match the
    # endpoint slopes so a repeat doesn't introduce a new rate step at the seam.
    slopes = np.diff(source) / np.diff(grid)
    previous = np.roll(slopes, 1)
    tangent = 2 * previous * slopes / (previous + slopes)
    aligned = np.empty_like(take)
    for i, (start, end) in enumerate(zip(grid, grid[1:])):
        width = end - start
        distance = source[i + 1] - source[i]
        left, right = width * tangent[i], width * tangent[(i + 1) % len(tangent)]
        u = np.arange(width, dtype=np.float64) / width
        position = source[i] + u * (left + u * (3 * distance - 2 * left - right + u * (left + right - 2 * distance)))
        index = position.astype(np.intp)
        fraction = (position - index).astype(np.float32)[:, None]
        a = np.take(take, index - 1, axis=0, mode="wrap")
        b = take[index]
        c = np.take(take, index + 1, axis=0, mode="wrap")
        d = np.take(take, index + 2, axis=0, mode="wrap")
        # Four-point interpolation keeps both channels on the same timeline
        # and avoids the high-frequency loss of a linear interpolator.
        aligned[start:end] = b + 0.5 * fraction * (
            c - a + fraction * (2 * a - 5 * b + 4 * c - d + fraction * (3 * (b - c) + d - a)))
    return aligned
