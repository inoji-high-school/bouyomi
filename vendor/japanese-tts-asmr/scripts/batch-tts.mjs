#!/usr/bin/env node
/**
 * UTF-8 safe batch TTS/ASMR synthesizer for JSON script manifests.
 * Supports speech.cpp / irodori-cpu HTTP servers (with timeout & response-size caps) and
 * `speech tts` CLI, automatic retry with audit-take QA, and aligned Irodori v5 continuation.
 */

import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { auditTake } from './audit-take.mjs';
import { execFileAsync, parseArgs, runIfMain } from './lib/cli.mjs';
import { encodeWav, parseWav, trimTail } from './lib/wav.mjs';

const USAGE = `Usage: node scripts/batch-tts.mjs <script.json> --out-dir <DIR> [options]

Manifest paths (e.g. voice_file) resolve relative to the script manifest directory.
Only use trusted local manifests.

Options:
  --out-dir <DIR>        Output directory for WAV takes and summary.json (required)
  --server <URL>         Use HTTP /v1/audio/speech (e.g. http://127.0.0.1:8199) instead of speech tts
  --speech <BIN>         speech binary path for CLI synthesis / ASR (default: speech)
  --asr <MODEL|off>      Override manifest ASR checker (e.g. haas-ja-v1.5, qwen3-asr-0.6b, off)
  --max-retries <N>      Override max seed attempts per line (1..50, default: manifest value or 3)
  --timeout-ms <N>       HTTP request timeout in ms (default: 120000)
  --max-bytes <N>        Maximum HTTP WAV response size in bytes (default: 67108864)
  --no-audit             Skip audio QA (incomplete synthesis still retries and can fail)
  --json                 Print machine-readable JSON summary
  -h, --help             Show this help
`;

const NUMERIC_OPTS = [
  'steps',
  'speed',
  'seconds',
  'duration_scale',
  'max_seconds',
  'temperature',
  'top_k',
  'top_p',
  'repetition_penalty',
  'cfg_scale_text',
  'cfg_scale_speaker',
  'cfg_scale_instructions',
  'cfg_scale_tag',
  'cfg_scale_voice_caption',
  'cfg_min_t',
  'cfg_max_t',
  'cfg_min_t_tag',
  'cfg_min_t_instructions',
  'cfg_min_t_voice_caption',
  'speaker_kv_scale',
  'speaker_kv_min_t',
  'speaker_kv_max_layers',
];

const STRING_OPTS = [
  'instructions',
  'voice_caption',
  'language',
  'cfg_guidance_mode',
  'codec_decoder',
];

const WINDOWS_RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i;
const DEFAULT_HTTP_TIMEOUT_MS = 120_000;
const DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024;
const MAX_ERROR_BODY_BYTES = 4096;

/** Validate a batch TTS script manifest, including portable IDs and case-insensitive uniqueness. */
export function validateScriptManifest(manifest) {
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    throw new Error('Script manifest must be a JSON object');
  }
  if (!Array.isArray(manifest.lines) || manifest.lines.length === 0) {
    throw new Error('Script manifest must contain a non-empty "lines" array');
  }
  const seen = new Set();
  for (let i = 0; i < manifest.lines.length; i++) {
    const line = manifest.lines[i];
    if (!line || typeof line.id !== 'string' || !line.id.trim()) {
      throw new Error(`lines[${i}] must have a non-empty string "id"`);
    }
    const id = line.id;
    if (
      /[\\/:*?"<>|\x00-\x1f]/.test(id) ||
      id === '.' ||
      id === '..' ||
      /[. ]$/.test(id) ||
      WINDOWS_RESERVED.test(id)
    ) {
      throw new Error(`lines[${i}] id "${id}" is not a portable filename`);
    }
    const key = id.normalize('NFC').toLowerCase();
    if (seen.has(key)) {
      throw new Error(`Duplicate line id "${id}" (case-insensitive collision)`);
    }
    seen.add(key);
    if (typeof line.text !== 'string' || !line.text.trim()) {
      throw new Error(`lines[${i}] (${id}) must have non-empty "text"`);
    }
  }
  return manifest;
}

/** Validate maxRetries (1..50) and seed range so retries always advance safe integer seeds. */
export function validateRetryConfig(rawMaxRetries, rawSeed, label) {
  const maxRetries = Number(rawMaxRetries);
  if (!Number.isInteger(maxRetries) || maxRetries < 1 || maxRetries > 50) {
    throw new RangeError(`${label}: max_retries must be an integer in 1..50, got ${rawMaxRetries}`);
  }
  const baseSeed = Number(rawSeed);
  if (
    !Number.isInteger(baseSeed) ||
    baseSeed < 0 ||
    baseSeed > Number.MAX_SAFE_INTEGER - (maxRetries - 1)
  ) {
    throw new RangeError(`${label}: seed must be a non-negative safe integer, got ${rawSeed}`);
  }
  return { maxRetries, baseSeed };
}

