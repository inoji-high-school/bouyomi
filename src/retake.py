"""Replace at most one pause-bounded phrase per 48 kHz utterance."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import parselmouth
from scipy import ndimage

from harmonics import harmonicity

PITCH_STEP = 0.005
HOP = 480  # 10 ms. One Irodori latent frame spans four hops.
QUIET = 0.006
CONTEXT = 6  # codec frames retained for alignment and fades
SEEDS = (500, 42523, 39412)


@dataclass(frozen=True)
class Pitch:
    ripple: float
    median: float
    harmonicity: float
    voiced: int


def measure(x, *, minimum=40):
    return measure_with_frequencies(x, minimum=minimum)[0]


def measure_with_frequencies(x, *, minimum=40, hnr=None, above_hz=None):
    sound = parselmouth.Sound(x, 48000)
    pitch = sound.to_pitch_cc(time_step=PITCH_STEP, pitch_floor=130, pitch_ceiling=550)
    h = harmonicity(sound) if hnr is None else hnr
    t = pitch.xs()
    hz = pitch.selected_array["frequency"]
    harm = np.interp(t, h.xs(), h.values[0])
    # Don't score jumps at the edges of voiced sounds or across breaths.
    mid = ndimage.binary_erosion((hz > 0) & (harm > 0), iterations=2)
    if above_hz is not None:
        mid &= hz > above_hz
    if mid.sum() < minimum:
        return None, hz
    st = np.interp(t, t[hz > 0], 12 * np.log2(hz[hz > 0]))
    residual = np.abs(st - ndimage.gaussian_filter1d(st, 4))
    summary = Pitch(
        np.percentile(residual[mid], 90),
        np.median(st[mid]),
        np.median(harm[mid]),
        mid.sum(),
    )
    return summary, hz


def envelope(x, *, gain=None):
    frames = x[: len(x) // HOP * HOP].reshape(-1, HOP)
    if gain is None:
        power = np.square(frames)
    else:
        # Only overwrite the scaled copy. A rejected retake keeps the input PCM.
        power = frames * gain
        np.square(power, out=power)
    return np.sqrt(np.mean(power, axis=1))


@dataclass(frozen=True)
class Phrase:
    start: int
    stop: int
    first: int
    end: int
    pitch: Pitch


def detect_phrases(x, *, include_short):
    quiet = envelope(x) < QUIET
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    pauses = [(int(a), int(b)) for a, b in edges.reshape(-1, 2) if b - a >= 12]
    for (left, a), (b, right) in pairwise(pauses):
        if not 15 <= b - a <= 155:
            continue
        if not include_short and (
            b - a < 60 or (~quiet[:left]).sum() < 12 or (~quiet[right:]).sum() < 12
        ):
            continue
        start = (a - min((a - left) // 2, 20)) * HOP
        stop = (b + min((right - b) // 2, 20)) * HOP
        short = b - a < 60
        p = measure(x[start:stop], minimum=10 if short else 40)
        if (
            p is None
            or p.ripple < (0.8 if short else 0.55)
            or p.voiced < 0.4 * (b - a) * 2
        ):
            continue
        # Keep generated noise within the available latent frames near the end.
        first = (a - 1) // 4
        yield Phrase(start, stop, first, min(first + 39, (b + 6) // 4), p)


def detect(x):
    return max(
        detect_phrases(x, include_short=False),
        key=lambda p: p.pitch.ripple,
        default=None,
    )


def acceptable(original, candidate, pitch):
    a, b = envelope(original), envelope(candidate)
    if max(*b[:2], *b[-2:]) >= QUIET:
        return None
    if not 0.5 <= np.mean(b**2) / np.mean(a**2) <= 2:
        return None
    if not np.corrcoef(np.sqrt(a), np.sqrt(b))[0, 1] >= 0.55:
        return None
    q = measure(candidate)
    if (
        q
        and q.ripple <= 0.80 * pitch.ripple
        and abs(q.median - pitch.median) <= 2
        and q.harmonicity >= pitch.harmonicity
        and 0.7 <= q.voiced / pitch.voiced <= 1.3
    ):
        return q
    return None


def retake_phrase(x, synthesize):
    phrase = detect(x)
    if phrase is None:
        return x, "対象なし"
    start, stop = phrase.start, phrase.stop
    label = f"{start / 48000:.2f}〜{stop / 48000:.2f}秒"
    offset = max(0, phrase.first - CONTEXT) * 4 * HOP
    for seed in SEEDS:
        pcm = synthesize(
            retake_from=phrase.first,
            retake_to=phrase.end,
            retake_context=CONTEXT,
            retake_seed=seed,
        )
        clip = pcm[start - offset : stop - offset]
        if len(clip) != stop - start:
            raise RuntimeError("リテイクの音声区間が不足しています。")
        p = acceptable(x[start:stop], clip, phrase.pitch)
        if p is None:
            continue
        y = splice(x, start, clip)
        return (
            y,
            f"{label} seed={seed} 揺れ {phrase.pitch.ripple:.3f}→{p.ripple:.3f}半音",
        )
    return x, f"{label} {len(SEEDS)}候補を見送り"


def splice(x, start, clip):
    stop = start + len(clip)
    weight = np.ones(len(clip), dtype=np.float32)
    weight[: 2 * HOP] = np.sin(np.linspace(0, np.pi / 2, 2 * HOP)) ** 2
    weight[-2 * HOP :] = weight[: 2 * HOP][::-1]
    y = x.copy()
    y[start:stop] = (1 - weight) * x[start:stop] + weight * clip
    return y
