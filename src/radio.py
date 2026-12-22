"""Measure a local radio corpus without persisting speech or transcripts."""

import argparse
import json
import re
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from pronunciation import TAG, reading_key
from prosody import RATE, pauses
from retake import envelope
from similarity import load_speaker, read_audio


def ending_group(text):
    # Keep a fixed vocabulary so no transcript fragments enter the profile.
    match = re.search(
        r"(ですよ|ました|ます|です|けど|ね)[。、？！?!」』）\s]*$",
        re.sub(TAG, "", text),
    )
    return "ending:" + match[1] if match else None


def measure(audio, text):
    import parselmouth

    mora = len(re.sub("[ャュョァィゥェォヮ]", "", reading_key(text)))
    if not mora or len(audio) < RATE // 4 or not np.isfinite(audio).all():
        return None
    level = envelope(audio)
    active = np.flatnonzero(level > max(0.001, np.percentile(level, 95) * 0.045))
    if not active.size:
        return None
    x = audio[active[0] * 480 : (active[-1] + 1) * 480]
    if len(x) < RATE // 4:
        return None
    gaps = [(b - a) / 100 for a, b in pauses(x)]
    pitch = parselmouth.Sound(resample_poly(x, 1, 3), 16000).to_pitch_ac(
        time_step=0.01, pitch_floor=75, pitch_ceiling=550
    )
    f = pitch.selected_array["frequency"]
    voiced = f[f > 0]
    if len(voiced) < 15:
        return None
    t = pitch.xs()[f > 0]
    st = 12 * np.log2(voiced)
    center = np.median(st)
    contour = [np.median(part) - center for part in np.array_split(st, 5)]
    contour.append(np.median(st[t > t[-1] - 0.14]) - center)
    seconds = len(x) / RATE
    return {
        "hz": float(2 ** (center / 12)),
        "span": float(np.ptp(np.percentile(st, [10, 90]))),
        "contour": contour,
        "rate": mora / (seconds - sum(gaps)),
        "silence": sum(gaps) / seconds,
        "gaps": gaps,
    }


def event_detector():
    import torch
    from transformers import ASTFeatureExtractor, ASTForAudioClassification

    revision = "f826b80d28226b62986cc218e5cec390b1096902"
    name = "MIT/ast-finetuned-audioset-10-10-0.4593"
    extractor = ASTFeatureExtractor.from_pretrained(
        name, revision=revision, local_files_only=True
    )
    model = ASTForAudioClassification.from_pretrained(
        name, revision=revision, local_files_only=True
    ).eval()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model.to(device)
    labels = [model.config.label2id[k] for k in ("Breathing", "Sigh", "Gasp")]

    @torch.inference_mode()
    def detect(batch):
        inputs = extractor(
            [resample_poly(x, 1, 3) for x in batch],
            sampling_rate=16000,
            return_tensors="pt",
        )
        return model(**inputs.to(device)).logits.sigmoid()[:, labels].amax(1).tolist()

    return detect


def summarize(rows):
    gaps = [gap for row in rows for gap in row["gaps"]]
    result = {
        key: np.median([r[key] for r in rows], axis=0).tolist()
        for key in ("hz", "span", "contour", "rate", "silence")
    }
    result.update(
        count=len(rows),
        gap=float(np.median(gaps)) if gaps else 0.25,
        gap_count=len(gaps),
    )
    if "breath" in rows[0]:
        result["breath_p90"] = float(np.percentile([r["breath"] for r in rows], 90))
    return result


def recordings(path):
    import soundfile as sf

    if path.suffix.lower() == ".jsonl":
        with path.open() as f:
            for line in f:
                item = json.loads(line)
                if (
                    item.get("split", "train") != "train"
                    or item.get("status", "adopted") != "adopted"
                ):
                    continue
                yield read_audio(path.parent / item["path"]), item
        return
    files = (
        sorted(p for p in path.iterdir() if p.suffix.lower() in (".wav", ".flac"))
        if path.is_dir()
        else [path]
    )
    for file in files:
        with sf.SoundFile(file) as f:
            while f.tell() < len(f):
                start = f.tell()
                block = f.read(10 * f.samplerate, dtype="float32", always_2d=True).mean(
                    axis=1
                )
                x = resample_poly(block, RATE, f.samplerate)
                if f.tell() < len(f):
                    # Prefer a pause near the end of this window to cutting a word.
                    cuts = [(a + b) * 240 for a, b in pauses(x) if a >= 400]
                    if cuts:
                        x = x[: cuts[-1]]
                        f.seek(start + round(len(x) * f.samplerate / RATE))
                if len(x) >= RATE and np.max(np.abs(x)) >= 0.006:
                    yield x, {}


def accepted(path, speaker):
    import haas

    for audio, item in recordings(path):
        if speaker:
            windows = (audio[: RATE * 3], audio[-RATE * 3 :])
            if any(
                len(x) < RATE or np.max(np.abs(x)) < 0.006 or speaker.score(x) < 0.82
                for x in windows
            ):
                continue
        text = item.get("reading_text") or haas.transcribe(audio)
        row = measure(audio, text)
        if row is not None:
            row["question"] = bool(item.get("question") or re.search("[?？]", text))
            row["ending"] = ending_group(text)
            yield row, audio


def analyze(argv):
    from itertools import batched

    parser = argparse.ArgumentParser(prog="bouyomi analyze-radio")
    parser.add_argument(
        "manifest",
        type=Path,
        help="音源、WAV/FLAC フォルダ、または path と reading_text を含む JSONL",
    )
    parser.add_argument("-o", type=Path, required=True)
    parser.add_argument(
        "--events", action="store_true", help="キャッシュ済みの AST で息の音を検出"
    )
    parser.add_argument(
        "--references", type=Path, help="本人の比較用 WAV フォルダ。WavLM で選別"
    )
    args = parser.parse_args(argv)
    if args.o.exists():
        parser.error("新しい出力先を指定してください。")
    speaker = load_speaker(args.references) if args.references else None
    detector = event_detector() if args.events else None
    rows = []
    for batch in batched(accepted(args.manifest, speaker), 6):
        current, clips = zip(*batch, strict=True)
        if detector:
            for row, value in zip(current, detector(clips), strict=True):
                row["breath"] = value
        rows.extend(current)
    if len(rows) < 3:
        raise ValueError("有声区間を含む録音が3件以上必要です。")
    result = {"overall": summarize(rows)}
    ordered = sorted(rows, key=lambda r: r["span"])
    for name, group in (
        ("question", [r for r in rows if r["question"]]),
        ("calm", ordered[: len(rows) // 3]),
        ("lively", ordered[-(len(rows) // 3) :]),
    ):
        if len(group) >= 5:
            result[name] = summarize(group)
    for key in sorted({r["ending"] for r in rows if r["ending"]}):
        samples = [r for r in rows if r["ending"] == key]
        if len(samples) >= 5:
            result[key] = summarize(samples)
    with args.o.open("x") as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(f"{len(rows)}区間を集計しました。{args.o}")


if __name__ == "__main__":
    import sys

    analyze(sys.argv[1:])
