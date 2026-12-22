#!/usr/bin/env node
/**
 * Audit Japanese TTS and ASMR takes for clipping (including pre-downmix stereo channels),
 * silence, short duration, implausible speaking rate, Irodori 50 ms tail cut-offs,
 * dropped words, and non-verbal ASMR SFX leaks (via speech.cpp Haas-ja-v1.5 or Qwen3-ASR).
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { execFileAsync, parseArgs, runIfMain } from './lib/cli.mjs';
import { analyzeAudio, parseWav } from './lib/wav.mjs';

const USAGE = `Usage: node scripts/audit-take.mjs <file.wav|dir> [options]

Options:
  --asr <model|off>      Run speech.cpp ASR (e.g. haas-ja-v1.5, qwen3-asr-0.6b, off)
  --speech <bin>         speech binary path (default: speech)
  --expected <text>      Expected spoken text (enables ASR coverage & rate check)
  --nonverbal            Flag any non-empty ASR output as a vocalized SFX leak
  --min-coverage <0-1>   Minimum order-sensitive expected coverage (default: 0.7)
  --tail-threshold <dB>  Minimum 50 ms tail RMS drop in dB (default: 35)
  --no-tail-check        Skip the Irodori tail cut-off check (use for Drama 3)
  --min-duration <sec>   Minimum duration in seconds (default: 0.3)
  --max-cps <n>          Maximum plausible speaking rate in chars/sec (default: 18)
  --min-rms <dB>         Flag takes quieter than this RMS dBFS (default: -55)
  --json                 Print machine-readable JSON output
  -h, --help             Show this help
`;

function parseFiniteNumber(raw, name, { min = -Infinity, max = Infinity } = {}) {
  const num = Number(raw);
  if (!Number.isFinite(num) || num < min || num > max) {
    throw new RangeError(`Invalid ${name}: "${raw}" (expected finite number in [${min}, ${max}])`);
  }
  return num;
}

/** Strip TTS tags, punctuation, and whitespace; fold katakana to hiragana for fair comparison. */
export function normalizeJa(text) {
  if (!text) return '';
  const stripped = String(text)
    .replace(/<\|[^|]*\|>/g, '')
    .replace(/<\/?[a-zA-Z][^>]*>/g, '')
    .replace(/\[[^\]]*\]/g, '')
    .replace(/[\s\p{P}\p{S}ー〜～…・]/gu, '')
    .toLowerCase();
  let out = '';
  for (const ch of stripped) {
    const code = ch.codePointAt(0);
    // Katakana U+30A1..U+30F6 -> Hiragana U+3041..U+3096
    if (code >= 0x30a1 && code <= 0x30f6) {
      out += String.fromCodePoint(code - 0x60);
    } else {
      out += ch;
    }
  }
  return out;
}

/** Compute Longest Common Subsequence length over Unicode code-point arrays (order-sensitive). */
function lcsLength(a, b) {
  const m = a.length;
  const n = b.length;
  if (m === 0 || n === 0) return 0;
  let prev = new Uint32Array(n + 1);
  let curr = new Uint32Array(n + 1);
  for (let i = 1; i <= m; i++) {
    const ai = a[i - 1];
    for (let j = 1; j <= n; j++) {
      curr[j] = ai === b[j - 1] ? prev[j - 1] + 1 : Math.max(prev[j], curr[j - 1]);
    }
    const tmp = prev;
    prev = curr;
    curr = tmp;
    curr.fill(0);
  }
  return prev[n];
}

/**
 * Evaluate ASR transcript against either expected spoken text (order-sensitive code-point LCS
 * coverage) or non-verbal silence rules.
 */
