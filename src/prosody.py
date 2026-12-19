"""Shared pitch and pause measurements for rendering and offline comparisons."""

import numpy as np
from scipy.ndimage import binary_closing

from retake import QUIET, envelope, measure_with_frequencies

RATE = 48000


def pauses(x):
    return pause_frames(envelope(x))


def pause_frames(levels):
    # Ignore brief sounds between quiet frames within one breath.
    quiet = binary_closing(levels < QUIET, structure=np.ones(11), border_value=1)
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    return [
        [int(a), int(b)]
        for a, b in edges.reshape(-1, 2)
        if a and b < len(quiet) and b - a >= 18
    ]


def try_features(x, *, high_hz=None, hnr=None):
    values, _ = features_with_frequencies(x, high_hz=high_hz, hnr=hnr)
    return values


def features_with_frequencies(x, *, high_hz=None, hnr=None):
    pitch, f = measure_with_frequencies(x, hnr=hnr)
    if pitch is None:
        return None, f
    voiced = f[f > 0]
    lo, hi = np.percentile(voiced, [10, 90])
    values = {
        "p90_hz": float(hi),
        "hz": float(np.exp2(pitch.median / 12)),
        "span": float(12 * np.log2(hi / lo)),
        "ripple": float(pitch.ripple),
        "seconds": len(x) / RATE,
    }
    if high_hz is not None:
        values["high_share"] = float(np.mean(voiced > high_hz))
    return values, f


def features(x):
    values = try_features(x)
    if values is None:
        raise ValueError("有声音が短すぎます")
    return values


def delivery_distance(row, target):
    hz, width = target
    return abs(12 * np.log2(row["hz"] / hz)) + abs(row["span"] - width)


def ac_profile(audio):
    import parselmouth

    pitch = parselmouth.Sound(audio, RATE).to_pitch_ac(
        time_step=0.005, pitch_floor=130, pitch_ceiling=550
    )
    hz = pitch.selected_array["frequency"]
    voiced = hz[hz > 0]
    if len(voiced) < 40:
        return None
    lo, hi = np.percentile(voiced, [10, 90])
    # Split voiced frames only, so moving a pause cannot shift every later bin.
    contour = [np.median(part) for part in np.array_split(voiced, 5)]
    times = pitch.xs()[hz > 0]
    ending = np.median(voiced[times > times[-1] - 0.140])
    return float(12 * np.log2(hi / lo)), np.array([*contour, ending])
