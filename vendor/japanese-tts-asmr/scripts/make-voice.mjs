#!/usr/bin/env node
/**
 * UTF-8 safe voice file builder wrapping `speech voice`, with reference duration checks,
 * Drama 3 auto-transcript via Haas-ja-v1.5, and ffmpeg silence-span detection.
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { execFileAsync, parseArgs, runIfMain } from './lib/cli.mjs';
import { parseWav } from './lib/wav.mjs';

const USAGE = `Usage:
  Build a voice file:
    node scripts/make-voice.mjs --model <MODEL> --out <OUT.voice.gguf> <REF.wav...> [options]

  Suggest clean 10-15 s voiced spans from a longer recording (uses ffmpeg silencedetect):
    node scripts/make-voice.mjs --detect-spans <IN.wav> [--min-sec 10] [--max-sec 15]

Options:
  --model <MODEL>         Target speech.cpp model (e.g. irodori-tts-v5, haas-ja-v1.5, or path to Drama-3-Japanese .gguf)
  --out <FILE>            Output .voice.gguf path (creates parent directories)
  --transcript <TEXT>     Exact transcript for a Drama 3 reference (repeatable, one per WAV)
  --auto-transcript       Transcribe each reference WAV with --asr before calling speech voice
  --asr <MODEL>           ASR model for --auto-transcript (default: haas-ja-v1.5)
  --speaker <N>           Drama 3 speaker index (repeatable)
  --lufs <N>              Irodori-TTS target loudness in LUFS (cannot combine with --keep-loudness)
  --keep-loudness         Irodori-TTS keep original loudness
  --device <NAME>         Device for speech voice (default: cpu)
  --speech <BIN>          speech binary path (default: speech)
  --ffmpeg <BIN>          ffmpeg binary path for --detect-spans (default: ffmpeg)
  --json                  Print machine-readable JSON output
  -h, --help              Show this help
`;

/** Parse ffmpeg `-af silencedetect` stderr into [{ start, end, duration }]. */
export function parseSilences(stderr) {
  const silences = [];
  let pendingStart = null;
  for (const line of String(stderr ?? '').split(/\r?\n/)) {
    const startMatch = line.match(/silence_start:\s*([0-9.]+)/);
    if (startMatch) {
      pendingStart = Number(startMatch[1]);
      continue;
    }
    const endMatch = line.match(
      /silence_end:\s*([0-9.]+)(?:\s*\|\s*silence_duration:\s*([0-9.]+))?/
    );
    if (endMatch) {
      const end = Number(endMatch[1]);
      const duration =
        endMatch[2] !== undefined
          ? Number(endMatch[2])
          : pendingStart !== null
            ? Math.max(0, end - pendingStart)
            : 0;
      const start = pendingStart !== null ? pendingStart : Math.max(0, end - duration);
      silences.push({ start, end, duration });
      pendingStart = null;
    }
  }
  if (pendingStart !== null) {
    silences.push({ start: pendingStart, end: Infinity, duration: Infinity });
  }
  return silences;
}

/** Compute total silence overlap (in seconds) inside [spanStart, spanEnd]. */
function silenceOverlapSec(silences, spanStart, spanEnd) {
  let total = 0;
  for (const s of silences) {
    const a = Math.max(spanStart, s.start);
    const b = Math.min(spanEnd, s.end);
    if (b > a) total += b - a;
  }
  return total;
}

/**
 * Given detected silences and total duration, group speech stretches into clean candidate spans
 * inside [minSec, maxSec] with sufficient voiced content (rejects all-silent intervals).
 */
