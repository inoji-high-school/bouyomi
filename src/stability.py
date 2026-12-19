"""Reduce rapid pitch variation within voiced stretches of the 48 kHz preset."""

import numpy as np
import parselmouth as pm
from parselmouth.praat import call
from scipy.ndimage import gaussian_filter1d, map_coordinates
from scipy.special import i0

from harmonics import HNR_STEP, WINDOW_MS, degraded, harmonicity_loss

STEP = 0.005
MAX_SHIFT = 1.4  # semitones


def _runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def _bounded_shift(delta, weight):
    """Limit individual pitch shifts while keeping the total displacement zero."""
    shift = (delta - np.average(delta, weights=weight)) * weight
    # Kiwiel, Variable Fixing Algorithms (2002), Algorithm 3.1.
    # A positive sum after clipping needs a larger bias. Only the lower
    # bound is then certain to stay fixed. Reverse the roles for a deficit.
    free = weight > 0
    while np.max(np.abs(shift)) > MAX_SHIFT:
        np.clip(shift, -MAX_SHIFT, MAX_SHIFT, out=shift)
        residual = shift.sum()
        if residual == 0:
            break
        bound = -MAX_SHIFT if residual > 0 else MAX_SHIFT
        fixed = free & (shift == bound)
        if not fixed.any():
            break
        free[fixed] = False
        if not free.any():
            break
        w = weight[free]
        bias = ((delta[free] * w).sum() + shift[~free].sum()) / w.sum()
        shift[free] = (delta[free] - bias) * w
    return shift


def _flutter_weight(notes, contour):
    """Leave slower movements alone when they dominate the local pitch change."""
    mid = gaussian_filter1d(notes, 0.016 / STEP, mode="nearest")
    fast = gaussian_filter1d(np.abs(notes - mid), 0.025 / STEP, mode="nearest")
    slow = gaussian_filter1d(np.abs(mid - contour), 0.025 / STEP, mode="nearest")
    # Cap the threshold in semitones so a rise cannot hide strong flutter.
    threshold = np.minimum(1.15 * slow, 0.145)
    return np.clip((fast - threshold) / 0.035, 0, 1)


