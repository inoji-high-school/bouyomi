"""Measure and adjust existing pauses next to isolated Japanese fillers."""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

import haas
from prosody import RATE, pauses
from retake import HOP


def quiet_edit(gap, delta):
    # A 10 ms crossfade on each side stays inside a continuous very quiet run.
    quiet = np.max(abs(gap.reshape(-1, HOP)), axis=1) < 0.001
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    lo, hi = max(edges, key=lambda p: p[1] - p[0], default=(0, 0))
    if hi - lo <= 2 or not delta:
        return gap
    fade = np.linspace(0, 1, HOP, dtype=gap.dtype)
    if delta < 0:
        n = min(-delta, hi - lo - 2)
        i = ((lo + hi - n - 1) // 2) * HOP
        j = i + n * HOP
        cross = gap[i : i + HOP] * (1 - fade) + gap[j : j + HOP] * fade
        return np.concatenate([gap[:i], cross, gap[j + HOP :]])
    i = ((lo + hi) // 2) * HOP
    return np.concatenate(
        [
            gap[: i - HOP],
            gap[i - HOP : i] * (1 - fade),
            np.zeros(delta * HOP, dtype=gap.dtype),
            gap[i : i + HOP] * fade,
            gap[i + HOP :],
        ]
    )


FILLERS = {"あの": "あのー*", "えっと": "え(?:っ|ー)とー*"}
PUNCT = "、。！？?!, "


def labels(words, gaps):
    # Haas emits token times on an 80 ms grid. Require punctuation inside
    # the acoustic pause, allowing one frame of timestamp rounding.
    boundaries = [
        (i, end) for i, (end, word) in enumerate(words) if word and word[-1] in PUNCT
    ]
    for a, b in gaps:
        hits = [i for i, end in boundaries if a - 8 <= end * 100 <= b + 8]
        if len(hits) != 1:
            continue
        split = hits[0] + 1
        left = "".join(w for _, w in words[:split]).rstrip(PUNCT)
        right = "".join(w for _, w in words[split:]).lstrip(PUNCT)
        if not left or not right:
            continue
        keys = []
        for name, pattern in FILLERS.items():
            if re.search(rf"(?:^|[{PUNCT}]){pattern}$", left):
                keys.append(f"after:{name}")
            if re.match(rf"{pattern}(?:[{PUNCT}]|$)", right):
                keys.append(f"before:{name}")
        if len(keys) == 1:
            yield a, b, keys[0]


def measure(paths):
    samples = defaultdict(list)
    for path in dict.fromkeys(p.resolve() for p in paths):
        info = sf.info(path)
        if info.channels != 1 or info.samplerate != RATE or not 0 < info.duration <= 30:
            raise ValueError(f"30秒以内の48 kHzモノラル音声を指定してください。{path}")
        x, _ = sf.read(path, dtype="float32")
        gaps = pauses(x)
        if gaps:
            for a, b, key in labels(haas.timed_words(path), gaps):
                samples[key].append(b - a)
    return dict(samples)


def load_profile(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    keys = {f"{side}:{word}" for word in FILLERS for side in ("before", "after")}
    if (
        not isinstance(data, dict)
        or data.keys() - keys
        or any(
            not isinstance(v, list)
            or any(type(n) is not int or not 18 <= n <= 3000 for n in v)
            for v in data.values()
        )
    ):
        raise ValueError("間の測定ファイルが不正です。")
    targets = {k: round(median(v)) for k, v in data.items() if len(v) >= 3}
    if not targets:
        raise ValueError("同じ言葉の同じ側で3件以上の間が必要です。")
    return targets


def adjust(x, spoken, targets):
    allowed = {
        name
        for name, pattern in FILLERS.items()
        if re.search(rf"(?:^|[{PUNCT}]){pattern}(?=[{PUNCT}]|$)", spoken)
    }
    if not any(k.split(":")[1] in allowed for k in targets) or len(x) > 30 * RATE:
        return x
    gaps = pauses(x)
    if not gaps:
        return x
    with TemporaryDirectory() as folder:
        path = Path(folder) / "take.wav"
        sf.write(path, x, RATE)
        words = haas.timed_words(path)
    for a, b, key in reversed(list(labels(words, gaps))):
        if key not in targets or key.split(":")[1] not in allowed:
            continue
        # Move halfway toward the median, keeping the take's own rhythm.
        delta = round((targets[key] - (b - a)) / 2)
        delta = max(-10, min(10, delta))
        gap = quiet_edit(x[a * HOP : b * HOP], delta)
        if len(gap) != (b - a) * HOP:
            print(
                f"{key} {(b - a) * 10} ms → {len(gap) // HOP * 10} ms", file=sys.stderr
            )
            x = np.concatenate([x[: a * HOP], gap, x[b * HOP :]])
    return x
