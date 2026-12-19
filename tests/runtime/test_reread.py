import unittest

import numpy as np

from reread import restore_articulation, same_pauses, shorter_pause_take
from retake import measure


def line(depth, hz=270, gap=0.40):
    t = np.arange(48000) / 48000
    f = hz * 2 ** (depth * np.sin(2 * np.pi * 15 * t) / 12)
    tone = 0.15 * np.sin((2 * np.pi / 48000) * np.cumsum(f))
    silence = np.zeros(12000)
    return np.concatenate(
        [silence, tone, np.zeros(round(gap * 48000)), tone, silence]
    ).astype("float32")


def phrase(gap, span=8, center=260):
    # Two sustained pitches separated by one internal pause.
    t = np.arange(48000) / 48000
    low, high = center * 2 ** (np.array([-span, span]) / 24)
    return np.r_[
        0.15 * np.sin(2 * np.pi * low * t),
        np.zeros(round(gap * 48000)),
        0.15 * np.sin(2 * np.pi * high * t),
    ].astype("float32")


class TestReread(unittest.TestCase):
    def test_retry_only_changes_high_lines_with_a_stable_alternative(self):
        from reread import lower_high_take

        high = line(0.5, hz=400)
        normal = line(0, hz=375)
        self.assertIsNone(lower_high_take(normal, [self.fail], 380))
        self.assertIsNone(lower_high_take(high, [lambda: line(1, hz=375)], 380))
        self.assertIsNone(lower_high_take(high, [lambda: line(0, hz=240)], 380))
        self.assertIsNone(lower_high_take(high, [lambda: normal[:48000]], 380))
        take, _ = lower_high_take(high, [lambda: high, lambda: normal, self.fail], 380)
        self.assertIs(take, normal)

    def test_high_take_compares_remaining_candidates_if_still_high(self):
        from reread import lower_high_take

        original = line(1, hz=400)
        first = line(0.7, hz=390)
        best = line(0.3, hz=387)
        take, _ = lower_high_take(original, [lambda: first, lambda: best], 390)
        self.assertIs(take, best)
        take, _ = lower_high_take(
            original, [lambda: first, lambda: line(0.8, hz=380)], 390
        )
        self.assertIs(take, first)

    def test_auto_pauses_only_retries_long_internal_pauses(self):
        for original in [line(0), np.zeros(48000)]:
            self.assertIsNone(
                shorter_pause_take(original, self.fail, self.fail, gain=1)
            )
        original = phrase(0.85)
        better = phrase(0.46)
        audio, _ = shorter_pause_take(original, lambda: better, self.fail, gain=1)
        self.assertIs(audio, better)

    def test_partial_reduction_must_improve_seconds_and_fraction(self):
        original = phrase(0.92)
        better = phrase(0.66)
        audio, _ = shorter_pause_take(original, lambda: better, self.fail, gain=1)
        self.assertIs(audio, better)
        for candidate in [phrase(0.80), np.pad(phrase(0.93), (0, 4800))]:
            self.assertIsNone(
                shorter_pause_take(
                    original, lambda take=candidate: take, self.fail, gain=1
                )
            )
        # Less silence in seconds only because the speech itself is shorter.
        self.assertIsNone(
            shorter_pause_take(
                phrase(0.62), lambda: phrase(0.60)[7000:], self.fail, gain=1
            )
        )

    def test_partial_reduction_cannot_introduce_a_high_register(self):
        high = phrase(0.66, 8, 380)[:-2400]
        self.assertTrue(291.26 < 2 ** (measure(high).median / 12) < 313)
        self.assertIsNone(
            shorter_pause_take(phrase(0.95), lambda: high, self.fail, gain=1)
        )

    def test_partial_reduction_stays_in_the_typical_range(self):
        for span in (5, 10):
            extreme = phrase(0.66, span)
            self.assertIsNone(
                shorter_pause_take(phrase(0.92), lambda x=extreme: x, self.fail, gain=1)
            )

    def test_expressive_take_does_not_add_another_breath(self):
        first = phrase(0.24, 4)
        audio, _ = shorter_pause_take(
            phrase(0.79), lambda: first, lambda: phrase(0.50), gain=1
        )
        self.assertIs(audio, first)

    def test_preserve_a_quiet_delivery_without_an_unnecessary_retry(self):
        first = phrase(0.45, 6)
        audio, _ = shorter_pause_take(phrase(0.85, 6), lambda: first, self.fail, gain=1)
        self.assertIs(audio, first)

    def test_auto_pauses_chooses_the_take_that_restores_pitch_span(self):
        for span in (4, 7.5):
            first = phrase(0.44, span)
            second = phrase(0.48, 9)

            def expressive(audio=second):
                return audio

            audio, render = shorter_pause_take(
                phrase(0.85, 9), lambda audio=first: audio, expressive, gain=1
            )
            self.assertIs(audio, second)
            self.assertIs(render, expressive)
        # An initially flat reading can recover even when the first retry rushed.
        better = phrase(0.4, 6.5)
        audio, _ = shorter_pause_take(
            phrase(0.85, 4), lambda: phrase(0.1), lambda: better, gain=1
        )
        self.assertIs(audio, better)

    def test_expressive_retry_cannot_override_a_better_or_safer_take(self):
        first = phrase(0.4, 5)
        for candidate in [
            phrase(0.4, 4),
            phrase(0.4, 8, 380)[:-2400],
            phrase(0.1),
            phrase(0.84),
        ]:
            audio, _ = shorter_pause_take(
                phrase(0.85), lambda: first, lambda take=candidate: take, gain=1
            )
            self.assertIs(audio, first)

    def test_auto_pauses_rejects_rushing_flattened_pauses_and_high_notes(self):
        original = phrase(0.85)
        for take in [
            phrase(0.1),
            phrase(1),
            line(0, hz=340),
            line(0)[::2].copy(),
            phrase(0.4)[24000:],
            line(1.5),
            np.zeros(48000),
        ]:
            self.assertIsNone(
                shorter_pause_take(original, lambda take=take: take, self.fail, gain=1)
            )

    def test_shorter_pause_rejects_a_long_unbroken_note(self):
        # Preserve the same voiced duration and two pitches, moving only the gap.
        original = phrase(0.85)
        shorter = phrase(0.4)
        late = np.r_[
            shorter[:48000], shorter[-48000:-19200], np.zeros(19200), shorter[-19200:]
        ]
        self.assertIsNone(shorter_pause_take(original, lambda: late, self.fail, gain=1))
        chosen, _ = shorter_pause_take(original, lambda: shorter, self.fail, gain=1)
        self.assertIs(chosen, shorter)

    def test_articulation_preserves_a_held_note_and_short_phrases(self):
        steady = 0.2 * np.sin(2 * np.pi * 270 * np.arange(96000) / 48000)
        for audio in (steady, line(0), np.zeros(96000), np.zeros(0)):
            chosen, report = restore_articulation(audio, lambda: self.fail())
            self.assertIs(chosen, audio)
            self.assertIsNone(report)

    def test_recover_consonants_preserving_pitch_loudness_and_breaths(self):
        t = np.arange(96000) / 48000
        phase = 2 * np.pi * np.cumsum(260 + 45 * np.sin(2 * np.pi * t)) / 48000
        voice = 0.2 * np.sin(phase)
        tail = voice[:24000]
        x = np.r_[voice, np.zeros(11520), tail]
        clear = np.r_[voice, np.zeros(12960), tail]
        clear[44000:49000] = 0
        chosen, _ = restore_articulation(x, lambda: clear)
        self.assertIs(chosen, clear)
        missing_pause = np.r_[clear[:96000], voice[:12960], tail]
        higher = 0.2 * np.sin(phase * 1.4)
        higher[44000:49000] = 0
        for bad in (
            x,
            clear * 0.4,
            clear[:48000],
            missing_pause,
            np.r_[higher, np.zeros(12960), tail],
            np.zeros_like(clear),
        ):
            chosen, _ = restore_articulation(x, lambda take=bad: take)
            self.assertIs(chosen, x)

    def test_pauses_must_not_disappear_move_or_shrink_too_far(self):
        gaps = [[55, 95], [152, 201]]
        self.assertTrue(same_pauses(gaps, [[60, 90], [144, 204]]))
        for other in ([[55, 95]], [[90, 130], [152, 201]], [[65, 85], [152, 201]]):
            self.assertFalse(same_pauses(gaps, other))
