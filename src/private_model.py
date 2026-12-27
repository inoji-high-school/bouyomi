"""Install a private model from an authenticated GitHub release."""

import gzip
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download(repository, tag, name, directory):
    subprocess.run(
        [
            "gh",
            "release",
            "download",
            tag,
            "--repo",
            repository,
            "--pattern",
            name,
            "--dir",
            str(directory),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return directory / name


def prepare(root, source):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+@[\w][\w.-]*", source, re.ASCII):
        raise ValueError("モデルの取得先は OWNER/REPO@TAG で指定してください。")
    repository, tag = source.split("@")
    folder = root / "models"
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        directory = Path(tmp)
        receipt = download(repository, tag, "SHA256SUMS", directory)
        spec = receipt.read_text().strip()
        pair = re.fullmatch(
            r"([0-9a-f]{64})  ([\w][\w.-]*)/([\w-]+\.gguf)\n([0-9a-f]{64})  prosody\.json",
            spec,
            re.ASCII,
        )
        if pair:
            from phrase_lift import load_predictor

            checksum, base_tag, name, weights = pair.groups()
            profile = download(repository, tag, "prosody.json", directory)
            if digest(profile) != weights:
                raise ValueError("抑揚モデルの SHA-256 が一致しません。")
            load_predictor(profile)
            model = fetch_model(folder, directory, repository, base_tag, checksum, name)
            target = folder / f"pdd2-{digest(receipt)}.gguf"
            staged = directory / target.name
            staged.hardlink_to(model)
            profile.replace(target.with_suffix(".json"))
            staged.replace(target)
            return target
        plain = re.fullmatch(r"([0-9a-f]{64})  pdd2/([\w-]+\.gguf)", spec, re.ASCII)
        if plain:
            checksum, name = plain.groups()
            model = fetch_model(folder, directory, repository, tag, checksum, name)
            target = folder / f"pdd2-{checksum}-plain.gguf"
            if not target.is_file() or not target.samefile(model):
                staged = directory / target.name
                staged.hardlink_to(model)
                staged.replace(target)
            return target
        match = re.fullmatch(r"([0-9a-f]{64})  ([\w-]+\.gguf)", spec)
        if not match:
            raise ValueError("SHA256SUMS の形式を確認してください。")
        return fetch_model(folder, directory, repository, tag, *match.groups())


def fetch_model(folder, directory, repository, tag, checksum, name):
    target = folder / f"{checksum}.gguf"
    if target.is_file() and digest(target) == checksum:
        return target
    archive = download(repository, tag, name + ".gz", directory)
    staged = directory / name
    with gzip.open(archive) as data, staged.open("xb") as file:
        shutil.copyfileobj(data, file, 1024 * 1024)
    if digest(staged) != checksum:
        raise ValueError("取得したモデルの SHA-256 が一致しません。")
    staged.replace(target)
    return target


def activate(root, model):
    folder = root / "models"
    link = folder / "default-rf.gguf"
    if link.exists() and not link.is_symlink():
        raise ValueError(f"既存ファイルを上書きできません。{link}")
    if model == "off":
        link.unlink(missing_ok=True)
        return
    target = Path(model)
    if target.parent != folder or not target.is_file():
        raise ValueError("モデルが見つかりません。")
    with TemporaryDirectory(dir=folder) as tmp:
        new = Path(tmp) / link.name
        new.symlink_to(target.name)
        new.replace(link)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    try:
        if sys.argv[1] == "prepare":
            print(prepare(root, sys.argv[2]))
        elif sys.argv[1] == "activate":
            activate(root, sys.argv[2])
    except (
        OSError,
        EOFError,
        TypeError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        sys.exit(f"モデルを切り替えられませんでした。{exc}")
