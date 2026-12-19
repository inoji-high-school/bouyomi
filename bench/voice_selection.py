"""Choose balanced voice clips and freeze recording roles from measured features."""

from collections import Counter, defaultdict, deque
from pathlib import Path

import numpy as np
from reference_audio import CODEC_HOP, MAX_FRAMES
from source_audio import RATE


def voice_candidates(rows):
    # Keep ties and duplicate attribution independent of analysis completion order.
    unique = {}
    for row in sorted(rows, key=lambda r: (r["source"], r["sha256"])):
        unique.setdefault(row["sha256"], row)
    rows = list(unique.values())
    if not rows:
        raise ValueError(
            "使える発話がありません。音楽のない1〜10秒の発話と前後の無音を確認してください。"
        )
    vectors = np.asarray([r["vector"] for r in rows])
    # The most central recording is a proxy for the dominant voice, not an identity check.
    anchor = vectors[np.argmax(vectors @ vectors.mean(axis=0))]
    candidates: list[dict] = [
        dict(r, similarity=float(s))
        for r, s in zip(rows, vectors @ anchor)
        if s >= 0.90
    ]
    return sorted(
        candidates, key=lambda r: (r["similarity"], r["scores"]["Speech"]), reverse=True
    )


def select(candidates, *, individual=False):
    low, high = np.percentile([r["hz"] for r in candidates], [25, 75])
    weights = {"中間": 2, "低め": 1, "高め": 1}
    groups = {band: defaultdict(deque) for band in weights}
    for r in candidates:
        band = "低め" if r["hz"] < low else "高め" if r["hz"] > high else "中間"
        groups[band][r["source"]].append(r)

    chosen = []
    by_band = Counter()
    by_source = Counter()
    remaining = MAX_FRAMES if individual else 120 * RATE
    while remaining:
        available = [band for band in weights if groups[band]]
        if not available:
            break
        band = min(available, key=lambda b: by_band[b] / weights[b])
        sources = groups[band]
        source = min(
            sources, key=lambda name: (by_source[name], -sources[name][0]["similarity"])
        )
        row = sources[source].popleft()
        if not sources[source]:
            del sources[source]
        size = row["samples"]
        cost = (size + CODEC_HOP - 1) // CODEC_HOP if individual else size
        if cost > remaining:
            continue
        chosen.append(
            dict(register=band, **{k: v for k, v in row.items() if k != "vector"})
        )
        by_source[source] += size
        by_band[band] += size
        remaining -= cost
    return chosen


def partition(rows, previous, *, checked=(), need_check=False):
    """Freeze whole recording roles before computing the voice anchor."""
    groups = defaultdict(list)
    for row in rows:
        groups[Path(row["clip"]).parts[0]].append(row)
    if not groups:
        raise ValueError("使える発話がありません。")
    roles = previous.copy()
    if any(role != "train" and key not in groups for key, role in roles.items()):
        raise ValueError(
            "比較用または確認用の録音が見つかりません。採用版を維持します。"
        )
    new = sorted(
        groups.keys() - roles.keys(),
        key=lambda key: (
            sum(r["samples"] for r in voice_candidates(groups[key])),
            key,
        ),
    )
    if "train" not in roles.values():
        if not new:
            raise ValueError("見本用の録音がありません。")
        roles[new.pop()] = "train"
    fresh = any(role == "check" and key not in checked for key, role in roles.items())
    if (
        new
        and not fresh
        and (need_check or "check" not in roles.values() or len(new) > 1)
        and ("select" in roles.values() or len(new) > 1)
    ):
        roles[new.pop(0)] = "check"
    if new and "select" not in roles.values():
        selected = new.pop(0)
        roles[selected] = "select"
        # Keep two training sources when available. Short WAV files may only
        # contain one utterance, so pool up to the usual six comparison clips.
        count = len(voice_candidates(groups[selected]))
        while len(new) > 1 and count < 6:
            selected = new.pop(0)
            roles[selected] = "select"
            count += len(voice_candidates(groups[selected]))
    roles.update(dict.fromkeys(new, "train"))
    buckets = defaultdict(list)
    known = {}
    for key in sorted(groups):
        role = roles[key]
        for row in groups[key]:
            if known.setdefault(row["sha256"], role) != role:
                raise ValueError("同じ発話が複数の用途に重なります。採用を保留します。")
            buckets[role].append(row)
    training = voice_candidates(buckets["train"])
    chosen = select(training)
    sets = {}
    if buckets["select"]:
        candidates = voice_candidates(buckets["select"])
        anchor = training[0]["vector"]
        candidates = [
            r
            for r in candidates
            if sum(a * b for a, b in zip(anchor, r["vector"], strict=True)) >= 0.90
        ]
        if not candidates:
            raise ValueError("見本と比較できる同じ話者の発話がありません。")
        sets["select"] = candidates
    return chosen, sets, roles
