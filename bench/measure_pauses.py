"""自分の録音から「あの」「えっと」の前後の間を10ミリ秒単位で測る。"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from filler_pauses import measure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("-o", type=Path, required=True)
    args = parser.parse_args()
    try:
        samples = measure(args.files)
        print({k: len(v) for k, v in samples.items()})
        if not any(len(v) >= 3 for v in samples.values()):
            parser.error("同じ言葉の同じ側で3件以上の間が必要です。")
        with args.o.open("x", encoding="utf-8") as f:
            json.dump(samples, f, ensure_ascii=False)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