export function checkTranscript(expected, heard, opts = {}) {
  const normHeard = normalizeJa(heard);
  const heardChars = [...normHeard];
  if (opts.nonverbal) {
    const leaked = heardChars.length > 0;
    return {
      mode: 'nonverbal',
      passed: !leaked,
      heard: String(heard ?? '').trim(),
      normalizedHeard: normHeard,
      coverage: leaked ? 0 : 1,
      issue: leaked ? `non-verbal leak detected by ASR: "${String(heard).trim()}"` : null,
    };
  }

  const normExpected = normalizeJa(expected);
  const expectedChars = [...normExpected];
  if (expectedChars.length === 0) {
    return {
      mode: 'transcribe',
      passed: true,
      heard: String(heard ?? '').trim(),
      normalizedHeard: normHeard,
      coverage: 1,
      issue: null,
    };
  }

  const matched = lcsLength(expectedChars, heardChars);
  const coverage = matched / expectedChars.length;
  const minCoverage = opts.minCoverage ?? 0.7;
  const passed = coverage >= minCoverage;
  return {
    mode: 'expected',
    passed,
    expected: String(expected).trim(),
    heard: String(heard ?? '').trim(),
    normalizedExpected: normExpected,
    normalizedHeard: normHeard,
    coverage: Number(coverage.toFixed(3)),
    minCoverage,
    issue: passed
      ? null
      : `ASR coverage ${(coverage * 100).toFixed(1)}% < ${(minCoverage * 100).toFixed(0)}% (heard: "${String(heard).trim()}")`,
  };
}

/** Run `speech asr <model> <filePath>` via UTF-8 safe execFile. */
export async function runAsr(filePath, opts = {}, deps = {}) {
  const exec = deps.execFile ?? execFileAsync;
  const speechBin = opts.speech ?? 'speech';
  const model = opts.asrModel ?? 'haas-ja-v1.5';
  const { stdout } = await exec(speechBin, ['asr', model, filePath]);
  return stdout.trim();
}

/** Audit a single WAV file for audio quality and optional ASR transcript accuracy / SFX leaks. */
export async function auditTake(filePath, opts = {}, deps = {}) {
  const readFile = deps.readFile ?? fs.readFile;
  const buf = await readFile(filePath);
  const wav = parseWav(buf);
  const tailThresholdDb = parseFiniteNumber(opts.tailThresholdDb ?? 35, 'tailThresholdDb', {
    min: 0,
    max: 120,
  });
  const minRmsDb = parseFiniteNumber(opts.minRmsDb ?? -55, 'minRmsDb', { min: -120, max: 0 });
  const minDurationSec = parseFiniteNumber(opts.minDurationSec ?? 0.3, 'minDurationSec', {
    min: 0,
    max: 3600,
  });
  const maxCharsPerSec = parseFiniteNumber(opts.maxCharsPerSec ?? 18, 'maxCharsPerSec', {
    min: 1,
    max: 200,
  });
  const minCoverage = parseFiniteNumber(opts.minCoverage ?? 0.7, 'minCoverage', {
    min: 0,
    max: 1,
  });
  const tailCheckEnabled = opts.tailCheck !== false;

  const stats = analyzeAudio(wav.samples, wav.sampleRate, { tailThresholdDb });
  const clippedSamples = Math.max(wav.sourceClippedSamples ?? 0, stats.clippedSamples);
  const issues = [];

  if (stats.durationSec < minDurationSec) {
    issues.push(`audio too short (${stats.durationSec.toFixed(3)} s < ${minDurationSec} s)`);
  }
  if (stats.rmsDb < minRmsDb) {
    issues.push(`audio near silent (rms ${stats.rmsDb.toFixed(1)} dBFS < ${minRmsDb} dBFS)`);
  }
  if (clippedSamples > 0) {
    issues.push(`clipping detected (${clippedSamples} full-scale samples)`);
  }
  if (tailCheckEnabled && !stats.tailCheck.passed) {
    issues.push(
      `possible cut-off tail (last 50 ms frame only ${stats.tailCheck.dropDb.toFixed(1)} dB below peak frame; need >= ${tailThresholdDb} dB)`
    );
  }
  if (!opts.nonverbal && opts.expected && stats.durationSec > 0) {
    const expectedChars = [...normalizeJa(opts.expected)].length;
    const cps = expectedChars / stats.durationSec;
    if (expectedChars >= 4 && cps > maxCharsPerSec) {
      issues.push(
        `implausibly fast speech (${cps.toFixed(1)} chars/s > ${maxCharsPerSec} chars/s; possible dropped words)`
      );
    }
  }

  let asr = null;
  const shouldRunAsr = opts.asr !== 'off' && Boolean(opts.asr || opts.expected || opts.nonverbal);
  if (shouldRunAsr) {
    const asrModel = opts.asr || 'haas-ja-v1.5';
    const heard = await runAsr(filePath, { speech: opts.speech, asrModel }, deps);
    asr = checkTranscript(opts.expected ?? '', heard, {
      nonverbal: Boolean(opts.nonverbal),
      minCoverage,
    });
    asr.model = asrModel;
    if (!asr.passed && asr.issue) issues.push(asr.issue);
  }

  return {
    file: filePath,
    ok: issues.length === 0,
    issues,
    audio: {
      sampleRate: wav.sampleRate,
      durationSec: Number(stats.durationSec.toFixed(3)),
      peakDb: Number(stats.peakDb.toFixed(2)),
      rmsDb: Number(stats.rmsDb.toFixed(2)),
      clippedSamples,
      tailDropDb: Number(stats.tailCheck.dropDb.toFixed(2)),
      tailChecked: tailCheckEnabled,
    },
    ...(asr ? { asr } : {}),
  };
}

