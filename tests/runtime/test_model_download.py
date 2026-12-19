import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from patches.model_download import download


class TestModelDownload(TestCase):
    @patch("patches.model_download.time.sleep")
    @patch("patches.model_download.subprocess.run")
    def test_partial_transfer_resumes_then_restarts_if_ranges_unsupported(
        self, run, sleep
    ):
        url = "https://example.invalid/weights"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model"

            def transfer(command, check):
                self.assertTrue(check)
                self.assertEqual(command[-3:], ["-o", path, url])
                if run.call_count == 1:
                    self.assertNotIn("--continue-at", command)
                    path.write_bytes(b"part")
                    raise subprocess.CalledProcessError(18, command)
                if run.call_count == 2:
                    self.assertEqual(command[-5:-3], ["--continue-at", "-"])
                    self.assertEqual(path.read_bytes(), b"part")
                    raise subprocess.CalledProcessError(33, command)
                self.assertNotIn("--continue-at", command)

            run.side_effect = transfer
            download(url, path)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(sleep.call_count, 2)

    @patch("patches.model_download.time.sleep")
    @patch("patches.model_download.subprocess.run")
    def test_retry_limit_and_local_write_failure(self, run, sleep):
        with TemporaryDirectory() as folder:
            for code, attempts in [(18, 4), (23, 1)]:
                with self.subTest(code=code):
                    run.reset_mock()
                    sleep.reset_mock()
                    run.side_effect = subprocess.CalledProcessError(code, "curl")
                    with self.assertRaises(subprocess.CalledProcessError) as error:
                        download(
                            "https://example.invalid/weights", Path(folder) / "model"
                        )
                    self.assertEqual(error.exception.returncode, code)
                    self.assertEqual(run.call_count, attempts)
                    self.assertEqual(sleep.call_count, attempts - 1)
