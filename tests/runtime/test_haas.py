import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

import haas
from reading_check import load_transcriber


class TestHaas(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(haas, "MODEL", Path(__file__)))
        self.enterContext(patch.object(haas, "SPEECH", Path(__file__)))
        self.enterContext(patch.dict(os.environ, BOUYOMI_ASR="auto"))

    def test_auto_checks_mono_take_and_cleans_up(self):
        files = []

        def recognize(args, **kwargs):
            path = Path(args[-1])
            files.append(path)
            info = sf.info(path)
            self.assertEqual(
                (info.samplerate, info.channels, info.frames), (48000, 1, 48000)
            )
            self.assertIn("verbatim", args)
            self.assertNotIn("原稿", args)
            return subprocess.CompletedProcess(
                args, 0, '{"stop":"complete","text":"あのね"}'
            )

        with patch("haas.subprocess.run", side_effect=recognize):
            check = load_transcriber("原稿", prefer_haas=True)
            self.assertEqual(check(np.ones(48000) * 0.1), "あのね")
        self.assertFalse(files[0].exists())

    def test_incomplete_never_triggers_a_retake(self):
        result = subprocess.CompletedProcess([], 0, '{"stop":"length","text":"途中"}')
        with (
            patch("haas.subprocess.run", return_value=result),
            self.assertRaises(RuntimeError),
        ):
            haas.recognize(Path("take.wav"))

    def test_explicit_missing_model_is_an_error(self):
        with (
            patch.dict(os.environ, BOUYOMI_ASR="haas"),
            patch.object(haas, "MODEL", Path("absent.gguf")),
            self.assertRaises(RuntimeError),
        ):
            load_transcriber("", prefer_haas=True)(np.zeros(48000))
