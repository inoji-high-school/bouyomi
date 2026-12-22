/**
 * Pure-JS WAV codec and audio DSP helpers for Japanese TTS & ASMR workflows.
 * Supports 16-bit PCM, 24-bit PCM, 32-bit IEEE float, and WAVE_FORMAT_EXTENSIBLE WAV input;
 * outputs 16-bit mono PCM WAV.
 */

const MIN_DB = -120;
export const MIN_SAMPLE_RATE = 8000;
export const MAX_SAMPLE_RATE = 192000;
export const DEFAULT_MAX_SAMPLES = 48000 * 60 * 60; // 1 hour @ 48 kHz
const RIFF_MAX_BYTES = 0xffffffff;

// KSDATAFORMAT_SUBTYPE_PCM & KSDATAFORMAT_SUBTYPE_IEEE_FLOAT (16-byte little-endian GUIDs)
const GUID_PCM = Buffer.from('0100000000001000800000aa00389b71', 'hex');
const GUID_IEEE_FLOAT = Buffer.from('0300000000001000800000aa00389b71', 'hex');

/** Convert linear amplitude to decibels (clamped at -120 dBFS). */
export function linearToDb(value) {
  const abs = Math.abs(value);
  if (!Number.isFinite(abs) || abs <= 1e-6) return MIN_DB;
  return Math.max(MIN_DB, 20 * Math.log10(abs));
}

/** Convert decibels to linear gain multiplier. */
export function dbToLinear(db) {
  if (!Number.isFinite(db)) throw new RangeError(`Expected finite dB value, got ${db}`);
  return 10 ** (db / 20);
}

function assertValidSampleRate(sampleRate, label = 'sampleRate') {
  if (
    !Number.isInteger(sampleRate) ||
    sampleRate < MIN_SAMPLE_RATE ||
    sampleRate > MAX_SAMPLE_RATE
  ) {
    throw new RangeError(
      `Invalid ${label}: ${sampleRate} (expected integer in ${MIN_SAMPLE_RATE}..${MAX_SAMPLE_RATE})`
    );
  }
}

/**
 * Parse a RIFF/WAVE buffer (16-bit PCM, 24-bit PCM, 32-bit float, or WAVE_FORMAT_EXTENSIBLE)
 * into mono Float32Array samples in [-1, 1], while tracking pre-downmix source channel clipping.
 */
