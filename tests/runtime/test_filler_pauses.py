import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf

from filler_pauses import HOP, adjust, labels, load_profile, measure


class TestFillerPauses(unittest.TestCase):
    def test_measure_and_adjust_without_touching_speech(self):
        voice = np.full(40 * HOP, 0.1, dtype="float32")

        def take(n):
            return np.concatenate([voice, np.zeros(n * HOP), voice])

        with (
            TemporaryDirectory() as folder,
            patch("haas.timed_words", return_value=[(0.4, "あの、"), (1.2, "次")]),
        ):
            files = []
            for i, n in enumerate([36, 40, 52]):
                path = Path(folder) / f"{i}.wav"
                sf.write(path, take(n), 48000)
                files.append(path)
            result = measure([*files, files[0]])
            self.assertEqual(result, {"after:あの": [36, 40, 52]})
            profile = Path(folder) / "profile.json"
            profile.write_text(json.dumps(result))
            targets = load_profile(profile)
            for n, want in [(20, 30), (50, 45), (80, 70)]:
                np.testing.assert_array_equal(
                    adjust(take(n), "あの、次", targets), take(want)
                )

    def test_boundary_in_second_half_but_not_inside_a_word(self):
        gaps = [(68, 103)]
        self.assertEqual(
            list(labels([(0.88, "あの、"), (1.44, "次")], gaps)),
            [(68, 103, "after:あの")],
        )
        self.assertEqual(
            list(labels([(0.88, "あの"), (1.12, "ね、"), (1.44, "次")], gaps)), []
        )

    def test_no_match(self):
        x = np.ones(48000)
        for text in ["あのね、次", "あの日", "えっとり"]:
            self.assertIs(adjust(x, text, {"after:あの": 30}), x)
        with TemporaryDirectory() as folder:
            profile = Path(folder) / "profile.json"
            for data in [{"before:あの": [23]}, {"after:えっと": [20, 30, -2]}, []]:
                profile.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    load_profile(profile)

    def test_before_and_after_are_separate(self):
        words = [(0.3, "今日は、"), (1.2, "えっと、"), (2, "次")]
        self.assertEqual(
            list(labels(words, [(30, 90), (120, 160)])),
            [(30, 90, "before:えっと"), (120, 160, "after:えっと")],
        )
