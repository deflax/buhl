"""Short-take tempo estimation uses source audio, not the shared clock."""

import unittest

import numpy as np

from vcpi.loop_analysis import prepare_loop


class LoopAnalysisTests(unittest.TestCase):
    def test_fractional_analysis_hop_does_not_accumulate_over_eight_bars(self):
        rate, beats, period = 8000, 32, 3500
        start = 2051
        end = start + beats * period
        samples = np.zeros((end + 1200, 2), dtype=np.float32)
        samples[217:257] = (0.95, -0.8)  # Nonperiodic pickup.
        for beat in range(beats):
            at = start + beat * period
            samples[at:at + 90] = (0.8, -0.6) if beat % 4 == 0 else (0.4, -0.32)
            if beat % 2:
                samples[at + 1700:at + 1730] = (0.12, -0.1)  # Offbeat percussion.
        take, bpm = prepare_loop(samples, end + 100, rate)
        self.assertAlmostEqual(bpm, 60 * rate / period, delta=0.01)
        self.assertEqual(len(take), beats * period)
        np.testing.assert_array_equal(take[:90], samples[start:start + 90])

    def test_supported_beats_are_evened_before_the_take_is_saved(self):
        rate, beats, period = 8000, 16, 3840
        start = 880
        end = start + beats * period
        samples = np.zeros((end + 1200, 2), dtype=np.float32)
        # A source that gradually lags by 14 ms and then catches up.
        drift = (0, 16, 32, 48, 64, 80, 96, 112, 96, 80, 64, 48, 32, 16, 0, 0)
        for beat, late in enumerate(drift):
            at = start + beat * period + late
            samples[at:at + 90] = (0.8, -0.6)
            samples[at + 1550:at + 1600] = (0.25, -0.1875)
        take, bpm = prepare_loop(samples, end + 100, rate)

        strong = take[:, 0] > 0.6
        attacks = np.flatnonzero(strong & ~np.r_[False, strong[:-1]])
        grid = np.rint(np.arange(beats) * (len(take) / beats))
        np.testing.assert_allclose(attacks, grid, atol=2)
        np.testing.assert_allclose(take[:, 1], -0.75 * take[:, 0], atol=2e-7)
        self.assertAlmostEqual(bpm, 125, delta=0.25)
        self.assertLess(float(np.max(take[-40:, 0])), 0.01)

    def test_an_incomplete_take_is_not_stretched_to_fake_a_final_beat(self):
        rate, period = 8000, 3840
        pcm = np.zeros((4 * period - 300, 2), dtype=np.float32)
        for beat in range(4):
            pcm[beat * period:beat * period + 75] = (0.9, -0.9)
        with self.assertRaisesRegex(ValueError, "ends before the fitted bar boundary"):
            _ = prepare_loop(pcm, len(pcm), rate)

    def test_isolated_loud_attack_is_not_a_beat_grid(self):
        pcm = np.zeros((24000, 2), dtype=np.float32)
        pcm[1337:1441] = (0.9, -0.9)
        with self.assertRaisesRegex(ValueError, "No steady source beat"):
            prepare_loop(pcm, len(pcm) - 1200, 8000)
