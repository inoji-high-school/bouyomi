import numpy as np

from retake import HOP


def tone(depth=0, pitch=270):
    t = np.arange(48000) / 48000
    f = pitch * 2 ** (depth * np.sin(2 * np.pi * 15 * t) / 12)
    return (0.15 * np.sin((2 * np.pi / 48000) * np.cumsum(f))).astype("float32")


def sentence(middle):
    pause = np.zeros(36 * HOP, dtype="float32")
    return np.concatenate([tone(), pause, middle, pause, tone()])
