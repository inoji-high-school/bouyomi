"""Local speech.cpp adapter for optional Studio models."""

import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from studio import ROOT

DRAMA_TAGS = {
    "whisper": "囁き",
    "soft": "優しく",
    "slow": "ゆっくりと",
    "fast": "早口で",
    "forceful": "力強く",
    "emphasis": "力を込めて",
    "stress": "力を込めて",
    "soft inhale": "息を吸う音",
    "soft sigh": "ため息",
    "brief pause": "少し間を置いて",
    "soft breathy chuckle": "含み笑い",
}


class StudioEngine:
    rate = 48000

    def __init__(self, profile):
        self.drama = profile.model == "drama"
        self.model = str(profile.gguf or "irodori-tts-mf:q4_k")
        if profile.gguf and not profile.gguf.is_file():
            raise FileNotFoundError(profile.gguf)
        if self.drama and not Path(self.model + ".json").is_file():
            raise FileNotFoundError(self.model + ".json")
        self.voice_file = profile.voice_file
        if self.voice_file and not self.voice_file.is_file():
            raise FileNotFoundError(self.voice_file)

    def translate(self, text, instructions, *, has_voice):
        if self.drama:
            text = re.sub(
                r"<(\w+)>",
                lambda m: f"[{DRAMA_TAGS[m[1]]}]" if m[1] in DRAMA_TAGS else "",
                text,
            )
            text = re.sub(r"</\w+>", "", text)
            for tag, japanese in DRAMA_TAGS.items():
                text = text.replace(f"[{tag}]", f"[{japanese}]")
            text = re.sub(r"\[[a-zA-Z ,_-]+\]", "", text)
            text = text.strip()
            if not has_voice and instructions:
                text = f"[{instructions}]" + text
        else:
            emoji = {
                "whisper": "👂",
                "soft": "🫶",
                "slow": "🐢",
                "fast": "⏩",
                "soft breathy chuckle": "🤭",
                "soft inhale": "😮‍💨",
                "soft sigh": "😮‍💨",
                "brief pause": "⏸️",
            }
            text = re.sub(
                r"<(\w+)>|\[([a-zA-Z ,_-]+)\]",
                lambda m: emoji.get(m[1] or m[2], ""),
                text,
            )
            text = re.sub(r"</\w+>", "", text)
        return text.strip()

    def speak(self, text, name, *, seed, speed, instructions="", **options):
        import numpy as np
        import soundfile as sf
        from scipy.signal import resample_poly

        if name != "none":
            raise ValueError("Studio 用の声は voice_file で指定してください。")
        local = ROOT / "bin/haas/speech"
        command = [
            os.environ.get("BOUYOMI_SPEECH")
            or (str(local) if local.is_file() else "speech"),
            "tts",
            self.model,
            "--seed",
            str(seed),
        ]
        if self.voice_file:
            command.extend(
                ["--add-voice", f"local={self.voice_file}", "--voice", "local"]
            )
        else:
            command.extend(["--voice", "none"])
        text = self.translate(text, instructions, has_voice=bool(self.voice_file))
        if not self.drama:
            command.extend(["--speed", str(speed)])
            if instructions:
                command.extend(["--instructions", instructions])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "take.wav"
            subprocess.run([*command, "-o", str(path), "--", text], check=True)
            samples, rate = sf.read(path, dtype="float32", always_2d=True)
            audio = resample_poly(samples.mean(axis=1), self.rate, rate)
            return np.clip(audio * 32768, -32768, 32767).astype("<i2").tobytes(), None
