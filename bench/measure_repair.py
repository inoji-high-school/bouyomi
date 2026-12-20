"""Compare balanced decoders and save a controlled rebound in a real pause."""

import subprocess
import sys
import wave
from contextlib import closing
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pause_repair import repair_pauses
from speak import RATE, float_samples, worker
from voices import Voice

TEXT = "こんにちは。今日は、どんな一日でしたか。"
SEED = 75275


def compare(folder):
    timings = {"fast-24k": [], "dena-768": []}
    reference = {}
    for run in range(7):
        for decoder in timings if run % 2 else reversed(timings):
            path = folder / f"{decoder}-{run}.wav"
            cmd = [
                ROOT / "bouyomi",
                "--balanced",
                "--decoder",
                decoder,
                "--speed",
                "0.95",
                "--threads",
                "8",
                "--seed",
                str(SEED),
                TEXT,
                "-o",
                path,
            ]
            start = perf_counter()
            subprocess.run(cmd, cwd=ROOT, check=True)
            ms = 1000 * (perf_counter() - start)
            with wave.open(str(path)) as audio:
                assert (
                    audio.getframerate(),
                    audio.getnchannels(),
                    audio.getsampwidth(),
                ) == (RATE, 1, 2)
                pcm = audio.readframes(audio.getnframes())
                assert any(pcm) and len(pcm) == 2 * audio.getnframes()
                assert reference.setdefault(decoder, pcm) == pcm
            if run:
                timings[decoder].append(ms)
    assert reference["fast-24k"] != reference["dena-768"]
    for decoder, times in timings.items():
        print(
            decoder,
            len(reference[decoder]) / (2 * RATE),
            "s",
            times,
            "ms",
            median(times),
            min(times),
            max(times),
        )


def controlled_burst(folder):
    voice = Voice("none")
    with closing(worker(voice, pdd=4, fast=True, threads=8, pack_int8=True)) as engine:
        pcm, error = engine.speak(
            TEXT, voice.name, seed=SEED, speed=0.95, instructions=voice.instructions
        )
        assert not error and engine.rate == RATE
    clean = float_samples(pcm)
    np.testing.assert_array_equal(repair_pauses(clean.copy()), clean)
    start = 160 * 240
    quiet = clean[start - 8 * 240 : start + 24 * 240]
    assert len(quiet) == 32 * 240 and abs(quiet).max() < 0.003, (
        "Expected a quiet pause at 800 ms"
    )
    before = clean.copy()
    before[start : start + 720] += 0.02 * np.sin(
        2 * np.pi * 1000 * np.arange(720) / RATE
    )
    before = np.rint(before * 32768) / 32768
    after = repair_pauses(before.copy())
    np.testing.assert_array_equal(after[: start - 240], before[: start - 240])
    np.testing.assert_array_equal(after[start + 1920 :], before[start + 1920 :])
    peaks = []
    for label, samples in (("before", before), ("after", after)):
        path = folder / f"{label}.wav"
        sf.write(path, samples, RATE, subtype="FLOAT")
        saved, rate = sf.read(path, dtype="float32")
        assert rate == RATE
        np.testing.assert_array_equal(saved, samples)
        bins = saved[start : start + 7 * 240].reshape(7, 240)
        peaks.append(
            10 * np.log10(np.mean(bins.astype(float) ** 2, axis=1).max() + 1e-12)
        )
        print(label, peaks[-1], "dBFS", len(saved), "samples")
    assert peaks[1] <= peaks[0] - 10


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True)
    compare(output)
    controlled_burst(output)
