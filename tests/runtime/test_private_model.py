import gzip
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from private_model import activate, prepare


class PrivateModelTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.link = self.root / "models/default-rf.gguf"
        self.data = b"GGUF test model"
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.archive = gzip.compress(self.data)
        self.receipt = f"{self.sha}  test.gguf\n"

    def transfer(self, command, **kwargs):
        self.assertEqual(
            command[:6], ["gh", "release", "download", "v1", "--repo", "owner/models"]
        )
        path = Path(command[-1]) / command[7]
        if path.name == "SHA256SUMS":
            path.write_text(self.receipt)
        else:
            self.assertEqual(path.name, "test.gguf.gz")
            path.write_bytes(self.archive)

    def test_only_activate_after_verification_and_keep_cache_on_disable(self):
        with patch("private_model.subprocess.run", side_effect=self.transfer) as run:
            model = prepare(self.root, "owner/models@v1")
            self.assertFalse(self.link.exists())
            activate(self.root, model)
            self.assertEqual(self.link.read_bytes(), self.data)
            self.assertEqual(prepare(self.root, "owner/models@v1"), model)
            self.assertEqual(run.call_count, 3)
            activate(self.root, "off")
            self.assertFalse(self.link.is_symlink())
            self.assertEqual(model.read_bytes(), self.data)

    def test_plain_pdd_verifies_and_reuses_model_without_profile(self):
        self.receipt = f"{self.sha}  pdd2/test.gguf\n"
        with patch("private_model.subprocess.run", side_effect=self.transfer) as run:
            model = prepare(self.root, "owner/models@v1")
            self.assertEqual(model.name, f"pdd2-{self.sha}-plain.gguf")
            self.assertFalse(model.with_suffix(".json").exists())
            self.assertFalse(self.link.exists())
            activate(self.root, model)
            self.assertEqual(self.link.read_bytes(), self.data)
            self.assertEqual(prepare(self.root, "owner/models@v1"), model)
            self.assertEqual(run.call_count, 3)
            self.receipt = f"{'0' * 64}  pdd2/test.gguf\n"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                prepare(self.root, "owner/models@v1")
            self.assertEqual(self.link.resolve(), model.resolve())

    def test_failure_keeps_previous_model(self):
        self.link.parent.mkdir()
        previous = self.link.parent / "old.gguf"
        previous.write_bytes(b"old")
        activate(self.root, previous)
        self.archive = gzip.compress(b"corrupt")
        with patch("private_model.subprocess.run", side_effect=self.transfer):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                prepare(self.root, "owner/models@v1")
            self.receipt = f"{self.sha}  ../test.gguf"
            with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                prepare(self.root, "owner/models@v1")
        self.assertEqual(self.link.read_bytes(), b"old")
        self.assertFalse((self.link.parent / f"{self.sha}.gguf").exists())

    def test_paired_model_verifies_both_components_before_activation(self):
        weights = b'{"mean":2.5,"weights":{}}'
        digest = hashlib.sha256(weights).hexdigest()
        receipt = f"{self.sha}  base/test.gguf\n{digest}  prosody.json\n"

        def transfer(command, **kwargs):
            path = Path(command[-1]) / command[7]
            if path.name == "test.gguf.gz":
                self.assertEqual(command[3], "base")
                path.write_bytes(self.archive)
            else:
                self.assertEqual(command[3], "v2")
                if path.name == "SHA256SUMS":
                    path.write_text(receipt)
                else:
                    self.assertEqual(path.name, "prosody.json")
                    path.write_bytes(weights)

        with patch("private_model.subprocess.run", side_effect=transfer):
            model = prepare(self.root, "owner/models@v2")
            self.assertFalse(self.link.exists())
            activate(self.root, model)
            self.assertEqual(self.link.read_bytes(), self.data)
            self.assertTrue(model.name.startswith("pdd2-"))
            weights = b"corrupt"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                prepare(self.root, "owner/models@v2")
            self.assertEqual(self.link.resolve(), model.resolve())
            self.assertEqual(
                hashlib.sha256(model.with_suffix(".json").read_bytes()).hexdigest(),
                digest,
            )
