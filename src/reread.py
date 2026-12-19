"""Recover missing articulation and adjust pauses without changing the script."""

import numpy as np
import parselmouth
from scipy.ndimage import binary_closing

from prosody import RATE, features_with_frequencies, pause_frames, pauses, try_features
from retake import HOP, PITCH_STEP, envelope, measure

LONG_VOICING = 1.4  # seconds
# Calibration recordings: Q1, Q3 and P90 of internal silence.
PAUSE_LOW, PAUSE_TRIGGER, PAUSE_LIMIT = 0.081, 0.213, 0.276
FLAT_SPAN = 5.5  # P10 of the pitch span, in semitones
TYPICAL_SPAN_LOW, TYPICAL_SPAN_HIGH = 6.75, 9.28  # Q1 and Q3
TYPICAL_PITCH = 291.26  # median in Hz
BREATH_HOPS = 25  # 250 ms


def _gap_samples(audio, gain):
    gaps = pause_frames(envelope(audio, gain=gain))
    return sum(end - start for start, end in gaps) * HOP


def _shorter_take_features(take, gain, original_length, before):
    after = _gap_samples(take, gain)
    fraction = after / len(take)
    if after >= before or fraction >= before / original_length:
        return None
    if not PAUSE_LOW <= fraction <= PAUSE_LIMIT:
        return None
    spoken = original_length - before
    if (
        len(take) < 0.8 * original_length
        or not 0.9 * spoken <= len(take) - after <= 1.1 * spoken
    ):
        return None
    pitch, frequencies = features_with_frequencies(take)
    if pitch is None or pitch["hz"] >= 313 or pitch["ripple"] >= 0.5:
        return None
    # For a partial reduction, keep only ordinary conversational delivery.
    if fraction > PAUSE_TRIGGER and (
        pitch["hz"] > TYPICAL_PITCH
        or not TYPICAL_SPAN_LOW <= pitch["span"] <= TYPICAL_SPAN_HIGH
    ):
        return None
    if _longest_run(frequencies)[0] >= LONG_VOICING:
        return None
    return dict(pitch, gap_samples=after)


def shorter_pause_take(original, retry, expressive, *, gain):
    """Keep the chosen audio and its delivery together for later local retakes."""
    before = _gap_samples(original, gain)
    if before <= PAUSE_TRIGGER * len(original):
        return None
    initial = try_features(original)
    if initial is None:
        return None

    take = retry()
    features = _shorter_take_features(take, gain, len(original), before)
    best = (take, retry) if features is not None else None
    span = (features or initial)["span"]
    if span >= FLAT_SPAN and span >= initial["span"] - 1:
        return best

    # Restore movement without driving a quiet line into a higher register.
    alternate = expressive()
    other = _shorter_take_features(alternate, gain, len(original), before)
    if other is None or other["hz"] > TYPICAL_PITCH:
        return best
    if (
        features is not None
        and other["gap_samples"] - features["gap_samples"] >= BREATH_HOPS * HOP
    ):
        return best
    target = max(initial["span"], TYPICAL_SPAN_LOW)
    if abs(other["span"] - target) < abs(span - target):
        return alternate, expressive
    return best


def _longest_voicing(x):
    """Duration and pitch span of the longest uninterrupted voiced stretch."""
    pitch = parselmouth.Sound(x, RATE).to_pitch_cc(
        time_step=PITCH_STEP, pitch_floor=130, pitch_ceiling=550
    )
    return _longest_run(pitch.selected_array["frequency"])


def _longest_run(hz):
    # Ignore pitch tracking gaps of up to 30 ms inside a vowel.
    voiced = hz > 0
    voiced |= binary_closing(voiced, structure=np.ones(7))
    edges = np.flatnonzero(np.diff(np.r_[False, voiced, False])).reshape(-1, 2)
    if not len(edges):
        return 0.0, 0.0
    start, end = max(edges, key=lambda pair: pair[1] - pair[0])
    run = hz[start:end]
    low, high = np.percentile(run[run > 0], [10, 90])
    return (end - start) * PITCH_STEP, 12 * np.log2(high / low)


def _similar_gap(first, second):
    a, b = first
    c, d = second
    return abs(a - c) <= 25 and abs(b - d) <= 25 and abs((b - a) - (d - c)) <= 18


def _preserves_breaths(original, candidate):
    # A recovered consonant can add a short gap. Longer pauses need a match
    # in both directions, even when one side falls just below 250 ms.
    return all(
        any(_similar_gap(gap, other) for other in target)
        for source, target in ((original, candidate), (candidate, original))
        for gap in source
        if gap[1] - gap[0] >= BREATH_HOPS
    )


def lower_high_take(original, retries, high_hz):
    """Keep improving the selected take until the high share is in range."""
    before = try_features(original, high_hz=high_hz)
    if before is None or before["high_share"] <= 0.1:
        return None
    selected = None
    best = before
    for retry in retries:
        take = retry()
        if not 0.9 <= len(take) / len(original) <= 1.1:
            continue
        after, frequencies = features_with_frequencies(take, high_hz=high_hz)
        if (
            after is None
            or after["high_share"] >= best["high_share"]
            or after["ripple"] > best["ripple"]
            or abs(12 * np.log2(after["hz"] / before["hz"])) > 2
            or not 0.5 <= np.mean(take**2) / np.mean(original**2) <= 2
            or not _preserves_breaths(pauses(original), pauses(take))
            or _longest_run(frequencies)[0] >= LONG_VOICING
        ):
            continue
        selected = take, retry
        best = after
        if best["high_share"] <= 0.1:
            break
    return selected


def restore_articulation(x, retry):
    """Try one more detailed render when consonant breaks may have disappeared."""
    if len(x) < LONG_VOICING * RATE:
        return x, None
    duration, span = _longest_voicing(x)
    if duration < LONG_VOICING or span < 3:
        return x, None

    take = retry()
    label = f"連続した有声区間 {duration:.2f}秒"
    keep = f"{label}、初回を維持"
    if not 0.9 <= len(take) / len(x) <= 1.1:
        return x, keep
    shorter, _ = _longest_voicing(take)
    if shorter >= LONG_VOICING or shorter > 0.8 * duration:
        return x, keep
    if not _preserves_breaths(pauses(x), pauses(take)):
        return x, keep
    if not 0.5 <= np.mean(take**2) / np.mean(x**2) <= 2:
        return x, keep
    a, b = measure(x), measure(take)
    if (
        a is None
        or b is None
        or abs(a.median - b.median) > 2
        or not 0.7 <= b.voiced / a.voiced <= 1.3
    ):
        return x, keep
    return take, f"{label}→{shorter:.2f}秒、読み直しを採用"


def same_pauses(original, candidate):
    if len(original) != len(candidate):
        return False
    return all(_similar_gap(a, b) for a, b in zip(original, candidate, strict=True))
