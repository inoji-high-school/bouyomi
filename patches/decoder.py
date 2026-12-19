"""Install a separate 48 kHz DeNA decoder for the patched irodori-cpu worker."""

import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

import gguf
import numpy as np
from model_download import download
from safetensors.numpy import load_file

REPO = "dena-ai/Semantic-DACVAE-Japanese-32dim-Distilled-Decoder"
REVISION = "6f0939ff6f9b87319d0d813390e1b08f8cdf64b1"
WEIGHTS = {
    384: "34bd29b01a67569952a1726b25d77bdc1575dd5c235c22763074f935f316d912",
    768: "92759e9fa37aa76af53c8c7d7c0267279af1edf7a513bef1258d45a17414dfa0",
}


OUTPUTS = {
    768: "76a491466362065e4f6f5174dabb4aff7765e79bf1e30f68f94db8d74756dce3",
    384: "f873e1a3a8719f40c6418a873bf7c7c33223c80831da7f79208bf9fb815384e6",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def decoder(path, width):
    if sha(path) != WEIGHTS[width]:
        raise ValueError("Expected a verified DeNA 48 kHz checkpoint")
    src = load_file(path)
    dst = {}

    def conv(key, name, up=False):
        axes = (2, 1, 0) if up else (2, 0, 1)
        dst[name + ".weight"] = np.ascontiguousarray(
            src.pop(key + ".weight").transpose(axes), dtype=np.float32
        )
        dst[name + ".bias"] = src.pop(key + ".bias").astype(np.float32)

    def snake(key, name):
        alpha = src.pop(key + ".alpha").reshape(-1).astype(np.float32)
        dst[name + ".alpha"] = alpha
        dst[name + ".inv_alpha"] = 1 / (alpha + 1e-9)

    conv("projection", "in_proj")
    conv("intro", "conv_in")
    for i in range(4):
        b = f"blocks.{i}."
        c = f"blk.{i}."
        snake(b + "0", c + "snake")
        conv(b + "1", c + "up", True)
        for j in range(3):
            r = b + f"{j + 2}.layers."
            d = c + f"res.{j}."
            for k in range(2):
                snake(r + str(k * 2), d + f"snake{k + 1}")
                conv(r + str(k * 2 + 1), d + f"conv{k + 1}")
    snake("post.0", "out_snake")
    conv("post.1", "conv_out")
    if src:
        raise ValueError("Unexpected checkpoint keys")
    return {"codec.dec." + k: v for k, v in dst.items()}


def convert(weights, width, dest):
    tensors = decoder(weights, width)
    writer = gguf.GGUFWriter(dest, "irodori-tts")
    writer.add_uint32("speech.sample_rate", 48000)
    writer.add_uint32("irodori-tts.latent_dim", 32)
    writer.add_uint32("irodori-tts.codec.hop_length", 1920)
    writer.add_array("irodori-tts.codec.decoder_rates", [12, 10, 8, 2])
    for name, value in tensors.items():
        writer.add_tensor(name, value)
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    out = gguf.GGUFReader(dest)
    if len(out.tensors) != len(tensors) or any(
        not np.array_equal(tensors[t.name], t.data) for t in out.tensors
    ):
        raise ValueError("decoder verification failed")


def install(width):
    folder = Path(__file__).resolve().parents[1] / "models"
    folder.mkdir(exist_ok=True)
    dest = folder / f"dena-{width}.gguf"
    if dest.exists() or dest.is_symlink():
        if dest.is_symlink() or sha(dest) != OUTPUTS[width]:
            raise ValueError(
                f"既存のファイルが期待する版と異なります。別の場所に移してください。{dest}"
            )
        print(dest)
        return
    with TemporaryDirectory(dir=folder) as tmp:
        weights = Path(tmp) / "model.safetensors"
        url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/w{width}-48k/model.safetensors"
        download(url, weights)
        result = Path(tmp) / dest.name
        convert(weights, width, result)
        if sha(result) != OUTPUTS[width]:
            raise ValueError("変換したデコーダーの SHA-256 が一致しません。")
        dest.hardlink_to(result)
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("width", type=int, choices=tuple(WEIGHTS))
    install(parser.parse_args().width)
