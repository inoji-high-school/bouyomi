"""Inspect ordered reference clips locally, without editing the recordings."""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal
from source_audio import RATE

CODEC_HOP = 1920
MAX_FRAMES = 3000


def _levels(x):
    """10 ms RMS in dBFS, advancing 5 ms at a time."""
    hop = RATE // 200
    windows = x[: len(x) // hop * hop].reshape(-1, hop)
    power = np.mean(windows**2, axis=1)
    return 10 * np.log10(np.maximum((power[1:] + power[:-1]) / 2, 1e-14))


def thumps(audio):
    """Times to inspect, not confirmed microphone strikes or cut points."""
    if len(audio) < RATE // 4:
        return []

    def band(low, high):
        sos = signal.butter(4, (low, high), "bandpass", fs=RATE, output="sos")
        return _levels(signal.sosfiltfilt(sos, audio))

    bass = band(25, 115)
    floor = max(np.percentile(bass, 95) + 16, np.percentile(_levels(audio), 95) - 18)
    peaks, _ = signal.find_peaks(bass, height=floor, distance=20)
    if not len(peaks):
        return []
    voice = band(160, 1000)
    air = band(1400, 6000)
    hits = []
    for i in peaks:
        if i < 25 or i + 25 >= len(bass):
            continue
        top = bass[i]
        if top - voice[i] < 10 or top - air[i] < 20:
            continue
        before, after = bass[i - 25 : i - 8], bass[i + 9 : i + 26]
        if top - max(np.percentile(before, 90), np.percentile(after, 90)) < 15:
            continue
        # The contiguous portion within 6 dB of the peak must end within 60 ms.
        left = np.flatnonzero(bass[i - 13 : i] <= top - 6)
        right = np.flatnonzero(bass[i + 1 : i + 14] <= top - 6)
        if len(left) and len(right) and 13 - left[-1] + right[0] <= 12:
            hits.append(int(i + 1) / 200)
    return hits


def inspect_clips(paths):
    clips = []
    for index, path in enumerate(paths, 1):
        info = sf.info(path)
        if (
            info.samplerate != RATE
            or info.channels != 1
            or info.format not in ("WAV", "WAVEX")
        ):
            raise ValueError(f"{index}本目は48 kHzのモノラルWAVを指定してください。")
        if info.frames < RATE:
            raise ValueError(f"{index}本目は1秒以上の発話を指定してください。")
        frames = (info.frames + CODEC_HOP - 1) // CODEC_HOP
        clips.append({"index": index, "samples": info.frames, "frames": frames})
    total = sum(c["frames"] for c in clips)
    if not 0 < total <= MAX_FRAMES:
        raise ValueError(f"合計{total}フレームです。1〜{MAX_FRAMES}に収めてください。")
    for clip, path in zip(clips, paths, strict=True):
        audio, _ = sf.read(path, dtype="float32")
        if not np.isfinite(audio).all():
            raise ValueError(f"{clip['index']}本目に有限でない値があります。")
        clip["thumps"] = thumps(audio)
    return {
        "seconds": sum(c["samples"] for c in clips) / RATE,
        "frames": total,
        "clips": clips,
    }


def main():
    parser = argparse.ArgumentParser(
        description="声の見本の長さと低い衝撃音の候補を確認します。"
    )
    parser.add_argument("clips", nargs="+", type=Path, help="登録順の48 kHzモノラルWAV")
    parser.add_argument(
        "--compare", type=Path, help="候補を含む発話を外して試す新規フォルダ"
    )
    args = parser.parse_args()
    try:
        report = inspect_clips(args.clips)
    except (ValueError, sf.LibsndfileError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if args.compare is None:
        return
    kept = [
        path
        for path, clip in zip(args.clips, report["clips"], strict=True)
        if not clip["thumps"]
    ]
    if not kept or len(kept) == len(args.clips):
        parser.error("発話を除いた比較ができません。登録ファイルは作りません。")
    try:
        args.compare.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError:
        parser.error("比較先が既にあります。新しいフォルダ名を指定してください。")
    binary = Path(__file__).resolve().parents[1] / "bin/irodori-cpu"
    subprocess.run(
        [
            binary,
            "voice",
            "--lufs",
            "-16",
            *(p.resolve() for p in kept),
            (args.compare / "voice.gguf").resolve(),
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