function validateContinuationLimit(maxSec) {
  if (!Number.isFinite(maxSec) || maxSec <= 0) {
    throw new RangeError('continuation_max_sec must be positive and finite');
  }
}

/**
 * Prepare a continuation WAV and aligned transcript for Irodori v5.
 * If the previous recording exceeds `maxSec`, requires explicit `continuationText` matching the
 * trimmed tail instead of silently sending a mismatched full transcript.
 */
export function buildContinuation(prevWavBuffer, prevText, opts = {}) {
  const maxSec = opts.maxSec ?? 12;
  validateContinuationLimit(maxSec);
  const parsed = parseWav(prevWavBuffer);
  if (parsed.durationSec > maxSec && !opts.continuationText) {
    throw new Error(
      `Previous clip is ${parsed.durationSec.toFixed(1)}s (> ${maxSec}s continuation limit). ` +
        'Provide an aligned "continuation_text" matching the trimmed tail, increase "continuation_max_sec", or shorten the previous line.'
    );
  }
  const wavBuffer =
    parsed.durationSec > maxSec
      ? encodeWav(trimTail(parsed.samples, parsed.sampleRate, maxSec), parsed.sampleRate)
      : prevWavBuffer;
  return {
    wavBuffer,
    text: opts.continuationText ?? prevText,
  };
}

/** Build the JSON payload for OpenAI-compatible POST /v1/audio/speech. */
export function buildHttpPayload(merged, seed, continuation) {
  const payload = {
    input: merged.text,
    voice: merged.voice ?? 'none',
    response_format: 'wav',
    seed,
  };
  if (merged.model) payload.model = merged.model;
  for (const key of STRING_OPTS) {
    if (merged[key] !== undefined) payload[key] = merged[key];
  }
  for (const key of NUMERIC_OPTS) {
    if (merged[key] !== undefined) payload[key] = merged[key];
  }
  if (continuation) {
    payload.original_audio = continuation.wavBuffer.toString('base64');
    payload.original_text = continuation.text;
  }
  return payload;
}

/** Build the CLI argument list for `speech tts` (UTF-8 safe via execFile). */
export function buildCliTtsArgs(
  merged,
  seed,
  outPath,
  baseDir,
  continuationPath,
  continuationText
) {
  if (!merged.model) throw new Error(`Line "${merged.id}" requires "model" in CLI mode`);
  const args = ['tts', merged.model, '-o', outPath, '--seed', String(seed)];
  if (merged.voice_file) {
    const voiceName = merged.voice ?? 'custom';
    const resolvedVoice = path.resolve(baseDir, merged.voice_file);
    args.push('--add-voice', `${voiceName}=${resolvedVoice}`, '--voice', voiceName);
  } else if (merged.voice) {
    args.push('--voice', merged.voice);
  }
  for (const key of STRING_OPTS) {
    if (merged[key] !== undefined) args.push(`--${key.replace(/_/g, '-')}`, String(merged[key]));
  }
  for (const key of NUMERIC_OPTS) {
    if (merged[key] !== undefined) args.push(`--${key.replace(/_/g, '-')}`, String(merged[key]));
  }
  if (continuationPath && continuationText) {
    args.push('--original-audio', continuationPath, '--original-text', continuationText);
  }
  args.push('--', merged.text);
  return args;
}

/** Read a Fetch response body up to `maxBytes` (works with Web Streams or mock arrayBuffer/text). */
async function readBoundedBytes(res, maxBytes) {
  if (res.body && typeof res.body.getReader === 'function') {
    const reader = res.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        const chunk = Buffer.from(value);
        total += chunk.length;
        if (total > maxBytes) {
          try {
            await reader.cancel();
          } catch {
            // ignore cancellation errors on aborted streams
          }
          throw new Error(`HTTP response exceeded ${maxBytes} byte limit`);
        }
        chunks.push(chunk);
      }
    } finally {
      reader.releaseLock?.();
    }
    return Buffer.concat(chunks, total);
  }
  const buf = Buffer.from(await res.arrayBuffer());
  if (buf.length > maxBytes) {
    throw new Error(`HTTP response exceeded ${maxBytes} byte limit`);
  }
  return buf;
}

function httpLimits(ctx) {
  const timeoutMs = ctx.timeoutMs ?? DEFAULT_HTTP_TIMEOUT_MS;
  const maxBytes = ctx.maxBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
  if (!Number.isSafeInteger(maxBytes) || maxBytes < 1) {
    throw new RangeError('--max-bytes must be a positive safe integer');
  }
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 2147483647) {
    throw new RangeError('--timeout-ms must be an integer in 1..2147483647');
  }
  return { timeoutMs, maxBytes };
}

