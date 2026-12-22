#!/usr/bin/env node
/**
 * Assemble multiple Japanese TTS / ASMR takes into a single seamless WAV master
 * with cosine fades, raised-cosine crossfades, soft-knee limiting, and a timestamped timeline JSON.
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { parseArgs, runIfMain } from './lib/cli.mjs';
import {
  MAX_SAMPLE_RATE,
  MIN_SAMPLE_RATE,
  analyzeAudio,
  encodeWav,
  mixTimeline,
  parseWav,
} from './lib/wav.mjs';

const USAGE = `Usage: node scripts/assemble-asmr.mjs <manifest.json> --out <master.wav> [options]

Manifest clip paths resolve relative to the manifest file directory.
Only use trusted local manifests.

Options:
  --out <FILE>           Output master WAV path (required)
  --timeline <FILE>      Optional JSON file for clip start/end timestamps and master stats
  --sample-rate <HZ>     Override manifest sample_rate (default: manifest value or 48000)
  --soft-knee <0-1>      Override master soft-knee limiter threshold (e.g. 0.78)
  --json                 Print machine-readable JSON summary
  -h, --help             Show this help
`;

function assertOptionalFinite(
  val,
  label,
  { min = -Infinity, max = Infinity, exclusive = false } = {}
) {
  if (val === undefined) return;
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    throw new Error(`${label} must be a finite number, got ${JSON.stringify(val)}`);
  }
  const tooLow = exclusive ? val <= min : val < min;
  const tooHigh = exclusive ? val >= max : val > max;
  if (tooLow || tooHigh) {
    throw new Error(`${label} out of range (${val})`);
  }
}

/** Validate an assembly manifest object and all numeric fields before touching any audio files. */
export function validateManifest(manifest) {
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    throw new Error('Manifest must be a JSON object');
  }
  if (manifest.sample_rate !== undefined) {
    if (
      !Number.isInteger(manifest.sample_rate) ||
      manifest.sample_rate < MIN_SAMPLE_RATE ||
      manifest.sample_rate > MAX_SAMPLE_RATE
    ) {
      throw new Error(
        `Manifest sample_rate must be an integer in ${MIN_SAMPLE_RATE}..${MAX_SAMPLE_RATE}, got ${JSON.stringify(manifest.sample_rate)}`
      );
    }
  }
  assertOptionalFinite(manifest.soft_knee, 'manifest.soft_knee', {
    min: 0,
    max: 0.999,
    exclusive: true,
  });
  if (!Array.isArray(manifest.clips) || manifest.clips.length === 0) {
    throw new Error('Manifest must contain a non-empty "clips" array');
  }
  for (let i = 0; i < manifest.clips.length; i++) {
    const clip = manifest.clips[i];
    if (!clip || typeof clip.file !== 'string' || !clip.file.trim()) {
      throw new Error(`clips[${i}] must have a non-empty "file" string`);
    }
    assertOptionalFinite(clip.gap_ms, `clips[${i}].gap_ms`, { min: 0 });
    assertOptionalFinite(clip.crossfade_ms, `clips[${i}].crossfade_ms`, { min: 0 });
    assertOptionalFinite(clip.fade_in_ms, `clips[${i}].fade_in_ms`, { min: 0 });
    assertOptionalFinite(clip.fade_out_ms, `clips[${i}].fade_out_ms`, { min: 0 });
    assertOptionalFinite(clip.gain_db, `clips[${i}].gain_db`, { min: -60, max: 60 });
    assertOptionalFinite(clip.soft_knee, `clips[${i}].soft_knee`, {
      min: 0,
      max: 0.999,
      exclusive: true,
    });
    if (clip.gap_ms !== undefined && clip.crossfade_ms !== undefined && clip.crossfade_ms > 0) {
      throw new Error(
        `clips[${i}] (${clip.id ?? clip.file}): set either gap_ms or crossfade_ms, not both`
      );
    }
  }
  return manifest;
}

// Existing hard links share device + inode. For new files, compare the nearest
// existing ancestor and the remaining path, including through directory links.
async function fileIdentity(file) {
  let current = path.resolve(file);
  let suffix = '';
  for (;;) {
    let stat;
    try {
      stat = await fs.stat(current, { bigint: true });
    } catch (error) {
      const parent = path.dirname(current);
      if (error.code !== 'ENOENT' || parent === current) throw error;
      // A dangling link could become valid after the first output is written.
      const entry = await fs.lstat(current).catch((failure) => {
        if (failure.code !== 'ENOENT') throw failure;
      });
      if (entry) throw new Error(`Dangling link or changed path: ${current}`);
      suffix = path.join(path.basename(current), suffix);
      current = parent;
      continue;
    }
    if (suffix && !stat.isDirectory()) {
      throw Object.assign(new Error(`Not a directory: ${current}`), { code: 'ENOTDIR' });
    }
    if (process.platform === 'win32') suffix = suffix.toLowerCase();
    return { key: `${stat.dev}:${stat.ino}:${suffix}`, existing: suffix ? null : stat };
  }
}

async function outputFile(file) {
  if (!file) return;
  // Preserve directory-only syntax before resolve strips it.
  if (file.endsWith('/') || file.endsWith(path.sep) || ['.', '..'].includes(path.basename(file))) {
    throw new Error(`Expected an output file name: ${file}`);
  }
  const name = path.resolve(file);
  const { key, existing } = await fileIdentity(name);
  if (existing && !existing.isFile()) throw new Error(`Expected a regular file: ${file}`);
  return { name, key, existing };
}

