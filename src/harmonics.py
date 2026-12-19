"""Compare periodic and noisy energy at the same times before and after a correction."""

import numpy as np
import parselmouth
from numpy.lib.stride_tricks import sliding_window_view

WINDOW_MS = 120
MAX_LOCAL_DB = 3
MIN_NOISE_INCREASE = 0.001
HNR_STEP = 0.005


def harmonicity(sound):
    return sound.to_harmonicity_cc(
        time_step=HNR_STEP, minimum_pitch=120, periods_per_window=3.5
    )


def harmonicity_loss(source, adjusted, rate=48000):
    """Pair frames before taking medians. A moved voiced edge is not a noise burst."""
    before, after = (
        harmonicity(parselmouth.Sound(x, rate)) for x in (source, adjusted)
    )
    return track_loss(before, after)


def track_loss(before, after):
    a, b = before.values[0], after.values[0]
    n = round(WINDOW_MS / (1000 * HNR_STEP))
    if len(a) < n:
        return None
    valid = sliding_window_view(a > 0, n).all(axis=1)
    if not valid.any():
        return None
    # Compare the same voiced frames. Treat Praat's -200 silence marker as
    # loss down to 0 dB. A large dB difference between two nearly periodic
    # signals can still mean a negligible change in the noise fraction.
    a, b = np.maximum(a, 0), np.maximum(b, 0)
    loss = a - b
    added = np.maximum(1 / (1 + 10 ** (b / 10)) - 1 / (1 + 10 ** (a / 10)), 0)
    local = np.median(sliding_window_view(loss, n)[valid], axis=1)
    increases = sliding_window_view(added, n)[valid].mean(axis=1)
    measurable = increases > MIN_NOISE_INCREASE
    worst = int(
        np.argmax(np.where(measurable, local, -np.inf) if measurable.any() else local)
    )
    index = np.flatnonzero(valid)[worst]
    return {
        "start_ms": round(1000 * (float(before.xs()[index]) - HNR_STEP / 2)),
        "local_db": float(local[worst]),
        "local_increase": float(increases[worst]),
        "overall_db": float(np.median(loss[a > 0])),
        "overall_increase": float(added[a > 0].mean()),
    }


def degraded(loss, *, local_only=False):
    return (
        loss["local_db"] > MAX_LOCAL_DB and loss["local_increase"] > MIN_NOISE_INCREASE
    ) or (
        not local_only
        and loss["overall_db"] > 1
        and loss["overall_increase"] > MIN_NOISE_INCREASE
    )