export function parseWav(buffer, opts = {}) {
  const maxSamples = opts.maxSamples ?? DEFAULT_MAX_SAMPLES;
  const clipLevel = opts.clipLevel ?? 0.9995;

  if (!Buffer.isBuffer(buffer) || buffer.length < 44) {
    throw new Error('Invalid WAV buffer: too short');
  }
  if (buffer.toString('ascii', 0, 4) !== 'RIFF' || buffer.toString('ascii', 8, 12) !== 'WAVE') {
    throw new Error('Invalid WAV header: missing RIFF/WAVE signature');
  }

  let audioFormat = 0;
  let numChannels = 0;
  let sampleRate = 0;
  let blockAlign = 0;
  let bitsPerSample = 0;
  let dataStart = -1;
  let dataSize = 0;

  let offset = 12;
  while (offset + 8 <= buffer.length) {
    const id = buffer.toString('ascii', offset, offset + 4);
    const size = buffer.readUInt32LE(offset + 4);
    const bodyStart = offset + 8;

    if (id === 'fmt ') {
      if (size < 16 || bodyStart + size > buffer.length) {
        throw new Error('Invalid WAV fmt chunk: truncated');
      }
      audioFormat = buffer.readUInt16LE(bodyStart);
      numChannels = buffer.readUInt16LE(bodyStart + 2);
      sampleRate = buffer.readUInt32LE(bodyStart + 4);
      blockAlign = buffer.readUInt16LE(bodyStart + 12);
      bitsPerSample = buffer.readUInt16LE(bodyStart + 14);

      if (audioFormat === 65534) {
        if (size < 40) {
          throw new Error('Invalid WAVE_FORMAT_EXTENSIBLE fmt chunk: expected at least 40 bytes');
        }
        const subFormat = buffer.subarray(bodyStart + 24, bodyStart + 40);
        if (subFormat.equals(GUID_PCM)) {
          audioFormat = 1;
        } else if (subFormat.equals(GUID_IEEE_FLOAT)) {
          audioFormat = 3;
        } else {
          throw new Error('Unsupported WAVE_FORMAT_EXTENSIBLE subtype GUID');
        }
      }
    } else if (id === 'data') {
      dataStart = bodyStart;
      // Streaming WAVs may set data size to 0xFFFFFFFF; otherwise reject truncated data chunks.
      if (size === 0xffffffff) {
        dataSize = buffer.length - bodyStart;
      } else {
        if (bodyStart + size > buffer.length) {
          throw new Error(
            `Truncated WAV data chunk: header declares ${size} bytes, only ${buffer.length - bodyStart} available`
          );
        }
        dataSize = size;
      }
      break;
    } else if (bodyStart + size > buffer.length) {
      throw new Error(`Truncated WAV chunk "${id}"`);
    }
    offset = bodyStart + size + (size % 2);
  }

  if (numChannels < 1 || numChannels > 16 || dataStart < 0) {
    throw new Error('Invalid WAV: missing fmt or data chunk (or unsupported channel count)');
  }
  assertValidSampleRate(sampleRate);

  const bytesPerSample = bitsPerSample / 8;
  const isPcm16 = audioFormat === 1 && bitsPerSample === 16;
  const isPcm24 = audioFormat === 1 && bitsPerSample === 24;
  const isFloat32 = audioFormat === 3 && bitsPerSample === 32;
  if (!isPcm16 && !isPcm24 && !isFloat32) {
    throw new Error(
      `Unsupported WAV format: audioFormat=${audioFormat}, bitsPerSample=${bitsPerSample}`
    );
  }

  const frameBytes = bytesPerSample * numChannels;
  if (blockAlign !== frameBytes) {
    throw new Error(`Invalid WAV blockAlign=${blockAlign}, expected ${frameBytes}`);
  }
  if (dataSize % frameBytes !== 0) {
    throw new Error(
      `Misaligned WAV data chunk: ${dataSize} bytes is not a multiple of frame size ${frameBytes}`
    );
  }

  const frameCount = dataSize / frameBytes;
  if (frameCount > maxSamples) {
    throw new RangeError(
      `WAV exceeds maximum allowed sample budget (${frameCount} > ${maxSamples} samples)`
    );
  }

  const samples = new Float32Array(frameCount);
  let sourcePeak = 0;
  let sourceClippedSamples = 0;

  for (let i = 0; i < frameCount; i++) {
    let sum = 0;
    const framePos = dataStart + i * frameBytes;
    for (let ch = 0; ch < numChannels; ch++) {
      const pos = framePos + ch * bytesPerSample;
      let sample;
      if (isPcm16) {
        sample = buffer.readInt16LE(pos) / 32768;
      } else if (isPcm24) {
        const b0 = buffer[pos];
        const b1 = buffer[pos + 1];
        const b2 = buffer[pos + 2];
        let val = b0 | (b1 << 8) | (b2 << 16);
        if (val & 0x800000) val |= ~0xffffff;
        sample = val / 8388608;
      } else {
        sample = buffer.readFloatLE(pos);
        if (!Number.isFinite(sample)) {
          throw new Error(`Non-finite float sample at frame ${i}, channel ${ch}`);
        }
      }
      const abs = Math.abs(sample);
      if (abs > sourcePeak) sourcePeak = abs;
      if (abs >= clipLevel) sourceClippedSamples++;
      sum += sample;
    }
    samples[i] = sum / numChannels;
  }

  return {
    sampleRate,
    numChannels,
    bitsPerSample,
    samples,
    durationSec: frameCount / sampleRate,
    sourcePeak,
    sourceClippedSamples,
  };
}

