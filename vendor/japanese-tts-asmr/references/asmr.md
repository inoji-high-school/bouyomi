# Whispered ASMR production guide

Use this workflow to make an audio file. For live E-chan readings use its
[asmr skill](https://github.com/shino369/echan/blob/main/skills/asmr/SKILL.md) instead.
For file production, try **Drama-3-Japanese Q4_K** for breath and timbre if you have
about 21 GiB for the model. For a smaller model with fast retakes use **Irodori v5 PDD4**.
Use full RF v5 when you need adjustable tag strength.

## 1. Cast and lock a whisper voice

- **Audition in the target whisper style.** Generate 5–6 short takes (`--voice none`, seeds 1–6)
  using a whispered ASMR caption and a clean 6–12 s line whose exact words are unambiguous. Drama
  carries the close-mic breathiness and cadence directly from the reference clip, so casting from a
  normal speaking take makes later whisper lines harder to keep soft.
- **Lock the chosen voice.** Pick the command for the model. For Drama set `M` to the
  Japanese GGUF path. Supply the exact speech, excluding captions, inline tags and sound effects.
  For Irodori use audio alone.

  ```bash
  # Drama-3-Japanese
  speech voice "$M" pick.wav --transcript "<exact spoken words>" drama.voice.gguf
  # Irodori v5 PDD4
  speech voice irodori-tts-v5-pdd4 pick.wav irodori.voice.gguf
  ```

- With a reference, remove the Drama caption or Irodori `--voice-caption`. Keep the delivery
  tags. On Windows PowerShell 5.1 use a UTF-8 process API for Japanese transcripts.

## 2. Write and chunk the script for whispers

- **One short sentence per request, with at most 1–2 commas.** Even well under 80 characters, a
  single sentence with three or more commas can reliably trigger early EOS right after a comma
  across every seed (observed: a 36-character sentence with 3 commas cut off at the 2nd comma on
  all 7 seeds; splitting it into two 1–2 clause requests succeeded on the first seed).
- **Spell tricky kanji in hiragana and loanwords in katakana.** Drama can misread uncommon or
  context-dependent kanji in quiet whispers without ASR catching it (for example, `労って` was
  spoken as `にぎらって` instead of `ねぎらって`). Prefer hiragana for soft colloquial words
  (`ねぎらって`, `ぎゅって`, `ゆっくり`, `よしよし`, `ふふっ`) and katakana for loanwords
  (`バグ`, `パソコン`).
- **Avoid dense consonant clusters.** Phrases like `パソコンもスマホも置いて` slur more easily in
  breath-heavy whispers than simpler phrasing (`もうパソコンも閉じて`).
- **For Irodori v4.1 MF, check ultra-short lines.** Whispered lines around 10 characters or fewer can drift
  from the voice file or add a short hallucinated tail word; combine them to ~15+ characters.
- **Repeat the intended delivery on independent lines.** Each Drama request is independent, so inline tags
  like `[耳元で][囁き]` on sentence 1 do not carry over to sentence 2. Repeat the whisper tags on
  every split request to keep the soft close-mic delivery locked from start to finish.
- **Vary inline tags across beats** so a multi-minute script breathes naturally instead of droning
  (on Irodori v5, always close `<whisper>…</whisper>` at the end of each sentence; if a v5 whisper
  comes out half voiced, try another seed or raise `cfg_scale_tag` to ~8 on `irodori-tts-v5`):

| Beat                    | Drama inline tags               | Irodori v5 tags                                                        | Irodori v4.1 emoji |
| ----------------------- | ------------------------------- | ---------------------------------------------------------------------- | ------------------ |
| Opening ear-whisper     | `[耳元で][囁き]`                | `<whisper>[hushed, breathy]…</whisper>`                                | `👂`               |
| Close breathy whisper   | `[耳元で][息多めに][囁き]`      | `<whisper>[soft breathy sigh][breathy]…</whisper>`                     | `👂😮‍💨`             |
| Gentle reassurance      | `[優しく][囁き]`                | `<whisper>[gentle]…</whisper>`                                         | `👂🫶`             |
| Playful teasing, giggle | `[くすくす笑い][囁き]`          | `<whisper>[soft breathy giggle][playfully teasing]…</whisper>`         | `👂🤭` / `😏`      |
| Soft sigh or pause      | `[吐息]` / `[一呼吸おいて]`     | `[breathy sigh]` / `[pause]`                                           | `😮‍💨` / `⏸️`        |
| Sleepy wind-down        | `[眠そうに][囁き]`              | `<whisper>[sleepy, soft]…</whisper>`                                   | `👂😪`             |
| Hypnotic / trance cue   | `[ゆっくりと][囁き]`            | `<soft>[soothing half-whisper, hypnotic, dreamy]<slow>…</slow></soft>` | `👂🐢`             |
| Lip / wet ASMR sound    | `[リップノイズ]` / `[唾液の音]` | `[wet sucking and lip-smacking sounds]んむっ…`                         | `💋` / `👅`        |

### Worked examples for native engines

These are alternative inputs for the same spoken words. Use one column for the whole track.
Repeat the delivery after splitting an utterance. A breath or pause belongs at one point,
so keep it with the intended words even when retrying only part of the sentence.

| Intent                   | Irodori v5, including PDD                                                        | Drama-3-Japanese                                           |
| ------------------------ | -------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Welcome                  | `<whisper>[gentle, intimate]おかえり、今日もお疲れさま。</whisper>`              | `[耳元で][囁き]おかえり、今日もお疲れさま。`               |
| Breathing cue            | `<soft>[calm, breathy]一緒に、[soft inhale]<slow>ゆっくり吸って。</slow></soft>` | `[優しく]一緒に、[息を吸う音][ゆっくりと]ゆっくり吸って。` |
| Pause before reassurance | `<whisper>[tender, breathy]大丈夫、[long pause]ここにいるよ。</whisper>`         | `[囁き]大丈夫、[少し間を置いて]ここにいるよ。`             |
| Quiet laugh at the end   | `<soft>[playful, teasing]もう眠くなっちゃった？[soft breathy giggle]</soft>`     | `[からかうように]もう眠くなっちゃった？[くすくす笑い]`     |

For a pause with a precise duration, split at that point and insert silence in the edit.
Tags such as `[long pause]` give an approximate effect.

### Irodori v5 lip, kiss, and wet mouth sounds

A single `[wet kissing sound]` tag often drops or barely registers under a reference voice at
default guidance. Use compound plural tier-1/2 tags from upstream `docs/tags.csv`, reinforced by
soft closed-mouth or breathy kana inside `<soft>` or `<whisper>`:

| Desired sound                                              | Tested Irodori v5 pattern                                                                                                                                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Light, dry peck                                            | `<soft>[playful, teasing, breathy][soft kissing sound]ちゅっ……[lip smack]ちゅっ……ふふ。</soft>`                                                                                                                                                                                                                                                                                                                              |
| Rapid playful kisses                                       | `<soft>[playful, teasing, breathy][soft kissing sound]ちゅっ、ちゅっ、[wet lip-smacking sounds]ちゅっ……[soft breathy giggle]ふふ。</soft>`                                                                                                                                                                                                                                                                                   |
| Wet kiss / sucking (`ちゅぱ`, `んちゅぅ`)                  | `<soft>[breathy, intimate][wet sucking and lip-smacking sounds]んむっ……[wet kissing sound]ちゅぱっ……[wet mouth sound and breathy sigh]はぁ……</soft>`                                                                                                                                                                                                                                                                         |
| Heavy slurp / ear-licking (`じゅるっ`, `れろっ`, `ぺろっ`) | `<soft>[intimate, breathy][wet mouth and tongue sounds]んっ……[wet licking and sucking sounds]れろっ……ちゅるっ……ぺろっ……[wet sucking and slurping sounds]じゅるっ……ちゅぱっ……[wet mouth sound and breathy sigh]はぁ……</soft>`                                                                                                                                                                                                 |
| One-take kiss → sighs → gentle ear-licking (25–32 s)       | `<soft>[intimate, breathy][soft inhale][wet kissing sound]んちゅっ……[wet mouth sound and breathy sigh]はぁ……[wet mouth and tongue sounds]んっ……[wet licking and sucking sounds]れろっ……ちゅぱっ……ぺろっ……[wet sucking and slurping sounds]ちゅるっ……ちゅぱっ……[wet mouth sound and breathy sigh]んっ……はぁ……[wet licking and sucking sounds]れろぉ……ぺろっ……ちゅぱっ……[wet mouth sound and breathy sigh]ふぅ……はぁ……</soft>` |
| Gulp / swallow                                             | `<soft>[intimate, breathy][soft kissing sound]ちゅっ……[pause][audible swallow]んくっ……ごくん……[wet mouth sound and breathy sigh]はぁ……</soft>`                                                                                                                                                                                                                                                                               |
| Short rhythmic chupa burst (6–8 s)                         | `<soft>[intimate, breathy][accompanied by continuous wet mouth sounds]んむっ……[rhythmic wet mouth sounds]ちゅぷっ……ちゅぱっ……ちゅっ……[wet sucking and lip-smacking sounds]んっ……[wet mouth sound and breathy sigh]はぁ……</soft>`                                                                                                                                                                                             |
| Speech over wet sounds                                     | `<soft>[murmured with continuous wet mouth sounds]んむっ……すき……[wet mouth and tongue sounds]んっ……もっと、ちかく……[wet mouth sound and breathy sigh]はぁっ……</soft>`                                                                                                                                                                                                                                                        |

- **Use `<soft>[intimate, breathy]` + an anchor for wet ear-licking and chupa—not pure `<whisper>`.**
  Pure `<whisper>` strips oral resonance and turns `れろっ` / `ぺろっ` into dry rustling or wind noise.
  Conversely, opening `<soft>` with stacked mood tags (`sweet, gentle, …`) and no anchor causes the
  model to speak `"ぺろぺろ"` or `"れろ"` aloud. Start with `<soft>[intimate, breathy]` and anchor
  wet sections with `[wet mouth and tongue sounds]んっ……` before `[wet licking and sucking sounds]`
  or `[wet sucking and slurping sounds]`. On RF v5, `cfg_scale_tag: 8.0–8.2` with
  `cfg_scale_speaker: 3.0–3.1` (`cfg_min_t_tag: 0.5`) reliably produces wet SFX without speech
  leakage.
- **Pair kana with wet tags—do not rely on bare kana.** Without wet tags, kana like `れろっ` falls
  back to whispered speech (`へろぉ…`); paired with `[wet licking and sucking sounds]` or
  `[wet sucking and slurping sounds]`, `れろっ`, `ぺろっ`, `じゅるっ`, `んちゅぅ`, and `ごくん`
  (with `[audible swallow]`) convert cleanly into realistic SFX.
- **Keep breathing natural, separate dialogue, and avoid mechanical loops.**
  - Space `[wet mouth sound and breathy sigh]はぁ……` at natural breathing intervals (~8–10 s apart)
    rather than every 2–3 s (which loops artificially). For a kiss-to-ear-licking finale, generate the
    kiss, sighs, and continuous ear-licking in **one `<soft>[intimate, breathy]` take** so room tone
    and mic proximity never jump at a splice.
  - Keep extended non-verbal ear-licking/chupa in its own dedicated request rather than mixing long
    wet SFX and spoken lines in one pass (which lets wet sounds bleed over dialogue).
  - For extended natural ear-licking/chupa (>10 s), prefer `[wet licking and sucking sounds]` +
    `[wet sucking and slurping sounds]` over `[rhythmic wet mouth sounds]` + rapid
    `ちゅぷっ…ちゅぱっ…ちゅっ…`, which can become metronomic or mechanical.

- **Never end an utterance on a bare wet sound tag.** Ending on `[wet kissing sound]` or
  `[wet mouth sound and breathy sigh]` with no trailing speech can clip or cut off (observed:
  `-0.6 dB` tail spike). Always land on a sigh or short phrase (`はぁ……`, `……好きだよ。`).
- **Avoid stacking `<slow>` and high `duration_scale` (> 1.15) on onomatopoeia.** Over-stretching
  kana like `れろっ` (`duration_scale: 1.35` inside `<slow>`) turns sound effects back into
  vocalized syllables. Keep `duration_scale` at `1.0–1.15` for wet kana. When mixing hypnotic slow
  speech and wet sounds in one request, use `duration_scale: 1.15` and wrap only the spoken
  hypnotic phrase in `<slow>`, leaving wet tags and kana outside `<slow>`.
- **RF v5 tuning vs fast models.** On `irodori-tts-v5`, raise `cfg_scale_tag` to `7–8`, lower
  `cfg_scale_speaker` to `3–3.5`, optionally set `cfg_min_t_tag: 0.5`, and add matching
  `instructions` (for example 「耳元でリップ音や水音をリアルに鳴らしながら、吐息多めに囁く。」).
  Designing a fresh close-mic take with `--voice none --voice-caption` produces the wettest
  texture; freeze a good take to `.voice.gguf` for reuse. Fast models (`irodori-tts-v5-pdd2`,
  `irodori-tts-v5-mf`) also produce clean lip/chupa sounds with the same tags when CFG is omitted.

### Irodori v5 hypnotic and sleep-induction voice

- **Prefer half-whisper over pure `<whisper>` for trance pacing.** Pure `<whisper>` removes most
  vocal pitch and can feel light or brisk. Wrapping the line in `<soft>` with
  `[soothing half-whisper, hypnotic, dreamy]` or `[hypnotic tone, soothing half-whisper, languid]`
  keeps warm low vocal pitch alongside breathiness, and `[trailing into a whisper]` melts the
  ending into pure breath:

  ```text
  <soft>[soothing half-whisper, hypnotic, dreamy]<slow>ふぅ……[soft breathy exhale]肩の力、抜いて……[pause]すって……[long pause]はいて……</slow>[soft inhalation]そう、えらいね……[trailing into a whisper]ゆっくり、沈んでいこうね……</soft>
  ```

- **Slow the cadence with `<slow>`, pauses, and `duration_scale`.** Place `[pause]` or
  `[long pause]` between countdown steps (`じゅう……[pause]きゅう……[pause]はち……`), add
  `[rhythmic breathing]` for guided breathing sync (keep cues sparse like
  `すって……[soft inhalation][pause]はいて……[soft breathy exhale]` and ask in `instructions` to avoid
  short rapid puffs if stray breath bursts appear), and pair with `duration_scale: 1.15–1.3` (even
  on `irodori-tts-v5-pdd2`, `duration_scale: 1.2` produces clean ~25 s hypnotic lines in < 0.4 s
  on GPU). On RF v5, raising `cfg_scale_tag` and `cfg_scale_instructions` to `7–8` while lowering
  `cfg_scale_speaker` to `3–3.5` locks in slow trance delivery.
- **Isolate extreme unvoiced `<whisper>` lines to prevent voiced drift.** Mixing `<soft>` (for
  example, countdown steps `6..2`) and `<whisper>` (for `ゼロ` and closing lines) in one request
  frequently drifts back toward half-voiced speech after a few seconds. Generate lines that must
  stay 100% unvoiced close-up whisper in a standalone `<whisper>[intimate, close-up whisper, breathy]`
  request (`cfg_scale_tag: ~8.4`, `cfg_scale_instructions: ~8.0` on RF v5), then splice into the
  `[pause]` / `[long pause]` silence gap (`~−75 dB` floor) to replace only the target words or phrase
  without re-rolling accepted neighbors.
- **Keep continuation windows under ~45–50 s total.** Continuation returns only the new speech
  (splice full Part 1 + Part 2 at assembly). When chaining hypnotic segments via `original_audio`
  (raw base64 WAV, no `data:` prefix) + `original_text`, end Part 1's penultimate span on
  `[long pause]` with a closed scope (`</soft>`), trim the WAV at that pause to the final
  self-contained ~10–15 s scope, and pass its exact tagged text verbatim. In testing, feeding an
  untrimmed ~34 s clip into a ~25 s continuation (~59 s combined) dropped opening words and
  repeated the final word, whereas trimming the prompt to 10.7 s (~34 s combined) produced a
  57 s seamless track with zero dropped or repeated words.

## 3. Generate, retry, and audit every segment

- **Run one persistent `speech serve` with `--add-voice`.** Poll
  `GET http://127.0.0.1:<port>/v1/models` until HTTP 200 so the model finishes loading (~6–12 s for
  Drama) before sending the first line. Keeping the server warm avoids reloading weights and caches
  the voice file's codec prompt across lines (~0.09–0.21 s first audio on RTX 5090, ~0.3 s on M4
  Pro after the first warm request).
