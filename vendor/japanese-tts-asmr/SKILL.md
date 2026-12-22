---
name: japanese-tts-asmr
description: Generate Japanese speech, character lines, whispered ASMR tracks and WAV files locally with speech.cpp or irodori-cpu, plus bundled Node.js scripts for take QA (tail cut-offs, clipping, Haas-ja-v1.5 SFX leak screening), UTF-8 safe batch synthesis with auto-retry and v5 continuation, seamless ASMR timeline mastering, and voice file creation. Use for Drama-3-Japanese, Irodori-TTS v5 (RF, MF, PDD4, PDD2) or v4.1, voice design and reference files, native tags, streaming, long-form narration, whispered ASMR, and fixing cut-off or drifting audio.
---

# Japanese TTS & ASMR locally

For a **live E-chan performance**, follow the [asmr skill](https://github.com/shino369/echan/blob/main/skills/asmr/SKILL.md)
when installed. Its `say --wait` controls playback, the bubble and the avatar. For a **WAV,
batch of lines, whispered ASMR master, or local API**, use the native tools and bundled scripts
below. They work independently of E-chan.

## Bundled scripts (Node.js ≥ 24, zero runtime deps)

| Script                                                   | Purpose                                                                                                                                              | Example                                                                                                                      |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| [`scripts/audit-take.mjs`](scripts/audit-take.mjs)       | Check WAV clipping, silence, Irodori 50 ms `-35 dB` tail cut-offs, and `haas-ja-v1.5` ASR word coverage or non-verbal SFX leaks (`--nonverbal`)      | `node scripts/audit-take.mjs takes/ --asr haas-ja-v1.5 --nonverbal`                                                          |
| [`scripts/batch-tts.mjs`](scripts/batch-tts.mjs)         | UTF-8 safe JSON manifest synthesis via `speech serve` HTTP or `speech tts`, with automatic QA retry and Irodori v5 continuation auto-trimming        | `node scripts/batch-tts.mjs examples/whisper-asmr.json --out-dir work/takes --server http://127.0.0.1:8199`                  |
| [`scripts/assemble-asmr.mjs`](scripts/assemble-asmr.mjs) | Assemble takes into a seamless 48 kHz WAV master with cosine fades, raised-cosine crossfades, soft-knee limiting, and timestamped timeline JSON      | `node scripts/assemble-asmr.mjs examples/timeline.json --out work/master.wav --timeline work/timeline.json`                  |
| [`scripts/make-voice.mjs`](scripts/make-voice.mjs)       | UTF-8 safe `speech voice` wrapper with Haas/Drama duration validation, `--auto-transcript` via `haas-ja-v1.5`, and `ffmpeg` silence span suggestions | `node scripts/make-voice.mjs --model "./models/Drama-3-Japanese-Q4_K.gguf" --out echan.voice.gguf --auto-transcript ref.wav` |

The batch tool retries incomplete synthesis even with `--no-audit`. Only complete takes can
replace an accepted WAV or feed a continuation. Use a positive integer for `--max-bytes`,
1–2147483647 for `--timeout-ms` and a positive, finite `continuation_max_sec` in the manifest.
Keep both assembly outputs separate from each other, the manifest and the input clips.
The voice builder creates missing output directories.

## Choose a runtime and model

- [speech.cpp](https://github.com/nyosegawa/speech.cpp) runs on Metal, Vulkan or CPU. Use
  **0.20.0+** for `haas-ja-v1.5` ASR, **0.19.0+** for PDD, 0.16.0+ for v5-MF, 0.15.0+ for v5 RF
  and 0.11.3+ for v4.1 or Drama. Prefer 0.18.2+ for v5 continuation fixes. Check `speech --version`
  and `speech info MODEL`.
- [irodori-cpu 0.2.0](references/irodori-cpu.md) runs the four v5 models on Linux x86-64,
  Linux arm64 and Apple silicon using just the CPU. It supports WAV, HTTP and JSON Lines.
  Check `irodori-cpu options MODEL --json` before changing model options.

| Need                                             | Model                             | What to set                                                                            |
| ------------------------------------------------ | --------------------------------- | -------------------------------------------------------------------------------------- |
| Fast expressive reading, including voice design  | `irodori-tts-v5-pdd4`             | Fixed 4 steps. Try `--codec-decoder w768-48k` for speed.                               |
| Short, latency-sensitive lines                   | `irodori-tts-v5-pdd2`             | Fixed 2 steps. Long continuations can slur.                                            |
| Fine control over guidance or long continuations | `irodori-tts-v5`                  | 40 steps by default. Try `--steps 16` for drafts.                                      |
| Fast v5 with a reference or random voice         | `irodori-tts-v5-mf`               | 4 steps by default. Omit `--voice-caption`.                                            |
| Emoji control on speech.cpp                      | `irodori-tts-mf` or `irodori-tts` | v4.1 MF or RF. Use one sentence per request.                                           |
| Japanese acting and close-mic whispers           | Drama-3-Japanese Q4_K GGUF        | Use the [local file path](references/drama3ja.md) with speech.cpp. Allow about 21 GiB. |

The v5 Q8_0 files are 1.65–1.76 GB each. See [benchmarks](references/benchmark.md) for
memory, first audio, character error rates and throughput. RTFx measures audio seconds per
compute second. A value above 1 leaves room for playback, but a long first sentence can still
delay the first sound. Audition the intended voice and style before committing to a model.

Irodori v5 Small, MF, [PDD4](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-4step),
[PDD2](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-2step) and v4.1 Small use MIT
terms. v4 Large uses Gemma terms. Check the [Fish Audio Community License](https://huggingface.co/Aratako/Drama-3-Japanese/blob/main/LICENSE)
for Drama-3-Japanese.

## Install

### `speech.cpp` (macOS Metal, Windows/Linux Vulkan, CPU)

Download the installer, read it, then run it (verifies release `SHA256SUMS`; `--no-modify-path`
leaves shell startup files alone):

```bash
f=$(mktemp) && curl -fsSL -o "$f" https://raw.githubusercontent.com/nyosegawa/speech.cpp/main/install.sh
less "$f"                       # read it before running
sh "$f" --no-modify-path
~/.local/bin/speech --version && ~/.local/bin/speech devices
```

Windows (PowerShell), instead of piping directly into `iex`:

```powershell
$f = Join-Path $env:TEMP "speech-install-$(Get-Random).ps1"
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/nyosegawa/speech.cpp/main/install.ps1 -OutFile $f
Get-Content $f                  # read it before running
powershell -ExecutionPolicy Bypass -File $f -NoModifyPath
$speech = Join-Path $env:LOCALAPPDATA "Programs\speech.cpp\current\speech.exe"
& $speech --version; & $speech devices
```

If a workspace policy blocks `Invoke-WebRequest` or `powershell`, fetch
`speech-<version>-windows-x64-vulkan.zip` and `SHA256SUMS` from GitHub Releases with `curl.exe`,
verify the SHA-256, and unpack into `%LOCALAPPDATA%\Programs\speech.cpp\<version>\`.

Below, `speech` means the installed executable. If it is outside PATH, use `~/.local/bin/speech`
or `& $speech` in PowerShell. Irodori models download by name on first use. For the Japanese Drama fine-tune follow
[references/drama3ja.md](references/drama3ja.md).

### `irodori-cpu` (Linux or Apple silicon)

```sh
f=$(mktemp) && curl -fsSL -o "$f" https://raw.githubusercontent.com/nyosegawa/irodori-cpu/main/install.sh
less "$f"                       # read it before running
sh "$f" --no-modify-path
~/.local/bin/irodori-cpu --help
```

These examples target irodori-cpu 0.2.0 on Linux x86-64 or arm64 with glibc 2.34+, or macOS 11+ on Apple silicon.
See [CPU setup, options and examples](references/irodori-cpu.md).

## Speak once

Choose one example. Run it in the output directory and choose a fresh output name for each take.

```bash
# Fast v5 with a designed voice (speech.cpp 0.19.0+)
speech tts irodori-tts-v5-pdd4 --voice none --seed 1 -o whisper.wav \
  --voice-caption "落ち着いた大人の女性の声。" --codec-decoder w768-48k \
  "<whisper>[gentle, breathy]ねえ、[soft inhale]<slow>目を閉じて。</slow></whisper>"

# Irodori v5 (speech.cpp 0.15.0+): separate voice_caption & instructions, English [tags] and <whisper>
speech tts irodori-tts-v5 --voice none --seed 1 -o out.wav \
  --voice-caption "若い女の子の、甘くてかわいいアニメ声。" \
  --instructions "近い距離感で、やわらかく話している。" \
  "<whisper>[gentle, breathy]ねえ…耳、こっちに貸して。</whisper>"

# CPU-only v5-MF with a random voice. Use a voice file below for a recurring speaker.
irodori-cpu say irodori-tts-v5-mf --voice none --precision int8 --seed 1 \
  --instructions "明るく親しげな話し方" \
  --text "[cheerful, animated]おはよう！今日もよろしくね。" -o out.wav

# Irodori v4.1: single --instructions caption, emoji in the text
speech tts irodori-tts-mf --voice none --seed 1 -o out.wav \
  --instructions "若い女の子の、甘くてかわいいアニメ声。近い距離感で、やわらかく話している。" "👂ねえ…耳、こっちに貸して。"

# Drama: caption as the first bracket, Japanese inline tags ($M = path of the .gguf)
speech tts "$M" --voice none --seed 1 -o out.wav \
  "[若い女の子の、甘くてかわいいアニメ声。近い距離感で、やわらかく話している。][耳元で][囁き]ねえ、耳、こっちに貸して。"
```

### Choose tags for the actual input

| Where you send the line                      | Whisper example                                                                    |
| -------------------------------------------- | ---------------------------------------------------------------------------------- |
| Raw Irodori v5, including MF and PDD         | `<whisper>[gentle, breathy]ねえ、[soft inhale]<slow>目を閉じて。</slow></whisper>` |
| E-chan `say` with v5 and its default tag map | `[囁き][gentle, breathy]ねえ、[soft inhale]<slow>目を閉じて。</slow>`              |
| Raw Drama-3-Japanese                         | `[耳元で][囁き]ねえ、[息を吸う音][ゆっくりと]目を閉じて。`                         |
| Raw Irodori v4.1                             | `👂ねえ、目を閉じて。`                                                             |

E-chan converts the leading `[囁き]` in row 2 into the paired scope in row 1. Raw v5 may read
Japanese brackets aloud. Give it lowercase English delivery tags like `[gentle, breathy]` and
place sounds exactly once where they belong. See [v5 scopes and v4.1 emoji](references/irodori.md),
[Drama tags by effect](references/drama3ja-tags.md) and [worked ASMR lines](references/asmr.md).

- `--seed` repeats a take on the same device and precision. Keep text quoted; text starting with `-`
  goes after `--`.
- Write English loanwords and numbers the way they should sound (カナ, 漢数字) when pronunciation
  matters.

## Fix one voice (voice file)

With `--voice none`, the voice can change between seeds and independent requests. For a recurring
character, generate candidates with seeds 1–6 and let the user pick one. Replace `take-4.wav`
with the selected recording and use the commands for your engine.

```bash
# Irodori on speech.cpp. Reuse the same model as in the PDD4 example.
speech voice irodori-tts-v5-pdd4 take-4.wav echan-irodori.voice.gguf
speech tts irodori-tts-v5-pdd4 --add-voice echan=echan-irodori.voice.gguf --voice echan \
  -o line.wav "[gentle]今日もがんばったね。"

# Alternatively, make an Irodori voice file on CPU.
irodori-cpu voice take-4.wav me.voice.gguf

# Drama needs the words spoken in the chosen take.
speech voice "$M" take-4.wav --transcript "<exact spoken words>" echan.voice.gguf
```

- A reference-based Irodori voice file works across v4.1 and all v5 variants. Both runtimes
  can use it with v5. Drama voice files need a matching Drama codec.
- Omit `--voice-caption` with a reference. Use `--instructions` to steer Irodori's delivery.
  For v5-MF, design a voice with v5 RF or PDD first, then reuse the voice file on v5-MF.
- **Drama needs exact reference words**: split a recording at pauses
  (`ffmpeg -i in.wav -af silencedetect=noise=-35dB:d=0.35 -f null -`), transcribe parts with
  `speech asr haas-ja-v1.5` (0.20.0+, Japanese `verbatim` default) or `speech asr qwen3-asr-1.7b`,
  and keep a clean 10–15 s span. On Windows PowerShell 5.1, invoke
  `speech voice` via a UTF-8 API (such as Node's `execFileSync`) so Japanese `--transcript` strings
  are not mangled.
- Recordings of a real person require their consent.

## Long text, continuation, and cut-off takes

- **Drama**: send one sentence per request (cut at `。！？`, then `、` past ~80 chars; sentences
  with 3+ commas can still cut off on every seed until split into 1–2 clause requests), reusing the
  same voice file.
- **Irodori v5 (`speech.cpp`)** allows 60 s per pass and 1,024 tokens including previous text.
  Close `<whisper>…</whisper>` at each sentence end so streaming can begin after the first
  sentence. Later pieces automatically continue it. For separate requests that
  continue prior speech, pass `--original-audio prev.wav --original-text "<exact prev text>"`
  (server: `original_audio` base64 WAV + `original_text`).
- **Irodori v5 (`irodori-cpu` 0.2.0)** supports the same continuation flags on `say`.
  Keep the audio excerpt and transcript aligned. For long scripts, use a fixed voice and the
  [worker or server](references/irodori-cpu.md). PDD4 and RF handle long continuations better than PDD2.
- **Irodori v4.1**: max 30 s / 256 tokens per request; `irodori-tts-mf` can slur past ~18 s
  (~100 chars) of one sentence. Very short whispered lines (~10 chars) can drift or append a short
  hallucinated word — combine to ~15+ chars or verify with ASR.
- **Automated take QA**:
  - Reject and retry up to twice with another seed when duration `< 0.3 s` or rate exceeds ~8–9
    weighted chars/s after removing tags and punctuation (complete takes run ~2–5; whispers ~1.5–4).
  - **Irodori v5 cut-ending check**: v5 occasionally stops mid-word (18 of 120 takes vs 0 of 80 on
    v4.1), and ASR often hallucinates the missing tail. Flag and retry any Irodori take whose last
    complete 50 ms frame RMS is within **35 dB** of its loudest 50 ms frame (do not apply to Drama,
    which often ends while sounding).
  - **ASR check**: for Japanese takes, `speech asr haas-ja-v1.5 out.wav` (**speech.cpp 0.20.0+**,
    0.68 GB, Apache 2.0, `verbatim` default) is faster, uses ~half the extra VRAM, halves false
    rejects on clean Japanese speech, and transcribes pure whispers much more accurately than
    `qwen3-asr-0.6b`. On older `speech.cpp` builds or multilingual audio, `speech asr qwen3-asr-0.6b
out.wav` catches dropped words and flagged 14/18 cut v5 endings (vs 5/18 for
    `cohere-transcribe-2.0`, which has fewer false alarms on clean speech). Treat ASR as a coarse
    filter on soft whispers and audit final takes by ear.

## Whispered ASMR

Full workflow (whisper casting, script rules, per-line QA, native-rate splicing, and cover video
visualizer): [references/asmr.md](references/asmr.md). Key rules:

- Cast a **whispered reference** (6–12 s of unambiguous words). With that voice file,
  drop the caption and repeat the delivery on each independent line. Use `[耳元で][囁き]`
  for Drama or `<whisper>[gentle, breathy]…</whisper>` for v5. Add `[吐息]` or
  `[soft breathy giggle]` only where that engine should produce the sound.
- For **Irodori v5 hypnotic voice and wet/lip ASMR sounds**, use warm half-whispers
  (`<soft>[soothing half-whisper, hypnotic, dreamy]<slow>…</slow></soft>`) for trance pacing and
  isolate pure unvoiced `<whisper>` follow-up lines in a separate `<whisper>`-only pass so they do
  not drift back to voiced speech. For wet ear-licking/chupa, use `<soft>[intimate, breathy]` (not
  `<whisper>`) anchored with `[wet mouth and tongue sounds]んっ……` plus compound wet tags
  (`[wet licking and sucking sounds]`, `[wet sucking and slurping sounds]`), and never end a line
  on a bare wet sound tag; see [references/asmr.md](references/asmr.md).
- Spell ambiguous kanji in hiragana (`労って` → `ねぎらって`) and split sentences with 3+ commas if
  seeds cut off at the same clause.
- Keep `speech serve --add-voice` warm, save each accepted line as its own WAV, audit by ear, then
  splice at native rate (48 kHz Irodori, 44.1 kHz Drama) with 10–20 ms edge fades and varied
  silences (0.45–2.0 s).

## Serve, worker, and stream

```bash
speech serve irodori-tts-v5-pdd4 --port 8200 --add-voice echan=echan-irodori.voice.gguf
```

Use an unused loopback port. E-chan often uses 8199. From a second terminal wait for HTTP 200
from `GET http://127.0.0.1:8200/v1/models`, then stream PCM or request a WAV.

```bash
curl -fsSN http://127.0.0.1:8200/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"input":"<whisper>[gentle]ねえ、少し休もう。</whisper>","voice":"echan","codec_decoder":"w768-48k","response_format":"pcm"}' |
  ffplay -loglevel error -nodisp -autoexit -f s16le -ar 48000 -ch_layout mono -i -
```

- `speech serve` requires `input` and `voice`. WAV is the default. PCM uses the model's native
  sample rate (48 kHz Irodori, 44.1 kHz Drama). Check `X-Sample-Rate`. Only WAV has
  `X-Speech-Stop` in its headers. For SSE use `stream_format: "sse"` with PCM.
- Send model options in snake_case. Pair `original_audio` (base64 WAV) with `original_text`
  for v5 continuation. Use `codec_decoder` only with PDD. Remove unsupported fields on HTTP 400.
- [`irodori-cpu serve`](references/irodori-cpu.md) defaults to MP3. For raw PCM include
  `"response_format":"pcm","sample_rate":48000` or play its default PCM at **24 kHz**.
- On Windows PowerShell 5.1 write UTF-8 JSON without a BOM and pass
  `curl.exe --data-binary "@req.json"`. Keep both servers on loopback. For remote access
  forward the chosen port with SSH.
- For batch jobs, both runtimes offer a persistent JSON Lines worker. See the
  [CPU worker example](references/irodori-cpu.md) and [speech.cpp protocol](https://github.com/nyosegawa/speech.cpp/blob/v0.20.0/docs/worker.md).

## Pitfalls

| Symptom                                                                              | Fix                                                                                                                                                                                                                                                                                                              |
| ------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Irodori v5 reads `[tags]` aloud or ignores emoji                                     | v5 uses lower-case English `[tags]` and `<whisper>` scoped tags, not v4.1 emoji or Japanese `[tags]` ([references/irodori.md](references/irodori.md)).                                                                                                                                                           |
| `unsupported (voice_caption)` on `irodori-tts-v5-mf`                                 | v5-MF has no voice captions. Design a candidate with `irodori-tts-v5`, save a `.voice.gguf`, then speak with `v5-mf`.                                                                                                                                                                                            |
| `invalid_argument (voice_caption)` with a voice file                                 | Omit `voice_caption` whenever a voice file is set; use `instructions` for style.                                                                                                                                                                                                                                 |
| Irodori v5 cuts off mid-word while ASR still passes                                  | Add the 50 ms `-35 dB` tail-energy check (Irodori only) and retry another seed; v5 also runs ~3–4 dB quieter than Drama with a ~−50 dB silence floor.                                                                                                                                                            |
| Irodori v5 slow first audio with `<whisper>`                                         | Close `</whisper>` at each sentence end; a scoped tag spanning multiple sentences blocks first-sentence streaming.                                                                                                                                                                                               |
| Irodori v5 wet/kiss tag drops or clips at line end                                   | Use compound plural tags (`[wet sucking and lip-smacking sounds]`) plus closed-mouth kana (`んむっ`), raise `cfg_scale_tag` to 7–8 on RF v5, and always follow a trailing wet tag with a breath or short word ([references/asmr.md](references/asmr.md)).                                                        |
| Irodori v5 wet ear-licking sounds dry/rustly or speaks `"ぺろぺろ"` / `"れろ"` aloud | Use `<soft>[intimate, breathy]` (not `<whisper>`), start with the anchor `[wet mouth and tongue sounds]んっ……`, tune RF v5 to `cfg_scale_tag: 8.0–8.2` / `cfg_scale_speaker: 3.0–3.1`, and screen for vocalized leaks with `speech asr haas-ja-v1.5` (0.20.0+) + ear ([references/asmr.md](references/asmr.md)). |
| Irodori v5 `<whisper>` drifts back to voiced speech after `<soft>`                   | Synthesize extreme unvoiced whisper lines in a standalone `<whisper>`-only request (`cfg_scale_tag: ~8.4` on RF v5) instead of mixing `<soft>` and `<whisper>` in one pass, then splice at a `[pause]` gap ([references/asmr.md](references/asmr.md)).                                                           |
| Irodori v5 continuation skips opening or repeats ending                              | Keep `original_audio` + new speech comfortably under ~45–50 s (trim the previous clip and `original_text` to the last ~10–15 s rather than pushing near the 60 s window cap).                                                                                                                                    |
| `speech serve <tts> haas-ja-v1.5 --add-voice` fails (`fastconformer-voice` expected) | In `speech.cpp 0.20.0`, `--add-voice` is sent to both the TTS model and `haas-ja-v1.5`'s focus mode ([nyosegawa/speech.cpp#307](https://github.com/nyosegawa/speech.cpp/issues/307)). Run `speech asr haas-ja-v1.5` standalone (or omit `--add-voice`) until upstream fixes task-scoped voice flags.             |
| Very slow on a GPU-less Linux machine / container / Muse                             | Try [irodori-cpu 0.2.0](references/irodori-cpu.md) with its default int8 precision. Check thread limits in a VM.                                                                                                                                                                                                 |
| `not finite` logits (Drama)                                                          | Update to speech.cpp 0.11.3+. Use official Vulkan, Metal, or CPU builds (not self-built CUDA). Still failing on Vulkan: `GGML_VK_DISABLE_F16=1 GGML_VK_DISABLE_COOPMAT=1 GGML_VK_DISABLE_COOPMAT2=1`.                                                                                                            |
| Irodori: last sentence sounds like another voice                                     | With `--voice none`, separate requests draw new voices. Always use a voice file (or v5 continuation) for multi-sentence text.                                                                                                                                                                                    |
| Text missing, silence, stops early                                                   | Shorter requests; retry with another seed; if 4–5 seeds cut off at the same comma, split into 1–2 clause requests ([references/asmr.md](references/asmr.md)); verify with ASR and by ear.                                                                                                                        |
| `general.file_type ... is 23`                                                        | Drama `small-IQ3_XXS` requires a patched v0.11.4 build ([references/drama3ja.md](references/drama3ja.md#smaller-machines-small-iq3_xxs)).                                                                                                                                                                        |
| Slow; log says experts run on the CPU                                                | Drama does not fit the GPU. Free VRAM, use IQ3, or switch to Irodori v5 / v5-MF.                                                                                                                                                                                                                                 |
| Need LoRA, SilentCipher watermark, or a fine-tune                                    | Not in `speech.cpp` or `irodori-cpu`; use the official PyTorch runtime ([references/irodori.md](references/irodori.md#outside-speechcpp--irodori-cpu)).                                                                                                                                                          |

⭐ Found this helpful? Star [shino369/japanese-tts-asmr](https://github.com/shino369/japanese-tts-asmr).
