# Drama-3-Japanese (drama3ja)

A 35B mixture-of-experts model (3B active per token), a Japanese fine-tune of Fish Audio Drama 3:
[Aratako/Drama-3-Japanese](https://huggingface.co/Aratako/Drama-3-Japanese). speech.cpp runs the
GGUF builds from
[StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf).
Output: 16-bit mono, 44.1 kHz. The StudioYebisu card's "s2-pro" and "non-commercial only" lines
contradict upstream. Check the [model license](https://huggingface.co/Aratako/Drama-3-Japanese/blob/main/LICENSE) before distribution.

## Download

Into a folder outside any repository; keep the `.gguf.json` sidecar beside the `.gguf`:

```bash
mkdir -p ~/Models/drama-3-japanese && cd ~/Models/drama-3-japanese
B=https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/resolve/main
curl -fL -C - --retry 5 -O "$B/Drama-35B-A3B-Japanese-v3-Q4_K.gguf" \
  -O "$B/Drama-35B-A3B-Japanese-v3-Q4_K.gguf.json" -O "$B/SHA256SUMS.txt" -O "$B/LICENSE"
grep -E 'Q4_K\.gguf(\.json)?$' SHA256SUMS.txt | shasum -a 256 -c -   # Linux: sha256sum -c -
```

Windows: `Get-FileHash -Algorithm SHA256 <file>` (or `certutil -hashfile <file> SHA256` if
`Get-FileHash` is unavailable in the shell) against `SHA256SUMS.txt`. The sums come from the
same repository: they catch broken downloads, not a tampered repository. `Q4_K` needs about
21 GiB of GPU or unified memory (Macs with 32 GB+, GPUs with 24 GB+ free); the `Q5_K` file needs
about 27 GiB.

## Text

Set `M` to the path of the downloaded Japanese GGUF. The built-in `drama-3` name selects the Fish Audio base model.

- Caption: a bracketed Japanese description at the very start, with `--voice none`. A caption of
  many traits may come out differently per seed.
- Inline tags in brackets steer delivery from where they stand; use only
  [drama3ja-tags.md](drama3ja-tags.md). Voice changes (whisper, laugh) take effect readily; large
  emotion shifts follow the words more than the tag.
- Treat this checkpoint as **single-speaker Japanese**. The general `drama-3` runtime also
  supports speaker switches, but the [Japanese model card](https://huggingface.co/Aratako/Drama-3-Japanese)
  describes single-speaker training. For dialogue, render each speaker separately.
- Options: `seed`, `temperature` (1), `top_p` (0.9), `top_k` (30), `max_seconds` (47.6 per chunk;
  CLI exit code 3 when hit). `instructions`, `speed`, `seconds`, and `repetition_penalty` are
  refused.

## Voice files

`speech voice "$M" take.wav --transcript "<exact words>" name.voice.gguf`. The transcript must be
the words spoken, without caption or tags. On Windows PowerShell 5.1, invoke `speech.exe` through
a UTF-8 process API (such as Node's `execFileSync`) so Japanese `--transcript` strings are not
mangled. For this checkpoint use up to three clips of the same speaker, with a matching
`--transcript` for each. The first request in a voice processes its recordings (about 1–1.6 s
to first audio). Later requests reuse them
(about 0.3 s on M4 Pro, 0.09–0.21 s on RTX 5090); keep references short (6–15 s). For casting,
chunking, and auditing multi-line whispered ASMR tracks, see [asmr.md](asmr.md).

## Smaller machines: small-IQ3_XXS

`Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf` (9.8 GB, sums in `SMALL_SHA256SUMS.txt`; also keep
`Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf.json` beside it, though it is not listed in
`SMALL_SHA256SUMS.txt`) is a different model: 36 of 40 layers keep 100 of 256 experts, distilled,
then 3-bit. It uses 9.5 GiB at the same speed as `Q4_K` but cut off more takes in the benchmark
(3 vs 1 of 15). Prefer `Q4_K` when it fits.

Official speech.cpp refuses it (`general.file_type ... is 23`). `drama3-small-speechcpp.patch`
from the same repository (see `LICENSE-SPEECH-CPP` and `NOTICE`; adds IQ3_XXS, per-layer expert
counts, and an opt-in pause clamp) applies to v0.11.4. Read the patch, then build (CMake 3.20+,
a C++17 compiler):

```bash
git clone --depth 1 --branch v0.11.4 https://github.com/nyosegawa/speech.cpp && cd speech.cpp
git submodule update --init --recursive --depth 1
git apply /path/to/drama3-small-speechcpp.patch
cmake -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --config Release -j --target speech-cli
./build/speech --version     # Windows (MSVC): .\build\Release\speech.exe --version; IQ3 file only
```

Linux/Windows GPUs: add `-DGGML_VULKAN=ON` (needs the Vulkan SDK). The repository's
`drama3-speechcpp-fast.patch` targets CUDA on v0.11.2 and is not covered here.
