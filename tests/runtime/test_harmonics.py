import unittest
from types import SimpleNamespace

import numpy as np

from harmonics import degraded, harmonicity_loss, track_loss


class TestHarmonics(unittest.TestCase):
    def test_disconnected_vowels_do_not_form_one_long_window(self):
        t = np.arange(3840) / 48000
        x = np.tile(np.r_[np.sin(2 * np.pi * 250 * t), np.zeros(9600)], 3)
        self.assertIsNone(harmonicity_loss(x, x))

    def test_nearly_pure_tones_do_not_hide_a_real_drop_in_another_window(self):
        def track(first, last):
            values = np.repeat([first, 0, last], 48)
            return SimpleNamespace(
                values=[values], xs=lambda: np.arange(len(values)) * 0.005 + 0.003
            )

        before = track(48, 20)
        pure = track_loss(before, track(34, 20))
        self.assertFalse(degraded(pure))
        changed = track_loss(before, track(34, 16))
        self.assertEqual(changed["local_db"], 4)
        self.assertGreaterEqual(changed["start_ms"], 480)
        self.assertTrue(degraded(changed, local_only=True))

    def test_silence_does_not_turn_into_two_hundred_db_of_noise(self):
        t = np.arange(48000) / 48000
        x = np.sin(2 * np.pi * 230 * t)
        result = harmonicity_loss(x, np.zeros_like(x))
        self.assertGreater(result["local_db"], 3)
        self.assertLess(result["local_db"], 150)