/** Encode mono Float32Array samples in [-1, 1] as a 16-bit PCM RIFF/WAVE Buffer. */
export function encodeWav(samples, sampleRate) {
  assertValidSampleRate(sampleRate);
  const count = samples.length;
  const dataBytes = count * 2;
  if (36 + dataBytes > RIFF_MAX_BYTES) {
    throw new RangeError(`Audio exceeds RIFF 4 GiB size limit (${dataBytes} bytes)`);
  }
  const buf = Buffer.alloc(44 + dataBytes);

  buf.write('RIFF', 0, 'ascii');
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write('WAVE', 8, 'ascii');
  buf.write('fmt ', 12, 'ascii');
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20); // PCM
  buf.writeUInt16LE(1, 22); // mono
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36, 'ascii');
  buf.writeUInt32LE(dataBytes, 40);

  for (let i = 0; i < count; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    const int16 = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767);
    buf.writeInt16LE(int16, 44 + i * 2);
  }
  return buf;
}

/** Linearly resample mono audio from `fromRate` to `toRate` with allocation budget checks. */
export function resampleLinear(samples, fromRate, toRate, opts = {}) {
  assertValidSampleRate(fromRate, 'fromRate');
  assertValidSampleRate(toRate, 'toRate');
  if (fromRate === toRate || samples.length === 0) {
    return new Float32Array(samples);
  }
  const maxSamples = opts.maxSamples ?? DEFAULT_MAX_SAMPLES;
  const outLength = Math.max(1, Math.round((samples.length * toRate) / fromRate));
  if (!Number.isSafeInteger(outLength) || outLength > maxSamples) {
    throw new RangeError(
      `Resampled audio exceeds maximum allowed sample budget (${outLength} > ${maxSamples})`
    );
  }
  const out = new Float32Array(outLength);
  const ratio = fromRate / toRate;
  for (let i = 0; i < outLength; i++) {
    const srcPos = i * ratio;
    const idx = Math.floor(srcPos);
    const frac = srcPos - idx;
    const s0 = samples[Math.min(idx, samples.length - 1)];
    const s1 = samples[Math.min(idx + 1, samples.length - 1)];
    out[i] = s0 + (s1 - s0) * frac;
  }
  return out;
}

/**
 * Analyze loudness, clipping, DC offset, and 50 ms frame tail drop (Irodori cut-off check).
 */
export function analyzeAudio(samples, sampleRate, opts = {}) {
  const frameMs = opts.frameMs ?? 50;
  const tailThresholdDb = opts.tailThresholdDb ?? 35;
  const clipLevel = opts.clipLevel ?? 0.9995;

  const n = samples.length;
  if (n === 0 || sampleRate <= 0) {
    return {
      durationSec: 0,
      peak: 0,
      peakDb: MIN_DB,
      rms: 0,
      rmsDb: MIN_DB,
      clippedSamples: 0,
      dcOffset: 0,
      tailCheck: {
        passed: false,
        maxFrameDb: MIN_DB,
        lastFrameDb: MIN_DB,
        dropDb: 0,
        thresholdDb: tailThresholdDb,
      },
    };
  }

  let peak = 0;
  let sumSq = 0;
  let sum = 0;
  let clippedSamples = 0;
  for (let i = 0; i < n; i++) {
    const s = samples[i];
    const abs = Math.abs(s);
    if (abs > peak) peak = abs;
    if (abs >= clipLevel) clippedSamples++;
    sumSq += s * s;
    sum += s;
  }
  const rms = Math.sqrt(sumSq / n);
  const dcOffset = sum / n;

  const frameLen = Math.max(1, Math.floor((sampleRate * frameMs) / 1000));
  const completeFrames = Math.floor(n / frameLen);
  let maxFrameRms = 0;
  let lastFrameRms = 0;

  if (completeFrames > 0) {
    for (let f = 0; f < completeFrames; f++) {
      let fSumSq = 0;
      const base = f * frameLen;
      for (let j = 0; j < frameLen; j++) {
        const s = samples[base + j];
        fSumSq += s * s;
      }
      const fRms = Math.sqrt(fSumSq / frameLen);
      if (fRms > maxFrameRms) maxFrameRms = fRms;
      if (f === completeFrames - 1) lastFrameRms = fRms;
    }
  } else {
    maxFrameRms = rms;
    lastFrameRms = rms;
  }

  const maxFrameDb = linearToDb(maxFrameRms);
  const lastFrameDb = linearToDb(lastFrameRms);
  const dropDb = maxFrameDb - lastFrameDb;

  return {
    durationSec: n / sampleRate,
    peak,
    peakDb: linearToDb(peak),
    rms,
    rmsDb: linearToDb(rms),
    clippedSamples,
    dcOffset,
    tailCheck: {
      passed: dropDb >= tailThresholdDb,
      maxFrameDb,
      lastFrameDb,
      dropDb,
      thresholdDb: tailThresholdDb,
    },
  };
}