- **Save each accepted line as its own WAV** (`line-01.wav`, `line-02.wav`, …) so individual lines
  can be re-rolled or split without regenerating the whole script.
- **Fast automated triage before listening:**
  - Reject takes where `X-Speech-Stop` is not `complete`, duration is `< 0.3 s`, or speaking rate
    exceeds ~7–8 characters per second. Complete whispered ASMR typically runs **1.5–4 characters
    per second**. On Irodori-TTS v5, also reject takes whose last complete 50 ms frame RMS is within
    **35 dB** of the loudest 50 ms frame (catches mid-word v5 cut endings that ASR fills in from
    context; do not apply to Drama).
  - For batch ASR scoring, strip bracketed tags, scoped markup and punctuation, fold katakana (`ァ–ヶ`) to hiragana,
    and compute sequence-match coverage against the target line: `< 0.6` reliably catches cut-offs
    or dropped clauses, and `< 0.8` flags lines worth a closer check.
  - Retry failed lines with distinct seeds (e.g. `3, 5, 7, 11, 13, 17, 19`). If 4–5 seeds still cut
    off at the same comma or clause, **split the sentence** rather than burning more seeds.
- **Checking voice drift on long batches:** pause-segmented pitch (F0) checks spot voice changes in
  normal voiced speech, but **fail on pure whispers** because whispers have little vocal-fold
  periodicity. To check speaker consistency automatically across many whispered clips, trim
  leading/trailing silence and compare speaker embeddings (e.g., ECAPA cosine similarity of each
  clip against the reference, and the last 2 s against the rest for end-of-take drift).
