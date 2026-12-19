import unittest

import numpy as np

from retake import HOP, SEEDS, acceptable, detect, envelope, retake_phrase

from .signals import sentence, tone


class TestRetake(unittest.TestCase):
    def setUp(self):
        self.x = sentence(tone(2))

    def test_gain_matches_scaling_before_framing_without_changing_input(self):
        for dtype in (np.float32, np.float64):
            audio = np.linspace(-0.02, 0.02, HOP * 9 + 1, dtype=dtype)
            audio.setflags(write=False)
            gain = 10 ** (-3.5 / 20)
            for x in (audio, audio[::2], audio[: HOP - 1]):
                np.testing.assert_array_equal(
                    envelope(x, gain=gain), envelope(x * gain)
                )

    def test_keeps_pauses_and_speech_outside_the_phrase(self):
        before = self.x.copy()
        target = detect(self.x)
        self.assertIsNotNone(target)
        new = sentence(tone())
        calls = []

        def generate(**args):
            calls.append(args["retake_seed"])
            offset = max(0, args["retake_from"] - args["retake_context"]) * 4 * HOP
            end = (args["retake_to"] + args["retake_context"]) * 4 * HOP
            return new[offset:end]

        y, _ = retake_phrase(self.x, generate)
        self.assertEqual(calls, [SEEDS[0]])
        np.testing.assert_array_equal(self.x, before)
        np.testing.assert_array_equal(y, new)
        self.assertEqual(len(y), len(before))

    def test_no_second_take_for_stable_or_unbounded_speech(self):
        for x in [sentence(tone()), tone(2), np.zeros(48000), np.zeros(0)]:
            self.assertIs(retake_phrase(x, lambda **_: self.fail())[0], x)

    def test_rejects_shifted_pitch_and_loud_edges(self):
        p = detect(self.x)
        original = self.x[p.start : p.stop]
        shifted = sentence(tone(pitch=360))[p.start : p.stop]
        self.assertIsNone(acceptable(original, shifted, p.pitch))
        loud = sentence(tone())[p.start : p.stop]
        loud[-HOP:] = 0.15
        self.assertIsNone(acceptable(original, loud, p.pitch))

    def test_rejected_takes_leave_original_untouched(self):
        calls = []

        def generate(**args):
            calls.append(args["retake_seed"])
            return np.zeros_like(self.x)

        self.assertIs(retake_phrase(self.x, generate)[0], self.x)
        self.assertEqual(tuple(calls), SEEDS)

    def test_engine_truncation_is_an_error(self):
        with self.assertRaises(RuntimeError):
            retake_phrase(self.x, lambda **_: np.zeros(1))
