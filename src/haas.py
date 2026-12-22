"""Local speech.cpp recognition. Only explicit model paths, never a network fetch."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SPEECH = ROOT / "bin/haas/speech"
MODEL = ROOT / "models/Haas-629M-ja-v1.5-Q8_0.gguf"


def _request(path: Path, speaker: Path | None, *, timestamps=False):
    if not SPEECH.is_file() or not MODEL.is_file():
        raise RuntimeError(
            "Haas の準備が必要です。docs/development.md を確認してください。"
        )
    args = [
        str(SPEECH),
        "asr",
        str(MODEL),
        "--format",
        "json",
        "--transcript-mode",
        "verbatim",
    ]
    if timestamps:
        args.append("--timestamps")
    if speaker is not None:
        args.extend(["--add-voice", f"target={speaker.resolve()}", "--voice", "target"])
    try:
        result = subprocess.run(
            [*args, str(path.resolve())],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Haas の認識が60秒以内に終わりませんでした。") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Haas の認識に失敗しました。{exc.stderr.strip()}") from exc
    row = json.loads(result.stdout)
    if (
        not isinstance(row, dict)
        or row.get("stop") != "complete"
        or not isinstance(row.get("text"), str)
    ):
        raise RuntimeError("Haas から完全な認識結果を取得できませんでした。")
    return row


def recognize(path: Path, *, speaker: Path | None = None) -> str:
    return _request(path, speaker)["text"].strip()


def timed_words(path: Path):
    row = _request(path, None, timestamps=True)
    tokens = row.get("tokens")
    if not tokens and row["text"].strip():
        raise RuntimeError("Haas から発話時刻を取得できませんでした。")
    return [(token["end"], token["text"]) for token in tokens or []]


def transcribe(audio, *, timestamps=False):
    import soundfile as sf

    with TemporaryDirectory() as folder:
        path = Path(folder) / "take.wav"
        sf.write(path, audio, 48000, subtype="PCM_16")
        if timestamps:
            return timed_words(path)
        return recognize(path)
