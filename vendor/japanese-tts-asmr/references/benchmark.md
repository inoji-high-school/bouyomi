# Japanese TTS benchmark

## Own run (2026-12-04)

Apple M4 Pro, 48 GB, speech.cpp 0.11.4 with Metal (the Drama IQ3 file on the patched build). Five
prompts (cheerful, whispered ASMR, teasing, sleepy, one 76-character paragraph), seeds 1–3, voice
`none` with the caption 「若い女の子の、甘くてかわいいアニメ声。近い距離感で、やわらかく親しげに話している。」
(Irodori: `instructions` plus emoji; Drama: a leading bracket plus tags), streamed as PCM through
`speech serve`, one request at a time.

| Model                          | Memory   | Load  | First audio | RTFx      | Coverage mean / min | Takes < 0.6 |
| ------------------------------ | -------- | ----- | ----------- | --------- | ------------------- | ----------- |
| `irodori-tts-mf` F16           | 2.0 GB   | 2 s   | 0.14–0.20 s | 9.2–10.2  | 0.86 / 0.69         | 0 / 15      |
| `irodori-tts` F16, 40 steps    | 2.0 GB   | 2 s   | 1.04–2.03 s | 2.1–2.7   | 0.88 / 0.79         | 0 / 15      |
| Drama-3-Japanese `Q4_K`        | 21.1 GiB | 6.6 s | 0.35–0.55 s | 1.13–1.25 | 0.80 / 0.32         | 1 / 15      |
| Drama-3-Japanese small IQ3_XXS | 9.5 GiB  | 12 s  | 0.32–0.50 s | 0.96–1.25 | 0.73 / 0.04         | 3 / 15      |

- Memory: the server's physical footprint after one request. Load: until the server answers,
  with the file in the OS cache.
- First audio: the server's own figure. Irodori's includes making the whole first sentence.
- RTFx: audio seconds over request seconds (Irodori's audio includes 0.9 s pauses between
  sentences).
- Coverage: the share of the prompt's characters (tags, emoji, punctuation removed; katakana
  folded to hiragana) found in a Qwen3-ASR 0.6B transcript. Kanji/kana spelling differences cap
  some short lines near 0.8 for every model, so read it as completeness, not accuracy. A take
  under 0.6 stopped early or lost a sentence.
- Irodori runs here used `--voice none`, so each sentence (2–3 requests per prompt) could draw a
  different voice; use a voice file for real use (see irodori.md).
- Not measured: expressiveness. In a listening test (one listener), Drama was preferred for cute and
  whispered voices.

Long requests (Drama `Q4_K`, one 300-character text):

| Request                         | Audio  | Result                                        |
| ------------------------------- | ------ | --------------------------------------------- |
| One request, voice file         | 35.6 s | about a third missing mid-text, last line cut |
| One request, `--voice none`     | 53.8 s | complete except the last two words            |
| Three requests, same voice file | 27 s   | complete, 0.31–0.32 s first audio each        |

## With a reference voice (2026-12-04)

Same machine and prompts, seeds 1–3, a 22 s free-material sample of an adult woman as the voice
file (no caption). Drama needs the reference's words: the first run used an ASR transcript with
two misheard words; "clean" used an 11 s span whose words were certain. Similarity: cosine of
SpeechBrain ECAPA (VoxCeleb) embeddings against the sample, median over complete takes; the same
measure gives 0.41–0.45 for the caption-only takes above (an unrelated voice). Tail: the last 2 s
of a take against the rest of it, takes over 5 s.

| Model, reference                                   | Complete (coverage ≥ 0.6) | Coverage mean | Similarity | Tail median / min |
| -------------------------------------------------- | ------------------------- | ------------- | ---------- | ----------------- |
| `irodori-tts-mf`, full sample                      | 14 / 15                   | 0.82          | 0.80       | 0.66 / 0.36       |
| `irodori-tts` 40 steps, full sample                | 15 / 15                   | 0.87          | 0.79       | 0.67 / 0.54       |
| Drama `Q4_K`, full sample                          | 10 / 15                   | 0.63          | 0.84       | 0.74 / 0.55       |
| Drama `Q4_K`, clean span                           | 12 / 15                   | 0.68          | 0.81       | 0.68 / 0.52       |
| Drama small IQ3_XXS, full sample                   | 6 / 15                    | 0.40          | 0.83       | 0.71 / 0.55       |
| Drama `Q4_K`, clean span, one sentence per request | 30 / 33 sentences         | 0.77          | 0.71*      | 0.69 / 0.46       |

