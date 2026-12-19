import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

from hiss import RATE, reduce_hiss


class TestHiss(unittest.TestCase):
    def test_preserves_alignment_and_quiets_a_steady_high_floor(self):
        x = 0.00085 * np.sin(np.arange(RATE * 5 + 117) * 2 * np.pi * 11000 / RATE)
        for start in (0, 4 * RATE - 2400, len(x) - 4800):
            x[start : start + 4800] += 0.18 * np.sin(
                np.arange(4800) * 2 * np.pi * 275 / RATE
            )
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.wav"
            target = Path(tmp) / "clean.wav"
            sf.write(source, x, RATE)
            reduce_hiss(source, target)
            y, r = sf.read(target)
            self.assertEqual((len(y), r), (len(x), RATE))
            self.assertLess(
                np.std(y[RATE : 2 * RATE]), np.std(x[RATE : 2 * RATE]) * 0.55
            )
            for start in (0, 4 * RATE - 2400, len(x) - 4800):
                window = slice(start, start + 4800)
                np.testing.assert_array_equal(sf.read(source)[0][window], y[window])
            with self.assertRaises(OSError):
                reduce_hiss(source, target)

    def test_rejects_incompatible_format(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.wav"
            sf.write(path, np.ones(1600), 16000)
            with self.assertRaises(ValueError):
                reduce_hiss(path, Path(tmp) / "out.wav")
