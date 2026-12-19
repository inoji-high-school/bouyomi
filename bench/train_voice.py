"""Build a local voice candidate from a directory of recordings."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, replace
from functools import cache as memoize
from pathlib import Path
from statistics import median

import numpy as np
import soundfile as sf
from expressions import delivery_examples, delivery_target, save, speak
from reference_audio import thumps
from source_audio import RATE, Preparation, decode, diarize, snapshot
from vocal_separator import MODEL_ID, VocalSeparator
from voice_selection import select, voice_candidates

from prosody import delivery_distance, pauses, try_features
from retake import HOP, QUIET, envelope
from similarity import Speaker, prepare_model, read_audio
from voices import OUTPUT, RECORDINGS, VOICES, Voice, load_voice, set_default

GOALS = {
    "ためらい": "落ち着いた声で、少したどたどしく話す。",
    "ゆっくり": "一言ずつ、ゆっくりやさしく話す。",
    "明るめ": "うれしそうに笑いながら、弾む声で話す。",
    "控えめ": "声を上げすぎず、穏やかに話す。",
}
AST_MODEL = "MIT/ast-finetuned-audioset-10-10-0.4593"
AST_REVISION = "f826b80d28226b62986cc218e5cec390b1096902"


def frame_levels(x):
    # Bound the RMS scratch space even for hour-long recordings.
    block = 60 * RATE
    return np.concatenate([envelope(x[i : i + block]) for i in range(0, len(x), block)])


def intervals(x, *, adaptive=False, long_windows=None):
    """Keep hesitations inside a phrase and trim only sustained silence."""
    if len(x) < RATE:
        return
    levels = frame_levels(x)
    threshold = QUIET
    if adaptive:
        floor, speech = np.percentile(levels, [15, 95])
        threshold = max(QUIET, min(2.5 * floor, 0.18 * speech))
    loud = np.flatnonzero(levels >= threshold)
    if not len(loud):
        return
    for part in np.split(loud, np.flatnonzero(np.diff(loud) > 35) + 1):
        start = max(0, int(part[0]) - 8) * HOP
        end = min(len(x), (int(part[-1]) + 11) * HOP)
        if long_windows is not None and end - start > 10 * RATE:
            # Music can mask every pause. Keep these windows for the second pass.
            count = (end - start + 10 * RATE - 1) // (10 * RATE)
            for i in range(count):
                window = (
                    start + (end - start) * i // count,
                    start + (end - start) * (i + 1) // count,
                )
                long_windows.add(window)
                yield window
        elif RATE <= end - start <= 10 * RATE:
            yield start, end


class Classifier:
    def __init__(self):
        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification

        prepare_model()
        self.speaker = None
        self.torch = torch
        self.processor = ASTFeatureExtractor.from_pretrained(
            AST_MODEL, revision=AST_REVISION
        )
        self.model = ASTForAudioClassification.from_pretrained(
            AST_MODEL, revision=AST_REVISION
        ).eval()

    def classify(self, x):
        from scipy.signal import resample_poly

        inputs = self.processor(
            resample_poly(x, 1, 3), sampling_rate=16000, return_tensors="pt"
        )
        with self.torch.inference_mode():
            scores = self.model(**inputs).logits.sigmoid()[0]
        return {
            name: float(scores[i])
            for i, name in self.model.config.id2label.items()
            if name in ("Speech", "Music", "Singing", "Laughter")
        }

    def embedding(self, clip, x):
        if self.speaker is None:
            self.speaker = Speaker([clip])
            return self.speaker.references[0].tolist()
        return self.speaker.embedding(x).tolist()


def is_speech(scores):
    return (
        scores["Speech"] >= 0.5
        and max(scores[k] for k in ("Music", "Singing", "Laughter")) < 0.1
    )


def spread(phrases, limit):
    if limit is None:
        return phrases
    if limit < 1:
        raise ValueError("音源ごとの発話数は1以上を指定してください。")
    items = list(phrases)
    if len(items) <= limit:
        return items
    return [items[(2 * i + 1) * len(items) // (2 * limit)] for i in range(limit)]


def recording_quality(audio):
    # A loud background and weak level separation must persist together.
    window = 30 * RATE
    count = len(audio) // window
    noisy = 0
    for i in range(count):
        quiet, loud = np.percentile(
            envelope(audio[i * window : (i + 1) * window]), [10, 90]
        )
        if quiet >= 0.01 and loud < quiet * 10 ** (24 / 20):
            noisy += 1
    return {
        "windows": count,
        "noisy_windows": noisy,
        "excluded": count >= 3 and noisy * 2 > count,
    }


def inspect_clip(x, start, folder, cache, get_classifier, *, pending=None):
    scores = get_classifier().classify(x)
    if not is_speech(scores):
        if pending is not None and has_background_music(scores):
            pending.append((start, start + len(x), True))
        return None
    features = try_features(x)
    if not features or np.mean(np.abs(x) >= 0.999) > 0.001:
        return None
    path = folder / f"{start}.wav"
    sf.write(path, x, RATE, subtype="FLOAT")
    return dict(
        clip=str(path.relative_to(cache)),
        start=start / RATE,
        samples=len(x),
        sha256=hashlib.sha256(x).hexdigest(),
        vector=get_classifier().embedding(path, x),
        high_floor_db=high_floor_db(x),
        scores=scores,
        **features,
    )


def has_background_music(scores):
    return (
        scores["Speech"] >= 0.5
        and scores["Music"] >= 0.1
        and max(scores["Singing"], scores["Laughter"]) < 0.1
    )


def analyze(source, cache, get_classifier, preparation, backgrounds=None):
    """Cache per recording so adding a new recording does not reclassify past audio."""
    with source.open("rb") as f:
        key = hashlib.file_digest(f, "sha256").hexdigest()
    folder = cache / key
    index = folder / "analysis.json"
    quality_file = folder / "recording.json"
    quality = None
    if preparation.adaptive and quality_file.exists():
        quality = json.loads(quality_file.read_text())
        if quality["excluded"]:
            return [], quality
    if index.exists() and (not preparation.adaptive or quality is not None):
        data = json.loads(index.read_text())
        if backgrounds is not None and data["music"]:
            backgrounds[source] = (folder, data["music"])
        return data["clips"], quality
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        pcm = Path(tmp) / "mono.raw"
        decode(source, pcm, preparation.denoise)
        if not pcm.stat().st_size:
            raise ValueError(f"音声が空です。{source}")
        audio = np.memmap(pcm, dtype="<f4", mode="r")
        if preparation.adaptive and quality is None:
            quality = recording_quality(audio)
            staged = Path(tmp) / "recording.json"
            save(staged, quality)
            staged.replace(quality_file)
            if quality["excluded"]:
                return [], quality
        music = []
        long_windows = set()
        phrases = intervals(
            audio, adaptive=preparation.adaptive, long_windows=long_windows
        )
        if preparation.diarize:
            phrases = diarize(audio, phrases, Path(tmp))
        for start, end in spread(phrases, preparation.limit):
            if (start, end) in long_windows:
                music.append((start, end, False))
                continue
            row = inspect_clip(
                audio[start:end].copy(),
                start,
                folder,
                cache,
                get_classifier,
                pending=music,
            )
            if row:
                rows.append(row)
        staged = Path(tmp) / "analysis.json"
        save(staged, {"clips": rows, "music": music})
        staged.replace(index)
        if backgrounds is not None and music:
            backgrounds[source] = (folder, music)
    return rows, quality


MIN_CONTRAST_DB = 28


def clip_levels(clip):
    """Level spread, not a calibrated signal-to-noise ratio."""
    quiet, loud = np.percentile(envelope(clip), [10, 90])
    return float(quiet), float(20 * np.log10(max(loud, 1e-8) / max(quiet, 1e-8)))


# A screening threshold for sustained high frequencies, not a noise label.
HIGH_FLOOR_DB = -48


def high_floor_db(clip):
    """Relative 4–12 kHz floor in 20 ms frames. Brief sibilants should not dominate."""
    size = RATE // 50
    frames = clip[: len(clip) // size * size].reshape(-1, size)
    power = np.abs(np.fft.rfft(frames * np.hanning(size))) ** 2
    speech = np.percentile(power[:, 2:70].sum(axis=1), 90)
    floor = np.percentile(power[:, 80:240].sum(axis=1), 10)
    if speech <= 0:
        return None
    return float(10 * np.log10(max(floor / speech, 1e-12)))


def sustained_highs(row):
    floor = row["high_floor_db"]
    return floor is not None and floor >= HIGH_FLOOR_DB


def reserve_recordings(candidates):
    """Freeze whole-file roles before supplementing the reference."""
    seconds = selection_seconds(candidates, "source")
    sources = sorted(seconds, key=lambda name: (seconds[name], name))
    sets = {}
    for role, limit in (("check", 2), ("select", 6)):
        if len(sources) < (3 if role == "check" else 2):
            continue
        source = sources.pop(0)
        sets[role] = [
            {k: v for k, v in row.items() if k != "vector"}
            for row in candidates
            if row["source"] == source
        ][:limit]
    keep = set(sources)
    pool = [r for r in candidates if r["source"] in keep]
    return pool, sets


def split_recordings(rows, cache=None):
    clean = [r for r in rows if not r.get("separated")]
    pool, sets = reserve_recordings(voice_candidates(clean or rows))
    if clean and len(clean) < len(rows):
        # supplement already screened and budgeted these against the clean pool.
        extra = [r for r in rows if r.get("separated")]
        return select(pool) + select(extra), sets
    if cache is None or sum(r["samples"] for r in pool) <= 120 * RATE:
        return select(pool), sets
    for row in pool:
        if "high_floor_db" not in row:
            row["high_floor_db"] = high_floor_db(read_audio(cache / row["clip"]))
    chosen = select(pool)
    old = sum(r["samples"] for r in chosen if sustained_highs(r))
    if old:
        # Break near ties only within the existing source and pitch queues.
        ranked = sorted(
            pool, key=lambda r: (-round(r["similarity"], 2), sustained_highs(r))
        )
        alternative = select(ranked)
        new = sum(r["samples"] for r in alternative if sustained_highs(r))
        if new < old and sum(r["samples"] for r in alternative) >= sum(
            r["samples"] for r in chosen
        ):
            chosen = alternative
    return chosen, sets


def selection_seconds(chosen, field):
    totals = Counter()
    for row in chosen:
        totals[row[field]] += row["samples"]
    return {name: size / RATE for name, size in totals.items()}


def summary(result):
    excluded = sum(r["excluded"] for r in result["recordings"].values())
    flagged = result.get("thump_clips", 0)
    high_floor = result.get("high_floor_clips", 0)
    separated = result.get("separated_seconds", 0)
    bands = result["register_seconds"]
    pitch = " / ".join(
        f"{key} {bands.get(key, 0):.1f}秒" for key in ("低め", "中間", "高め")
    )
    return (
        f"{result['voice']}  {result['seconds']:.2f}秒  "
        f"採用音源 {len(result['source_seconds'])}/{result['source_count']}  {pitch}"
        + (f"  うち BGM 分離 {separated:.2f}秒" if separated else "")
        + (f"  背景音で除外 {excluded}本" if excluded else "")
        + (
            f"  高域の持続音の候補 {high_floor}発話（selection.json）"
            if high_floor
            else ""
        )
        + (f"  低い衝撃音の候補 {flagged}発話（selection.json）" if flagged else "")
    )


@dataclass(frozen=True)
class TrialVoice(Voice):
    file: Path = Path()
    radio: bool = False


def pause_seconds(audio):
    return sum(end - start for start, end in pauses(audio)) / 100


BRIGHT_SPEED = 1.04


def sample(voice, prompt, text, seed, wav, *, bright=False, engine=None):
    plan = speak.phrasing(None, seed, 1)
    guided = not bright or voice.high_hz is not None
    if bright and guided:
        voice = replace(voice, bright_instructions=prompt)
        plan = speak.bright_plan(voice, [text], plan)
    elif not bright:
        plan = replace(plan, instructions=[prompt])
    speak.render(
        [text],
        plan,
        BRIGHT_SPEED if bright else 1.0,
        wav,
        voice=voice,
        style=f"[{speak.PRESETS['bright']}] " if bright else None,
        bright=bright and guided,
        check_articulation=guided,
        auto_pauses=not bright and isinstance(voice, TrialVoice) and voice.radio,
        shared_engine=engine,
    )
    if guided:
        speak.finish_single_voice(wav)


def reference_ceiling(first):
    values = try_features(read_audio(first / "reference.wav"))
    if values is None:
        raise ValueError("見本の高音域を測定できません。")
    return values["p90_hz"]


def stability_metrics(takes):
    # A median alone hides a single strained call among ordinary sentences.
    return {
        "ripple": round(median(t["ripple"] for t in takes), 3),
        "max_ripple": round(max(t["ripple"] for t in takes), 3),
        "high_excess": max(0.0, max(t["high_share"] for t in takes) - 0.1),
    }


def regressions(old, new):
    return [k for k in ("ripple", "max_ripple", "high_excess") if new[k] > old[k]]


def tune(
    voice, folder, target, *, high_hz, pause_target=None, suggestion=None, bright=False
):
    timing = pause_target is not None
    if bright:
        prompts = [
            voice.bright_prompt,
            "笑顔で、呼びかけのあとに一呼吸おいて話す。"
            if timing
            else "驚いた瞬間だけ声を上げて、語尾は自然な地声に戻す。",
            "楽しそうに、言葉の間を短めにして話す。"
            if timing
            else "楽しそうに微笑んで、声を張りすぎずに話す。",
        ]
        texts = (
            ["あっ、えっとね、もう少しだけ待ってね！", "せーの、ほら、できたよー！"]
            if timing
            else ["えーっ、ほんとに？　うれしい！", "あははっ、こっちだよー！"]
        )
    elif timing:
        prompts = [
            voice.instructions,
            "少し考えながら、言葉の間を取ってゆっくり話す。",
            "間を短めにして自然に話す。",
        ]
        texts = [
            "あのね、えっと、何を言おうとしたんだっけ。",
            "それでね、少し迷って、やっぱり戻ったの。",
        ]
    else:
        prompts = [
            voice.instructions,
            "少し考えながら、低めのやさしい声で話す。",
            "自然な抑揚で、明るく語りかける。",
        ]
        texts = [
            "こんにちは。今日は、どんな一日でしたか。",
            "あのね、こっちだよー！　少しだけ待ってね。",
        ]
    if suggestion:
        prompts.append(suggestion)
    trials: list[dict] = []
    with closing(speak.worker(voice)) as engine:
        for i, prompt in enumerate(dict.fromkeys(prompts)):
            takes: list[dict] = []
            for j, text in enumerate(texts):
                wav = folder / f"trial-{i}-{j}.wav"
                seed = 75275 + j
                sample(voice, prompt, text, seed, wav, bright=bright, engine=engine)
                audio = read_audio(wav)
                values = try_features(audio, high_hz=high_hz)
                if values is None:
                    break
                share = pause_seconds(audio) / values["seconds"]
                takes.append(
                    dict(
                        file=wav.name,
                        text=text,
                        seed=seed,
                        pause_ratio=share,
                        distance=delivery_distance(values, target),
                        **values,
                    )
                )
            if len(takes) != len(texts):
                if not i:
                    raise ValueError("基準の読み方を測定できませんでした。")
                continue
            trial = {
                "instructions": prompt,
                "takes": takes,
                **stability_metrics(takes),
                "distance": median(t["distance"] for t in takes),
            }
            if pause_target is not None:
                trial["pause_error"] = median(
                    abs(t["pause_ratio"] - pause_target) for t in takes
                )
            rejected = regressions(trials[0], trial) if trials else []
            if timing and trials and trial["distance"] > trials[0]["distance"]:
                rejected.append("distance")
            trial["rejected"] = rejected
            trials.append(trial)
    objective = "pause_error" if timing else "distance"
    best = min((t for t in trials if not t["rejected"]), key=lambda t: t[objective])
    return {
        "trials": trials,
        "high_hz": high_hz,
        "mode": "bright" if bright else "standard",
        "speed": BRIGHT_SPEED if bright else 1.0,
        "bright_instructions": best["instructions"]
        if bright
        else voice.bright_instructions,
        "instructions": voice.instructions if bright else best["instructions"],
        "preview": best["takes"][0]["file"],
    }


def separated_clips(backgrounds, cache, preparation, get_classifier, reserved, counts):
    separator = None
    for source, (folder, windows) in backgrounds.items():
        if source.name in reserved:
            continue
        dest = folder / MODEL_ID
        dest.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            audio = None
            for start, end, detected in windows:
                if preparation.limit and counts[source.name] >= preparation.limit:
                    break
                index = dest / f"{start}-{end}.json"
                if index.exists():
                    clips = json.loads(index.read_text())
                else:
                    if audio is None:
                        pcm = Path(tmp) / "mono.raw"
                        decode(source, pcm, preparation.denoise)
                        audio = np.memmap(pcm, dtype="<f4", mode="r")
                    x = audio[start:end].copy()
                    clips = []
                    if detected or has_background_music(get_classifier().classify(x)):
                        print(
                            f"BGM を分離します。{source.name} {start / RATE:.1f}秒〜",
                            flush=True,
                        )
                        if separator is None:
                            separator = VocalSeparator()
                        voice = separator(x)
                        for a, b in intervals(voice, adaptive=preparation.adaptive):
                            row = inspect_clip(
                                voice[a:b], start + a, dest, cache, get_classifier
                            )
                            if row:
                                clips.append(dict(row, separated=True))
                    staged = Path(tmp) / "clips.json"
                    save(staged, clips)
                    staged.replace(index)
                for row in clips:
                    if preparation.limit and counts[source.name] >= preparation.limit:
                        break
                    yield dict(row, source=source.name)


def supplement(rows, backgrounds, cache, preparation, get_classifier, accept):
    clean = voice_candidates(rows) if rows else []
    if sum(r["samples"] for r in clean) >= 120 * RATE:
        return
    pool, sets = reserve_recordings(clean)
    reserved = {r["source"] for group in sets.values() for r in group}
    remaining = 120 * RATE - sum(r["samples"] for r in pool)
    if remaining < RATE:
        return
    seen = {r["sha256"] for r in rows}
    counts = Counter(r["source"] for r in rows)
    clips = separated_clips(
        backgrounds, cache, preparation, get_classifier, reserved, counts
    )
    with closing(clips):
        for row in clips:
            if row["sha256"] in seen or row["samples"] > remaining:
                continue
            if clean:
                row["similarity"] = float(np.dot(clean[0]["vector"], row["vector"]))
                if row["similarity"] < 0.90:
                    continue
            if not accept(row):
                continue
            seen.add(row["sha256"])
            rows.append(row)
            counts[row["source"]] += 1
            remaining -= row["samples"]
            if remaining < RATE:
                break


def analyze_recordings(sources, preparation, cache):
    get_classifier = memoize(Classifier)
    rows = []
    backgrounds = {}
    recordings = {}
    for i, (path, _, _) in enumerate(sources, 1):
        print(f"{i}/{len(sources)} {path.name}", flush=True)
        clips, quality = analyze(path, cache, get_classifier, preparation, backgrounds)
        if quality is not None:
            recordings[path.name] = quality
        rows.extend(dict(r, source=path.name) for r in clips)
    if recordings and all(q["excluded"] for q in recordings.values()):
        raise ValueError(
            "全音源が背景音の判定で除外されました。見本の作成を中止しました。"
        )
    rejected = Counter()
    high_floor = Counter()

    def accept(row):
        if not preparation.adaptive:
            return True
        row["quiet_rms"], row["contrast_db"] = clip_levels(
            read_audio(cache / row["clip"])
        )
        if row["contrast_db"] < MIN_CONTRAST_DB:
            rejected[row["source"]] += 1
        elif row["quiet_rms"] > QUIET:
            high_floor[row["source"]] += 1
        else:
            return True
        return False

    rows = list(filter(accept, rows))
    if backgrounds:
        try:
            supplement(rows, backgrounds, cache, preparation, get_classifier, accept)
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            if not rows:
                raise
            print(f"BGM 分離を中断し、取得済みの発話で続けます。{exc}", flush=True)
    if (rejected or high_floor) and not rows:
        raise ValueError(
            f"音量差{MIN_CONTRAST_DB} dB以上で静かな部分の実効値が{QUIET}以下の発話がありません。"
        )
    get_classifier.cache_clear()
    return rows, {
        "recordings": recordings,
        "low_contrast_rejected": dict(rejected),
        "high_floor_rejected": dict(high_floor),
        "min_contrast_db": MIN_CONTRAST_DB if preparation.adaptive else None,
        "preparation": preparation.key,
    }


def write_reference(folder, cache, chosen, sets, *, fixed_voice=None):
    reference = folder / "reference.wav"
    with sf.SoundFile(reference, "x", RATE, 1, subtype="PCM_16") as audio:
        for row in chosen:
            clip = read_audio(cache / row["clip"])
            row["pause_seconds"] = pause_seconds(clip)
            row["thumps"] = thumps(clip)
            if "high_floor_db" not in row:
                row["high_floor_db"] = high_floor_db(clip)
            audio.write(clip)
    save(folder / "selection.json", chosen)
    for role, clips in sets.items():
        directory = folder / "references" / role
        directory.mkdir(parents=True)
        for i, row in enumerate(clips, 1):
            shutil.copyfile(cache / row["clip"], directory / f"{i:03}.wav")
    gguf = folder / "voice.gguf"
    if fixed_voice is None:
        model, _ = speak.speech_models.resolve(speak.ROOT)
        subprocess.run(
            [speak.BINARY, "voice", "--model", model, "--lufs", "-16", reference, gguf],
            check=True,
        )
    else:
        shutil.copyfile(fixed_voice, gguf)
    seconds = sf.info(reference).duration
    return {
        "seconds": seconds,
        "separated_seconds": sum(r["samples"] for r in chosen if r.get("separated"))
        / RATE,
        "high_floor_clips": sum(map(sustained_highs, chosen)),
        "thump_clips": sum(bool(row["thumps"]) for row in chosen),
        "source_seconds": selection_seconds(chosen, "source"),
        "register_seconds": selection_seconds(chosen, "register"),
        "high_hz": reference_ceiling(folder),
        "target_hz": median(r["hz"] for r in chosen),
        "target_span": median(r["span"] for r in chosen),
        "target_pause": sum(r["pause_seconds"] for r in chosen) / seconds,
    }


def train(name, sources, preparation, *, template=None):
    base = template or load_voice(name)
    root = OUTPUT / name / "training"
    cache = root / "cache" / preparation.key
    rows, analysis = analyze_recordings(sources, preparation, cache)
    chosen, sets = split_recordings(rows, cache)
    if snapshot(RECORDINGS / name) != sources:
        raise ValueError("処理中に録音が変わりました。")
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    target = write_reference(folder, cache, chosen, sets)
    gguf = folder / "voice.gguf"
    version = next_version(name)
    voice = replace(base, name=version)
    preview = folder / "preview.wav"
    sample(
        TrialVoice(**vars(voice), file=gguf),
        voice.instructions,
        "こんにちは。今日は、どんな一日でしたか。",
        75275,
        preview,
    )
    if snapshot(RECORDINGS / name) != sources:
        raise ValueError("試し読み中に録音が変わりました。")
    roles = {path.name: "no_clip" for path, _, _ in sources}
    roles.update((row["source"], "unused") for row in rows)
    for role, group in sets.items():
        roles.update((row["source"], role) for row in group)
    roles.update((row["source"], "reference") for row in chosen)
    result = {
        "stage": 1,
        "base": name,
        "voice": version,
        "source_count": len(sources),
        "source_roles": roles,
        "references": sets,
        **analysis,
        **target,
        "instructions": voice.instructions,
        "preview": preview.name,
    }
    install(voice, folder, result)
    return folder


def next_version(name):
    version = name
    n = 1
    while (
        any(os.path.lexists(VOICES / f"{version}.{ext}") for ext in ("gguf", "toml"))
        or (OUTPUT / version / "references").exists()
    ):
        n += 1
        version = f"{name}-v{n}"
    return version


def advance(previous, stage, goal):
    suggestion = GOALS[goal] if goal else None
    prior = json.loads((previous / "result.json").read_text())
    if prior.get("stage") != stage - 1:
        raise ValueError(f"第{stage - 1}段階の出力フォルダを指定してください。")
    if "references" not in prior:
        raise ValueError(
            "録音の振り分け記録がありません。第1段階から作成してください。"
        )
    base = load_voice(prior["voice"])
    root = OUTPUT / load_voice(prior["base"]).name / "training"
    if previous.resolve().parent != root.resolve() or not previous.name.startswith(
        "run-"
    ):
        raise ValueError("出力フォルダを確認してください。")
    if (
        base.file.with_suffix(".toml").read_bytes()
        != (previous / "voice.toml").read_bytes()
    ):
        raise ValueError("登録後に設定が変更されています。")
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    gguf = folder / "voice.gguf"
    shutil.copyfile(previous / "voice.gguf", gguf)
    high_hz = reference_ceiling(previous) if stage == 2 else prior["high_hz"]
    voice = replace(base, name=next_version(prior["base"]), high_hz=high_hz)
    bright = goal == "明るめ" or (goal is None and prior.get("mode") == "bright")
    target = (prior["target_hz"], prior["target_span"])
    if bright:
        first = previous if stage == 2 else previous.parent / prior["previous"]
        rows = json.loads((first / "selection.json").read_text())
        calls = delivery_examples(rows, "bright")
        if not calls:
            raise ValueError("明るめの調整には高めの発話を含む見本が必要です。")
        target = delivery_target(calls)
    report = tune(
        TrialVoice(**vars(voice), file=gguf),
        folder,
        target,
        high_hz=high_hz,
        bright=bright,
        pause_target=prior["target_pause"] if stage == 3 else None,
        suggestion=suggestion,
    )
    result = {
        **prior,
        **report,
        "stage": stage,
        "voice": voice.name,
        "previous": previous.name,
        "bright_target": target if bright else None,
        "goal": goal,
        "suggestion": suggestion,
    }
    install(voice, folder, result, references=previous / "references")
    return folder


def preview_command(name, bright):
    if bright:
        return f"bouyomi --voice {name} --mode bright --speed {BRIGHT_SPEED} --no-match 'わあ、ありがとう！'"
    return f"bouyomi --voice {name} 'こんにちは。'"


def install(voice, folder, result, *, references=None):
    gguf = folder / "voice.gguf"
    settings = {k: v for k, v in vars(voice).items() if k != "name" and v}
    settings["instructions"] = result["instructions"]
    if result.get("mode") == "bright":
        settings["bright_instructions"] = result["bright_instructions"]
    settings["high_hz"] = result["high_hz"]
    toml = folder / "voice.toml"
    toml.write_text(
        "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in settings.items()
        )
    )
    if references is not None and result["references"]:
        shutil.copytree(references, folder / "references")
    # Install with no replacement, even if two runs finish together.
    settings_path = voice.file.with_suffix(".toml")
    with tempfile.TemporaryDirectory(dir=VOICES) as tmp:
        staged = Path(tmp)
        for f in (toml, gguf):
            (staged / f.name).write_bytes(f.read_bytes())
        os.link(staged / toml.name, settings_path)
        try:
            if (folder / "references").is_dir():
                shutil.copytree(folder / "references", voice.references)
            os.link(staged / gguf.name, voice.file)
        except OSError:
            settings_path.unlink()
            raise
    save(folder / "result.json", result)
    set_default(voice.name, first_only=True)
    print(
        summary(result),
        f"第{result['stage']}段階",
        result["preview"],
        settings["bright_instructions"]
        if result.get("mode") == "bright"
        else settings["instructions"],
    )
    print(
        folder,
        preview_command(voice.name, result.get("mode") == "bright"),
        sep="\n",
        flush=True,
    )


CHECK_TEXTS = (
    "あの、駅を出たら、右に曲がってくださいね。",
    "えっ、もうこんな時間なの？",
    "昨日買った本、帰りの電車で読み終わっちゃいました。",
    "わあ、来てくれたんだ！　ありがとー！",
    "あははっ、待って、もう一回いくよー！",
)


BRIGHT_CHECK_TEXTS = (
    "わあ、すごい！　びっくりした！",
    "せーのっ、みんな、ただいまー！",
    *CHECK_TEXTS[2:],
)


def evaluate(voice, speaker, reference, folder, label, *, bright=False):
    takes: list[dict] = []
    with closing(speak.worker(voice)) as engine:
        for i, text in enumerate(BRIGHT_CHECK_TEXTS if bright else CHECK_TEXTS):
            path = folder / f"{label}-{i}.wav"
            seed = 83621 + i
            sample(
                voice,
                voice.bright_prompt if bright else voice.instructions,
                text,
                seed,
                path,
                bright=bright,
                engine=engine,
            )
            audio = read_audio(path)
            values = try_features(audio, high_hz=reference["high_hz"])
            if not values:
                raise ValueError(f"判定用の発話を測定できません。{path}")
            takes.append(
                dict(
                    file=path.name,
                    text=text,
                    seed=seed,
                    similarity=speaker.score(audio),
                    contrast_db=clip_levels(audio)[1],
                    delivery_error=delivery_distance(
                        values,
                        reference["bright_target"]
                        if bright and speak.is_call(text)
                        else (reference["target_hz"], reference["target_span"]),
                    ),
                    pause_error=abs(
                        pause_seconds(audio) / values["seconds"]
                        - reference["target_pause"]
                    ),
                    **values,
                )
            )
    metrics = {
        key: float(median(t[key] for t in takes))
        for key in (
            "similarity",
            "delivery_error",
            "pause_error",
            "contrast_db",
        )
    }
    metrics.update(stability_metrics(takes))
    return {"voice": voice.name, "takes": takes, "metrics": metrics}


def rejections(old, new):
    reasons = regressions(old, new)
    if new["similarity"] < old["similarity"]:
        reasons.append("similarity")
    if (
        sum(new[key] < old[key] for key in ("delivery_error", "pause_error", "ripple"))
        < 2
    ):
        reasons.append("insufficient_improvement")
    return reasons


def same_synthesis(incumbent, challenger):
    # The worker's voice ID only selects the GGUF, not the sampling seed.
    return (
        replace(incumbent, name=challenger.name) == challenger
        and incumbent.file.read_bytes() == challenger.file.read_bytes()
    )


def reuse_evaluation(current, name, folder):
    takes = []
    for i, take in enumerate(current["takes"]):
        dest = folder / f"candidate-{i}.wav"
        shutil.copyfile(folder / take["file"], dest)
        takes.append({**take, "file": dest.name})
    return {"voice": name, "takes": takes, "metrics": current["metrics"].copy()}


def compare(first, candidate, incumbent):
    reference = json.loads((first / "result.json").read_text())
    reference["high_hz"] = reference_ceiling(first)
    result = json.loads((candidate / "result.json").read_text())
    bright = result.get("mode") == "bright"
    if bright:
        reference["bright_target"] = result["bright_target"]
    chosen = json.loads((first / "selection.json").read_text())
    selected = [
        first / "references" / "select" / f"{i:03}.wav"
        for i, _ in enumerate(reference["references"].get("select", []), 1)
    ]
    prepare_model()
    with tempfile.TemporaryDirectory(dir=candidate) as temp:
        files = list(selected)
        if not files:
            with sf.SoundFile(first / "reference.wav") as audio:
                for i, row in enumerate(chosen):
                    clip = Path(temp) / f"{i}.wav"
                    sf.write(clip, audio.read(row["samples"]), RATE)
                    files.append(clip)
        speaker = Speaker(files)
        old = evaluate(
            incumbent, speaker, reference, candidate, "current", bright=bright
        )
        challenger = load_voice(result["voice"])
        identical = same_synthesis(incumbent, challenger)
        if identical:
            new = reuse_evaluation(old, challenger.name, candidate)
        else:
            new = evaluate(
                challenger, speaker, reference, candidate, "candidate", bright=bright
            )
    if (first.parent / "best.json").exists() and best_voice(
        first.parent, incumbent.name
    ).name != incumbent.name:
        raise ValueError("比較中に採用版が変わりました。")
    reasons = rejections(old["metrics"], new["metrics"])
    promoted = not reasons
    winner = new if promoted else old
    report = {
        "reference": first.name,
        "same_synthesis": identical,
        "similarity_source": "select" if selected else "reference",
        "bright_target": result.get("bright_target"),
        "mode": "bright" if bright else "standard",
        "speed": BRIGHT_SPEED if bright else 1.0,
        "high_hz": reference["high_hz"],
        "rejected": reasons,
        "current": old,
        "candidate": new,
        "promoted": promoted,
        "voice": winner["voice"],
    }
    save(candidate / "comparison.json", report)
    state = {"voice": winner["voice"], "comparison": candidate.name}
    staged = candidate / "decision.json"
    save(staged, state)
    staged.replace(first.parent / "best.json")
    print("採用" if promoted else "維持", winner["voice"], winner["takes"][0]["file"])
    print(candidate, preview_command(winner["voice"], bright), sep="\n", flush=True)


def best_voice(root, name):
    path = root / "best.json"
    if path.exists():
        name = json.loads(path.read_text())["voice"]
    voice = load_voice(name)
    voice.check_file()
    return voice


def grow(name, sources, preparation, goal):
    root = OUTPUT / name / "training"
    incumbent = None
    if (root / "best.json").exists() or load_voice(name).file.exists():
        incumbent = best_voice(root, name)
    first = train(name, sources, preparation, template=incumbent)
    if incumbent is None:
        initial = json.loads((first / "result.json").read_text())["voice"]
        incumbent = load_voice(initial)
    candidate = advance(first, 2, goal)
    if snapshot(RECORDINGS / name) != sources:
        raise ValueError("調整中に録音が変わりました。")
    compare(first, candidate, incumbent)


def main():
    parser = argparse.ArgumentParser(
        description="音源から声の見本と読み方の候補を作ります。"
    )
    parser.add_argument(
        "name",
        metavar="ID_OR_RUN",
        help="第1段階はボイス名、第2・3段階は直前の出力フォルダ",
    )
    parser.add_argument(
        "--stage",
        type=int,
        choices=(1, 2, 3),
        default=1,
        help="1 見本と試聴（既定）、2 抑揚、3 間",
    )
    parser.add_argument(
        "--goal",
        choices=tuple(GOALS),
        help="第2・3段階の希望。明るめは bright で呼びかけを調整",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="録音の追加・変更を監視します。終了は Ctrl+C",
    )
    parser.add_argument(
        "--diarize", action="store_true", help="各録音で最も長く話す人だけの区間を選ぶ"
    )
    parser.add_argument(
        "--denoise", action="store_true", help="録音に含まれる小さな定常ノイズを弱める"
    )
    parser.add_argument(
        "--grow",
        action="store_true",
        help="第2段階まで作り、現在の採用版と比較して更新",
    )
    parser.add_argument(
        "--limit", type=int, help="1音源で分析する発話の上限（発話順で均等に抽出）"
    )
    parser.add_argument(
        "--adaptive", action="store_true", help="録音ごとの背景音に合わせて発話を区切る"
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit は1以上です。")
    if args.stage != 1:
        if args.watch or args.diarize or args.denoise or args.limit or args.adaptive:
            parser.error("監視と前処理は第1段階だけで指定できます。")
        previous = Path(args.name).resolve()
        os.chdir(speak.ROOT)
        try:
            candidate = advance(previous, args.stage, args.goal)
            if args.grow:
                prior = json.loads((previous / "result.json").read_text())
                first = (
                    previous if args.stage == 2 else previous.parent / prior["previous"]
                )
                compare(first, candidate, best_voice(previous.parent, prior["voice"]))
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
        return
    if args.goal is not None and not args.grow:
        parser.error("--goal は --grow または第2・3段階で指定してください。")

    def run(sources):
        if args.grow:
            grow(args.name, sources, preparation, args.goal)
        else:
            train(args.name, sources, preparation)

    preparation = Preparation(args.diarize, args.denoise, args.limit, args.adaptive)
    os.chdir(speak.ROOT)
    source = RECORDINGS / load_voice(args.name).name
    if not args.watch:
        if not source.is_dir() or not (sources := snapshot(source)):
            parser.error(f"{source} に音源を置いてください。")
        run(sources)
        return
    source.mkdir(parents=True, exist_ok=True)
    print(f"監視中 {source}", flush=True)
    state = OUTPUT / args.name / "training" / f"watched-{preparation.key}.json"
    if args.grow:
        state = state.with_stem(f"{state.stem}-grow-{args.goal or 'standard'}")
    processed = json.loads(state.read_text()) if state.is_file() else []
    previous = []
    while True:
        current = snapshot(source)
        signature = [[p.name, size, mtime] for p, size, mtime in current]
        if current and current == previous and signature != processed:
            try:
                run(current)
            except (ValueError, OSError, subprocess.CalledProcessError) as error:
                print(f"作成を中断しました。{error}", flush=True)
            else:
                save(state, signature)
            processed = signature
        previous = current
        time.sleep(15)


if __name__ == "__main__":
    main()