/** Synthesize one attempt via HTTP `/v1/audio/speech` or `speech tts` CLI and write `outPath`. */
export async function synthesizeAttempt(merged, seed, outPath, ctx, deps = {}) {
  const writeFile = deps.writeFile ?? fs.writeFile;
  const fetchFn = deps.fetch ?? globalThis.fetch;
  const exec = deps.execFile ?? execFileAsync;

  if (ctx.server) {
    const url = `${ctx.server.replace(/\/$/, '')}/v1/audio/speech`;
    const payload = buildHttpPayload(merged, seed, ctx.continuation);
    const { timeoutMs, maxBytes } = httpLimits(ctx);
    const res = await fetchFn(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) {
      let errText = '';
      if (res.body && typeof res.body.getReader === 'function') {
        try {
          errText = (await readBoundedBytes(res, MAX_ERROR_BODY_BYTES)).toString('utf8');
        } catch {
          errText = '(response body truncated)';
        }
      } else if (typeof res.text === 'function') {
        errText = await res.text();
      }
      throw new Error(`HTTP ${res.status} from ${url}: ${errText.slice(0, 300)}`);
    }
    const buf = await readBoundedBytes(res, maxBytes);
    // Validate the WAV payload before writing it to disk.
    parseWav(buf);
    await writeFile(outPath, buf);
    const stop = res.headers?.get?.('x-speech-stop') ?? 'complete';
    return { outPath, stop };
  }

  let tempDir = null;
  let contPath = null;
  try {
    if (ctx.continuation) {
      tempDir = await (deps.mkdtemp ?? fs.mkdtemp)(path.join(os.tmpdir(), 'jtts-cont-'));
      contPath = path.join(tempDir, 'continuation.wav');
      await writeFile(contPath, ctx.continuation.wavBuffer);
    }
    const args = buildCliTtsArgs(
      merged,
      seed,
      outPath,
      ctx.baseDir,
      contPath,
      ctx.continuation?.text
    );
    const res = await exec(ctx.speech ?? 'speech', args, { allowExitCodes: [3] });
    const stop = res?.exitCode === 3 ? 'model_limit' : 'complete';
    return { outPath, stop };
  } finally {
    if (tempDir) {
      try {
        await (deps.rm ?? fs.rm)(tempDir, { recursive: true, force: true });
      } catch {
        // ignore best-effort temp cleanup failure
      }
    }
  }
}

