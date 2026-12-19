"""Read back a batch of local audio files using the Mac's MLX Whisper installation."""

import json
import sys

import mlx_whisper
from huggingface_hub import snapshot_download


def main():
    model = snapshot_download(
        "mlx-community/whisper-large-v3-turbo", local_files_only=True
    )
    paths = json.load(sys.stdin)
    words = "--words" in sys.argv[1:]
    results = []
    for p in paths:
        result = mlx_whisper.transcribe(
            p,
            path_or_hf_repo=model,
            language="ja",
            temperature=0,
            condition_on_previous_text=False,
            verbose=None,
            word_timestamps=words,
        )
        if words:
            results.append(
                [
                    [w["end"], w["word"]]
                    for segment in result["segments"]
                    for w in segment["words"]
                ]
            )
        else:
            results.append(result["text"])
    json.dump(results, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