/** Return a gain-scaled copy of `samples`. */
export function applyGainDb(samples, gainDb) {
  if (!gainDb) return new Float32Array(samples);
  const gain = dbToLinear(gainDb);
  const out = new Float32Array(samples.length);
  for (let i = 0; i < samples.length; i++) out[i] = samples[i] * gain;
  return out;
}

/**
 * Smooth C1 soft-knee limiter above `threshold` (0 < threshold < 1).
 * Leaves samples with |x| <= threshold untouched and smoothly saturates peaks strictly below ceiling.
 */
export function applySoftKneeLimiter(samples, threshold = 0.78, ceiling = 0.999) {
  if (!Number.isFinite(threshold) || threshold <= 0 || threshold >= ceiling) {
    throw new RangeError(`Soft-knee threshold must be in (0, ${ceiling}), got ${threshold}`);
  }
  const headroom = ceiling - threshold;
  const out = new Float32Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const x = samples[i];
    const abs = Math.abs(x);
    if (abs <= threshold) {
      out[i] = x;
    } else {
      const shaped = threshold + headroom * Math.tanh((abs - threshold) / headroom);
      out[i] = x < 0 ? -shaped : shaped;
    }
  }
  return out;
}

/** Apply half-cosine fade-in and fade-out ramps (in ms) without altering interior audio. */
export function applyCosineFades(samples, sampleRate, fadeInMs = 0, fadeOutMs = 0) {
  const out = new Float32Array(samples);
  const n = out.length;
  if (n === 0) return out;

  const inLen = Math.min(n, Math.max(0, Math.round((sampleRate * fadeInMs) / 1000)));
  for (let i = 0; i < inLen; i++) {
    const w = 0.5 * (1 - Math.cos((Math.PI * i) / inLen));
    out[i] *= w;
  }

  const outLen = Math.min(n, Math.max(0, Math.round((sampleRate * fadeOutMs) / 1000)));
  for (let i = 0; i < outLen; i++) {
    const w = 0.5 * (1 + Math.cos((Math.PI * (i + 1)) / outLen));
    out[n - outLen + i] *= w;
  }
  return out;
}

/** Keep at most the last `maxSec` seconds of audio (for Irodori v5 continuation clips). */
export function trimTail(samples, sampleRate, maxSec) {
  if (!Number.isFinite(maxSec) || maxSec <= 0) {
    throw new RangeError(`maxSec must be a positive finite number, got ${maxSec}`);
  }
  const maxSamples = Math.round(sampleRate * maxSec);
  if (samples.length <= maxSamples) return new Float32Array(samples);
  return new Float32Array(samples.subarray(samples.length - maxSamples));
}

/** Complementary raised-cosine crossfade weight for incoming sample k in [0, len-1]. */
function crossfadeInWeight(k, len) {
  if (len <= 1) return 0.5;
  return 0.5 * (1 - Math.cos((Math.PI * (k + 0.5)) / len));
}

/**
 * Assemble clips onto a single timeline at `sampleRate` with gaps, complementary raised-cosine
 * crossfades, per-clip gain/fades/soft-knee, optional master soft-knee, and sample budget checks.
 */
