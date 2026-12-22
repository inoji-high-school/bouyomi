# irodori-cpu 0.2.0

Use [irodori-cpu](https://github.com/nyosegawa/irodori-cpu/tree/v0.2.0) for CPU-only Irodori v5
on Linux x86-64 or arm64 (glibc 2.34+) and Apple silicon (macOS 11+). This includes containers
and Muse VMs. The runtime is Apache-2.0 and the four models are MIT. For Metal, Vulkan,
native Windows, Drama, Irodori v4.1 or ASR use speech.cpp.

## Install and check

Inspect the installer first. It verifies the archive against SHA256SUMS and checks the release
signature when `ssh-keygen` is available. The path below leaves shell startup files unchanged.

```sh
f=$(mktemp) && curl -fsSL -o "$f" https://raw.githubusercontent.com/nyosegawa/irodori-cpu/v0.2.0/install.sh
less "$f"
sh "$f" --version 0.2.0 --no-modify-path
~/.local/bin/irodori-cpu --help
```

Use the full path if the executable is outside PATH. Run `irodori-cpu update --check` to
check for releases. On other POSIX hosts with CMake and C++17, build from source with
`cmake -B build && cmake --build build -j` in the upstream checkout.

## Model choice

| Model                 | Steps      | Voice caption | Q8_0 / F16 file |
| --------------------- | ---------- | ------------- | --------------- |
| `irodori-tts-v5-pdd4` | 4 fixed    | yes           | 1.76 / 2.85 GB  |
| `irodori-tts-v5-pdd2` | 2 fixed    | yes           | 1.76 / 2.85 GB  |
| `irodori-tts-v5-mf`   | 4 default  | no            | 1.65 / 2.73 GB  |
| `irodori-tts-v5`      | 40 default | yes           | 1.66 / 2.75 GB  |

Named models download on first use. Use `irodori-cpu pull MODEL` to fetch ahead of time.
Q8_0 is the default file. Append `:f16` for F16, or give the path of a compatible speech.cpp GGUF.
Get the actual [options](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.0/docs/options.md)
with `irodori-cpu options irodori-tts-v5-pdd4 --json`.

- Choose PDD4 for fast voice design and longer passages. Reserve PDD2 for short lines.
  Only PDD supports `--codec-decoder original|w768-48k|w384-48k`. Omit `--steps` on PDD.
- MF works well for an existing voice. Choose RF for adjustable guidance such as
  `--cfg-scale-tag`. All four accept `--instructions` for style and [v5 tags](irodori.md).
- Use lowercase English tags for delivery and events, even if an older sample shows `[笑い]`.
  Use `[soft breathy giggle]` for a quiet laugh.

## Design and reuse a voice

Try several seeds, save each take separately and let the user pick a voice. With a reference,
omit `--voice-caption`. For a real person's recording, obtain consent first.

```sh
irodori-cpu say irodori-tts-v5-pdd4 --voice none --seed 3 \
  --voice-caption "落ち着いた低めの声。" --instructions "やさしく穏やかに。" \
  --text "[calm, gentle]今日も一日、お疲れさまでした。ゆっくり休んでくださいね。" -o take-3.wav

irodori-cpu voice --model irodori-tts-v5-pdd4 take-3.wav me.voice.gguf
irodori-cpu say irodori-tts-v5-pdd4 --voice me.voice.gguf --codec-decoder w768-48k \
  --text "<whisper>[gentle, breathy]おやすみ、また明日ね。</whisper>" -o line.wav
```

`voice` accepts one or more WAVs totaling up to 120 s, at any rate or channel count. The default
codec source is v5-MF. Specify an already downloaded model to reuse its encoder. Default
loudness is −16 LUFS. Use `--lufs` or `--keep-loudness` for quiet references. The resulting
voice file also works with speech.cpp's Irodori models.

## HTTP, worker and continuation

[HTTP](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.0/docs/serve.md) listens on
`127.0.0.1:8080` by default. Keep it local. Start this in one terminal.

```sh
irodori-cpu serve irodori-tts-v5-pdd4 --add-voice me=me.voice.gguf
```

From another terminal, check `GET /v1/models` for the model and registered voice. Request WAV
explicitly because HTTP defaults to MP3.

```sh
curl -fsS http://127.0.0.1:8080/v1/models
curl -fsS http://127.0.0.1:8080/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"input":"[gentle]おはよう。よく眠れた？","voice":"me","response_format":"wav"}' -o morning.wav
```

- HTTP accepts up to 4,096 input characters including tags and line breaks. Register a voice
  for multiple sentences. It inserts 0.3 s between sentences and 0.7 s between paragraphs.
- HTTP raw `pcm` defaults to **24 kHz**. Set `"sample_rate":48000` for 48 kHz and read
  `X-Sample-Rate`. For SSE set `"stream_format":"sse"` and concatenate decoded
  `speech.audio.delta` audio in order until `speech.audio.done`.
- For a [JSON Lines worker](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.0/docs/worker.md),
  start `irodori-cpu worker irodori-tts-v5-pdd4 --add-voice me=me.voice.gguf`, wait for
  `ready`, then write one JSON object per line. Use `text` here and `input` over HTTP.

```text
{"type":"synthesize","id":"1","text":"[calm, measured narration]今日は晴れです。","voice":"me","seed":1}
```

The worker streams base64 `chunk` records with signed 16-bit little-endian mono PCM at
**48 kHz**. Collect chunks by id and sequence until `end` or `error`. With `--parallel N`,
requests can finish out of order.

To continue speech, supply both the preceding audio and its matching transcript.

| Interface | Previous audio                                                                                            | Transcript                      |
| --------- | --------------------------------------------------------------------------------------------------------- | ------------------------------- |
| `say`     | `--original-audio prev.wav`                                                                               | `--original-text "…"`           |
| `serve`   | `original_audio` as base64 WAV                                                                            | `original_text`                 |
| `worker`  | Send PCM `chunk` records for the same id starting at `seq: 0`, then include `sample_rate` on `synthesize` | `original_text` on `synthesize` |

Trim the previous audio and transcript together so both parts fit the 60 s window. A continuation
can add up to 59 s. For a multi-sentence HTTP request only the first sentence continues the
supplied recording. Use the upstream [read-aloud helper](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.0/skills/irodori-cpu/scripts/read-aloud.py)
for resumable long jobs. Keep the output and its parts directory together.

## CPU tuning and Muse

- `--precision int8` is the default. Try `f32` for comparisons or `bf16` where supported.
  Precision changes can produce different takes at the same seed. AVX2 works. AVX-512 VNNI,
  ARM dot product and i8mm accelerate int8 on supported CPUs.
- Threads default to physical cores capped by visible cgroup quotas, or performance cores on
  macOS. For hidden limits such as 1.5 CPUs on a four-vCPU Muse VM, try `--threads 2`.
- `--low-memory` reduces peak memory at the cost of speed. Keep `--parallel 1` for a single
  interactive request. See [measured CPU results](benchmark.md) for batch throughput.
- On Muse, save voices and outputs under `/home/hatch/` for persistence and run long jobs in
  the foreground so they survive until the work completes.
