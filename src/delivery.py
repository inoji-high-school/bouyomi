"""Resolve performance directions separately from the synthesis model."""

import math
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

SCOPES = ("soft", "whisper", "slow", "fast", "forceful", "emphasis", "stress")


def valid_style(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not re.search(r"[\[\]<>\r\n\x00]", value)
    )


def validate_scopes(names):
    if not isinstance(names, list) or any(name not in SCOPES for name in names):
        raise ValueError(
            "範囲タグは次の名前の配列で指定してください。" + ", ".join(SCOPES)
        )
    if len(set(names)) != len(names) or {"slow", "fast"} <= set(names):
        raise ValueError("範囲タグの重複や slow と fast の併用はできません。")


@dataclass(frozen=True)
class Profile:
    style: str
    instructions: str
    scopes: tuple[str, ...] = ()
    model: str = "auto"
    measurements: Path | None = None
    references: Path | None = None
    candidates: int = 1
    events: bool = True
    compact_pauses: bool = False
    speed: float | None = None
    verify_reading: bool = False
    voice: str | None = None
    gguf: Path | None = None
    voice_file: Path | None = None


PROFILES = {
    "radio": Profile(
        "conversational, relaxed, warm",
        "落ち着いた地声で、ラジオで一人の聞き手に話しかけるように。言葉を探すところで少し間を取り、語尾は自然に下ろす。",
    ),
    "expressive": Profile(
        "animated, expressive, conversational",
        "親しい相手に、驚きや笑みが自然に声に出るように、緩急をつけて話す。",
    ),
    "soft": Profile(
        "warm, gentle",
        "すぐそばにいる人に、やわらかな小声でゆっくり語りかける。",
        ("soft",),
    ),
    "asmr": Profile(
        "gentle, breathy",
        "耳元で、息を混ぜて静かにささやく。",
        ("whisper",),
    ),
}