export function mixTimeline(clips, sampleRate, opts = {}) {
  if (!Array.isArray(clips) || clips.length === 0) {
    throw new Error('Timeline must contain at least one clip');
  }
  assertValidSampleRate(sampleRate, 'target sampleRate');
  const maxSamples = opts.maxSamples ?? DEFAULT_MAX_SAMPLES;
  if (opts.softKnee !== undefined) {
    if (!Number.isFinite(opts.softKnee) || opts.softKnee <= 0 || opts.softKnee >= 0.999) {
      throw new RangeError(`Invalid master softKnee threshold: ${opts.softKnee}`);
    }
  }

  const prepared = clips.map((clip, idx) => {
    const gapMs = clip.gapMs ?? 0;
    const crossfadeMs = clip.crossfadeMs ?? 0;
    const fadeInMs = clip.fadeInMs ?? 0;
    const fadeOutMs = clip.fadeOutMs ?? 0;
    const gainDb = clip.gainDb ?? 0;
    for (const [k, v] of [
      ['gapMs', gapMs],
      ['crossfadeMs', crossfadeMs],
      ['fadeInMs', fadeInMs],
      ['fadeOutMs', fadeOutMs],
    ]) {
      if (!Number.isFinite(v) || v < 0) {
        throw new RangeError(`Clip ${idx} invalid ${k}: ${v}`);
      }
    }
    if (!Number.isFinite(gainDb)) throw new RangeError(`Clip ${idx} invalid gainDb: ${gainDb}`);

    let audio = resampleLinear(clip.samples, clip.sampleRate ?? sampleRate, sampleRate, {
      maxSamples,
    });
    if (gainDb) audio = applyGainDb(audio, gainDb);
    if (clip.softKnee !== undefined) audio = applySoftKneeLimiter(audio, clip.softKnee);
    if (fadeInMs || fadeOutMs) audio = applyCosineFades(audio, sampleRate, fadeInMs, fadeOutMs);

    return {
      id: clip.id ?? `clip_${idx + 1}`,
      file: clip.file ?? null,
      audio,
      gapMs,
      crossfadeMs,
    };
  });

  const placements = [];
  let cursor = 0;
  for (let i = 0; i < prepared.length; i++) {
    const c = prepared[i];
    let start = cursor;
    let xfadeSamples = 0;
    if (i === 0) {
      start = Math.round((sampleRate * c.gapMs) / 1000);
    } else if (c.crossfadeMs > 0) {
      const prevLen = prepared[i - 1].audio.length;
      xfadeSamples = Math.min(
        Math.round((sampleRate * c.crossfadeMs) / 1000),
        prevLen,
        c.audio.length
      );
      start = Math.max(0, cursor - xfadeSamples);
    } else {
      start = cursor + Math.round((sampleRate * c.gapMs) / 1000);
    }
    const end = start + c.audio.length;
    if (!Number.isSafeInteger(end) || end > maxSamples) {
      throw new RangeError(
        `Assembled timeline exceeds maximum allowed sample budget (${end} > ${maxSamples} samples)`
      );
    }
    placements.push({ ...c, start, end, xfadeSamples });
    cursor = end;
  }

  const totalSamples = placements.reduce((max, p) => Math.max(max, p.end), 0);
  const out = new Float32Array(totalSamples);

  for (let i = 0; i < placements.length; i++) {
    const p = placements[i];
    const nextXfade = i + 1 < placements.length ? placements[i + 1].xfadeSamples : 0;
    const len = p.audio.length;

    for (let j = 0; j < len; j++) {
      let gain = 1;
      if (p.xfadeSamples > 0 && j < p.xfadeSamples) {
        gain *= crossfadeInWeight(j, p.xfadeSamples);
      }
      if (nextXfade > 0 && j >= len - nextXfade) {
        const k = j - (len - nextXfade);
        gain *= 1 - crossfadeInWeight(k, nextXfade);
      }
      out[p.start + j] += p.audio[j] * gain;
    }
  }

  const finalSamples = opts.softKnee !== undefined ? applySoftKneeLimiter(out, opts.softKnee) : out;
  const timeline = placements.map((p) => ({
    id: p.id,
    ...(p.file ? { file: p.file } : {}),
    startSec: Number((p.start / sampleRate).toFixed(3)),
    endSec: Number((p.end / sampleRate).toFixed(3)),
    durationSec: Number((p.audio.length / sampleRate).toFixed(3)),
    startTimestamp: formatTimestamp(p.start / sampleRate),
    endTimestamp: formatTimestamp(p.end / sampleRate),
  }));

  return { samples: finalSamples, timeline };
}

/** Format seconds as MM:SS.mmm. */
export function formatTimestamp(sec) {
  const clamped = Math.max(0, Number.isFinite(sec) ? sec : 0);
  const totalMs = Math.round(clamped * 1000);
  const minutes = Math.floor(totalMs / 60000);
  const seconds = Math.floor((totalMs % 60000) / 1000);
  const ms = totalMs % 1000;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}.${String(ms).padStart(3, '0')}`;
}
