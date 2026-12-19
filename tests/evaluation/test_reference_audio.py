import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf
from reference_audio import inspect_clips, main, thumps
from source_audio import RATE


class TestReferenceAudio(unittest.TestCase):
    def test_quiet_thump_is_localized_without_altering_the_clip(self):
        audio = np.zeros(2 * RATE)
        t = np.arange(RATE // 5) / RATE
        audio[RATE : RATE + len(t)] = (
            0.4 * np.sin(2 * np.pi * 86 * t) * np.exp(-t / 0.023)
        )
        saved = audio.copy()
        hits = thumps(audio)
        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(hits[0], 1.01, delta=0.035)
        np.testing.assert_array_equal(audio, saved)

    def test_vowel_breath_and_sustained_bass_are_not_thumps(self):
        t = np.arange(2 * RATE) / RATE
        for hz in (86, 285, 3000):
            self.assertEqual(thumps(np.sin(2 * np.pi * hz * t)), [])
        rng = np.random.default_rng(12)
        audio = np.zeros(2 * RATE)
        audio[: RATE // 4] = np.hanning(RATE // 4) * rng.normal(size=RATE // 4)
        self.assertEqual(thumps(audio), [])
        self.assertEqual(thumps(np.zeros(8)), [])

    def test_round_each_clip_before_adding_frames(self):
        with TemporaryDirectory() as d:
            paths = [Path(d) / f"{i}.wav" for i in range(2)]
            for path, samples in zip(
                paths, [60 * RATE + 1, 60 * RATE - 1], strict=True
            ):
                sf.write(path, np.zeros(samples), RATE)
            with self.assertRaisesRegex(ValueError, "3001"):
                inspect_clips(paths)
            sf.write(paths[0], np.zeros(RATE), RATE)
            sf.write(paths[1], np.zeros(RATE + 1), RATE)
            report = inspect_clips(paths)
            self.assertEqual(report["frames"], 51)
            self.assertEqual(report["clips"][1]["frames"], 26)
            self.assertEqual(report["clips"][0]["thumps"], [])

    def test_reject_wrong_rate_and_stereo(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "clip.wav"
            for rate, channels in [(16000, 1), (RATE, 2)]:
                sf.write(path, np.zeros((rate, channels)), rate)
                with self.assertRaises(ValueError):
                    inspect_clips([path])

    def test_compare_creates_only_a_new_voice_without_the_flagged_clip(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            clean, hit = root / "clean.wav", root / "hit.wav"
            sf.write(clean, np.zeros(2 * RATE), RATE)
            t = np.arange(RATE) / RATE
            burst = 0.4 * np.sin(2 * np.pi * 86 * t) * np.exp(-t / 0.023)
            sf.write(hit, np.concatenate((np.zeros(RATE), burst)), RATE)
            dest = root / "comparison"
            args = ["inspect", "--compare", str(dest), str(hit), str(clean)]
            with (
                patch("sys.argv", args),
                patch("sys.stdout"),
                patch("sys.stderr"),
                patch("reference_audio.subprocess.run") as run,
            ):
                main()
                self.assertEqual(
                    run.call_args.args[0][1:],
                    [
                        "voice",
                        "--lufs",
                        "-16",
                        clean.resolve(),
                        dest.resolve() / "voice.gguf",
                    ],
                )
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
                run.assert_called_once()
