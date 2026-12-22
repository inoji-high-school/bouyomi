"""Apply bouyomi defaults to a speech.cpp batch, then master only accepted takes."""

import argparse
import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import soundfile as sf

from delivery import Profile, default_profile, resolve_profile
from direction import Direction
from pronunciation import TAG, default_dictionary
from speak import (
    DEFAULT_SPEED,
    RATE,
    directed_lines,
    finish_single_voice,
    phrasing,
    speech_request,
    split_text,
)
from studio import ROOT, master, tool_command
from studio_engine import StudioEngine
from voices import Voice, default_voice, load_voice

MODELS = {
    "rf": "irodori-tts-v5",
    "mf": "irodori-tts-v5-mf",
    "turbo": "irodori-tts-v5-pdd2",
}
MIX = ("gap_ms", "crossfade_ms", "gain_db", "fade_in_ms", "fade_out_ms", "soft_knee")


def prepare(script, profile, base, server):
    engine = StudioEngine(profile) if profile.model in ("v4", "drama") else None
    if engine and server:
        raise ValueError(
            "v4 と Drama はローカル合成を使ってください。HTTP は studio batch で指定できます。"
        )
    if (
        not isinstance(script, dict)
        or not isinstance(script.get("defaults", {}), dict)
        or "lines" not in script
    ):
        raise ValueError("台本と defaults はオブジェクトで指定してください。")
    lines = script.get("lines")
    if (
        not isinstance(lines, list)
        or not lines
        or not all(
            isinstance(row, dict)
            and isinstance(row.get("text"), str)
            and row["text"].strip()
            for row in lines
        )
    ):
        raise ValueError("lines に読み上げる文章を指定してください。")
    texts = [row["text"] for row in lines]
    director = Direction(replace(profile, references=None), None)
    speed = profile.speed or DEFAULT_SPEED
    plan = director.plan(
        texts,
        phrasing(None, 75275, len(lines)),
        speed,
        fixed_speed=profile.speed is not None,
    )
    pronounce = default_dictionary()
    voice = Voice("none") if engine else profile.voice or default_voice()
    if isinstance(voice, str):
        voice = load_voice(voice)
    batch = []
    for i, row in enumerate(lines):
        item = {**script.get("defaults", {}), **row}
        if engine:
            if (
                item.get("model", engine.model) != engine.model
                or item.get("continue_from")
                or "voice_caption" in item
            ):
                raise ValueError(
                    "v4 と Drama のモデル切り替え、continue_from、voice_caption は非対応です。"
                )
            item["model"] = engine.model
            if engine.voice_file and "voice" not in item and "voice_file" not in item:
                item.update(voice_file=str(engine.voice_file.absolute()), voice="local")
            if engine.drama and "speed" in item:
                raise ValueError("Drama は speed 非対応です。")
        else:
            if not server:
                item.setdefault(
                    "model", MODELS.get(profile.model, "irodori-tts-v5-pdd4")
                )
            if not str(item.get("model", "irodori-tts-v5")).startswith(
                "irodori-tts-v5"
            ):
                raise ValueError(
                    "v4 と Drama は対応するプロファイルで指定してください。"
                )
        if "voice_file" in item:
            if server:
                raise ValueError(
                    "HTTP の声はサーバーに登録し、voice で指定してください。"
                )
            if (
                not isinstance(item["voice_file"], str)
                or not item["voice_file"].strip()
            ):
                raise ValueError("voice_file に声ファイルのパスを指定してください。")
            item["voice_file"] = str((base / item["voice_file"]).absolute())
        elif "voice" not in item and "voice_caption" not in item:
            item["voice"] = voice.name
            if not server and voice.name != "none":
                voice.check_file()
                item["voice_file"] = str(voice.file)
        item.setdefault("seed", plan.seeds[i])
        if item.get("nonverbal"):
            if item.get("asr") == "off":
                raise ValueError("非言語音の検査には音声認識が必要です。")
            item.setdefault("asr", "haas-ja-v1.5")
        else:
            item.setdefault("speed", plan.speeds[i] if plan.speeds else speed)
            spoken = pronounce(item["text"])
            item.setdefault("expected", re.sub(TAG, "", spoken))
            if not re.search(TAG, spoken):
                style = f"[{profile.style}] " if profile.style else voice.prefix
                if director.events[i] and "instructions" not in item:
                    style += f"[{director.events[i]}] "
                item["text"], _, _ = speech_request(
                    spoken,
                    voice=voice,
                    style=style,
                    scopes=profile.scopes,
                    speed=item["speed"],
                    seed=item["seed"],
                    steady=False,
                )
            else:
                item["text"] = spoken
            prompt = plan.instructions[i] if plan.instructions else profile.instructions
            if prompt:
                item.setdefault("instructions", prompt)
        if engine:
            item["text"] = engine.translate(
                item["text"],
                item.get("instructions", ""),
                has_voice=bool(
                    item.get("voice_file") or item.get("voice", "none") != "none"
                ),
            )
            if engine.drama:
                item.pop("speed", None)
                item.pop("instructions", None)
        batch.append(item)
    return batch, plan, director


