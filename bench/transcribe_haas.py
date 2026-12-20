"""録音素材や保存済みの短いWAVを、必要なら話者を指定して書き起こす。"""

import argparse
import json
import sys
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from haas import recognize


def clip(path: str) -> Path:
    source = Path(path)
    try:
        info = sf.info(source)
    except (OSError, RuntimeError) as exc:
        raise argparse.ArgumentTypeError(f"音声を読めません。{path}") from exc
    if info.format not in {"WAV", "WAVEX"} or not 0 < info.duration <= 30:
        raise argparse.ArgumentTypeError(f"30秒以内のWAVを指定してください。{path}")
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speaker", type=clip, help="対象の人だけが話す0.5〜30秒のWAV")
    parser.add_argument("files", nargs="+", type=clip)
    args = parser.parse_args()
    if args.speaker and sf.info(args.speaker).duration < 0.5:
        parser.error("話者の見本は0.5秒以上必要です。")
    if args.speaker:
        print(
            "話者指定でも別人の発言を含むことがあります。本人の判定には使えません。",
            file=sys.stderr,
        )
    for path in args.files:
        try:
            text = recognize(path, speaker=args.speaker)
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        print(
            json.dumps({"file": str(path), "text": text}, ensure_ascii=False),
            flush=True,
        )


if __name__ == "__main__":
    main()
