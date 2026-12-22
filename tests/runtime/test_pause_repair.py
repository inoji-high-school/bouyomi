import unittest

import numpy as np

from pause_repair import repair_pauses


def burst(j=32, count=80):
    bins = np.full((count, 240), 0.0002, dtype=np.float32)
    bins[:8] = 0.1
    bins[j : j + 3] = 0.02
    return bins


class TestPauseRepair(unittest.TestCase):
    def test_borrow_quiet_audio_and_only_crossfade_inside_45_ms(self):
        bins = burst()
        bins[47:56] = -0.0003
        original = bins.flatten()
        out = repair_pauses(original.copy()).reshape(-1, 240)
        np.testing.assert_array_equal(out[:31], bins[:31])
        np.testing.assert_array_equal(out[40:], bins[40:])
        np.testing.assert_allclose(out[32:38], bins[48:54], atol=1e-8)
        self.assertAlmostEqual(out[31, 120], -0.00005)
        self.assertAlmostEqual(out[39, 0], -0.00005)

    def test_keep_original_trim_when_final_burst_disappears(self):
        out = repair_pauses(burst().flatten(), trim=True)
        self.assertEqual(len(out), (17 + 11) * 480)
        self.assertLess(out[32 * 240 :].max(), 0.001)

    def test_preserve_speech_onsets_and_unsafe_donors(self):
        for reason, start, stop, level in [
            ("strong", 32, 35, 0.05),
            ("weak", 32, 35, 0.004),
            ("rising vowel", 33, 35, 0.04),
            ("slow onset", 32, 33, 0.008),
            ("previous speech", 30, 31, 0.006),
            ("short gap", 25, 26, 0.005),
            ("sustained sound", 36, 38, 0.01),
            ("following speech", 40, 41, 0.004),
            ("donor", 55, 56, 0.005),
            ("fade lead", 47, 48, 0.004),
        ]:
            with self.subTest(reason=reason):
                bins = burst()
                bins[start:stop] = level
                original = bins.flatten()
                np.testing.assert_array_equal(repair_pauses(original.copy()), original)

    def test_rise_and_minimum_reduction(self):
        for prior, donor in [(0.0035, 0.0002), (0.0002, 0.003)]:
            bins = burst()
            bins[32:35] = 0.006
            bins[29:32] = prior
            bins[48:56] = donor
            np.testing.assert_array_equal(repair_pauses(bins.flatten()), bins.flatten())

    def test_tail_guards_and_frame_crossing(self):
        for count, noise in [(60, None), (64, 33), (64, 63), (64, None)]:
            with self.subTest(count=count, noise=noise):
                bins = burst(37, count)
                if noise is not None:
                    bins[noise] = 0.01
                out = repair_pauses(bins.flatten())
                if count == 64 and noise is None:
                    self.assertLess(out[37 * 240], 0.001)
                else:
                    np.testing.assert_array_equal(out, bins.flatten())

    def test_normal_line_is_bit_identical(self):
        x = np.zeros(240 * 80 + 11, dtype=np.float32)
        x[240 * 32 : 240 * 55] = 0.02
        np.testing.assert_array_equal(repair_pauses(x.copy()), x)
