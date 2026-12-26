"""Resolve one voice, its delivery instructions and its private recordings."""

import argparse
import re
import tempfile
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VOICES = ROOT / "voices"
RECORDINGS = ROOT / "recordings"
OUTPUT = ROOT / "output"
MODEL_VOICE = "none"
VOICE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")


@dataclass(frozen=True)
class Voice:
    name: str
    style: str = ""
    instructions: str | None = "自然な話し方で、聞き取りやすく話す。"
    long_instructions: str | None = "落ち着いて、言葉の区切りを意識して話す。"
    shorter_pause: str = "間を短めにして、自然に話す。"
    expressive: str = "自然な抑揚で語りかける。"
    bright_instructions: str = ""
    whisper_prompt: str = ""
    high_hz: float | None = None
    gentle_instructions: str = ""

    @property
    def bright_prompt(self):
        return self.bright_instructions or self.expressive

    @property
    def file(self):
        return VOICES / f"{self.name}.gguf"

    @property
    def references(self):
        return OUTPUT / self.name / "references"

    @property
    def output(self):
        return OUTPUT if self.name == MODEL_VOICE else OUTPUT / self.name

    @property
    def prefix(self):
        return f"[{self.style}] " if self.style else ""

    def check_file(self):
        if not self.file.is_file():
            raise ValueError(f"声の見本がありません。{self.file}")
        with self.file.open("rb") as f:
            if f.read(4) != b"GGUF":
                raise ValueError(
                    f"GGUF を読み込めません。声の見本を作り直してください。{self.file}"
                )


def load_voice(name):
    if not VOICE_ID.fullmatch(name) or name == MODEL_VOICE:
        raise ValueError(f"ボイス名を確認してください。{name}")
    path = VOICES / f"{name}.toml"
    if not path.exists():
        return Voice(name)
    with path.open("rb") as f:
        settings = tomllib.load(f)
    allowed = {field.name for field in fields(Voice)} - {"name"}
    for key, value in settings.items():
        if key in ("instructions", "long_instructions") and value is False:
            settings[key] = None
            continue
        if key == "high_hz":
            if type(value) not in (int, float) or not 130 <= value <= 550:
                raise ValueError(f"ボイス設定の high_hz を確認してください。{path}")
            continue
        if (
            key not in allowed
            or not isinstance(value, str)
            or not value.strip()
            or re.search(r"[\[\]<>\r\n\x00]", value)
        ):
            raise ValueError(f"ボイス設定の {key} を確認してください。{path}")
    return Voice(name, **settings)


def set_default(name, *, first_only=False):
    voice = load_voice(name)
    voice.check_file()
    target = VOICES / ".default"
    with tempfile.TemporaryDirectory(dir=VOICES) as tmp:
        staged = Path(tmp) / "id"
        staged.write_text(name + "\n", encoding="utf-8")
        if first_only:
            try:
                target.hardlink_to(staged)
            except FileExistsError:
                return
        else:
            staged.replace(target)
    print(f"既定の声を {name} に設定しました。")


def default_voice():
    try:
        return (VOICES / ".default").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return Voice(MODEL_VOICE, gentle_instructions="ゆっくり、やさしく話す。")


def add_voice_option(parser):
    def parse(name):
        try:
            voice = load_voice(name)
            voice.check_file()
            return voice
        except (OSError, ValueError) as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    parser.add_argument(
        "--voice",
        type=parse,
        default=default_voice(),
        metavar="ID",
        help="登録した声の ID（省略時は最初に登録した声、未登録ならモデルにお任せ）",
    )


def voice_names():
    for path in sorted(VOICES.glob("*.gguf")):
        if (
            path.is_file()
            and VOICE_ID.fullmatch(path.stem)
            and path.stem != MODEL_VOICE
        ):
            yield path.stem


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="bouyomi set-default")
    parser.add_argument("name", metavar="ID")
    parser.add_argument("--if-unset", action="store_true")
    args = parser.parse_args()
    try:
        set_default(args.name, first_only=args.if_unset)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