export function suggestCleanSpans(silences, durationSec, opts = {}) {
  const minSec = opts.minSec ?? 10;
  const maxSec = opts.maxSec ?? 15;
  const minVoicedRatio = opts.minVoicedRatio ?? 0.5;
  if (!Number.isFinite(durationSec) || durationSec <= 0) return [];
  if (!Number.isFinite(minSec) || !Number.isFinite(maxSec) || minSec <= 0 || maxSec < minSec) {
    throw new RangeError(`Invalid span bounds: minSec=${minSec}, maxSec=${maxSec}`);
  }

  const clamped = silences
    .map((s) => ({
      start: Math.max(0, Math.min(durationSec, s.start)),
      end: Math.max(0, Math.min(durationSec, Number.isFinite(s.end) ? s.end : durationSec)),
    }))
    .filter((s) => s.end > s.start);

  const cuts = [0];
  for (const s of clamped) {
    const mid = (s.start + s.end) / 2;
    if (mid > cuts[cuts.length - 1] && mid < durationSec) {
      cuts.push(Number(mid.toFixed(3)));
    }
  }
  if (cuts[cuts.length - 1] < durationSec) {
    cuts.push(Number(durationSec.toFixed(3)));
  }

  const spans = [];
  let i = 0;
  while (i < cuts.length - 1) {
    const start = cuts[i];
    let best = null;
    for (let j = i + 1; j < cuts.length; j++) {
      const end = cuts[j];
      const len = end - start;
      if (len > maxSec) break;
      if (len >= minSec) {
        const voicedSec = Math.max(0, len - silenceOverlapSec(clamped, start, end));
        if (voicedSec >= len * minVoicedRatio) {
          best = { j, end, len, voicedSec };
        }
      }
    }
    if (best) {
      spans.push({
        start: Number(start.toFixed(3)),
        end: Number(best.end.toFixed(3)),
        duration: Number(best.len.toFixed(3)),
        voicedSec: Number(best.voicedSec.toFixed(3)),
      });
      i = best.j;
    } else {
      i++;
    }
  }
  return spans;
}

/** Validate flags and assemble the exact argument list for `speech voice`. */
export function buildVoiceArgs(opts) {
  if (!opts.model) throw new Error('Missing required --model');
  if (!opts.out) throw new Error('Missing required --out');
  if (!Array.isArray(opts.inputs) || opts.inputs.length === 0) {
    throw new Error('Provide at least one reference WAV or voice file');
  }
  if (opts.lufs !== undefined && opts.keepLoudness) {
    throw new Error('Cannot combine --lufs and --keep-loudness');
  }
  if (
    opts.lufs !== undefined &&
    (!Number.isFinite(opts.lufs) || opts.lufs < -60 || opts.lufs > 0)
  ) {
    throw new RangeError(`Invalid --lufs value: ${opts.lufs} (expected finite number in [-60, 0])`);
  }

  const wavInputs = opts.inputs.filter((p) => p.toLowerCase().endsWith('.wav'));
  const transcripts = opts.transcripts ?? [];
  const isDrama = /drama/i.test(opts.model);
  if (isDrama && wavInputs.length > 0 && transcripts.length === 0) {
    throw new Error(
      'Drama 3 models require exact --transcript text for each WAV (or pass --auto-transcript)'
    );
  }
  if (transcripts.length > 0 && transcripts.length !== wavInputs.length) {
    throw new Error(
      `Expected ${wavInputs.length} --transcript value(s) (one per WAV), got ${transcripts.length}`
    );
  }

  const args = ['voice', opts.model, ...opts.inputs, opts.out];
  if (opts.lufs !== undefined) args.push('--lufs', String(opts.lufs));
  if (opts.keepLoudness) args.push('--keep-loudness');
  for (const t of transcripts) args.push('--transcript', t);
  for (const s of opts.speakers ?? []) {
    const spk = Number(s);
    if (!Number.isInteger(spk) || spk < 0) {
      throw new RangeError(`Invalid --speaker index: "${s}" (expected non-negative integer)`);
    }
    args.push('--speaker', String(spk));
  }
  if (opts.device) args.push('--device', opts.device);
  return args;
}

/** Read WAV reference durations and enforce model-specific duration bounds. */
export async function validateReferenceDurations(inputs, model, deps = {}) {
  const readFile = deps.readFile ?? fs.readFile;
  const isHaas = /haas-ja-v1\.5/i.test(model);
  const isDrama = /drama/i.test(model);
  const checked = [];
  for (const file of inputs) {
    if (!file.toLowerCase().endsWith('.wav')) continue;
    const wav = parseWav(await readFile(file));
    if (isHaas && (wav.durationSec < 0.5 || wav.durationSec > 60)) {
      throw new Error(
        `Haas-ja-v1.5 requires reference recordings between 0.5 and 60 s (${file} is ${wav.durationSec.toFixed(2)} s)`
      );
    }
    if (isDrama && (wav.durationSec < 1 || wav.durationSec > 30)) {
      throw new Error(
        `Drama 3 reference recordings should be between 1 and 30 s (${file} is ${wav.durationSec.toFixed(2)} s; 10-15 s recommended)`
      );
    }
    checked.push({
      file,
      durationSec: Number(wav.durationSec.toFixed(3)),
      sampleRate: wav.sampleRate,
    });
  }
  return checked;
}

