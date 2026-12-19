"""Install both pinned PDD checkpoints, leaving existing files untouched."""

from pathlib import Path
from tempfile import TemporaryDirectory

from model_download import download
from pdd import convert, sha256

TEACHER = "sakasegawa/Irodori-TTS-v5-Small-GGUF/resolve/2ee8d8a2446038ea34ef09d55f5c0ad51251af33/Irodori-TTS-1.3B-v5-Q8_0.gguf"
REVISIONS = {
    4: "a18e2a2f21398e3b870af86110804d551a6d216c",
    2: "13233a00063cfd5fd7b8252fcc9a489771fba70e",
}
OUTPUTS = {
    4: "0cdf1d090f1c520b266dbacc48ff3511b3afbf75a63b9414941dc5b241136c9f",
    2: "48e07fe3fa82b165881df0aa7d27a40692f59d1245465cb87b03aedfaebbaa33",
}


def install():
    folder = Path(__file__).resolve().parents[1] / "models"
    folder.mkdir(exist_ok=True)
    pending = []
    for steps in REVISIONS:
        target = folder / f"pdd{steps}.gguf"
        if target.is_symlink() or target.exists():
            if target.is_symlink() or sha256(target) != OUTPUTS[steps]:
                raise ValueError(
                    f"既存のモデルが想定と異なります。別の場所に移してください。{target}"
                )
        else:
            pending.append((steps, target))
    if not pending:
        return
    with TemporaryDirectory(dir=folder) as tmp:
        base = Path(tmp) / "teacher.gguf"
        print("PDD 変換用の共通モデルを取得します。", flush=True)
        download(f"https://huggingface.co/{TEACHER}", base)
        for steps, target in pending:
            print(f"PDD {steps}ステップ版を取得して変換します。", flush=True)
            with TemporaryDirectory(dir=tmp) as work:
                pdd = Path(work) / "model.safetensors"
                result = Path(work) / target.name
                download(
                    f"https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-{steps}step/resolve/{REVISIONS[steps]}/model.safetensors",
                    pdd,
                )
                convert(base, pdd, result, "q8")
                if sha256(result) != OUTPUTS[steps]:
                    raise ValueError("PDD モデルの SHA-256 が一致しません。")
                target.hardlink_to(result)


if __name__ == "__main__":
    install()
