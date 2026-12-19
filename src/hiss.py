"""Attenuate only high frequencies in the quiet spaces between utterances."""

import numpy as np
import soundfile as sf
from scipy.ndimage import maximum_filter1d, uniform_filter1d
from scipy.signal import firwin, oaconvolve

RATE = 48000
HIGH = firwin(193, 7350, fs=RATE, pass_zero=False)
GUARD = RATE // 20
FADE = RATE // 50
FULL = 10 ** (-60 / 20)
BYPASS = 10 ** (-48 / 20)


def quiet_only(x):
    # Protect even brief consonants and leave a margin around audible speech.
    peak = maximum_filter1d(np.abs(x), 2 * GUARD + 1)
    amount = np.clip((BYPASS - peak) / (BYPASS - FULL), 0, 1)
    amount = np.clip(uniform_filter1d(amount, FADE + 1), 0, 1)
    y = x - 0.5 * amount * oaconvolve(x, HIGH, mode="same")
    return np.where(peak >= BYPASS, x, y)


def reduce_hiss(source, dest):
    info = sf.info(source)
    if info.samplerate != RATE or info.channels != 1 or not info.frames:
        raise ValueError("雑音を抑えるには48 kHzのモノラル音声が必要です。")
    with (
        sf.SoundFile(source) as track,
        sf.SoundFile(dest, "x", RATE, 1, subtype=info.subtype) as out,
    ):
        for start in range(0, info.frames, RATE * 4):
            end = min(start + RATE * 4, info.frames)
            left = max(0, start - GUARD - FADE)
            right = min(info.frames, end + GUARD + FADE)
            track.seek(left)
            y = quiet_only(track.read(right - left))[start - left : end - left]
            if not np.isfinite(y).all() or np.max(np.abs(y)) > 1:
                raise ValueError("雑音処理後の音量が範囲外です。")
            if info.subtype == "PCM_16":
                y = np.rint(y * 32768) / 32768
            out.write(y)