\* Short clips give noisier embeddings. The three failed sentences were empty (0.05 s); retrying
two of them with four other seeds each gave 7 complete takes of 8.

- Speed was as without a reference (Irodori MF 0.13–0.22 s first audio, RTFx 9–10; Drama
  RTFx 1.1–1.25 on complete takes), except Drama's first request in a voice: 1.6 s first audio
  with the 22 s reference, 1.0 s with the 11 s span.
- The Irodori takes whose ending drifted most (tail 0.36–0.54) all end in a short sentence
  (「かわいいなぁ。」, 「おやすみ、また明日ね。」). Without a voice file the same measure reached 0.18.

## speech.cpp's published numbers

The [speech.cpp 0.20.0 benchmark](https://github.com/nyosegawa/speech.cpp/blob/v0.20.0/README.md#accuracy-and-speed)
uses 20 Japanese sentences and one request at a time. Each pair is **Apple M5 Metal / RTX 2080
Vulkan**. RTFx measures audio seconds per compute second. Lower character error rate (CER)
means fewer transcription errors with Qwen3-ASR 1.7B. This metric cannot rank breath or acting.

| Model                                | First audio p50 (s) | RTFx       | CER         |
| ------------------------------------ | ------------------- | ---------- | ----------- |
| `irodori-tts-v5-pdd4` Q8_0, original | 0.122 / 0.120       | 8.9 / 15   | 1.3% / 1.2% |
| `irodori-tts-v5-pdd4` Q8_0, w384-48k | 0.083 / 0.101       | 22 / 28    | 2.0% / 1.0% |
| `irodori-tts-v5-pdd2` Q8_0, original | 0.092 / 0.082       | 9.5 / 18   | 1.6% / 2.0% |
| `irodori-tts-v5-mf` Q8_0             | 0.139 / 0.125       | 7.6 / 12   | 2.9% / 3.7% |
| `irodori-tts-v5` Q8_0, 40 steps      | 1.22 / 1.08         | 2.5 / 3.3  | 2.2% / 2.2% |
| `irodori-tts-mf` F16                 | 0.16 / 0.12         | 9.0 / 18   | 6.1% / 6.4% |
| `irodori-tts` F16, 16 steps          | 0.75 / 0.52         | 4.9 / 8.5  | 3.2% / 3.2% |
| `irodori-tts-large` Q8_0, 16 steps   | 2.2 / 1.25          | 1.7 / 3.3  | 5.4% / 5.5% |
| Fish Audio `drama-3` base Q4_K       | 0.28 / 0.57         | 1.1 / 0.55 | 1.8% / 2.3% |

Both PDD models use about 1.78 GiB on M5 or 1.98 GiB on RTX 2080 at Q8_0. PDD4 with
`w768-48k` reached 16 / 23 RTFx in the [decoder comparison](https://github.com/nyosegawa/speech.cpp/blob/v0.20.0/docs/models/irodori-tts.md#decoders).
See [Irodori model choice](irodori.md) for PDD2's much higher CER on long continuations.
For the Japanese Drama fine-tune, use the separate local results above.

Quantization note from speech.cpp's model page: `irodori-tts-v5` and `irodori-tts-v5-mf` default to
`Q8_0` (~1.66 GB, ~1.7 GiB M5 / ~1.9 GiB RTX 2080 VRAM, matching `F16` CER in two-thirds the
memory). Avoid `irodori-tts-v5-mf:q4_k`: it hit 15.6% CER on M5 due to tail word repetition on one
long sentence (`Q8_0`/`Q6_K`/`Q5_K` stayed at 1.8–4.8%).

The StudioYebisu card reports Drama-3-Japanese `Q4_K` at RTFx about 0.23 on CPU only, and the IQ3
file with its CUDA patch at RTFx 3.9 and 0.28 s first audio on an RTX 4090.

## Irodori-TTS v5 and take-checker measurements (`kyoten-voice`, 2026-12-10)

Apple M4 Pro, Metal, speech.cpp 0.15.0 (v4.1 as F16; v5 as Q8_0, ~1.8 GiB), heard CER over two
seeds:

| Preset              | Heard CER     | First audio p50 | RTFx | Notes                                             |
| ------------------- | ------------- | --------------- | ---- | ------------------------------------------------- |
| `irodori-tts-mf`    | 4.31% / 2.65% | 0.16 s          | 9.7  | v4.1, fastest; first audio under 0.2 s            |
| `irodori-tts-16`    | 1.66% / 1.66% | 0.72 s          | 4.6  | v4.1 RF, lowest CER here                          |
| `irodori-tts-v5-16` | 2.82% / 3.65% | 0.86 s          | 4.2  | v5 at 16 steps; keeps ahead of playback           |
| `irodori-tts-v5`    | 2.82% / 2.49% | 2.03 s          | 2.2  | v5 at 40 steps; long sentences can stall a stream |

- Leaving `<whisper>` open across several sentences raised v5 first audio from 1.1–2.1 s to
  4.0–4.4 s; close scoped tags per sentence.
- v5 stopped mid-word in **18 of 120** takes (v4.1: **0 of 80**), and runs ~3–4 dB quieter than
  Drama with a constant ~−50 dB silence floor (Drama: ~−70 dB).
- ASR take checkers measured across 45 good takes, 5 known-bad Drama takes, and those 18 cut v5
  endings:
  - `qwen3-asr-0.6b` (~1.1 GiB): 4/45 false rejections, 5/5 bad Drama caught, **14/18** cut v5
    endings caught.
  - `cohere-transcribe-2.0` (~2.5 GiB, speech.cpp 0.15.0+): 1/45 false rejections, 5/5 bad Drama
    caught, only **5/18** cut v5 endings caught (fills missing endings from context).
  - Combining ASR with the 50 ms `-35 dB` tail-energy check (`tailSounding`, Irodori only) catches
    the remaining cut endings.

## CPU-only (irodori-cpu 0.2.0)

[Upstream results, 2026-12-17](https://github.com/nyosegawa/irodori-cpu/tree/v0.2.0)
on a GCP c4d-highcpu-4 (AMD EPYC 9B45, 4 vCPUs), 20 Japanese sentences, about 150 s
of audio, int8 precision. CER uses Qwen3-ASR 1.7B.

| Model          | RTFx, 4 threads | RTFx, 1.5 CPU cap and 2 threads | CER   |
| -------------- | --------------- | ------------------------------- | ----- |
| v5-MF          | 11.9            | 8.43                            | 1.16% |
| PDD4, original | 11.9            | 8.44                            | 1.91% |
| PDD4, w768-48k | 17.8            | 12.9                            | 2.07% |
| PDD4, w384-48k | 20.8            | 15.1                            | 1.99% |
| PDD2, original | 15.2            | 10.7                            | 1.41% |

At four threads RF v5 achieved 1.35 RTFx at 40 steps or 3.08 at 16 steps. MF peaked at
0.9 GiB in int8, 1.6 GiB in bf16 and 1.7 GiB in f32. CPU features and quotas matter.
For example, upstream measured roughly 3.4 RTFx on a Muse EPYC 9D25 VM with v0.1.8,
MF, two threads and int8. Do not extrapolate the GCP numbers to every container.

## Windows RTX 5090 spot-checks (2026-12-04 & 2026-12-13)

Windows x64, RTX 5090 (32 GB), official Vulkan builds (`Vulkan0`, default flags, no
`GGML_VK_DISABLE_*` needed), warm `speech serve` with voice file:

| Model                              | speech.cpp | Load      | First audio / wall | RTFx    | Notes                                                                                |
| ---------------------------------- | ---------- | --------- | ------------------ | ------- | ------------------------------------------------------------------------------------ |
| `irodori-tts-v5` Q8_0, 40 steps    | 0.15.0     | 1.07 s    | 0.63 s (6.64 s)    | 10.5    | Whispered ASMR (`<whisper>[gentle, breathy]…`) with shared v4.1 `.voice.gguf`        |
| `irodori-tts-v5` Q8_0, 16 steps    | 0.15.0     | 1.07 s    | 0.29 s (6.64 s)    | 23.0    | Same line; voice-caption design (`--voice none`, 3.32 s take) ran at 11.4 RTFx       |
| `irodori-tts-mf` F16 (v4.1)        | 0.11.4     | 0.8–1.5 s | 0.10–0.11 s        | 47–63   | Both `--voice none` and voice file                                                   |
| `irodori-tts` F16, 40 steps (v4.1) | 0.11.4     | 1.1 s     | 0.44–0.48 s        | 17–18   | Voice file, 3-sentence ASMR                                                          |
| Drama-3-Japanese `Q4_K`            | 0.11.4     | 5.6–6.7 s | 0.09–0.50 s        | 3.0–3.6 | Full GPU, zero `not finite` errors; 0.09–0.21 s warm cached voice via `speech serve` |
