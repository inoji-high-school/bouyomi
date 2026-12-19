import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
import vocal_separator as v


class TestVocalSeparator(unittest.TestCase):
    def test_incomplete_download_is_never_cached(self):
        def download(args, **kwargs):
            Path(args[-2]).write_bytes(b"partial")

        with (
            TemporaryDirectory() as tmp,
            patch.object(v, "ROOT", Path(tmp)),
            patch.object(v.subprocess, "run", side_effect=download),
        ):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                v.VocalSeparator()
            self.assertFalse((Path(tmp) / v.MODEL).exists())

    def test_verified_model_does_not_download_again(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(v, "ROOT", Path(tmp)),
            patch.object(v, "SHA256", hashlib.sha256(b"model").hexdigest()),
            patch.object(v.subprocess, "run") as run,
        ):
            path = Path(tmp) / v.MODEL
            path.write_bytes(b"model")
            self.assertEqual(v.model_path(), path)
            run.assert_not_called()

    def test_identity_model_preserves_timing_across_block_boundary(self):
        separator = v.VocalSeparator.__new__(v.VocalSeparator)
        separator.session = Mock()

        def identity(_, feeds):
            data = feeds["input"]
            self.assertEqual(data.shape, (1, 4, 3072, 256))
            self.assertEqual(data.dtype, np.float32)
            return [data / 1.021]

        separator.session.run.side_effect = identity
        x = np.sin(2 * np.pi * 440 * np.arange(6 * 48000 + 1) / 48000).astype(
            np.float32
        )
        y = separator(x)
        self.assertEqual(y.dtype, x.dtype)
        self.assertEqual(y.shape, x.shape)
        self.assertEqual(separator.session.run.call_count, 2)
        np.testing.assert_allclose(y[2000:-2000], x[2000:-2000], atol=0.005)