- **Fast Japanese whisper & SFX-leak screening with `haas-ja-v1.5`:** On **speech.cpp 0.20.0+**,
  `speech asr haas-ja-v1.5 out.wav` (Q8_0 0.68 GB, Apache 2.0, `verbatim` mode by default; ~+494 MiB
  VRAM over PDD4 and ~34 ms p50 on RTX 5090 when co-loaded without `--add-voice`) accurately
  transcribes even pure unvoiced whispers and immediately flags non-verbal ASMR takes that
  accidentally speak onomatopoeia aloud (clean ear-licking/chupa takes return `""`, while leaked
  takes immediately print `"れろれろ"`, `"ぺろぺろ"`, `"ごく"`, etc.). Note: on `speech.cpp 0.20.0`,
  do not co-load a TTS model + `haas-ja-v1.5` with `--add-voice <name>=<tts>.voice.gguf` in one
  `speech serve` process—`--add-voice` is also passed to `haas-ja-v1.5`'s focus mode and fails
  ([nyosegawa/speech.cpp#307](https://github.com/nyosegawa/speech.cpp/issues/307)); run
  `speech asr haas-ja-v1.5` standalone instead. For Python / CPU-only batch screening without
  `speech.cpp`, [`third-intelligence/Haas-ja-v1.5-ONNX`](https://huggingface.co/third-intelligence/Haas-ja-v1.5-ONNX)
  (`Haas-ja-v1.5-int8`, `verbatim` mode on CPU ONNX Runtime, >100× real-time) gives the same
  screen at zero VRAM. Still audit surviving candidates by ear to catch dry rustling, mechanical
  cadence, or tone shifts that ASR cannot judge.
- **Always audit final takes by ear—treat ASR as a coarse filter only.** On soft whispers,
  `qwen3-asr-0.6b` produces both false positives on cleanly pronounced words (mishearing whispered
  `バグ` as `僕`, `囁いてて` as `支えてて`, or `ぎゅって` as `急って`) and false negatives on subtle
  kanji misreadings or flat delivery. Listen to every kept clip before final assembly.

## 4. Assemble the full track

- **Keep the native format:** 44.1 kHz 16-bit mono for Drama, 48 kHz 16-bit mono for Irodori. Avoid
  unnecessary resampling.
- **Match loudness gently with soft-knee limiting (do not clip wet peaks).** Wet mouth SFX often
  hit `0 dB` peaks despite low RMS (`−25` to `−28 dB`). Boosting them by `+4 dB` without limiting
  causes audible mic-overload crackle; apply modest gain (`+1.5–+2.2 dB`) through a soft-knee
  limiter (`0.78–0.86` threshold). For closing ear-licking/breath outros, apply a long cosine
  fade-out (`6–7 s`) followed by ~1 s of silence.
- **Fade every clip edge (10–20 ms)** with a short linear or cosine fade-in and fade-out to remove
  DC clicks and pops at splice points. For surgical single-word swaps inside a multi-beat take
  (such as fixing one countdown number), cut inside `[pause]` / `[long pause]` silence windows
  (`~−75 dB`) with 35–40 ms fades.
- **Use varied, intentional silences between lines** instead of a fixed interval:
  - `0.45–0.65 s` between tightly linked sentences or split clauses
  - `0.9–1.3 s` between conversational beats
  - `1.5–2.0 s` before a final goodnight or closing whisper
- Splice with `ffmpeg` (`afade` + `concat`) when available, or parse/write standard 44-byte PCM WAV
  headers directly in Node.js or Python's built-in `wave` module when `ffmpeg` is not installed.

## 5. Optional: Cover video with a circular audio visualizer

Whispered ASMR has low average RMS (~0.03–0.10), long silent pauses, and prominent breath/sibilant
energy in 1–7 kHz, so naive linear-FFT visualizers look nearly flat or dead in the upper bands:

- **Whisper-tuned spectrum normalization:** compute log-spaced bands across roughly **110 Hz–7.2
  kHz** with a gentle upward high-frequency tilt. Normalize against the **95th–97th percentile of
  active speech frames** (excluding silent pauses), blending ~75–80% per-band reference with
  ~20–25% global reference so upper breath harmonics bloom alongside lower vocal warmth.
- **Soft-knee compression and asymmetric smoothing:** compress normalized bands with `log1p` /
  fractional power (`~0.8`) and smooth over time with a faster attack than release so bars respond
  to soft whispers without jittering harshly during quiet passages.
- **Clean compositing and playback compatibility:** render the visualizer supersampled (2×) inside
  the cover art's open space (only updating the visualizer patch per frame for speed), and encode
  to H.264 (`yuv420p`) + AAC at the native audio sample rate with `-movflags +faststart`.
