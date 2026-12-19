"""Conservative pitch and spectrum matching on the assembled 48 kHz reading."""

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import parselmouth
from scipy import ndimage, signal

from retake import HOP, envelope, splice
from stability import smooth_pitch

RATE = 48000
BANDS = np.geomspace(140, 9000, 37)
# 90th percentile of local peaks in the six reference recordings.
PEAK_THRESHOLD = 0.57


def spectrum(x):
    frequencies, power = signal.welch(x, fs=RATE, nperseg=4096)
    energy = np.sum(power[(frequencies > 140) & (frequencies < 9000)])
    if not np.isfinite(energy) or energy <= 0:
        raise ValueError("比較できる音声成分がありません。")
    levels = 10 * np.log10(
        np.maximum(1e-11, np.interp(BANDS, frequencies, power / energy))
    )
    return ndimage.gaussian_filter1d(levels, 2.0)


def match_tone(x, reference):
    change = np.clip((reference - spectrum(x)) * 0.5, -2, 2)
    change *= np.interp(BANDS, [140, 300, 6300, 9000], [0, 1, 1, 0])
    # Odd symmetric FIR, centred convolution. Keep the timestamps.
    kernel = signal.firwin2(
        513, np.r_[0, BANDS, RATE // 2], np.r_[1, 10 ** (change / 20), 1], fs=RATE
    )
    y = signal.oaconvolve(x, kernel.astype("float32"), mode="same")
    y *= np.sqrt(np.mean(x * x) / np.mean(y * y))
    return y


@dataclass(frozen=True)
class Contour:
    voiced: np.ndarray
    semitones: np.ndarray
    peak: float


def contour(x):
    y = signal.resample_poly(x, 1, 4)
    # Praat filtered AC, attenuation 0.03 at 800 Hz, applied only to the detector.
    sigma = 12000 * np.sqrt(-2 * np.log(0.03)) / (2 * np.pi * 800)
    filtered = ndimage.gaussian_filter1d(y, sigma)
    ac = parselmouth.Sound(filtered, 12000).to_pitch_ac(
        time_step=0.005,
        pitch_floor=100,
        pitch_ceiling=800,
        voicing_threshold=0.50,
        silence_threshold=0.09,
        octave_cost=0.055,
    )
    cc = parselmouth.Sound(y, 12000).to_pitch_cc(
        time_step=0.005, pitch_floor=130, pitch_ceiling=550
    )
    a = ac.selected_array["frequency"]
    c = np.interp(ac.xs(), cc.xs(), cc.selected_array["frequency"])
    st = 12 * np.log2(np.maximum(a, 1))
    voiced = (a > 0) & (c > 0) & (abs(st - 12 * np.log2(np.maximum(c, 1))) < 1)
    residual = np.zeros_like(st)
    indices = np.flatnonzero(voiced)
    for run in np.split(indices, np.where(np.diff(indices) != 1)[0] + 1):
        if len(run) < 9:
            voiced[run] = False
            continue
        residual[run] = abs(
            st[run] - ndimage.gaussian_filter1d(st[run], 4, mode="nearest")
        )
        voiced[run[:2]] = False
        voiced[run[-2:]] = False
    # A 160 ms window captures sustained fluctuations rather than one bad pitch estimate.
    power = ndimage.uniform_filter1d(residual.clip(0, 2) ** 2 * voiced, 32)
    return Contour(voiced, st, math.sqrt(max(0, power.max())))


def repair(x):
    quiet = envelope(x) < 0.005
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    pauses = [(a, b) for a, b in edges.reshape(-1, 2) if b - a >= 9]
    result = x.copy()
    edits = []
    for (left, a), (b, right) in pairwise(pauses):
        if not 21 <= b - a <= 250:
            continue
        start = (a - min(10, (a - left) // 2)) * HOP
        stop = (b + min(10, (right - b) // 2)) * HOP
        original = x[start:stop]
        before = contour(original)
        if before.peak <= PEAK_THRESHOLD:
            continue
        for strength in (0.32, 0.44, 0.56):
            candidate = smooth_pitch(original, RATE, strength=strength)
            after = contour(candidate)
            joint = before.voiced & after.voiced
            if (
                after.peak > 0.8 * before.peak
                or joint.sum() < 0.9 * max(before.voiced.sum(), after.voiced.sum())
                or np.percentile(
                    abs(after.semitones[joint] - before.semitones[joint]), 95
                )
                >= 0.8
                or not np.corrcoef(envelope(original), envelope(candidate))[0, 1] > 0.96
            ):
                continue
            result[start:stop] = splice(original, 0, candidate)
            edits.append(
                f"{start / RATE:.2f}〜{stop / RATE:.2f}秒 {before.peak:.3f}→{after.peak:.3f}半音"
            )
            break
    return result, edits


def improves(baseline, candidate):
    old = np.asarray(baseline["windows"])
    new = np.asarray(candidate["windows"])
    if old.shape != new.shape or baseline["seconds"] != candidate["seconds"]:
        raise ValueError("仕上げの前後で音声の長さが違います。")
    return (
        new.mean() > old.mean()
        and new.min() >= old.min()
        and (new > old).sum() > len(old) / 2
    )


def finish(x, path, baseline, speaker, write):
    import sys

    from similarity import read_audio

    reference = np.median([spectrum(read_audio(f)) for f in speaker.files], axis=0)
    stable, edits = repair(x)
    for message in edits:
        print(f"局所補正の候補  {message}", file=sys.stderr)
    options = [("音色と揺れ" if edits else "音色", match_tone(stable, reference))]
    if edits:
        options.append(("揺れのみ", stable))
    for name, y in options:
        candidate = path.with_name("candidate.wav")
        write(candidate, y)
        if np.max(abs(read_audio(candidate))) >= 32767 / 32768:
            print(f"{name}  振幅の上限に達したため見送り", file=sys.stderr)
            continue
        trial = speaker.score_file(candidate)
        accepted = improves(baseline, trial)
        print(
            f"{name}  全編 {baseline['similarity']:.5f}→{trial['similarity']:.5f} "
            f"{'採用' if accepted else '見送り'}",
            file=sys.stderr,
        )
        if accepted:
            return candidate, trial
    return path, baseline
