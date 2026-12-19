"""Rank local edits against the reference voice in the context of the entire line."""

import json
import math
from dataclasses import dataclass

import numpy as np

from retake import QUIET, SEEDS, Phrase, detect_phrases, envelope, measure, splice
from stability import smooth_pitch


@dataclass(frozen=True)
class Window:
    start: int
    stop: int
    first: int
    end: int

    def phrase(self, x):
        clip = x[self.start : self.stop]
        if (
            self.stop > len(x)
            or len(clip) != self.stop - self.start
            or not quiet_edges(clip)
        ):
            raise ValueError(
                f"指定区間の両端に静かな余白が必要です。開始 {self.start / 48000:.2f}秒"
            )
        p = measure(clip, minimum=10)
        if p is None:
            raise ValueError("指定区間の声の高さを測れません。")
        return Phrase(self.start, self.stop, self.first, self.end, p)


def read_focus(path, lines):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("修正箇所を配列で指定してください。")
    result = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError("区間番号と4つの時刻を指定してください。")
        line, a, b, c, d = row
        if (
            type(line) is not int
            or not 1 <= line <= len(lines)
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in row[1:])
        ):
            raise ValueError("区間番号または秒数が不正です。")
        if not (0 <= a <= b < c <= d and 0.20 <= d - a <= 3):
            raise ValueError("修正と接続の時間範囲を確認してください。")
        w = Window(round(a * 48000), round(d * 48000), round(b * 25), round(c * 25))
        windows = result.setdefault(line, [])
        if w.first >= w.end or (windows and windows[-1].stop > w.start):
            raise ValueError("修正範囲は重ねず、時刻順に指定してください。")
        windows.append(w)
    return result


def quiet_edges(clip):
    e = envelope(clip)
    return len(e) >= 4 and max(*e[:2], *e[-2:]) < QUIET


def candidates(phrase, synthesize):
    start, stop = phrase.start, phrase.stop
    # Decode enough quiet context on both sides for a 20 ms crossfade.
    context = max(0, phrase.first - start // 1920, math.ceil(stop / 1920) - phrase.end)
    offset = max(0, phrase.first - context) * 1920
    for seed in (*SEEDS, 9967):
        pcm = synthesize(
            retake_from=phrase.first,
            retake_to=phrase.end,
            retake_seed=seed,
            retake_context=context,
        )
        clip = pcm[start - offset : stop - offset]
        if len(clip) != stop - start:
            raise RuntimeError("読み直した候補の音声区間が不足しています。")
        if not quiet_edges(clip):
            continue
        yield str(seed), clip
        yield f"{seed}+局所補正", smooth_pitch(clip, 48000)


def choose(x, phrase, options, score, before):
    source = x[phrase.start : phrase.stop]
    a = envelope(source)
    p = phrase.pitch
    best = before
    result = x
    best_pitch = p
    name = "維持"
    for tag, clip in options:
        b = envelope(clip)
        if not quiet_edges(clip) or not 0.5 <= np.mean(b**2) / np.mean(a**2) <= 2:
            continue
        if not np.corrcoef(a**0.5, b**0.5)[0, 1] >= 0.55:
            continue
        q = measure(clip, minimum=10)
        if (
            q is None
            or q.ripple > 0.8 * p.ripple
            or abs(q.median - p.median) > 2
            or q.harmonicity < p.harmonicity - 1
            or not 0.7 <= q.voiced / p.voiced <= 1.3
        ):
            continue
        y = splice(x, phrase.start, clip)
        similarity = score(y)
        if similarity > best:
            name, result, best, best_pitch = tag, y, similarity, q
    report = (
        f"{phrase.start / 48000:.2f}〜{phrase.stop / 48000:.2f}秒 {name} "
        f"類似度 {before:.5f}→{best:.5f} 揺れ {p.ripple:.3f}→{best_pitch.ripple:.3f}半音"
    )
    return result, report, best


def refine(x, synthesize, score, windows=None):
    if windows is None:
        if len(x) < 48000:
            return x, ["1秒未満のため元の音声を維持"]
        phrases = sorted(
            detect_phrases(x, include_short=True),
            key=lambda p: p.pitch.ripple,
            reverse=True,
        )[:2]
    else:
        phrases = sorted(
            [w.phrase(x) for w in windows], key=lambda p: p.pitch.ripple, reverse=True
        )
    reports = []
    if not phrases:
        return x, reports
    before = score(x)
    for phrase in phrases:
        # Prefer keeping the original articulation when a local pitch edit is sufficient.
        clip = x[phrase.start : phrase.stop]
        local = (
            (f"局所補正{strength:.2f}", smooth_pitch(clip, 48000, strength=strength))
            for strength in (0.32, 0.44, 0.56)
        )
        y, report, best = choose(x, phrase, local, score, before)
        if y is x:
            y, report, best = choose(
                x, phrase, candidates(phrase, synthesize), score, before
            )
        x, before = y, best
        reports.append(report)
    return x, reports