async function writeOutput({ name, existing }, data, mkdir, writeFile) {
  await mkdir(path.dirname(name), { recursive: true });
  // Let the filesystem detect aliases between new names on case-insensitive volumes.
  if (!existing) return writeFile(name, data, { flag: 'wx' });

  // Open without truncating. A path may have changed while we were mixing.
  const handle = await fs.open(name, 'r+');
  try {
    const current = await handle.stat({ bigint: true });
    if (current.dev !== existing.dev || current.ino !== existing.ino) {
      throw new Error(`Output changed during assembly: ${name}`);
    }
    await handle.truncate(0);
    await writeFile(handle, data);
  } finally {
    await handle.close();
  }
}

/** Assemble a timeline manifest into a master WAV buffer, timeline array, and encoded audio metrics. */
export async function assembleAsmr(manifestPath, opts = {}, deps = {}) {
  const readFile = deps.readFile ?? fs.readFile;
  const writeFile = deps.writeFile ?? fs.writeFile;
  const mkdir = deps.mkdir ?? fs.mkdir;

  // Normalize once. On POSIX, passing a raw link/../name to writeFile
  // would follow the link before resolving .., unlike path.resolve.
  const out = await outputFile(opts.out);
  const timelinePath = await outputFile(opts.timeline);
  const outputs = [out, timelinePath].filter(Boolean);
  const destinations = new Set(outputs.map((output) => output.key));
  if (destinations.size !== outputs.length) {
    throw new Error('--out and --timeline must be different file paths');
  }
  if (destinations.has((await fileIdentity(manifestPath)).key)) {
    throw new Error('Outputs cannot overwrite the input manifest');
  }

  const raw = (await readFile(path.resolve(manifestPath), 'utf8')).replace(/^\uFEFF/, '');
  const manifest = validateManifest(JSON.parse(raw));
  const baseDir = path.dirname(path.resolve(manifestPath));
  const targetRate =
    opts.sampleRate !== undefined ? Number(opts.sampleRate) : (manifest.sample_rate ?? 48000);
  if (
    !Number.isInteger(targetRate) ||
    targetRate < MIN_SAMPLE_RATE ||
    targetRate > MAX_SAMPLE_RATE
  ) {
    throw new RangeError(`Invalid sampleRate: ${targetRate}`);
  }
  const masterSoftKnee = opts.softKnee !== undefined ? Number(opts.softKnee) : manifest.soft_knee;
  if (
    masterSoftKnee !== undefined &&
    (!Number.isFinite(masterSoftKnee) || masterSoftKnee <= 0 || masterSoftKnee >= 0.999)
  ) {
    throw new RangeError(`Invalid softKnee: ${masterSoftKnee}`);
  }

  const loadedClips = [];
  for (let i = 0; i < manifest.clips.length; i++) {
    const entry = manifest.clips[i];
    const resolved = path.resolve(baseDir, entry.file);
    if (destinations.has((await fileIdentity(resolved)).key)) {
      throw new Error(`Outputs cannot overwrite input clip ${entry.file}`);
    }
    const wav = parseWav(await readFile(resolved));
    loadedClips.push({
      id: entry.id ?? path.parse(entry.file).name,
      file: entry.file,
      samples: wav.samples,
      sampleRate: wav.sampleRate,
      gapMs: entry.gap_ms ?? 0,
      crossfadeMs: entry.crossfade_ms ?? 0,
      gainDb: entry.gain_db ?? 0,
      fadeInMs: entry.fade_in_ms ?? 0,
      fadeOutMs: entry.fade_out_ms ?? 0,
      softKnee: entry.soft_knee,
    });
  }

  const { samples, timeline } = mixTimeline(loadedClips, targetRate, { softKnee: masterSoftKnee });
  const wavBuf = encodeWav(samples, targetRate);
  // Report metrics from the actual encoded 16-bit WAV so peakDb and clipping match the written file.
  const encodedStats = analyzeAudio(parseWav(wavBuf).samples, targetRate);

  const summary = {
    out: opts.out,
    sampleRate: targetRate,
    durationSec: Number(encodedStats.durationSec.toFixed(3)),
    peakDb: Number(encodedStats.peakDb.toFixed(2)),
    rmsDb: Number(encodedStats.rmsDb.toFixed(2)),
    clippedSamples: encodedStats.clippedSamples,
    clips: timeline,
  };

  if (out) await writeOutput(out, wavBuf, mkdir, writeFile);
  if (timelinePath) {
    await writeOutput(timelinePath, `${JSON.stringify(summary, null, 2)}\n`, mkdir, writeFile);
  }

  return summary;
}

export async function main(argv, deps = {}) {
  const { flags, positionals } = parseArgs(argv, {
    booleans: ['json', 'help'],
    values: ['out', 'timeline', 'sample-rate', 'soft-knee'],
  });
  const log = deps.log ?? console.log;
  if (flags.help || positionals.length === 0 || !flags.out) {
    log(USAGE.trimEnd());
    return flags.help ? 0 : 2;
  }

  const summary = await assembleAsmr(
    positionals[0],
    {
      out: flags.out,
      timeline: flags.timeline,
      sampleRate: flags['sample-rate'] !== undefined ? Number(flags['sample-rate']) : undefined,
      softKnee: flags['soft-knee'] !== undefined ? Number(flags['soft-knee']) : undefined,
    },
    deps
  );

  log(
    flags.json
      ? JSON.stringify(summary, null, 2)
      : `Wrote ${summary.out} (${summary.durationSec}s, ${summary.sampleRate} Hz, peak=${summary.peakDb} dB, clips=${summary.clips.length})`
  );
  return 0;
}

runIfMain(import.meta.url, main);
