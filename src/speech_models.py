"""Resolve the model and decoder before starting a worker or encoding a voice."""

import os
import subprocess
import sys
from pathlib import Path
from typing import TypeGuard


def default_model(root):
    staged = os.environ.get("BOUYOMI_SETUP_RF")
    if staged == "off":
        return None
    path = Path(staged) if staged else root / "models/default-rf.gguf"
    if staged or path.is_symlink() or path.is_file():
        return path.resolve(strict=True)
    return None


def is_private_pdd(model: Path | None) -> TypeGuard[Path]:
    return model is not None and model.name.startswith("pdd2-")


def uses_fast_decoder(steps, decoder):
    return decoder == "fast-24k" or (decoder is None and steps is not None)


def resolve(root, steps=4, decoder=None):
    folder = root / "models"
    if steps not in (None, 2, 4):
        raise ValueError("PDD は2または4ステップです。")
    if uses_fast_decoder(steps, decoder):
        variant = "mf" if steps is None else f"pdd{steps}"
        local = folder / f"{variant}.gguf"
        model = str(local) if steps and local.is_file() else pull(root, variant)
        return model, ["--codec-decoder", "fast-24k"]
    if steps is not None:
        assert decoder is not None
        model = folder / f"pdd{steps}.gguf"
        sidecar = folder / f"{decoder}.gguf"
        if model.is_file() and sidecar.is_file():
            return str(model), ["--decoder", str(sidecar)]
        width = decoder.removeprefix("dena-")
        return pull(root, f"pdd{steps}"), ["--codec-decoder", f"w{width}-48k"]

    model = pull(root, "mf")
    if decoder is None:
        return model, []
    sidecar = folder / f"{decoder}.gguf"
    if not sidecar.is_file():
        print(f"MF 用の {decoder} をダウンロードして変換します。", file=sys.stderr)
        try:
            subprocess.run(
                [
                    "uv",
                    "run",
                    "--no-project",
                    "--python",
                    "3.14",
                    "--with",
                    "numpy==2.5.5",
                    "--with",
                    "gguf==0.19.0",
                    "--with",
                    "safetensors==0.8.0",
                    "python",
                    root / "patches/decoder.py",
                    decoder.removeprefix("dena-"),
                ],
                stdin=subprocess.DEVNULL,
                stdout=sys.stderr,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(
                f"{decoder} を準備できませんでした。uv とネット接続、空き容量を確認するか、--decoder を外してください。"
            ) from exc
    return model, ["--decoder", str(sidecar)]


def pull(root, variant):
    try:
        result = subprocess.run(
            [
                root / "bin/irodori-cpu",
                "pull",
                "irodori-tts-v5" if variant == "rf" else f"irodori-tts-v5-{variant}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        hint = (
            " 追加取得を避けるには --turbo --pdd 4 で読み上げられます。"
            if variant == "pdd2"
            else ""
        )
        raise RuntimeError(
            f"{variant.upper()} のモデルを取得できませんでした。ネット接続と空き容量を確認して、同じコマンドをもう一度実行してください。{hint}"
        ) from exc
    return result.stdout.strip()


if __name__ == "__main__":
    try:
        print(resolve(Path(__file__).resolve().parents[1])[0])
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
