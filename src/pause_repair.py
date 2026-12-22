"""Repair isolated rebounds in mono 48 kHz worker output."""

import numpy as np

BIN = 240  # 5 ms


def trim_bounds(samples):
    frames = samples[: len(samples) // 480 * 480].reshape(-1, 480)
    active = np.flatnonzero(np.mean(frames**2, axis=1) > 10 ** (-48 / 10))
    if not active.size:
        raise RuntimeError("発声部分が見つかりません。")
    return slice(max(0, active[0] - 7) * 480, (active[-1] + 11) * 480)


def levels(samples):
    bins = samples[: len(samples) // BIN * BIN].reshape(-1, BIN)
    return 10 * np.log10(np.mean(bins**2, axis=1, dtype=np.float64) + 1e-12)


def repair_pauses(samples, *, trim=False):
    """Keep the original timing even if the last active frame disappears."""
    bounds = trim_bounds(samples) if trim else slice(None)
    db = levels(samples)
    # Match irodori-cpu v0.2.1 synthesizer.cpp, including the relaxed tail gap.
    candidates = np.flatnonzero(np.diff(db) >= 7) + 1
    resume = 8
    for j in candidates:
        if j < resume or j + 24 > len(db):
            continue
        top = db[j : j + 3].max()
        if not -46 <= top <= -29 or db[j] < top - 5:
            continue
        if (
            db[j - 2 : j].max() > -47
            or db[j + 6 : j + 12].max() > -51
            or db[j + 4 : j + 6].max() > top - 9
        ):
            continue
        if j + 40 < len(db) and db[j - 8 : j].max() > -48:
            continue
        frame = j // 8 * 8
        if j - frame > 2 and db[frame:j].max() > -42:
            continue
        src = frame + 16
        end = src + (16 if j + 3 >= frame + 8 else 8)
        if end > len(db) or db[src:end].max() > -49:
            continue

        # Include a quiet lead-in for the 5 ms fade into the borrowed waveform.
        if db[src - 1] > -49 or db[src : src + 7].max() > top - 10:
            continue
        donor = samples[(src - 1) * BIN : (src + 8) * BIN]
        target = samples[(j - 1) * BIN : (j + 8) * BIN]
        i = np.arange(-BIN, 8 * BIN)
        weight = np.minimum(1, np.minimum((i + BIN) / BIN, (8 * BIN - i) / (2 * BIN)))
        replacement = target + weight * (donor - target)
        if levels(replacement)[1:8].max() > top - 10:
            continue
        target[:] = replacement
        resume = j + 12
    return samples[bounds]
