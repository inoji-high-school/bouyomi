"""Measure reference speech and compare delivery tags on unseen lines (Apple Silicon)."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from contextlib import closing
from itertools import chain
from pathlib import Path
from statistics import median

import numpy as np
import soundfile as sf
from pykakasi import kakasi

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import speak
from prosody import delivery_distance, features, pauses
from similarity import load_speaker, read_audio


def save(path, data):
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )


def label(dataset, holdout, folder):
    rows = []
    seen = set()
    for item in json.loads(dataset.read_text()):
        path = (dataset.parent / item["audio"]).resolve()
        x = read_audio(path)
        digest = hashlib.sha256(x.tobytes()).hexdigest()
        if digest in seen:
            raise ValueError(f"重複音声: {path}")
        seen.add(digest)
        group = str(item.get("group") or path.stem.split("_")[0])
        rows.append(
            dict(
                audio=str(path),
                text=item["text"],
                speaker=item["speaker"],
                group=group,
                split="check" if group in holdout else "select",
                sha256=digest,
                emotion=item.get("emotion"),
                gaps=[b - a for a, b in pauses(x)],
                filler=re.findall(
                    r"えっと|あの[、ねー]|なんか|その、|えーと|あれ、", item["text"]
                ),
                **features(x),
            )
        )
    train = [r for r in rows if r["split"] == "select"]
    if not train or len(train) == len(rows):
        raise ValueError("調整用と検証用に分けられる収録グループを指定してください。")
    cuts = {k: np.percentile([r[k] for r in train], [25, 75]) for k in ("hz", "span")}
    for row in rows:
        pitch, width = [int(np.searchsorted(cuts[k], row[k])) for k in cuts]
        row["register"] = ["低め", "中間", "高め"][pitch]
        row["range"] = ["小さい", "中程度", "大きい"][width]
        row["style_captions"] = [
            f"声の高さは{row['register']}で、抑揚の幅は{row['range']}。"
        ]
    save(folder / "labels.json", rows)
    save(folder / "training.json", training_rows(rows))
    return rows


def training_rows(rows):
    examples = []
    for row in rows:
        if row["split"] != "select":
            continue
        item = {k: row[k] for k in ("text", "audio", "speaker", "style_captions")}
        tag = row.get("emotion")
        if tag:
            if not re.fullmatch("[a-z]+(?:[ ,]+[a-z]+)*", tag):
                raise ValueError("確認済みの感情タグは英小文字で指定してください。")
            item["text"] = f"[{tag}] {item['text']}"
        examples.append(item)
    return examples


KANA = kakasi()


def normalize(text):
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("ねぇ", "ねえ").replace("わぁ", "わあ")
    # Preserve standalone counter readings without changing 12人, 2人前 or 11個.
    single_digit = r"(?<![\d〇零一二三四五六七八九十百千万億兆.])"
    text = re.sub(
        single_digit + r"[1-9](?=回)",
        lambda match: "〇一二三四五六七八九"[int(match[0])],
        text,
    )
    text = re.sub(single_digit + "1個", "一個", text)
    text = re.sub(
        single_digit + r"([12]人)(?=$|[のはをにでがとも]|[^\w])",
        lambda match: {"1人": "ひとり", "2人": "ふたり"}[match[1]],
        text,
    )
    # Whisper can spell a count as 2つ even when the script says 二つ.
    text = re.sub(
        r"[一二三四五六七八九](?=つ)",
        lambda match: str(int(unicodedata.numeric(match[0]))),
        text,
    )
    text = re.sub(single_digit + r"1つ", "ひとつ", text)
    text = re.sub(single_digit + r"2つ", "ふたつ", text)
    text = re.sub(r"^あのー(?=[、,])", "あの", text)
    text = "".join(c for c in text if c.isalnum())
    # pykakasi 2.3.0 reads the adjective 欲しかった as ほっしかった.
    text = text.replace("欲しかった", "ほしかった")
    return "".join(part["hira"] for part in KANA.convert(text))


def transcribe(python, paths, *, words=False):
    process = subprocess.run(
        [
            python,
            str(ROOT / "bench" / "transcribe.py"),
            *(["--words"] if words else []),
        ],
        input=json.dumps([str(p) for p in paths]),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        env={**os.environ, "HF_HUB_OFFLINE": "1"},
    )
    return json.loads(process.stdout)


def audition(engine, speaker, lines, tags, folder, python, voice):
    folder.mkdir()
    rows = []
    for j, (text, seed) in enumerate(lines):
        for k, tag in enumerate(tags):
            p = folder / f"{j}-{k}.wav"
            x = speak.synthesize_line(
                engine,
                text,
                j,
                voice=voice,
                seed=seed,
                speed=0.93,
                steady=False,
                style=f"[{tag}] " if tag else "",
            )
            speak.write_candidate(p, x)
            mp3 = speak.encode_mp3(p)
            y = read_audio(mp3)
            rows.append(
                dict(
                    text=text,
                    seed=seed,
                    style=tag,
                    file=mp3.name,
                    similarity=speaker.score(y),
                    **features(y),
                )
            )
            print(folder.name, j, tag, flush=True)
    decoded = transcribe(python, [folder / r["file"] for r in rows])
    for row, transcript in zip(rows, decoded, strict=True):
        row["transcript"] = transcript
        row["matches"] = normalize(transcript) == normalize(row["text"])
    save(folder / "scores.json", rows)
    return rows


TARGETS = {
    "bright": ("register", "高め"),
    "calm": ("register", "低め"),
    "animated": ("range", "大きい"),
}


def delivery_examples(references, mode):
    key, value = TARGETS[mode]
    return [r for r in references if r[key] == value]


def delivery_target(examples):
    return median(r["hz"] for r in examples), median(r["span"] for r in examples)


def compare(rows, references, mode, tag):
    examples = delivery_examples(references, mode)
    if not examples:
        return {"style": tag, "reject": ["no_examples"]}
    target = delivery_target(examples)
    limit = float(np.percentile([r["ripple"] for r in references], 90))
    # Each audition starts with the selected voice’s baseline tag.
    before = [r for r in rows if r["style"] == rows[0]["style"]]
    after = [r for r in rows if r["style"] == tag]
    if not before or [(r["seed"], r["text"]) for r in before] != [
        (r["seed"], r["text"]) for r in after
    ]:
        raise ValueError("標準と候補の台詞・シードが異なります。")

    gains = [
        delivery_distance(a, target) - delivery_distance(b, target)
        for a, b in zip(before, after, strict=True)
    ]
    changes = [
        b["similarity"] - a["similarity"] for a, b in zip(before, after, strict=True)
    ]
    reject = []
    if not all(r["matches"] for r in after):
        reject.append("transcript")
    if min(changes) < -0.03 or np.mean(changes) < -0.01:
        reject.append("voice")
    if any(
        b["ripple"] > max(a["ripple"], limit)
        for a, b in zip(before, after, strict=True)
    ):
        reject.append("ripple")
    if median(gains) <= 0 or np.mean(gains) <= 0:
        reject.append("prosody")
    return {
        "style": tag,
        "reject": reject,
        "target_hz": target[0],
        "target_span": target[1],
        "references": len(examples),
        "gain": float(np.mean(gains)),
        "voice_delta": float(np.mean(changes)),
    }


def rank(rows, refs, styles):
    scores = {}
    winners = {}
    for mode, tags in styles.items():
        scores[mode] = [compare(rows, refs, mode, t) for t in tags]
        passed = [r for r in scores[mode] if not r["reject"]]
        if passed:
            winners[mode] = max(passed, key=lambda r: r["gain"])["style"]
    return scores, winners


def shortlist(plan, labels, first, retry):
    refs = [r for r in labels if r["split"] == "select"]
    scores, picked = rank(first, refs, plan["styles"])
    next_styles = {k: v for k, v in plan["retry"].items() if k not in picked}
    if next_styles and retry is not None:
        second, more = rank(
            [row for row in first if row["style"] == first[0]["style"]] + retry,
            refs,
            next_styles,
        )
        for mode, results in second.items():
            scores[mode].extend(results)
        picked.update(more)
    return scores, picked, next_styles


def validate(plan, labels, first, retry, engine, folder, python, voice):
    scores, picked, _ = shortlist(plan, labels, first, retry)
    report = {"select": scores, "shortlist": picked, "check": {}, "listen": {}}
    if picked:
        tags = list(dict.fromkeys([voice.style, *picked.values()]))
        test = audition(
            engine,
            load_speaker(voice.references / "check"),
            plan["check"],
            tags,
            folder / "check",
            python,
            voice,
        )
        refs = [r for r in labels if r["split"] == "check"]
        for mode, tag in picked.items():
            result = compare(test, refs, mode, tag)
            report["check"][mode] = result
            if result["reject"]:
                continue
            report["listen"][mode] = tag
            audio = []
            for row in test:
                if row["style"] in (voice.style, tag):
                    audio.extend(
                        [
                            read_audio(folder / "check" / row["file"]),
                            np.zeros(speak.RATE // 2),
                        ]
                    )
            wav = folder / f"{mode}.wav"
            sf.write(wav, np.concatenate(audio), speak.RATE)
            speak.encode_mp3(wav)
    save(folder / "report.json", report)
    print(json.dumps(report["listen"], ensure_ascii=False))


def run(dataset, holdout, plan, folder, python, voice):
    folder.mkdir(parents=True)
    save(folder / "trials.json", plan)
    labels = label(dataset, holdout, folder)
    with closing(speak.worker(voice)) as engine:
        speaker = load_speaker(voice.references / "select")
        tags = list(
            dict.fromkeys([voice.style, *chain.from_iterable(plan["styles"].values())])
        )
        first = audition(
            engine, speaker, plan["select"], tags, folder / "select", python, voice
        )
        _, _, missing = shortlist(plan, labels, first, None)
        retry = None
        if missing:
            extra = list(dict.fromkeys(chain.from_iterable(missing.values())))
            retry = audition(
                engine, speaker, plan["select"], extra, folder / "retry", python, voice
            )
        del speaker
        validate(plan, labels, first, retry, engine, folder, python, voice)


def screen(plan, baseline):
    left = {normalize(text) for text, _ in plan["select"]}
    right = {normalize(text) for text, _ in plan["check"]}
    if not left or not right or left & right or "" in left | right:
        raise ValueError("調整用と検証用に異なる台詞を用意してください。")
    if (
        not plan["styles"]
        or set(plan["styles"]) != set(plan["retry"])
        or not set(plan["styles"]) <= TARGETS.keys()
    ):
        raise ValueError("試す話し方と再試行のキーが一致しません。")
    for mode, first in plan["styles"].items():
        tags = [baseline, *first, *plan["retry"][mode]]
        if len(set(tags)) != len(tags) or not first or not plan["retry"][mode]:
            raise ValueError("初回と再試行には重複しない候補を指定してください。")


def pick_line(rows, refs, mode):
    base = rows[0]
    reviews = []
    for row in rows[1:]:
        result = compare([base, row], refs, mode, row["style"])
        reviews.append(dict(result, file=row["file"]))
    valid = [r for r in reviews if not r["reject"]]
    return reviews, max(valid, key=lambda r: r["gain"]) if valid else None


def try_line(plan, labels, mode, text, seed, folder, python, voice):
    if list(speak.split_text(text)) != [text.strip()] or not normalize(text):
        raise ValueError("一度に1つ、100文字以内の台詞を入力してください。")
    folder.mkdir(parents=True)
    refs = [r for r in labels if r["split"] == "select"]
    rows = []
    speaker = load_speaker(voice.references / "select")
    with closing(speak.worker(voice)) as engine:
        for phase, tags in [
            ("select", [voice.style, *plan["styles"][mode]]),
            ("retry", plan["retry"][mode]),
        ]:
            batch = audition(
                engine,
                speaker,
                [(text.strip(), seed)],
                tags,
                folder / phase,
                python,
                voice,
            )
            rows.extend([dict(r, file=phase + "/" + r["file"]) for r in batch])
            reviews, best = pick_line(rows, refs, mode)
            if best:
                break
    save(
        folder / "line.json",
        {"mode": mode, "rows": rows, "results": reviews, "candidate": best},
    )
    export_comparison(folder, rows[0], best)


def export_comparison(folder, base, best):
    if best:
        shutil.copyfile(folder / best["file"], folder / "candidate.mp3")
        pair = [read_audio(folder / r["file"]) for r in (base, best)]
        wav = folder / "listen.wav"
        sf.write(
            wav,
            np.concatenate([pair[0], np.zeros(speak.RATE * 3 // 4), pair[1]]),
            speak.RATE,
        )
        print(speak.encode_mp3(wav))
    else:
        print(
            f"基準を通った候補なし。判定理由は {folder / 'line.json'} に保存しました。"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dataset",
        type=Path,
        help="音声一覧のJSON。--line 使用時は作成済みの labels.json",
    )
    parser.add_argument("output", type=Path, help="新規の保存先")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--holdout", nargs="+", help="確認用に取り分ける収録グループ")
    action.add_argument("--line", help="この台詞に合う読みを探す")
    parser.add_argument("--mode", choices=TARGETS)
    parser.add_argument("--seed", type=int, default=75275)
    parser.add_argument(
        "--trials",
        type=Path,
        default=Path(__file__).parent / "fixtures/expression-trials.json",
    )
    parser.add_argument("--asr-python", required=True)
    speak.add_voice_option(parser)
    args = parser.parse_args()
    plan = json.loads(args.trials.read_text())
    screen(plan, args.voice.style)
    if args.line is not None:
        if args.mode not in plan["styles"]:
            parser.error("--line と一緒に --mode を指定してください。")
        try_line(
            plan,
            json.loads(args.dataset.read_text()),
            args.mode,
            args.line,
            args.seed,
            args.output,
            args.asr_python,
            args.voice,
        )
    else:
        if args.mode or args.seed != 75275:
            parser.error("--mode と --seed は --line 専用です。")
        run(
            args.dataset,
            set(args.holdout),
            plan,
            args.output,
            args.asr_python,
            args.voice,
        )
