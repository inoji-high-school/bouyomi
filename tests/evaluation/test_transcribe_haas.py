import json
import sys
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf
import transcribe_haas


class TestRecording(unittest.TestCase):
    def test_focus_uses_separate_sample(self):
        with TemporaryDirectory() as tmp:
            sample = Path(tmp) / "speaker.wav"
            clip = Path(tmp) / "talk.wav"
            for p in (sample, clip):
                sf.write(p, np.ones(16000) * 0.1, 16000)
            with (
                patch.object(
                    sys, "argv", ["read", "--speaker", str(sample), str(clip)]
                ),
                patch.object(
                    transcribe_haas, "recognize", return_value="えっと"
                ) as read,
                patch.object(sys, "stderr", new_callable=StringIO) as err,
                patch.object(sys, "stdout", new_callable=StringIO) as out,
            ):
                transcribe_haas.main()
                self.assertIn("別人", err.getvalue())
                read.assert_called_once_with(clip, speaker=sample)
                self.assertEqual(
                    json.loads(out.getvalue()), {"file": str(clip), "text": "えっと"}
                )
            sf.write(sample, np.zeros(100), 16000)
            with (
                patch.object(
                    sys, "argv", ["read", "--speaker", str(sample), str(clip)]
                ),
                patch.object(sys, "stderr", StringIO()),
                patch.object(transcribe_haas, "recognize") as read,
                self.assertRaises(SystemExit),
            ):
                transcribe_haas.main()
            read.assert_not_called()