def custom_profile(data, folder):
    if not isinstance(data, dict) or set(data) - {
        "base",
        "style",
        "instructions",
        "scopes",
        "model",
        "measurements",
        "references",
        "candidates",
        "events",
        "compact_pauses",
        "speed",
        "verify_reading",
        "voice",
        "gguf",
        "voice_file",
    }:
        raise ValueError("独自プロファイルのキーを確認してください。")
    base = data.get("base", "radio")
    if not isinstance(base, str) or base not in PROFILES:
        raise ValueError("base に組み込みの話し方を指定してください。")
    parent = PROFILES[base]
    style = data.get("style", parent.style)
    prompt = data.get("instructions", parent.instructions)
    scopes = data.get("scopes", list(parent.scopes))
    validate_scopes(scopes)
    if not valid_style(style) or not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("style と instructions を確認してください。")
    if data.get("model", "auto") not in (
        "auto",
        "balanced",
        "full",
        "mf",
        "rf",
        "turbo",
        "drama",
        "v4",
    ):
        raise ValueError("model を確認してください。")
    if data.get("model") in ("v4", "drama"):
        if "voice" in data:
            raise ValueError("Studio 用の声を voice_file に指定してください。")
        if data["model"] == "drama" and ("gguf" not in data or "speed" in data):
            raise ValueError("Drama は gguf が必要です。speed は非対応です。")
    elif "gguf" in data or "voice_file" in data:
        raise ValueError("gguf と voice_file は v4 と drama 専用です。")
    count = data.get("candidates", 1)
    if type(count) is not int or not 1 <= count <= 8:
        raise ValueError("candidates は1〜8で指定してください。")
    for key in ("events", "verify_reading", "compact_pauses"):
        if type(data.get(key, False)) is not bool:
            raise ValueError(f"{key} は真偽値です。")
    if data.get("compact_pauses") and "measurements" not in data:
        raise ValueError("compact_pauses には measurements が必要です。")
    speed = data.get("speed", 1)
    if type(speed) not in (float, int) or not math.isfinite(speed) or speed <= 0:
        raise ValueError("speed は正の数です。")
    for key in ("voice", "references", "measurements", "voice_file", "gguf"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            raise ValueError(f"{key} を確認してください。")
    options = {
        k: v
        for k, v in data.items()
        if k not in ("base", "style", "instructions", "scopes")
    }
    for key in ("references", "measurements", "voice_file", "gguf"):
        if key in options:
            options[key] = folder / Path(options[key]).expanduser()
    return Profile(style, prompt, tuple(scopes), **options)


def profile_config(root):
    home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    for path in (root / "config/local.toml", home / "bouyomi/config.toml"):
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        value = config.get("profile")
        extra = config.get("profiles", {})
        if (
            set(config) - {"profile", "profiles"}
            or not isinstance(extra, dict)
            or not isinstance(value, str)
        ):
            raise ValueError(f"{path} の profile を確認してください。")
        profiles = PROFILES.copy()
        for name, data in extra.items():
            if name in profiles or name == "standard" or not name.strip():
                raise ValueError(f"{path} の独自プロファイル名を確認してください。")
            profiles[name] = custom_profile(data, path.parent)
        if value != "standard" and value not in profiles:
            raise ValueError(f"{path} の profile を確認してください。")
        return value, profiles
    return "standard", PROFILES


def default_profile(root):
    return profile_config(root)[0]


def resolve_profile(root, name):
    if name in PROFILES:
        return PROFILES[name]
    profiles = profile_config(root)[1]
    if name not in profiles:
        raise ValueError(f"未登録のプロファイルです。{name}")
    return profiles[name]


RF_SCALES = (
    "cfg_scale_tag",
    "cfg_scale_speaker",
    "cfg_scale_instructions",
    "cfg_scale_text",
    "cfg_scale_voice_caption",
)
RF_TIMES = (
    "cfg_min_t",
    "cfg_max_t",
    "cfg_min_t_tag",
    "cfg_min_t_instructions",
    "cfg_min_t_voice_caption",
    "speaker_kv_min_t",
)


def add_guidance_options(parser):
    for key in RF_SCALES:
        parser.add_argument(
            "--" + key.replace("_", "-"),
            type=float,
            help=f"RF の {key.removeprefix('cfg_scale_')} の誘導の強さ",
        )
    for key in RF_TIMES:
        parser.add_argument(
            "--" + key.replace("_", "-"),
            type=float,
            help="RF の誘導を切り替える時刻（0〜1）",
        )
    parser.add_argument("--cfg-guidance-mode", choices=("independent", "alternating"))
    parser.add_argument("--speaker-kv-scale", type=float)
    parser.add_argument("--speaker-kv-max-layers", type=int)


def guidance_options(args):
    options = {}
    for key in (
        *RF_SCALES,
        *RF_TIMES,
        "cfg_guidance_mode",
        "speaker_kv_scale",
        "speaker_kv_max_layers",
    ):
        value = getattr(args, key)
        if value is None:
            continue
        if not args.rf:
            raise ValueError(f"--{key.replace('_', '-')} は --rf 専用です。")
        if key != "cfg_guidance_mode" and (
            not math.isfinite(value)
            or value < 0
            or (key in RF_TIMES and value > 1)
            or (key in ("speaker_kv_scale", "speaker_kv_max_layers") and value == 0)
        ):
            raise ValueError(f"--{key.replace('_', '-')} の範囲を確認してください。")
        if key.endswith("voice_caption") and not args.voice_caption:
            raise ValueError("声質の誘導には --voice-caption が必要です。")
        options[key] = value
    if options.get("cfg_min_t", 0) > options.get("cfg_max_t", 1):
        raise ValueError("--cfg-min-t は --cfg-max-t 以下にしてください。")
    return options


def audit_take(audio, rate):
    """Check unpadded PCM before fades, gain or reuse as continuation audio."""
    import numpy as np

    if len(audio) < 0.3 * rate:
        return "発話が0.3秒未満です"
    if (
        not np.isfinite(audio).all()
        or audio.max() >= 32767 / 32768
        or audio.min() <= -1
    ):
        return "波形が振り切れています"
    if np.mean(audio**2) < 10 ** (-55 / 10):
        return "ほぼ無音です"
    # japanese-tts-asmr compares complete 50 ms frames using RMS. Here we compare squared values.
    width = round(rate * 0.05)
    frames = audio[: len(audio) // width * width].reshape(-1, width)
    power = np.mean(frames**2, axis=1)
    if power[-1] > power.max() * 10 ** (-35 / 10):
        return "語尾が切れている可能性があります"
    return None


def select_take(audio, seed, synthesize, index, rate):
    for attempt in range(3):
        issue = audit_take(audio, rate)
        if issue is None:
            return audio, seed
        print(f"{index + 1}区間目 seed={seed}  {issue}", file=sys.stderr)
        if attempt < 2:
            seed = (seed + 1) % 2**53
            audio = synthesize(seed=seed)
    raise RuntimeError(f"{index + 1}区間目で音声検査に3回失敗しました。")
