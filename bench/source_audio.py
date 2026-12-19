"""Prepare a private copy of each source and locate single-speaker intervals."""

import hashlib
import json
import platform
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

import soundfile as sf

RATE = 48000
FORMATS = {
    ".wav",
    ".flac",
    ".mp3",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".mp4",
    ".mkv",
    ".webm",
}
VERSION = "0.18.1"
RELEASES = {
    ("Darwin", "arm64"): (
        "macos-arm64-metal",
        "e423969b88718ee1b9cf63ed29e7fea4f69eb45fbf93d53aca0fd60eba660f96",
        "libspeech.4.dylib",
    ),
    ("Linux", "x86_64"): (
        "linux-x64-cpu",
        "47bf6dcc0fce2e5f8943b97f279d3f672eec37d04445ba0a7440b48826f9f9f4",
        "libspeech.so.4",
    ),
}


class EvaluationChanged(RuntimeError):
    """A new worker must reload the evaluation conditions before retrying."""


def snapshot(folder):
    result = []
    for p in sorted(folder.iterdir()):
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in FORMATS:
            stat = p.stat()
            result.append((p, stat.st_size, stat.st_mtime_ns))
    return result


def speech_binary():
    target = (platform.system(), platform.machine())
    if target not in RELEASES:
        raise ValueError(
            "話者の判別には Apple Silicon または Linux x86_64 が必要です。"
        )
    tag, digest, library = RELEASES[target]
    root = Path(__file__).resolve().parents[1] / "bin"
    folder = root / f"speech-{VERSION}-{tag}"
    if not folder.exists():
        root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            archive = Path(tmp) / "speech.zip"
            url = f"https://github.com/nyosegawa/speech.cpp/releases/download/v{VERSION}/speech-{VERSION}-{tag}.zip"
            subprocess.run(
                [
                    "curl",
                    "--fail",
                    "--location",
                    "--max-time",
                    "180",
                    "-o",
                    archive,
                    url,
                ],
                check=True,
            )
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                raise ValueError("speech.cpp の SHA-256 が一致しません。")
            stage = Path(tmp) / "release"
            with ZipFile(archive) as package:
                for name in ("speech", library):
                    package.extract(name, stage)
            (stage / "speech").chmod(0o755)
            stage.rename(folder)
    return folder / "speech"


@dataclass(frozen=True)
class Preparation:
    diarize: bool = False
    denoise: bool = False
    limit: int | None = None
    adaptive: bool = False

    @property
    def key(self):
        mode = ("diarize-" + VERSION if self.diarize else "solo") + (
            "-mild" if self.denoise else "-raw"
        )

        if self.adaptive:
            mode += "-adaptive"
        return mode if self.limit is None else f"{mode}-limit-{self.limit}"


def decode(source, destination, denoise):
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        source,
        "-ac",
        "1",
        "-ar",
        str(RATE),
    ]
    if denoise:
        # afftdn has a 25 ms delay at 48 kHz. Flush the tail before trimming the delay.
        command += [
            "-af",
            "aformat=sample_rates=48000:channel_layouts=mono,apad=pad_len=1200,afftdn=nr=6:nf=-50,atrim=start_sample=1200",
        ]
    subprocess.run([*command, "-f", "f32le", destination], check=True)


def dominant_intervals(segments, intervals):
    """Only keep phrases with speech and no overlap with any other speaker."""
    totals = Counter()
    for segment in segments:
        totals[segment["speaker"]] += segment["end"] - segment["start"]
    if not totals:
        return
    dominant = totals.most_common(1)[0][0]
    yield from single_speaker_intervals(segments, intervals, dominant)


def single_speaker_intervals(segments, intervals, speaker=None):
    cursor = 0
    for start, end in intervals:
        while cursor < len(segments) and segments[cursor]["end"] <= start / RATE:
            cursor += 1
        found = False
        expected = speaker
        for i in range(cursor, len(segments)):
            segment = segments[i]
            if segment["start"] >= end / RATE:
                break
            if segment["end"] <= start / RATE:
                continue
            if expected is None:
                expected = segment["speaker"]
            if segment["speaker"] != expected:
                found = False
                break
            found = True
        if found:
            yield start, end


def diarize(audio, intervals, folder, *, dominant_only=True):
    wav = folder / "speech.wav"
    sf.write(wav, audio, RATE, subtype="PCM_16")
    result = subprocess.run(
        [
            speech_binary(),
            "diarize",
            "nemotron-3-diarization",
            "--format",
            "json",
            "--device",
            "cpu",
            wav,
        ],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    select = dominant_intervals if dominant_only else single_speaker_intervals
    return select(
        sorted(json.loads(result.stdout)["segments"], key=lambda s: s["start"]),
        intervals,
    )


if __name__ == "__main__":
    import sys

    print(len(snapshot(Path(sys.argv[1]))))
