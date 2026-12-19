import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import parselmouth as pm
import soundfile as sf
from scipy.signal import resample_poly

from stability import (
    STEP,
    _adjust_hz,
    _analysis_copy,
    _bounded_shift,
    _voicing_samples,
    correct_flutter_file,
    reduce_high_flutter,
    shift_pitch,
    smooth_pitch,
)


class PitchTests(unittest.TestCase):
    def test_lower_flutter_is_limited_to_voiced_endings_before_a_pause(self):
        rate = 48000
        t = np.arange(rate) / rate
        hz = 225 + 8 * np.sin(2 * np.pi * 20 * t)
        x = np.r_[0.4 * np.sin(2 * np.pi * np.cumsum(hz) / rate), np.zeros(rate // 5)]
        y = reduce_high_flutter(x, rate, endings=True)
        np.testing.assert_array_equal(x[: int(0.75 * rate)], y[: int(0.75 * rate)])
        np.testing.assert_array_equal(x[rate:], y[rate:])

        def spread(signal):
            pitch = pm.Sound(signal, rate).to_pitch_cc(time_step=STEP)
            return np.std(
                pitch.selected_array["frequency"][
                    (pitch.xs() > 0.86) & (pitch.xs() < 0.97)
                ]
            )

        self.assertLess(spread(y), 0.65 * spread(x))

    def test_zero_semitones_preserves_every_sample(self):
        t = np.arange(48000) / 48000
        x = (
            0.35 * np.sin(2 * np.pi * 225 * t) + 0.02 * np.sin(2 * np.pi * 448 * t)
        ).astype(np.float32)
        np.testing.assert_array_equal(shift_pitch(x, 48000, 0), x)

    def test_pitch_translation_preserves_duration_and_headroom(self):
        x = 0.4 * np.sin(2 * np.pi * 225 * np.arange(48000) / 48000)
        y = shift_pitch(x, 48000, -0.8)
        self.assertEqual(x.shape, y.shape)
        self.assertLessEqual(np.max(np.abs(y)), 0.991)
        measured = pm.Sound(y, 48000).to_pitch_ac().selected_array["frequency"]
        self.assertAlmostEqual(np.median(measured), 225 * 2 ** (-0.8 / 12), delta=1.0)

    def test_high_vowel_keeps_syllable_movement_but_loses_fast_flutter(self):
        rate = 48000
        t = np.arange(rate) / rate
        for frequency, amplitude in [(5, 12), (8, 12), (20, 5), (20, 12)]:
            with self.subTest(frequency=frequency, amplitude=amplitude):
                hz = 365 + amplitude * np.sin(2 * np.pi * frequency * t)
                x = 0.4 * np.sin(2 * np.pi * np.cumsum(hz) / rate)
                y = reduce_high_flutter(x, rate)
                before, after = [
                    pm.Sound(wave, rate)
                    .to_pitch_ac()
                    .selected_array["frequency"][12:-12]
                    for wave in (x, y)
                ]
                if frequency <= 8:
                    self.assertLess(np.std(after - before), 0.5)
                else:
                    self.assertLess(np.std(after), 0.5 * np.std(before))

    def test_flutter_below_high_register_and_low_voice_in_same_recording(self):
        rate = 48000
        t = np.arange(rate) / rate

        def tone(start):
            hz = start + 8 * t + 9 * np.sin(2 * np.pi * 20 * t)
            return 0.4 * np.sin(2 * np.pi * np.cumsum(hz) / rate)

        gap = np.zeros(rate // 5)
        x = np.r_[tone(218), gap, tone(268), gap, tone(330)]
        y = reduce_high_flutter(x, rate)
        start = rate + len(gap)
        np.testing.assert_array_equal(y[:start], x[:start])
        track = pm.Sound(y[start : start + rate], rate).to_pitch_ac()
        error = track.selected_array["frequency"] - (268 + 8 * track.xs())
        self.assertLess(np.sqrt(np.mean(error**2)), 3)

    def test_limited_shift_returns_to_original_timing(self):
        delta = np.array([0, 0.2, -0.1, 6, -0.5, 0.4, 0])
        weight = np.array([0, 0.5, 1, 1, 1, 0.5, 0])
        shift = _bounded_shift(delta, weight)
        self.assertEqual(shift[3], 1.4)
        self.assertLessEqual(np.max(np.abs(shift)), 1.4)
        np.testing.assert_array_equal(shift[[0, -1]], 0)
        self.assertAlmostEqual(shift.sum(), 0)
        self.assertAlmostEqual(shift[2] - shift[4], delta[2] - delta[4])

    def test_both_limits_and_zero_weights_match_bracketed_solution(self):
        from scipy.optimize import brentq

        rng = np.random.default_rng(7723)
        for n in (3, 8, 17, 45, 100):
            for scale in (0.01, 1, 5, 25):
                delta = rng.normal(size=n) * scale
                weight = rng.uniform(size=n)
                weight[::3] = 0

                def clipped(bias, delta=delta, weight=weight):
                    return np.clip((delta - bias) * weight, -1.4, 1.4)

                root = brentq(lambda x: clipped(x).sum(), delta.min(), delta.max())
                actual = _bounded_shift(delta, weight)
                np.testing.assert_allclose(actual, clipped(root), atol=2e-12, rtol=0)
                np.testing.assert_array_equal(actual[weight == 0], 0)
                self.assertLessEqual(np.max(abs(actual)), 1.4)
                self.assertAlmostEqual(actual.sum(), 0, places=11)

    def test_isolated_pitch_jump_does_not_weaken_surrounding_correction(self):
        rate = 48000
        t = np.arange(rate) / rate
        hz = 365 + 12 * np.sin(2 * np.pi * 20 * t)
        hz += 95 * np.exp(-0.5 * ((t - 0.5) / 0.010) ** 2)
        x = 0.4 * np.sin(2 * np.pi * np.cumsum(hz) / rate)
        y = reduce_high_flutter(x, rate)
        track = pm.Sound(y, rate).to_pitch_ac()
        outside_jump = np.abs(track.xs() - 0.5) > 0.15
        error = track.selected_array["frequency"][outside_jump] - 365
        self.assertLess(np.sqrt(np.mean(error**2)), 3)

    def test_high_flutter_preserves_slow_rise_and_boundaries(self):
        rate = 48000
        t = np.arange(rate) / rate
        melody = 330 + 70 * t
        hz = melody + 12 * np.sin(2 * np.pi * 20 * t)
        voiced = 0.4 * np.sin(2 * np.pi * np.cumsum(hz) / rate)
        gap = np.zeros(9600)
        x = np.r_[gap, voiced, gap]
        y = reduce_high_flutter(x, rate)
        self.assertEqual(x.shape, y.shape)
        np.testing.assert_array_equal(y[: len(gap)], gap)
        np.testing.assert_array_equal(y[-len(gap) :], gap)
        track = pm.Sound(y[len(gap) : -len(gap)], rate).to_pitch_ac()
        error = track.selected_array["frequency"] - (330 + 70 * track.xs())
        self.assertLess(np.sqrt(np.mean(error**2)), 3)

    def test_high_correction_skips_short_and_unvoiced_audio(self):
        for x in [np.ones(960), np.zeros(48000)]:
            self.assertIs(reduce_high_flutter(x, 48000), x)

    def test_attenuates_flutter_without_flattening_slow_intonation(self):
        t = np.arange(400) * STEP
        melody = np.sin(2 * np.pi * 2 * t) * 3
        flutter = np.sin(2 * np.pi * 23 * t) * 0.8
        hz = 300 * np.exp2((melody + flutter) / 12)
        adjusted = 12 * np.log2(_adjust_hz(t, hz) / 300)
        self.assertLess(np.std(adjusted - melody), np.std(flutter) * 0.6)
        self.assertGreater(np.corrcoef(adjusted, melody)[0, 1], 0.99)

    def test_consonant_separates_notes(self):
        t = np.r_[np.arange(40), np.arange(50, 90)] * STEP
        pitch = np.repeat([215.0, 398.0], 40)
        np.testing.assert_allclose(_adjust_hz(t, pitch), pitch)

    def test_pitch_error_cannot_cause_a_large_correction(self):
        hz = np.full(40, 220.0)
        hz[20] = 440
        out = _adjust_hz(np.arange(len(hz)) * STEP, hz)
        self.assertAlmostEqual(12 * np.log2(out[20] / hz[20]), -0.8)
        np.testing.assert_array_equal(out[[0, -1]], hz[[0, -1]])

    def test_revert_only_the_damaged_correction_with_its_original_boundaries(self):
        t = np.arange(96000) / 48000
        source = 0.1 * np.sin(2 * np.pi * 275 * t)
        damaged = source[12000:24000] + np.random.default_rng(2).normal(0, 0.01, 12000)
        kept = source[60000:72000] * 0.99
        spans = [(a - 1, a + 12001, [a, a + 12000], [0, 0]) for a in (12000, 60000)]
        with (
            patch("stability._flutter_spans", return_value=spans),
            patch("stability.map_coordinates", side_effect=[damaged, kept]),
        ):
            adjusted = reduce_high_flutter(source, 48000)
        np.testing.assert_array_equal(adjusted[:60000], source[:60000])
        np.testing.assert_array_equal(adjusted[60000:72000], kept)
        np.testing.assert_array_equal(adjusted[72000:], source[72000:])

    def test_voicing_filter_matches_scipy_across_edges_and_rate_changes(self):
        rng = np.random.default_rng(91)
        for n in (0, 1, 2, 3, 4, 29, 30, 31, 61, 62, 8191, 192000, 192001):
            with self.subTest(length=n):
                x = rng.uniform(-1, 1, n)
                expected = resample_poly(x, 1, 3)
                np.testing.assert_array_equal(_voicing_samples(x, 48000), expected)
        for rate, dtype in ((24000, np.float64), (48000, np.float32)):
            x = rng.normal(size=545).astype(dtype)
            np.testing.assert_array_equal(
                _voicing_samples(x, rate), resample_poly(x, 16000, rate)
            )

    def test_resampling_matches_whole_file_across_block_edges_and_partial_frames(self):
        block = 4 * 48000 - 60
        pcm = np.random.default_rng(1).integers(
            -32768, 32768, 2 * block + 2, dtype=np.int16
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            for length in (block - 1, block, block + 1, 4 * 48000, 2 * block + 2):
                with self.subTest(length=length):
                    sf.write(path, pcm[:length], 48000)
                    expected = resample_poly(sf.read(path)[0], 16000, 48000)
                    with (
                        sf.SoundFile(path) as file,
                        patch.dict("sys.modules", {"scipy.signal": None}),
                    ):
                        np.testing.assert_array_equal(_analysis_copy(file), expected)

    def test_file_correction_matches_full_track_with_pauses_and_odd_length(self):
        t = np.arange(48000) / 48000
        hz = 365 + 12 * np.sin(2 * np.pi * 20 * t)
        tone = 0.4 * np.sin(2 * np.pi * np.cumsum(hz) / 48000)
        samples = np.r_[tone, np.zeros(127553), tone, np.zeros(15401), tone]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.wav"
            expected = Path(tmp) / "expected.wav"
            for endings in (False, True):
                with self.subTest(endings=endings):
                    sf.write(path, samples, 48000)
                    original, rate = sf.read(path)
                    corrected = reduce_high_flutter(original, rate, endings=endings)
                    self.assertFalse(np.array_equal(corrected, original))
                    sf.write(expected, corrected, rate)
                    correct_flutter_file(path, endings=endings)
                    self.assertEqual(path.read_bytes(), expected.read_bytes())

    def test_silence(self):
        x = np.zeros(24000, dtype=np.float32)
        np.testing.assert_array_equal(smooth_pitch(x, 48000), x)

    def test_resynthesis(self):
        rate = 48000
        t = np.arange(rate) / rate
        x = (
            0.8 * np.sin(2 * np.pi * 280 * t + 0.8 * np.sin(2 * np.pi * 20 * t))
        ).astype(np.float32)
        y = smooth_pitch(x, rate)
        self.assertEqual(y.shape, x.shape)
        self.assertEqual(y.dtype, x.dtype)
        self.assertFalse(np.array_equal(x, y))
        self.assertTrue(np.max(np.abs(y)) <= 1.0)
        self.assertGreater(np.mean(y**2), 0.2)