def _windows(spans, rate, length):
    # Corrections that can affect the same 120 ms window must be judged together.
    hop = round(rate * HNR_STEP)
    margin = round((WINDOW_MS + 30) / (1000 * HNR_STEP)) * hop
    first = 0
    for i, span in enumerate(spans):
        b = span[1]
        if i + 1 < len(spans) and spans[i + 1][0] - b <= margin:
            continue
        a = spans[first][0]
        # Keep Praat's grid by trimming whole hops from both sides. The next
        # group starts more than a margin away on the same pitch grid.
        start = max(0, a // hop * hop - margin)
        trim = max(0, (length - b) // hop * hop - margin)
        yield slice(start, length - trim), spans[first : i + 1]
        first = i + 1


def _analysis_filter():
    # SciPy 1.18.1 resample_poly(1, 3): 61 taps, Kaiser beta 5, unity DC gain.
    t = np.arange(-30, 31, dtype=np.float64)
    window = i0(5 * np.sqrt(1 - (t / 30) ** 2)) / i0(5)
    taps = (1 / 3) * np.sinc(t * (1 / 3)) * window
    return taps / taps.sum()


_ANALYSIS_FILTER = _analysis_filter()
_ANALYSIS_BLOCK = 48000 * 4


def _voicing_samples(x, rate):
    if rate == 48000 and x.dtype == np.float64 and len(x) <= _ANALYSIS_BLOCK:
        if not len(x):
            return x.copy()
        # Only evaluate windows retained by the 3:1 decimator.
        windows = np.lib.stride_tricks.sliding_window_view(np.pad(x, 30), 61)
        return windows[::3] @ _ANALYSIS_FILTER
    from scipy.signal import resample_poly

    return resample_poly(x, 16000, rate)


def _degrades_voicing(original, candidate, rate):
    before, after = (_voicing_samples(x, rate) for x in (original, candidate))
    loss = harmonicity_loss(before, after, 16000)
    return loss is not None and degraded(loss, local_only=True)


def reduce_high_flutter(samples, rate, *, endings=False):
    """Correct rapid flutter in high registers and optionally before pauses."""
    if len(samples) < 10 * STEP * rate:
        return samples
    if endings:
        from scipy.signal import resample_poly

        # Only the analysis copy is downsampled. Keep the original waveform for resynthesis.
        sound = pm.Sound(resample_poly(samples, 16000, rate), 16000)
    else:
        sound = pm.Sound(samples, rate)
    pitch = sound.to_pitch_cc(time_step=STEP, pitch_floor=130, pitch_ceiling=550)
    # Release Praat’s waveform before allocating the corrected track.
    del sound
    spans = _flutter_spans(pitch, rate, endings)
    if not spans:
        return samples
    result = samples.copy()
    for a, b, corrected in _changes(samples.__getitem__, spans, rate, len(samples)):
        result[a:b] = corrected
    return result


def _analysis_copy(file):
    # SciPy 1.18.1 uses a 61-tap FIR for 1:3. Pad each internal edge by
    # its half-width and keep the decimation phase aligned to sample zero.
    halo = 30
    # Include both margins in the four-second input budget.
    block = _ANALYSIS_BLOCK - 2 * halo
    analysis = np.empty((len(file) + 2) // 3)
    for start in range(0, len(file), block):
        end = min(start + block, len(file))
        left = max(0, start - halo)
        file.seek(left)
        down = _voicing_samples(file.read(end + halo - left), 48000)
        offset = (start - left) // 3
        analysis[start // 3 : (end + 2) // 3] = down[
            offset : offset + (end - start + 2) // 3
        ]
    return analysis


def correct_flutter_file(path, *, endings=False):
    """Find pitch on one timeline and edit only the affected PCM16 windows."""
    import soundfile as sf

    with sf.SoundFile(path, "r+") as file:
        rate = file.samplerate
        if rate != 48000 or file.channels != 1 or file.subtype != "PCM_16":
            raise ValueError("語尾補正には48 kHzのモノラルPCM16が必要です。")
        if len(file) < 10 * STEP * rate:
            return
        sound = (
            pm.Sound(_analysis_copy(file), 16000) if endings else pm.Sound(str(path))
        )
        pitch = sound.to_pitch_cc(time_step=STEP, pitch_floor=130, pitch_ceiling=550)
        del sound
        spans = _flutter_spans(pitch, rate, endings)

        def read(part):
            file.seek(part.start)
            return file.read(part.stop - part.start)

        for a, _, corrected in _changes(read, spans, rate, len(file)):
            file.seek(a)
            file.write(corrected)


def _flutter_spans(pitch, rate, endings):
    hz = pitch.selected_array["frequency"]
    times = pitch.xs() * rate
    spans = []
    for left, right in _runs(hz > 0):
        if right - left < 10:
            continue
        notes = 12 * np.log2(hz[left:right])
        contour = gaussian_filter1d(notes, 0.032 / STEP, mode="nearest")
        # Cap the onset at 275 Hz for peaks of 305 Hz or higher.
        smooth_hz = np.exp2(contour / 12)
        onset = np.clip(smooth_hz.max() - 30, 245, 275)
        # Lower the threshold over 50 ms at the end of a voiced stretch.
        # Require 80 ms without voicing so short consonants do not trigger it.
        gap = round(0.080 / STEP)
        if endings and right + gap <= len(hz) and not hz[right : right + gap].any():
            remaining = (len(notes) - np.arange(len(notes))) * STEP
            fade_in = np.clip((0.200 - remaining) / 0.050, 0, 1)
            onset = onset - fade_in * (onset - 180)
        if np.all(smooth_hz <= onset):
            continue
        distance = np.arange(len(notes))
        fade = np.minimum(1, np.minimum(distance, distance[::-1]) / 2)
        weight = np.clip((smooth_hz - onset) / 30, 0, 1) * fade
        weight *= _flutter_weight(notes, contour)
        for start, stop in _runs(weight > 0):
            if stop - start < 7:
                continue
            # With zero-weight endpoints a zero sum also gives a zero integral.
            span = slice(start - 1, stop + 1)
            shift = _bounded_shift((contour[span] - notes[span]) * 0.95, weight[span])
            if np.max(np.abs(shift)) < 0.14:
                continue
            points = times[left:right][span]
            slope = shift * np.log(2) / 12
            areas = np.diff(points) * (slope[1:] + slope[:-1]) / 2
            offset = np.cumulative_sum(areas, include_initial=True)
            a, b = int(np.ceil(points[0])), int(np.floor(points[-1])) + 1
            spans.append((a, b, points, offset))
    return spans


def _changes(read, spans, rate, length):
    for part, group in _windows(spans, rate, length):
        original = read(part)
        result = _correct_window(original, group, part.start)
        if not _degrades_voicing(original, result, rate):
            a, b = group[0][0], group[-1][1]
            yield a, b, result[a - part.start : b - part.start]


def _correct_window(original, group, start):
    result = original.copy()
    for a, b, points, offset in group:
        # Use absolute positions for interpolation and preserve both endpoints.
        pos = np.arange(a + 1, b - 1)
        source = pos - a + np.interp(pos, points, offset)
        lo, hi = a - start, b - start
        result[lo + 1 : hi - 1] = map_coordinates(
            original[lo:hi], [source], mode="nearest"
        )
    return result


def _adjust_hz(times, hz, *, strength=0.56):
    adjusted = hz.copy()
    # Interpolation across unvoiced consonants would couple unrelated syllables.
    for run in np.split(
        np.arange(len(times)), np.flatnonzero(np.diff(times) > 1.5 * STEP) + 1
    ):
        if len(run) < 3:
            continue
        semitones = 12 * np.log2(hz[run])
        contour = gaussian_filter1d(semitones, 0.020 / STEP, mode="nearest")
        # Fade at voicing boundaries and limit the shift even at a pitch tracking error.
        distance = np.minimum(np.arange(len(run)), np.arange(len(run))[::-1])
        fade = np.minimum(1, distance * STEP / 0.020)
        shift = np.clip(strength * (contour - semitones), -0.8, 0.8) * fade
        adjusted[run] *= np.exp2(shift / 12)
    return adjusted


def smooth_pitch(samples, rate, *, strength=0.56):
    """Keep the original duration and apply PSOLA."""
    sound = pm.Sound(samples, rate)
    manipulation = call(sound, "To Manipulation", STEP, 130, 550)
    tier = call(manipulation, "Extract pitch tier")
    if call(tier, "Get number of points") < 3:
        return samples
    times, hz = call(call(tier, "Down to TableOfReal", "Hertz"), "To Matrix").values.T
    adjusted = _adjust_hz(times, hz, strength=strength)
    if np.array_equal(adjusted, hz):
        return samples
    call(tier, "Remove points between", 0, sound.xmax)
    for t, f in zip(times, adjusted, strict=True):
        call(tier, "Add point", t, f)
    return _resynthesize(samples, manipulation, tier)


def shift_pitch(samples, rate, semitones):
    """Translate an entire voiced contour without changing the time axis."""
    if semitones == 0:
        return samples
    return resynthesize_pitch(samples, rate, semitones)


def resynthesize_pitch(samples, rate, semitones):
    """Run the synthesis path even at zero for a matched processing control."""
    sound = pm.Sound(samples, rate)
    manipulation = call(sound, "To Manipulation", STEP, 130, 550)
    tier = call(manipulation, "Extract pitch tier")
    if call(tier, "Get number of points") < 3:
        return samples
    call(tier, "Multiply frequencies", sound.xmin, sound.xmax, 2 ** (semitones / 12))
    return _resynthesize(samples, manipulation, tier)


def _resynthesize(samples, manipulation, tier):
    call([tier, manipulation], "Replace pitch tier")
    result = call(manipulation, "Get resynthesis (overlap-add)").values[0]
    if (
        result.shape != samples.shape
        or not np.isfinite(result).all()
        or not np.any(result)
    ):
        raise RuntimeError("声の揺れを補正した音声が不正です。")
    return (result / max(1.0, np.max(np.abs(result)) / 0.99)).astype(np.float32)