/** Detect clean silence-bounded reference spans via ffmpeg silencedetect. */
export async function detectSpans(filePath, opts = {}, deps = {}) {
  const exec = deps.execFile ?? execFileAsync;
  const readFile = deps.readFile ?? fs.readFile;
  const wav = parseWav(await readFile(filePath));
  const noiseDb = opts.noiseDb ?? -35;
  const minSilenceSec = opts.minSilenceSec ?? 0.35;
  const { stderr } = await exec(opts.ffmpeg ?? 'ffmpeg', [
    '-i',
    filePath,
    '-af',
    `silencedetect=noise=${noiseDb}dB:d=${minSilenceSec}`,
    '-f',
    'null',
    '-',
  ]);
  const silences = parseSilences(stderr);
  const spans = suggestCleanSpans(silences, wav.durationSec, {
    minSec: opts.minSec ?? 10,
    maxSec: opts.maxSec ?? 15,
  });
  return { file: filePath, durationSec: Number(wav.durationSec.toFixed(3)), silences, spans };
}

/** Run the full voice build flow (duration validation, optional ASR auto-transcript, speech voice). */
export async function makeVoice(opts, deps = {}) {
  if (opts.autoTranscript && Array.isArray(opts.transcripts) && opts.transcripts.length > 0) {
    throw new Error('Cannot combine --auto-transcript with manual --transcript values');
  }
  const exec = deps.execFile ?? execFileAsync;
  const speechBin = opts.speech ?? 'speech';
  const durations = await validateReferenceDurations(opts.inputs, opts.model, deps);

  let transcripts = [...(opts.transcripts ?? [])];
  if (opts.autoTranscript) {
    const asrModel = opts.asr ?? 'haas-ja-v1.5';
    transcripts = [];
    for (const ref of durations) {
      const { stdout } = await exec(speechBin, ['asr', asrModel, ref.file]);
      const text = stdout.trim();
      if (!text) throw new Error(`ASR (${asrModel}) returned empty transcript for ${ref.file}`);
      transcripts.push(text);
    }
  }

  const args = buildVoiceArgs({ ...opts, transcripts });
  await (deps.mkdir ?? fs.mkdir)(path.dirname(opts.out), { recursive: true });
  await exec(speechBin, args);
  return { out: opts.out, model: opts.model, references: durations, transcripts, args };
}

export async function main(argv, deps = {}) {
  const { flags, positionals } = parseArgs(argv, {
    booleans: ['auto-transcript', 'keep-loudness', 'json', 'help'],
    values: [
      'model',
      'out',
      'asr',
      'lufs',
      'device',
      'speech',
      'ffmpeg',
      'detect-spans',
      'min-sec',
      'max-sec',
    ],
    repeatable: ['transcript', 'speaker'],
    defaults: { asr: 'haas-ja-v1.5', device: 'cpu', speech: 'speech', ffmpeg: 'ffmpeg' },
  });
  const log = deps.log ?? console.log;

  if (flags.help) {
    log(USAGE.trimEnd());
    return 0;
  }

  if (flags['detect-spans']) {
    const res = await detectSpans(
      flags['detect-spans'],
      {
        ffmpeg: flags.ffmpeg,
        minSec: flags['min-sec'] !== undefined ? Number(flags['min-sec']) : 10,
        maxSec: flags['max-sec'] !== undefined ? Number(flags['max-sec']) : 15,
      },
      deps
    );
    log(
      flags.json
        ? JSON.stringify(res, null, 2)
        : `Found ${res.spans.length} clean span(s) in ${res.file} (${res.durationSec}s):\n` +
            res.spans
              .map((s) => `  ${s.start}s .. ${s.end}s (${s.duration}s, voiced ${s.voicedSec}s)`)
              .join('\n')
    );
    return 0;
  }

  if (!flags.model || !flags.out || positionals.length === 0) {
    log(USAGE.trimEnd());
    return 2;
  }

  const res = await makeVoice(
    {
      model: flags.model,
      out: flags.out,
      inputs: positionals,
      transcripts: flags.transcript,
      autoTranscript: Boolean(flags['auto-transcript']),
      asr: flags.asr,
      speakers: flags.speaker,
      lufs: flags.lufs !== undefined ? Number(flags.lufs) : undefined,
      keepLoudness: Boolean(flags['keep-loudness']),
      device: flags.device,
      speech: flags.speech,
    },
    deps
  );

  log(
    flags.json
      ? JSON.stringify(res, null, 2)
      : `Built ${res.out} for ${res.model} (${res.references.length} WAV reference(s))`
  );
  return 0;
}

runIfMain(import.meta.url, main);
