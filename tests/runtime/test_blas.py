import os
import subprocess
import unittest
from pathlib import Path

POLICY = Path(__file__).resolve().parents[2] / "patches" / "blas.sh"
FULL = "processor : 0\nflags : sse avx512bw avx512vl avx512f\n"


def mode(info, system="Linux", machine="x86_64", kernels=""):
    return subprocess.check_output(
        ["bash", str(POLICY), system, machine, "/dev/stdin"],
        input=info,
        text=True,
        env=dict(os.environ, IRODORI_KERNELS=kernels),
    ).strip()


class TestBlas(unittest.TestCase):
    def test_only_skip_blas_when_all_processors_support_the_native_kernel(self):
        self.assertEqual(mode(FULL + FULL.replace(": 0", ": 1")), "OFF")
        for flag in ("avx512bw", "avx512vl", "avx512f"):
            with self.subTest(flag=flag):
                self.assertEqual(mode(FULL + FULL.replace(flag, flag + "x")), "ON")

    def test_keep_existing_platforms_and_explicit_selection(self):
        self.assertEqual(mode(FULL, machine="aarch64"), "ON")
        self.assertEqual(mode(FULL, system="Darwin"), "ON")
        self.assertEqual(mode(FULL, kernels="openblas"), "ON")
        self.assertEqual(mode(""), "ON")
        self.assertEqual(mode(FULL + "processor : 1\n"), "ON")