/** Audit either a single WAV file or every `.wav` file inside a directory (sorted). */
export async function auditTarget(targetPath, opts = {}, deps = {}) {
  const statFn = deps.stat ?? fs.stat;
  const readdirFn = deps.readdir ?? fs.readdir;
  const info = await statFn(targetPath);

  if (!info.isDirectory()) {
    return [await auditTake(targetPath, opts, deps)];
  }
  const entries = (await readdirFn(targetPath))
    .filter((name) => name.toLowerCase().endsWith('.wav'))
    .sort();
  if (entries.length === 0) {
    throw new Error(`No .wav files found in ${targetPath}`);
  }
  const results = [];
  for (const name of entries) {
    results.push(await auditTake(path.join(targetPath, name), opts, deps));
  }
  return results;
}

/** Format audit results as a concise human-readable table. */
export function formatAuditReport(results) {
  const lines = [];
  for (const r of results) {
    const badge = r.ok ? 'PASS' : 'FAIL';
    const base = path.basename(r.file);
    const meta = `${r.audio.durationSec.toFixed(2)}s peak=${r.audio.peakDb.toFixed(1)}dB rms=${r.audio.rmsDb.toFixed(1)}dB tailDrop=${r.audio.tailDropDb.toFixed(1)}dB`;
    const asrPart = r.asr ? ` asr="${r.asr.heard}"` : '';
    lines.push(`[${badge}] ${base}  ${meta}${asrPart}`);
    for (const issue of r.issues) lines.push(`       - ${issue}`);
  }
  const passed = results.filter((r) => r.ok).length;
  lines.push(`Summary: ${passed}/${results.length} passed`);
  return lines.join('\n');
}

export async function main(argv, deps = {}) {
  const { flags, positionals } = parseArgs(argv, {
    booleans: ['nonverbal', 'tail-check', 'json', 'help'],
    values: [
      'asr',
      'speech',
      'expected',
      'min-coverage',
      'tail-threshold',
      'min-duration',
      'max-cps',
      'min-rms',
    ],
    defaults: { speech: 'speech', 'tail-check': true },
  });
  if (flags.help || positionals.length === 0) {
    (deps.log ?? console.log)(USAGE.trimEnd());
    return flags.help ? 0 : 2;
  }

  const opts = {
    asr: flags.asr,
    speech: flags.speech,
    expected: flags.expected,
    nonverbal: Boolean(flags.nonverbal),
    minCoverage: flags['min-coverage'] !== undefined ? Number(flags['min-coverage']) : 0.7,
    tailThresholdDb: flags['tail-threshold'] !== undefined ? Number(flags['tail-threshold']) : 35,
    minDurationSec: flags['min-duration'] !== undefined ? Number(flags['min-duration']) : 0.3,
    maxCharsPerSec: flags['max-cps'] !== undefined ? Number(flags['max-cps']) : 18,
    tailCheck: flags['tail-check'] !== false,
    minRmsDb: flags['min-rms'] !== undefined ? Number(flags['min-rms']) : -55,
  };

  const results = await auditTarget(positionals[0], opts, deps);
  const output = flags.json
    ? JSON.stringify(results.length === 1 ? results[0] : results, null, 2)
    : formatAuditReport(results);
  (deps.log ?? console.log)(output);
  return results.every((r) => r.ok) ? 0 : 1;
}

runIfMain(import.meta.url, main);
