"""On-demand CPU inference with UVR's Voc_FT model by Anjok07 and aufr33."""

import hashlib
import importlib
import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

import numpy as np
from scipy import signal

MODEL_ID = "mdx-voc-ft-v1"
ROOT = Path(__file__).resolve().parents[1] / "models"
MODEL = "UVR-MDX-NET-Voc_FT.onnx"
URL = (
    "https://huggingface.co/nomadkaraoke/public_uvr_models/resolve/f47f33a33c05035e6829432e3063c2e37a99263f/"
    + MODEL
)
SHA256 = "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111"
ORT_VERSION = "1.32.0"
# Model parameters: https://huggingface.co/aaatmy/uvr-mdx-net-onnx/blob/main/manifest.json
FFT, HOP, BINS = 7680, 1024, 3072
BLOCK = 255 * HOP
TRIM = FFT // 2
USEFUL = BLOCK - 2 * TRIM


def model_path():
    ROOT.mkdir(exist_ok=True)
    dest = ROOT / MODEL
    if not dest.exists():
        print("BGM 分離モデル（約67 MB）を取得します。", flush=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / MODEL
            subprocess.run(
                [
                    "curl",
                    "-fsSL",
                    "--retry",
                    "3",
                    "--connect-timeout",
                    "30",
                    "-o",
                    path,
                    URL,
                ],
                check=True,
            )
            verify(path)
            path.replace(dest)
    else:
        verify(dest)
    return dest


def verify(path):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            raise ValueError(f"BGM 分離モデルの SHA-256 が一致しません。{path}")


def runtime():
    target = (
        ROOT
        / f"ort-{ORT_VERSION}-{sys.implementation.cache_tag}-{sysconfig.get_platform()}"
    )
    if not target.exists():
        print("BGM 分離用の ONNX Runtime を準備します。", flush=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            staged = Path(tmp) / "runtime"
            # Only the inference API is used; NumPy is already in the project.
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    sys.executable,
                    "--target",
                    staged,
                    "--no-deps",
                    "--only-binary",
                    ":all:",
                    f"onnxruntime=={ORT_VERSION}",
                ],
                check=True,
            )
            try:
                staged.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    sys.path.insert(0, str(target))
    try:
        return importlib.import_module("onnxruntime")
    finally:
        sys.path.pop(0)


class VocalSeparator:
    def __init__(self):
        try:
            path = model_path()
            ort = runtime()
            ort.disable_telemetry_events()
            options = ort.SessionOptions()
            options.intra_op_num_threads = min(4, os.process_cpu_count() or 1)
            self.session = ort.InferenceSession(
                str(path), options, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise ValueError(
                f"BGM 分離の準備に失敗しました。ネット接続と空き容量を確認してください。{exc}"
            ) from exc

    def _block(self, x):
        # Voc_FT expects unscaled stereo spectra, real and imaginary parts interleaved.
        _, _, z = signal.stft(
            x, nperseg=FFT, noverlap=FFT - HOP, boundary="even", padded=False
        )
        z = z[:BINS] * TRIM
        z[:3] = 0
        stereo = np.stack((z.real, z.imag, z.real, z.imag))[None]
        try:
            y = self.session.run(None, {"input": stereo})[0][0]
        except Exception as exc:
            raise ValueError(f"BGM を分離できませんでした。{exc}") from exc
        mono = ((y[0] + y[2]) + 1j * (y[1] + y[3])) * (1.021 / (2 * TRIM))
        _, wave = signal.istft(
            np.pad(mono, ((0, TRIM + 1 - BINS), (0, 0))),
            nperseg=FFT,
            noverlap=FFT - HOP,
        )
        return wave[TRIM:-TRIM]

    def __call__(self, x):
        # Convert 48 kHz to 44.1 kHz once, crossfade transitions and restore the exact sample count.
        if x.ndim != 1 or not x.size or not np.isfinite(x).all():
            raise ValueError("BGM 分離には有限のモノラル音声が必要です。")
        mix = signal.resample_poly(x.astype(np.float32, copy=False), 147, 160)
        padded = np.pad(mix, (TRIM, BLOCK))
        out = np.zeros_like(mix)
        fade = np.linspace(0, 1, 8 * HOP, dtype=np.float32)
        for start in range(0, mix.size, USEFUL - fade.size):
            part = self._block(padded[start : start + BLOCK])
            dest = out[start : start + USEFUL]
            if start:
                part[: fade.size] = part[: fade.size] * fade + dest[: fade.size] * (
                    1 - fade
                )
            dest[:] = part[: dest.size]
            if start + USEFUL >= mix.size:
                break
        if not np.isfinite(out).all():
            raise ValueError("BGM 分離の出力に異常があります。")
        return signal.resample_poly(out, 160, 147)[: x.size]
