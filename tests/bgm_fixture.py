from pathlib import Path

import numpy as np
import soundfile as sf


def mix(x):
    sr = 48000
    t = np.arange(len(x)) / sr
    # 120 bpm arpeggio with a bass line and a pulsed kick
    note = np.floor(t * 4).astype(int)
    hz = 440 * 2 ** (
        (
            np.array([60, 64, 67, 72, 69, 72, 76, 72, 65, 69, 72, 77, 67, 71, 74, 79])[
                note % 16
            ]
            - 69
        )
        / 12
    )
    phase = np.cumsum(hz) * (2 * np.pi / sr)
    m = (np.sin(phase) + 0.32 * np.sin(phase * 2) + 0.14 * np.sin(phase * 3)) * np.exp(
        -9 * (t % 0.25)
    )
    bass = 440 * 2 ** ((np.array([36, 33, 41, 43])[note // 4 % 4] - 69) / 12)
    m += 0.72 * np.sin(np.cumsum(bass) * 2 * np.pi / sr)
    r = t % 0.5
    m += np.sin(2 * np.pi * (50 * r + 4 * (1 - np.exp(-36 * r)))) * np.exp(-17 * r)
    return (x + 0.06 * m).astype("float32")


if __name__ == "__main__":
    import sys

    dry, target = map(Path, sys.argv[1:])
    x, sr = sf.read(dry, dtype="float32")
    if sr != 48000 or x.ndim != 1 or not np.max(abs(x)):
        raise ValueError("Expected nonempty mono speech at 48 kHz")
    x = x / np.max(abs(x)) * 0.65
    with target.open("xb") as output:
        sf.write(output, mix(np.tile(np.r_[x, np.zeros(24000)], 4)), sr, format="WAV")
