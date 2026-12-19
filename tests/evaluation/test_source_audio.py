import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from source_audio import (
    RATE,
    Preparation,
    decode,
    dominant_intervals,
    single_speaker_intervals,
)


class TestSourceAudio(unittest.TestCase):
    def test_keeps_only_dominant_speaker_and_excludes_overlap_and_silence(self):
        segments = [
            {"start": 0, "end": 1, "speaker": 0},
            {"start": 1, "end": 6, "speaker": 1},
            {"start": 3.25, "end": 4.25, "speaker": 0},
        ]
        phrases = [(i * RATE, (i + 1) * RATE) for i in range(7)]
        self.assertEqual(
            list(dominant_intervals(segments, phrases)),
            [phrases[1], phrases[2], phrases[5]],
        )
        self.assertEqual(list(dominant_intervals([], phrases)), [])

    def test_single_speaker_keeps_shorter_guest_for_identity_check_but_rejects_overlap(
        self,
    ):
        segments = [
            {"start": 0, "end": 1, "speaker": 0},
            {"start": 1, "end": 5, "speaker": 1},
            {"start": 2, "end": 2.2, "speaker": 0},
        ]
        phrases = [
            (0, RATE),
            (RATE, 3 * RATE),
            (3 * RATE, 5 * RATE),
            (5 * RATE, 6 * RATE),
        ]
        self.assertEqual(
            list(single_speaker_intervals(segments, phrases)), [phrases[0], phrases[2]]
        )

    def test_preparation_cache_separates_every_mode(self):
        keys = {
            Preparation(a, b, c, d).key
            for a in (True, False)
            for b in (True, False)
            for c in (None, 20, 40)
            for d in (False, True)
        }
        self.assertEqual(len(keys), 24)

    def test_denoise_preserves_alignment_and_tail(self):
        x = np.random.default_rng(27).normal(0, 0.003, RATE * 2)
        x[RATE] = 0.65
        x[-80] = 0.7
        with TemporaryDirectory() as temp:
            source = Path(temp) / "original.wav"
            destination = Path(temp) / "clean.raw"
            sf.write(source, x, RATE, subtype="FLOAT")
            original = source.read_bytes()
            decode(source, destination, True)
            self.assertEqual(original, source.read_bytes())
            filtered = np.fromfile(destination, dtype="<f4")
        self.assertEqual(len(filtered), len(x))
        self.assertEqual(np.argmax(abs(filtered[: RATE + 500])), RATE)
        self.assertEqual(np.argmax(abs(filtered)), len(x) - 80)
        self.assertLess(np.std(filtered[5000:36000]), np.std(x[5000:36000]))
