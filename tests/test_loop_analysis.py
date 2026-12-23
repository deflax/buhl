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
        take, bpm, phase = prepare_loop(samples, end + 100, rate)
        self.assertAlmostEqual(bpm, 60 * rate / period, delta=0.01)
        self.assertEqual(phase, 0)
        self.assertEqual(len(take), beats * period)
        np.testing.assert_array_equal(take[:90], samples[start:start + 90])

    def test_timing_variation_is_preserved_in_the_saved_audio(self):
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
        original = samples[start:].copy()
        take, bpm, _ = prepare_loop(samples, end + 100, rate)

        seam = round(rate * 0.005)
        np.testing.assert_array_equal(take[:-seam], original[:len(take) - seam])
        self.assertAlmostEqual(bpm, 125, delta=0.25)
        self.assertLess(float(np.max(take[-40:, 0])), 0.01)

    def test_incomplete_first_bar_uses_a_half_bar_without_retiming(self):
        rate, period = 8000, 3840
        pcm = np.zeros((4 * period - 300, 2), dtype=np.float32)
        for beat in range(4):
            pcm[beat * period:beat * period + 75] = (0.9, -0.9)
        take, bpm, phase = prepare_loop(pcm, len(pcm), rate)
        self.assertAlmostEqual(bpm, 125)
        self.assertEqual(len(take), 2 * period)
        self.assertEqual(phase, 0)
        np.testing.assert_array_equal(take[:-40], pcm[:2 * period - 40])

    def test_midbar_stop_cannot_select_a_weaker_pulse_that_fits_whole_bars(self):
        rate, kick_period, accent_period = 8000, 3000, 3750
        # 35 kicks at 160 BPM make 8¾ bars. The weaker accents at 128 BPM
        # make seven complete bars in exactly the same interval.
        stop = 35 * kick_period
        pcm = np.zeros((stop + 1200, 2), dtype=np.float32)
        for at in range(0, stop, accent_period):
            pcm[at:at + 90] = (0.32, -0.24)
        for at in range(0, stop, kick_period):
            pcm[at:at + 90] = (0.85, -0.65)

        for press in (stop, 32 * kick_period):
            with self.subTest(stop=press):
                take, bpm, _ = prepare_loop(pcm, press, rate)
                self.assertAlmostEqual(bpm, 160, delta=0.03)
                self.assertAlmostEqual(len(take), 32 * kick_period, delta=rate // 500)

    def test_isolated_attack_is_saved_intact_without_inventing_a_tempo(self):
        pcm = np.zeros((24000, 2), dtype=np.float32)
        pcm[1337:1441] = (0.9, -0.9)
        original = pcm.copy()
        take, bpm, phase = prepare_loop(pcm, len(pcm) - 1200, 8000)
        self.assertIsNone(bpm)
        self.assertEqual(phase, 0)
        np.testing.assert_array_equal(take, original)

    def test_silence_does_not_replace_a_take_with_an_empty_wave(self):
        pcm = np.zeros((12000, 2), dtype=np.float32)
        with self.assertRaisesRegex(ValueError, "No audio was captured"):
            _ = prepare_loop(pcm, len(pcm) - 1200, 8000)