/** Run the full script manifest with retry + QA + aligned v5 continuation. */
export async function runBatch(manifestPath, opts = {}, deps = {}) {
  const readFile = deps.readFile ?? fs.readFile;
  const writeFile = deps.writeFile ?? fs.writeFile;
  const copyFile = deps.copyFile ?? fs.copyFile;
  const mkdir = deps.mkdir ?? fs.mkdir;
  const audit = deps.auditTake ?? auditTake;

  const rawManifest = (await readFile(manifestPath, 'utf8')).replace(/^\uFEFF/, '');
  const manifest = validateScriptManifest(JSON.parse(rawManifest));
  const baseDir = path.dirname(path.resolve(manifestPath));
  const outDir = path.resolve(opts.outDir);
  const candidatesDir = path.join(outDir, 'candidates');

  const defaults = manifest.defaults ?? {};
  // Reject invalid limits before creating directories or synthesizing any line.
  if (opts.server) httpLimits(opts);
  const lineConfigs = manifest.lines.map((line, i) => {
    const merged = { ...defaults, ...line };
    validateContinuationLimit(Number(merged.continuation_max_sec ?? 12));
    const { maxRetries, baseSeed } = validateRetryConfig(
      opts.maxRetries ?? merged.max_retries ?? 3,
      merged.seed ?? 100 + i * 10,
      `line "${merged.id}"`
    );
    return { merged, maxRetries, baseSeed };
  });

  await mkdir(candidatesDir, { recursive: true });

  const completed = new Map();
  const failedIds = new Set();
  const results = [];

  for (const { merged, maxRetries, baseSeed } of lineConfigs) {
    const asr = opts.asr !== undefined ? opts.asr : merged.asr;
    const doAudit = opts.audit !== false;
    const isDrama = /drama/i.test(merged.model ?? '');
    const defaultTailCheck = !isDrama;

    let continuation = null;
    if (merged.continue_from) {
      if (failedIds.has(merged.continue_from)) {
        failedIds.add(merged.id);
        results.push({
          id: merged.id,
          file: null,
          text: merged.text,
          seed: null,
          ok: false,
          attempts: 0,
          issues: [`skipped: continuation source "${merged.continue_from}" failed QA`],
        });
        continue;
      }
      const prev = completed.get(merged.continue_from);
      if (!prev) {
        throw new Error(
          `Line "${merged.id}" references continue_from="${merged.continue_from}", which has not been generated yet`
        );
      }
      continuation = buildContinuation(await readFile(prev.file), prev.text, {
        maxSec: Number(merged.continuation_max_sec ?? 12),
        continuationText: merged.continuation_text,
      });
    }

    const attempts = [];
    let winner = null;
    for (let attempt = 0; attempt < maxRetries; attempt++) {
      const seed = baseSeed + attempt;
      const candPath = path.join(candidatesDir, `${merged.id}_s${seed}.wav`);
      const { stop } = await synthesizeAttempt(
        merged,
        seed,
        candPath,
        {
          server: opts.server,
          speech: opts.speech,
          baseDir,
          continuation,
          timeoutMs: opts.timeoutMs,
          maxBytes: opts.maxBytes,
        },
        deps
      );

      if (!doAudit) {
        const record = {
          seed,
          file: candPath,
          ok: stop === 'complete',
          issues: stop === 'complete' ? [] : [`incomplete stop: ${stop}`],
        };
        attempts.push(record);
        if (record.ok) {
          winner = record;
          break;
        }
        continue;
      }

      const qa = await audit(
        candPath,
        {
          asr,
          speech: opts.speech,
          expected: merged.nonverbal ? '' : (merged.expected ?? merged.text),
          nonverbal: Boolean(merged.nonverbal),
          tailCheck:
            merged.tail_check !== undefined ? Boolean(merged.tail_check) : defaultTailCheck,
          minCoverage: merged.min_coverage ?? 0.7,
        },
        deps
      );
      const issues = [...qa.issues];
      if (stop !== 'complete') issues.unshift(`incomplete synthesis stop: ${stop}`);
      const ok = qa.ok && stop === 'complete';
      const record = { seed, file: candPath, ok, issues, audit: qa };
      attempts.push(record);
      if (ok) {
        winner = record;
        break;
      }
    }

    if (winner) {
      const finalPath = path.join(outDir, `${merged.id}.wav`);
      await copyFile(winner.file, finalPath);
      const entry = {
        id: merged.id,
        file: finalPath,
        text: merged.text,
        seed: winner.seed,
        ok: true,
        attempts: attempts.length,
        issues: [],
      };
      completed.set(merged.id, entry);
      results.push(entry);
    } else {
      // Do NOT overwrite final <id>.wav or feed a failed take into downstream continuations.
      const last = attempts[attempts.length - 1];
      failedIds.add(merged.id);
      results.push({
        id: merged.id,
        file: null,
        failedCandidate: last.file,
        text: merged.text,
        seed: last.seed,
        ok: false,
        attempts: attempts.length,
        issues: last.issues,
      });
    }
  }

  const summary = {
    manifest: manifestPath,
    outDir,
    passed: results.filter((r) => r.ok).length,
    total: results.length,
    lines: results,
  };
  await writeFile(
    path.join(outDir, 'summary.json'),
    `${JSON.stringify(summary, null, 2)}\n`,
    'utf8'
  );
  return summary;
}

export async function main(argv, deps = {}) {
  const { flags, positionals } = parseArgs(argv, {
    booleans: ['audit', 'json', 'help'],
    values: ['out-dir', 'server', 'speech', 'asr', 'max-retries', 'timeout-ms', 'max-bytes'],
    defaults: { speech: 'speech', audit: true },
  });
  const log = deps.log ?? console.log;
  if (flags.help || positionals.length === 0 || !flags['out-dir']) {
    log(USAGE.trimEnd());
    return flags.help ? 0 : 2;
  }

  const summary = await runBatch(
    positionals[0],
    {
      outDir: flags['out-dir'],
      server: flags.server,
      speech: flags.speech,
      asr: flags.asr,
      maxRetries: flags['max-retries'] !== undefined ? Number(flags['max-retries']) : undefined,
      timeoutMs: flags['timeout-ms'] !== undefined ? Number(flags['timeout-ms']) : undefined,
      maxBytes: flags['max-bytes'] !== undefined ? Number(flags['max-bytes']) : undefined,
      audit: flags.audit !== false,
    },
    deps
  );

  log(
    flags.json
      ? JSON.stringify(summary, null, 2)
      : `Synthesized ${summary.total} line(s) into ${summary.outDir} (${summary.passed}/${summary.total} passed QA)`
  );
  return summary.passed === summary.total ? 0 : 1;
}

runIfMain(import.meta.url, main);
