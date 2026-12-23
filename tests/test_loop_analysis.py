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

    def test_isolated_loud_attack_is_not_a_beat_grid(self):
        pcm = np.zeros((24000, 2), dtype=np.float32)
        pcm[1337:1441] = (0.9, -0.9)
        with self.assertRaisesRegex(ValueError, "No steady source beat"):
            prepare_loop(pcm, len(pcm) - 1200, 8000)