def render(argv):
    parser = argparse.ArgumentParser(prog="bouyomi studio render")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("text", nargs="?")
    source.add_argument("--script", type=Path)
    parser.add_argument("--profile")
    parser.add_argument("--server", help="同じMacで起動した speech.cpp の URL")
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.server is not None and not re.fullmatch(
        r"http://(?:127\.0\.0\.1|localhost|\[::1\]):[0-9]+/?", args.server
    ):
        parser.error("ローカル HTTP サーバーの URL を指定してください。")
    name = args.profile or default_profile(ROOT)
    profile = Profile("", "") if name == "standard" else resolve_profile(ROOT, name)
    if args.script:
        script = json.loads(args.script.read_text(encoding="utf-8-sig"))
        base = args.script.parent
    else:
        lines = (
            split_text(args.text)
            if profile.model == "drama"
            else directed_lines(args.text, v4=profile.model == "v4")
        )
        script = {
            "lines": [{"id": str(i), "text": line} for i, line in enumerate(lines, 1)]
        }
        base = Path.cwd()
    rows, plan, director = prepare(script, profile, base, args.server)
    out = args.out_dir.absolute()
    out.mkdir(parents=True, exist_ok=False)
    manifest = out / "script.json"
    manifest.write_text(json.dumps({"lines": rows}, ensure_ascii=False, indent=2))
    batch = ["batch", str(manifest), "--out-dir", str(out / "takes")]
    if args.server:
        batch.extend(["--server", args.server])
    subprocess.run(tool_command(batch), check=True)
    clips = []
    (out / "selected").mkdir()
    for i, row in enumerate(rows):
        file = f"selected/{row['id']}.wav"
        audio, rate = sf.read(out / "takes" / f"{row['id']}.wav", dtype="float32")
        if audio.ndim != 1:
            raise ValueError("モノラル音声が必要です。")
        if rate != RATE:
            from scipy.signal import resample_poly

            audio = resample_poly(audio, RATE, rate)
        if not row.get("nonverbal"):
            audio = director.compact(i, audio)
        sf.write(out / file, audio, RATE, subtype="PCM_16")
        if not row.get("nonverbal"):
            finish_single_voice(
                out / file,
                endings=row.get("model", "").startswith("irodori-tts-v5-pdd4"),
            )
        audio, rate = sf.read(out / file, dtype="float32")
        gap = director.padding(i, audio, plan.pauses[i])
        clip = {key: row[key] for key in MIX if key in row}
        if "crossfade_ms" not in clip:
            clip.setdefault("gap_ms", round(1000 * gap / RATE))
        clips.append({"id": row["id"], "file": file, **clip})
    timeline = out / "timeline.json"
    timeline.write_text(json.dumps({"clips": clips}, ensure_ascii=False, indent=2))
    master(out)
