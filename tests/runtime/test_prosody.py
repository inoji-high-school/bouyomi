import unittest

import numpy as np

from prosody import RATE, delivery_distance, features, pauses, try_features


class TestProsody(unittest.TestCase):
    def test_pitch_and_internal_pause(self):
        tone = 0.1 * np.sin(2 * np.pi * 280 * np.arange(RATE * 6 // 10) / RATE)
        x = np.r_[tone, np.zeros(RATE * 4 // 10), tone]
        self.assertEqual(pauses(x), [[60, 100]])
        values = features(x)
        self.assertAlmostEqual(values["hz"], 280, delta=1)
        self.assertLess(values["span"], 0.1)
        self.assertAlmostEqual(values["seconds"], 1.6)

    def test_pitch_span_excludes_silence_between_notes(self):
        t = np.arange(RATE // 2) / RATE
        low = 0.1 * np.sin(2 * np.pi * 200 * t)
        high = 0.1 * np.sin(2 * np.pi * 400 * t)
        values = features(np.r_[low, np.zeros(RATE), high])
        self.assertAlmostEqual(values["span"], 12, delta=0.1)

    def test_high_share_uses_only_voiced_frames_and_reference_ceiling(self):
        t = np.arange(RATE // 2) / RATE
        notes = np.r_[
            np.sin(2 * np.pi * 200 * t), np.zeros(RATE), np.sin(2 * np.pi * 400 * t)
        ]
        ceiling = features(notes)["p90_hz"]
        self.assertAlmostEqual(ceiling, 400, delta=1)
        self.assertAlmostEqual(
            try_features(notes, high_hz=300)["high_share"], 0.5, delta=0.02
        )
        self.assertEqual(try_features(notes, high_hz=450)["high_share"], 0)

    def test_silence_has_no_pitch_or_internal_pause(self):
        x = np.zeros(RATE)
        self.assertEqual(pauses(x), [])
        self.assertIsNone(try_features(x))
        with self.assertRaises(ValueError):
            features(x)

    def test_distance_in_semitones(self):
        self.assertAlmostEqual(delivery_distance({"hz": 440, "span": 6}, (220, 8)), 14)
