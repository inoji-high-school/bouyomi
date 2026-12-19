"""Convert a verified DeNA PDD checkpoint with the v5 RF teacher as GGUF template."""

import hashlib
from pathlib import Path

import gguf
import numpy as np
from safetensors import safe_open


def key(name):
    s = name.removeprefix("dit.")
    if s.startswith("cond."):
        return f"cond_module.{2 * int(s[-1])}.weight"
    if s == "out_norm":
        return s + ".weight"
    if not s.startswith("blk."):
        return s
    _, idx, k = s.split(".", 2)
    pre = f"blocks.{idx}."
    if "_ada." in k:
        layer, role, part = k.split(".", 2)
        layer = {"attn_ada": "attention_adaln", "ffn_ada": "mlp_adaln"}[layer]
        return (
            pre + layer + "." + role + "_" + ("down.weight" if part == "down" else part)
        )
    if k.startswith("ffn_"):
        return (
            pre
            + "mlp."
            + {"ffn_gate": "w1", "ffn_up": "w3", "ffn_down": "w2"}[k]
            + ".weight"
        )
    k = (
        k.replace("attn_gate", "gate")
        .replace("attn_", "w")
        .replace("caption", "voice")
        .replace("prefix", "latent")
    )
    return pre + "attention." + k + ".weight"


STEPS_BY_SHA256 = {
    "d4743f3fd21c94ac15458dd920a7ba5c62a19f872676c2a886f3f2539fcb05e7": 2,
    "d012100123a4ac959a6911d3137a015a8dffd00d639e0e6050193442f96a6ddd": 4,
}


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def convert(base, pdd, dest, precision):
    if (
        sha256(base)
        != "b7e32a22df96c0de6c720b8f1fefcb44e4f4f2660e8e55d1ca310e703ac6cda7"
    ):
        raise ValueError(f"unexpected model {base}")
    steps = STEPS_BY_SHA256.get(sha256(pdd))
    if steps is None:
        raise ValueError(f"unexpected model {pdd}")
    r = gguf.GGUFReader(base)
    overrides = {
        "general.name": f"DeNA Irodori v5 Small PDD-{steps} {precision}",
        "irodori-tts.flow": "pdd",
        "irodori-tts.sampler.default_steps": steps,
    }
    w = gguf.GGUFWriter(dest, r.fields["general.architecture"].contents())
    for name, f in r.fields.items():
        if name == "general.architecture" or name.startswith("GGUF."):
            continue
        sub = f.types[-1] if f.types[0] == gguf.GGUFValueType.ARRAY else None
        w.add_key_value(
            name, overrides.get(name, f.contents()), f.types[0], sub_type=sub
        )
    with safe_open(pdd, framework="np") as weights:
        for t in r.tensors:
            if not t.name.startswith("dit."):
                w.add_tensor(t.name, t.data, raw_dtype=t.tensor_type)
                continue
            a = weights.get_tensor(key(t.name))
            shape = list(t.shape[::-1])
            if t.name.startswith("dit.out_proj."):
                shape[0] *= steps
            if list(a.shape) != shape:
                raise ValueError((t.name, shape, a.shape))
            if precision == "q8" and t.tensor_type == gguf.GGMLQuantizationType.Q8_0:
                w.add_tensor(
                    t.name, gguf.quantize(a, t.tensor_type), raw_dtype=t.tensor_type
                )
            else:
                w.add_tensor(t.name, a)
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    out = gguf.GGUFReader(dest)
    for a, b in zip(r.tensors, out.tensors, strict=True):
        if a.name != b.name or (
            not a.name.startswith("dit.") and not np.array_equal(a.data, b.data)
        ):
            raise ValueError(a.name)
    print(dest, len(out.tensors), dest.stat().st_size)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("base", "pdd", "dest"):
        p.add_argument(arg, type=Path)
    p.add_argument("--precision", choices=["q8", "f32"], default="q8")
    args = p.parse_args()
    if args.dest.exists():
        p.error("destination already exists")
    convert(**vars(args))
