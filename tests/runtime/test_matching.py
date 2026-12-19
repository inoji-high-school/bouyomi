import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from matching import Window, choose, read_focus, refine
from retake import detect_phrases

from .signals import sentence, tone


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.x = sentence(tone(2))
        self.phrase = Window(56000, 123000, 34, 59).phrase(self.x)
        self.stable = sentence(tone())[56000:123000]

    def test_ranks_valid_edits_by_similarity_not_generation_order(self):
        scores = iter([0.8, 0.85, 0.92, 0.87])
        options = [
            ("a", self.stable),
            ("b", self.stable * 0.9),
            ("c", self.stable * 0.8),
        ]
        y, report, best = choose(
            self.x, self.phrase, options, lambda _: next(scores), next(scores)
        )
        self.assertEqual(best, 0.92)
        self.assertIn(" b ", report)
        np.testing.assert_array_equal(y[:56000], self.x[:56000])
        np.testing.assert_array_equal(y[123000:], self.x[123000:])
        np.testing.assert_allclose(y[65000:113000], (self.stable * 0.9)[9000:57000])

    def test_rejects_dissimilar_candidates_and_noisy_high_scores(self):
        scores = iter([0.8, 0.79])
        loud = self.stable.copy()
        loud[-480:] = 0.5
        options = [
            ("clip", loud),
            ("shaky", self.x[56000:123000]),
            ("other", self.stable),
        ]
        self.assertIs(
            choose(self.x, self.phrase, options, lambda _: next(scores), next(scores))[
                0
            ],
            self.x,
        )

    def test_honors_empty_focus_and_rejects_nonquiet_cuts(self):
        self.assertIs(refine(self.x, self.fail, self.fail, [])[0], self.x)
        with self.assertRaises(ValueError):
            Window(0, 48000, 3, 23).phrase(self.x)

    def test_detects_short_and_opening_phrases(self):
        pause = np.zeros(12000)
        x = np.concatenate([pause, tone(2), pause, tone(2)[:16000], pause])
        self.assertEqual(len(list(detect_phrases(x, include_short=True))), 2)

    def test_rejects_malformed_overlapping_and_unknown_ranges(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "ranges.json"
            for text in [
                "[]",
                "[[1,0,1,0,1]]",
                "[[1,0,0,1,2],[1,1,1,2,3]]",
                "[[2,0,0,1,1]]",
                "[[1,0,0,NaN,1]]",
            ]:
                f.write_text(text)
                with self.assertRaises(ValueError):
                    read_focus(f, ["line"])
