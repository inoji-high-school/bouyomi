import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import numpy as np
import soundfile as sf

from polish import BANDS, RATE, contour, finish, improves, match_tone, repair, spectrum

from .signals import tone


def scores(values):
    return {"windows": values, "seconds": 30, "similarity": np.mean(values)}


class PolishTests(unittest.TestCase):
    def test_preserves_level_duration_and_alignment(self):
        rng = np.random.default_rng(412)
        x = rng.normal(0, 0.05, RATE).astype("float32")
        x[RATE // 2] = 0.8
        reference = spectrum(x) + np.where(BANDS < 1000, 6, -6)
        y = match_tone(x, reference)
        self.assertEqual(x.shape, y.shape)
        self.assertEqual(abs(y).argmax(), RATE // 2)
        self.assertAlmostEqual(np.mean(x * x), np.mean(y * y), places=7)
        self.assertLess(
            np.mean(abs(spectrum(y) - reference)), np.mean(abs(spectrum(x) - reference))
        )

    def test_no_tone_replacement_for_silence(self):
        with self.assertRaises(ValueError):
            spectrum(np.zeros(RATE, dtype="float32"))

    def test_gentle_melody_and_pauses_survive(self):
        pause = np.zeros(RATE // 4, dtype="float32")
        x = np.concatenate([pause, tone(0.1), pause, tone(), pause])
        y, edits = repair(x)
        self.assertEqual(edits, [])
        np.testing.assert_array_equal(y, x)

    def test_dual_tracking_distinguishes_flutter(self):
        self.assertLess(contour(tone(0.05)).peak, 0.1)
        self.assertGreater(contour(tone(2)).peak, 0.57)
        self.assertEqual(contour(np.zeros(RATE)).peak, 0)

    def test_score_needs_majority_mean_and_worst_window(self):
        base = scores([0.90, 0.91, 0.92])
        self.assertTrue(improves(base, scores([0.91, 0.92, 0.919])))
        for values in [
            [0.90, 0.91, 0.92],
            [0.90, 0.91, 0.96],
            [0.89, 0.95, 0.95],
            [0.901, 0.911, 0.90],
        ]:
            self.assertFalse(improves(base, scores(values)))
        with self.assertRaises(ValueError):
            improves(base, scores([0.99]))

    def test_rejected_file_leaves_baseline_intact(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "base.wav"
            x = tone()
            sf.write(path, x, RATE)
            original = path.read_bytes()
            base = scores([0.92])
            speaker = Mock(files=[path])
            speaker.score_file.return_value = scores([0.91])
            got, report = finish(
                x, path, base, speaker, lambda f, y: sf.write(f, y, RATE)
            )
            self.assertEqual(got, path)
            self.assertIs(report, base)
            self.assertEqual(path.read_bytes(), original)
