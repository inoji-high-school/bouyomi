"""Japanese speech synthesis. Adapted from irodori-cpu 0.1.4 read-aloud.py (Apache-2.0)."""

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from importlib import import_module
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "build/irodori-cpu-0.2.1/skills/irodori-cpu/scripts"
sys.path[:0] = [str(ROOT / "src"), str(SCRIPTS)]
import speech_models
from delivery import (
    SCOPES,
    Profile,
    add_guidance_options,
    audit_take,
    default_profile,
    guidance_options,
    resolve_profile,
    select_take,
    valid_style,
    validate_scopes,
)
from pronunciation import Dictionary, default_dictionary
from reading_check import check_reading, load_transcriber
from voices import MODEL_VOICE, Voice, add_voice_option, voice_names

PROGRAM = "bouyomi"
BINARY = ROOT / "bin/irodori-cpu"
# Short pronunciation failures can slip past the prolonged-voicing check.
DEFAULT_PDD = 4
DEFAULT_SPEED = 0.95
# None explicitly requests MeanFlow. Omission selects the preset.
_PRESET_PDD = object()
STANDARD_STEPS = 6
GENTLE_SEED = 813420
RETRY_STEPS = 8
PRESETS = {
    "bright": "excited, playful",
    "animated": "flustered",
    "calm": "soft, low pitch",
}
STEADY = {
    "steps": 8,
    "instructions": "穏やかでやわらかな地声で、声の高さと声量を安定させて、自然に語りかけるように。",
}
RATE = 48000


def split_text(text):
    """Keep each short line together so pauses and quoted dialogue stay in context."""
    for line in text.splitlines():
        line = line.strip()
        while len(line) > 100:
            edges = [
                match.end()
                for match in re.finditer(r"[。！？!?]+[」』）)]*", line[:100])
            ]
            if not edges:
                # Look past the line limit too: a thousands separator may be character 100.
                edges = [
                    match.end()
                    for match in re.finditer(
                        r"[、 ]|(?<!\d)[,，]|[,，](?!\d)", line[:101]
                    )
                    if match.end() <= 100
                ]
            if not edges:
                raise ValueError("100文字以内を目安に句読点か改行を入れてください。")
            yield line[: edges[-1]]
            line = line[edges[-1] :].strip()
        if line:
            yield line


@dataclass(frozen=True)
class Phrasing:
    seeds: list[int]
    pauses: list[int]  # Samples before each line and after the final line.
    instructions: list[str | None] | None = None
    speeds: list[float | None] | None = None
    styles: list[str | None] | None = None
    scopes: list[list[str] | None] | None = None

    def as_json(self):
        result = {
            "seeds": self.seeds,
            "pauses": [n / RATE for n in self.pauses],
        }
        if self.instructions is not None:
            result["instructions"] = self.instructions
        if self.speeds is not None:
            result["speeds"] = self.speeds
        if self.styles is not None:
            result["styles"] = self.styles
        if self.scopes is not None:
            result["scopes"] = self.scopes
        return result


def phrasing(path, seed, count):
    if path is not None:
        return read_phrasing(path, count)
    if seed is not None:
        return Phrasing(
            list(range(seed, seed + count)),
            [0] + [round(0.30 * RATE)] * (count - 1) + [0],
        )
    # Keep the timing and the second line's alternate take from the seven-line sample.
    seeds = list(range(75275, 75275 + count))
    if count > 1:
        seeds[1] = 76276
    gaps = (0.25, 0.28, 0.27, 0.35, 0.43, 0.47)
    pauses = [0.10, *(gaps[i % len(gaps)] for i in range(count - 1)), 0.22]
    return Phrasing(seeds, [round(t * RATE) for t in pauses])


def read_phrasing(path, count):
    data = json.loads(path.expanduser().read_text(encoding="utf-8"))
    optional = {"instructions", "speeds", "styles", "scopes"}
    if not isinstance(data, dict) or data.keys() - optional != {"seeds", "pauses"}:
        raise ValueError(
            "読み方のJSONには seeds、pauses と任意の instructions、speeds、styles、scopes だけを指定してください。"
        )
    seeds, pauses = data["seeds"], data["pauses"]
    if (
        not isinstance(seeds, list)
        or len(seeds) != count
        or any(type(n) is not int or not 0 <= n < 2**53 for n in seeds)
    ):
        raise ValueError(f"seeds に {count} 区間分の乱数を整数で指定してください。")
    if (
        not isinstance(pauses, list)
        or len(pauses) != count + 1
        or any(type(t) not in (int, float) or not 0 <= t <= 10 for t in pauses)
    ):
        raise ValueError(
            f"pauses に先頭と末尾を含む {count + 1} 個の秒数（0〜10）を指定してください。"
        )
    instructions = data.get("instructions")
    if "instructions" in data and (
        not isinstance(instructions, list)
        or len(instructions) != count
        or any(
            s is not None and (not isinstance(s, str) or not s.strip() or "\x00" in s)
            for s in instructions
        )
    ):
        raise ValueError(
            f"instructions に {count} 区間分の話し方か null を指定してください。"
        )
    speeds = data.get("speeds")
    if "speeds" in data and (
        not isinstance(speeds, list)
        or len(speeds) != count
        or any(
            s is not None and (type(s) not in (int, float) or not 0 < s < math.inf)
            for s in speeds
        )
    ):
        raise ValueError(
            f"speeds に {count} 区間分の正の速さか null を指定してください。"
        )
    styles = data.get("styles")
    if "styles" in data and (
        not isinstance(styles, list)
        or len(styles) != count
        or any(v is not None and not valid_style(v) for v in styles)
    ):
        raise ValueError(
            f"styles に {count} 区間分の角括弧なしのタグか null を指定してください。"
        )
    scopes = data.get("scopes")
    if "scopes" in data:
        if not isinstance(scopes, list) or len(scopes) != count:
            raise ValueError(
                f"scopes に {count} 区間分の範囲タグの配列か null を指定してください。"
            )
        for names in scopes:
            if names is not None:
                validate_scopes(names)
    return Phrasing(
        seeds, [round(t * RATE) for t in pauses], instructions, speeds, styles, scopes
    )


def is_call(line):
    return "！" in line or "!" in line


def bright_plan(voice, lines, plan):
    return replace(
        plan,
        instructions=[
            voice.bright_prompt if is_call(line) else voice.instructions
            for line in lines
        ],
    )


def add_pdd_option(parser):
    models = parser.add_mutually_exclusive_group()
    models.add_argument(
        "--rf",
        action="store_true",
        help="Irodori v5 RFで表情・話者・演技指示の強さを調整",
    )
    models.add_argument(
        "--mf", action="store_true", help="MeanFlow を使用（部分読み直し用）"
    )
    models.add_argument(
        "--pdd",
        type=int,
        choices=(2, 4),
        help="標準は DeNA PDD 4ステップ。デコーダーの既定は fast-24k。本人の同意がある声に限ります。",
    )


def worker(
    voice,
    *additional_voices,
    decoder=None,
    pdd=_PRESET_PDD,
    fast=False,
    threads=None,
    turbo=False,
    resident=False,
    pack_int8=False,
    parallel=1,
    rf=False,
    private_model=None,
):
    from irodori_worker import Worker

    if pdd is _PRESET_PDD:
        pdd = 2 if turbo else DEFAULT_PDD
    if turbo:
        fast = True
    registrations = []
    for item in (voice, *additional_voices):
        if item.name == MODEL_VOICE:
            continue
        item.check_file()
        registrations.extend(["--add-voice", f"{item.name}={item.file}"])
    if threads is None:
        threads = 8
        if sys.platform == "linux" and os.uname().machine == "x86_64":
            available = os.process_cpu_count()
            if available is not None and available <= 4:
                threads = min(2, available)
    if private_model is not None:
        model = str(private_model)
        decoder_args = (
            ["--codec-decoder", "fast-24k"]
            if speech_models.is_private_pdd(private_model)
            else []
        )
    elif rf:
        model, decoder_args = speech_models.pull(ROOT, "rf"), []
    else:
        model, decoder_args = speech_models.resolve(ROOT, pdd, decoder)
    command = [
        str(BINARY),
        "worker",
        model,
        *decoder_args,
        *registrations,
        *(["--steps", "4"] if pdd is None and not rf else []),
        "--precision",
        "int8" if fast else "f32",
        "--threads",
        str(threads),
    ]
    if parallel > 1:
        if resident or parallel > threads:
            raise ValueError("並列数はスレッド数以下にして、常駐を無効にしてください。")
        command.extend(["--parallel", str(parallel)])
    if resident:
        from resident import acquire

        return acquire(command)
    return Worker(command, pack_int8=turbo or pack_int8)


def speech_request(
    line, *, voice, seed, speed, steady, style=None, scopes=(), **options
):
    text = (voice.prefix if style is None else style) + line
    for name in reversed(scopes):
        text = f"<{name}>{text}</{name}>"
    return (
        text,
        voice.name,
        dict(speed=speed, seed=seed, **(STEADY if steady else {}), **options),
    )


def synthesize_pcm(engine, line, i, *, audit=False, **options):
    text, name, request = speech_request(line, **options)
    pcm, error = engine.speak(text, name, **request)
    if error:
        raise ValueError(f"{i + 1}区間目で合成できません。{error['message']}")
    if not audit and "on_chunk" not in options and (not pcm or not any(pcm)):
        raise RuntimeError("音声が空です。")
    return pcm


def ordered_pcm(process, requests, max_pending):
    """Bound both outstanding jobs and out-of-order results to one window."""
    import base64

    pending = {}
    sequences = {}
    finished = set()
    source = enumerate(requests)
    current = 0
    while True:
        while len(pending) < max_pending:
            item = next(source, None)
            if item is None:
                break
            i, (text, voice, options) = item
            request = dict(
                type="synthesize", id=str(i), text=text, voice=voice, **options
            )
            process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            pending[i] = bytearray()
            sequences[i] = 0
        if not pending:
            return
        process.stdin.flush()
        while current not in finished:
            line = process.stdout.readline()
            if not line:
                raise RuntimeError("並列合成中に合成器が終了しました。")
            reply = json.loads(line)
            i = int(reply["id"])
            if i not in pending or i in finished:
                raise RuntimeError("並列合成の応答IDが一致しません。")
            if reply["type"] == "chunk":
                if reply["seq"] != sequences[i]:
                    raise RuntimeError(f"{i + 1}区間目の音声の順番が不正です。")
                sequences[i] += 1
                pending[i].extend(base64.b64decode(reply["pcm"], validate=True))
            elif reply["type"] == "end":
                if len(pending[i]) != reply["samples"] * 2 or not any(pending[i]):
                    raise RuntimeError(f"{i + 1}区間目の音声が空か不完全です。")
                finished.add(i)
            elif reply["type"] == "error":
                raise ValueError(
                    f"{i + 1}区間目で合成できません。{reply['error']['message']}"
                )
            else:
                raise RuntimeError("並列合成の応答が不正です。")
        finished.remove(current)
        del sequences[current]
        yield pending.pop(current)
        current += 1


def float_samples(pcm):
    import numpy as np

    return np.multiply(np.frombuffer(pcm, dtype="<i2"), 1 / 32768, dtype=np.float32)


def synthesize_line(engine, line, i, *, read_pcm=float_samples, **options):
    return read_pcm(synthesize_pcm(engine, line, i, **options))


OUTPUT_GAIN = 10 ** (-3.5 / 20)


def mp3_command(dest, *source):
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-n",
        *source,
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(dest),
    ]


@contextmanager
def reply_writer(dest):
    if dest.suffix == ".mp3":
        cmd = mp3_command(
            dest, "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0"
        )
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            assert encoder.stdin is not None
            # Close stdin before waiting, including when synthesis aborts.
            # The caller publishes the temporary MP3 only on success.
            yield encoder.stdin.write
        if encoder.returncode:
            raise subprocess.CalledProcessError(encoder.returncode, cmd)
    else:
        import wave

        with dest.open("xb") as f, wave.open(f, "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            yield out.writeframesraw


def fade_edges(samples):
    import numpy as np

    ramp = np.linspace(0, 1, 240)
    samples[:240] *= ramp
    samples[-240:] *= ramp[::-1]


def save_replies(dest, plan, requests, *, waveform_repair=False):
    """Stream gain-adjusted PCM to the requested encoder in line order."""
    frames = 0
    with reply_writer(dest) as write:

        def send(pcm):
            nonlocal frames
            write(pcm)
            frames += len(pcm) // 2

        for i, synthesize in enumerate(requests):
            send(bytes(plan.pauses[i] * 2))
            start = frames
            if waveform_repair:
                import numpy as np

                from pause_repair import repair_pauses

                multi = len(plan.seeds) > 1
                samples = repair_pauses(float_samples(synthesize()), trim=multi)
                if multi:
                    fade_edges(samples)
                send(np.floor(samples * OUTPUT_GAIN * 32768).astype("<i2").tobytes())
            else:
                synthesize(file_gain=OUTPUT_GAIN, on_chunk=send)
            if frames == start:
                raise RuntimeError("音声が空です。")
            print(
                f"{i + 1}/{len(plan.seeds)}  seed={plan.seeds[i]}  {(frames - start) / RATE:.2f}秒",
                file=sys.stderr,
            )
        send(bytes(plan.pauses[-1] * 2))
    return frames / RATE


def output_path(path, fmt, *, directory=ROOT / "output"):
    if path is None:
        path = directory / f"{PROGRAM}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    path = path.expanduser().absolute()
    if not path.suffix:
        path = path.with_suffix("." + (fmt or "mp3"))
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".wav") or (fmt and suffix != "." + fmt):
        raise ValueError(
            "保存先の拡張子は .mp3 または .wav で、指定した形式に合わせてください。"
        )
    if os.path.lexists(path):
        raise ValueError(f"未使用のファイル名を指定してください。{path}")
    return path


def encode_mp3(source):
    dest = source.with_suffix(".mp3")
    subprocess.run(mp3_command(dest, "-i", str(source)), check=True)
    return dest


def write_candidate(path, x):
    import soundfile as sf

    sf.write(path, x * OUTPUT_GAIN, RATE, subtype="PCM_16")


def _prepare_reading():
    # A single thread imports the numerical libraries in order. The C++
    # worker can load its voice while Python prepares the first reading.
    for module in ("soundfile", "reread", "stability"):
        import_module(module)


def direct_reply(lines, repair_pauses, continue_lines, parallel):
    return len(lines) == 1 or (repair_pauses and not continue_lines and parallel == 1)


def render(
    lines,
    plan,
    speed,
    dest,
    *,
    voice,
    steady=False,
    style=None,
    scopes=(),
    voice_caption=None,
    bright=False,
    smooth=False,
    retake=False,
    pending_speaker=None,
    focus=None,
    drafts=None,
    clips=None,
    check_articulation=False,
    auto_pauses=False,
    before_pause_adjustment=None,
    pronounce=None,
    radio_pauses=None,
    transcribe=None,
    shared_engine=None,
    decoder=None,
    pdd=_PRESET_PDD,
    mf_steps=None,
    guidance=None,
    private_model=None,
    audit_takes=False,
    direction=None,
    startup_pool=None,
    fast=False,
    threads=None,
    continue_lines=False,
    turbo=False,
    resident=False,
    repair_pauses=False,
    parallel=1,
):
    if pdd is _PRESET_PDD:
        pdd = 2 if turbo else DEFAULT_PDD
    meanflow = pdd is None and guidance is None
    waveform_repair = repair_pauses and speech_models.uses_fast_decoder(pdd, decoder)
    trim_edges = len(lines) > 1 and not (direction and direction.preserve_edges)
    pending = (
        startup_pool.submit(_prepare_reading) if startup_pool is not None else None
    )
    with ExitStack() as resources:
        engine = shared_engine
        if engine is None:
            engine = resources.enter_context(
                closing(
                    worker(
                        voice,
                        decoder=decoder,
                        pdd=pdd,
                        fast=fast,
                        threads=threads,
                        turbo=turbo,
                        resident=resident,
                        pack_int8=fast and repair_pauses,
                        parallel=parallel,
                        rf=guidance is not None,
                        private_model=private_model,
                    )
                )
            )
        if pending is not None and meanflow:
            pending.result()

        if pronounce is None:
            pronounce = default_dictionary()
        if engine.rate != RATE:
            raise RuntimeError("音声モデルのサンプルレートが違います。")

        def line_options(i):
            line_speed = plan.speeds[i] if plan.speeds is not None else None
            options = {
                "voice": voice,
                "seed": plan.seeds[i],
                "speed": speed if line_speed is None else line_speed,
                "steady": steady,
                "style": style,
                "scopes": scopes,
            }
            if audit_takes:
                options["audit"] = True
            if voice_caption is not None:
                options["voice_caption"] = voice_caption
            if guidance:
                options.update(guidance)
            if plan.styles is not None and plan.styles[i] is not None:
                options["style"] = f"[{plan.styles[i].strip()}] "
            if plan.scopes is not None and plan.scopes[i] is not None:
                options["scopes"] = plan.scopes[i]
            if direction and direction.events[i]:
                options["style"] = (
                    options["style"] or ""
                ) + f"[{direction.events[i]}] "
            if repair_pauses and not waveform_repair:
                options["repair_pauses"] = "trim" if trim_edges else "keep"
            if plan.instructions is not None and plan.instructions[i] is not None:
                options["instructions"] = plan.instructions[i]
            return options

        # The CLI excludes retakes and analysis in turbo mode.
        if (
            turbo
            and direct_reply(lines, repair_pauses, continue_lines, parallel)
            and clips is None
            and drafts is None
            and not (
                smooth
                or retake
                or bright
                or check_articulation
                or transcribe
                or pending_speaker
            )
        ):
            requests = (
                partial(synthesize_pcm, engine, pronounce(line), i, **line_options(i))
                for i, line in enumerate(lines)
            )
            return save_replies(dest, plan, requests, waveform_repair=waveform_repair)

        import numpy as np
        import soundfile as sf

        import pause_repair

        if pending_speaker is not None:
            from matching import refine
        if retake:
            from retake import retake_phrase
        if smooth:
            from stability import smooth_pitch

        out = resources.enter_context(
            sf.SoundFile(dest, "x", samplerate=RATE, channels=1, subtype="PCM_16")
        )

        def read_pcm(pcm):
            samples = float_samples(pcm)
            if waveform_repair:
                return pause_repair.repair_pauses(samples, trim=trim_edges)
            return samples

        spoken_lines = map(pronounce, lines)
        batch = None
        if parallel > 1:
            from itertools import tee

            spoken_lines, ahead = tee(spoken_lines)
            requests = (
                speech_request(spoken, **line_options(i))
                for i, spoken in enumerate(ahead)
            )
            # One extra job keeps a lane busy when a later line finishes first.
            batch = ordered_pcm(engine.process, requests, parallel + 1)

        previous = None
        for i, (line, spoken) in enumerate(zip(lines, spoken_lines, strict=True)):
            synthesize = partial(
                synthesize_line, engine, spoken, i, read_pcm=read_pcm, **line_options(i)
            )
            if previous is not None:
                synthesize = partial(synthesize, previous=previous)
            if meanflow and (mf_steps is not None or check_articulation):
                synthesize = partial(synthesize, steps=mf_steps or STANDARD_STEPS)
            x = synthesize() if batch is None else read_pcm(next(batch))
            if i == 0 and pending is not None and not meanflow:
                pending.result()
            seed = plan.seeds[i]
            if direction:
                x, seed, synthesize = direction.choose(
                    i, spoken, x, seed, synthesize, line_options(i)["speed"]
                )
            if bright and voice.high_hz is not None:
                from reread import lower_high_take

                retries = (
                    partial(synthesize, style=f"[{tag}] ")
                    for tag in ("excited, cheerful, smiling", "happy, playful, warm")
                )
                chosen = lower_high_take(x, retries, voice.high_hz)
                if chosen is not None:
                    x, synthesize = chosen
                    print(f"{i + 1}区間目  高音を抑えた読みを採用", file=sys.stderr)
            if check_articulation:
                from reread import restore_articulation, shorter_pause_take

                detailed = synthesize
                chosen, report = x, None
                if meanflow:
                    detailed = partial(synthesize, steps=RETRY_STEPS)
                    chosen, report = restore_articulation(x, detailed)
                if report:
                    print(
                        f"{i + 1}区間目  {RETRY_STEPS}ステップと比較  {report}",
                        file=sys.stderr,
                    )
                if chosen is not x:
                    # A later local retake must use the same sampling steps.
                    x, synthesize = chosen, detailed
                elif auto_pauses and not report and 30 <= len(line) < 50:
                    expressive = partial(synthesize, instructions=voice.expressive)
                    take = shorter_pause_take(
                        x,
                        partial(synthesize, instructions=voice.shorter_pause),
                        expressive,
                        gain=OUTPUT_GAIN,
                    )
                    if take is not None:
                        if before_pause_adjustment is not None:
                            before_pause_adjustment(i, x)
                        x, synthesize = take
                        detail = "（抑揚を維持）" if synthesize is expressive else ""
                        print(
                            f"{i + 1}区間目  間を短くした読みを採用{detail}",
                            file=sys.stderr,
                        )
            y = smooth_pitch(x, RATE) if smooth else x
            if retake:
                y, report = retake_phrase(x, synthesize)
                print(f"{i + 1}区間目の部分リテイク  {report}", file=sys.stderr)
            speaker = pending_speaker.result() if pending_speaker is not None else None
            if speaker is not None:
                windows = None if focus is None else focus.get(i + 1, [])
                y, reports = refine(y, synthesize, speaker.score, windows)
                for message in reports:
                    print(f"{i + 1}区間目  {message}", file=sys.stderr)
            if audit_takes:
                y, seed = select_take(y, seed, synthesize, i, RATE)
                x = y
            if transcribe is not None:

                def retry_reading(new_seed, generate=synthesize, matcher=speaker):
                    take = partial(generate, seed=new_seed)
                    audio = take()
                    if matcher is not None:
                        audio, _ = refine(audio, take, matcher.score)
                    return audio

                candidate, candidate_seed = check_reading(
                    line,
                    spoken,
                    y,
                    seed,
                    retry_reading,
                    transcribe,
                    voice.output / "reading-errors.jsonl",
                    audit=partial(audit_take, rate=RATE) if audit_takes else None,
                )
                if candidate_seed != seed:
                    x = y = candidate
                    seed = candidate_seed
            if continue_lines and i + 1 < len(lines):
                # Keep the selected take before trimming, fades and output gain.
                previous = (
                    spoken,
                    (y * 32768).clip(-32768, 32767).astype("<i2").tobytes(),
                )
            if trim_edges and not repair_pauses:
                y = y[pause_repair.trim_bounds(x)]
            if len(lines) > 1:
                fade_edges(y)
            if direction:
                y = direction.compact(i, y)
            if radio_pauses is not None:
                from filler_pauses import adjust

                y = adjust(y, spoken, radio_pauses)
            padding = plan.pauses[i]
            if direction:
                padding = direction.padding(i, y * OUTPUT_GAIN, padding)
            gap = np.zeros(padding, dtype="float32")
            if drafts is not None:
                drafts.extend((gap, y))
            if clips is not None:
                clips.append(y)
            if direction:
                direction.save(i, y * OUTPUT_GAIN, len(gap))
            out.write(gap)
            out.write(y * OUTPUT_GAIN)
            print(
                f"{i + 1}/{len(lines)}  seed={seed}  {len(y) / RATE:.2f}秒",
                file=sys.stderr,
            )
        if plan.pauses[-1]:
            tail = np.zeros(plan.pauses[-1], dtype="float32")
            out.write(tail)
            if drafts is not None:
                drafts.append(tail)
        if direction:
            direction.finish()
        return out.tell() / RATE


def finish_single_voice(path, *, endings=False):
    """Apply the high-register correction once, before scoring or encoding."""
    from stability import correct_flutter_file

    correct_flutter_file(path, endings=endings)


def sentence_input(source, *, first_only=False, stops="。"):
    """Commit at an unquoted Japanese full stop, without waiting for a newline."""
    closing_marks = dict(zip("「『（(【“〈《[", "」』）)】”〉》]", strict=True))
    stack = []
    buffer = []
    start = 0
    for offset, char in enumerate(iter(lambda: source.read(1), "")):
        if char == "\n":
            if buffer:
                yield start, "".join(buffer)
                if first_only:
                    yield from line_input(source, offset + 1)
                    return
                buffer.clear()
            stack.clear()
            continue
        if not buffer and (char.isspace() or char == "。"):
            continue
        if not buffer:
            start = offset
        if stack and char == stack[-1]:
            stack.pop()
        elif char == '"':
            stack.append(char)
        elif char in closing_marks:
            stack.append(closing_marks[char])
        buffer.append(char)
        if char in stops and not stack:
            yield start, "".join(buffer)
            if first_only:
                yield from line_input(source, offset + 1)
                return
            buffer.clear()
    if buffer:
        yield start, "".join(buffer)


def line_input(source, offset=0):
    for raw in source:
        yield offset, raw
        offset += len(raw)


def stream_segments(source, sentences, first_only=False):
    """Keep offsets in the original decoded text, before pronunciation changes."""
    chunks = (
        sentence_input(source, first_only=first_only)
        if sentences or first_only
        else line_input(source)
    )
    for offset, raw in chunks:
        cursor = 0
        for line in split_text(raw):
            cursor = raw.index(line, cursor) + len(line)
            yield line, offset + cursor


class StreamWorker:
    """Do not reserve a resident worker while waiting for input or playback."""

    rate = RATE

    def __init__(self, open_worker):
        self.open_worker = open_worker

    def speak(self, *args, **kwargs):
        with closing(self.open_worker()) as engine:
            if engine.rate != RATE:
                raise RuntimeError("音声モデルのサンプルレートが違います。")
            return engine.speak(*args, **kwargs)


def stop_stream(signum, frame):
    # Unwind the stream's temporary files and worker lease on caller cancellation.
    raise SystemExit(128 + signum)


def stream_audio(
    engine,
    voice,
    pronounce,
    source,
    sink,
    *,
    turbo=False,
    auto_pauses=True,
    seed=75275,
    progress=None,
    sentences=False,
    first_only=False,
    chunks=False,
    style=None,
    scopes=(),
    voice_caption=None,
    instructions=None,
):
    """Emit audio, reporting PCM boundaries only after a successful flush."""
    import wave
    from tempfile import TemporaryDirectory

    if chunks and not turbo:
        raise ValueError("分割出力はturbo専用です。")
    if engine.rate != RATE:
        raise RuntimeError("音声モデルのサンプルレートが違います。")
    frames = 0

    def send(pcm):
        nonlocal frames, audible
        if sink.write(pcm) != len(pcm):
            raise OSError("音声を最後まで書き込めませんでした。")
        sink.flush()
        frames += len(pcm) // 2
        if chunks and not audible:
            audible = any(pcm)

    with nullcontext() if turbo else TemporaryDirectory() as directory:
        for i, (line, end_char) in enumerate(
            stream_segments(source, sentences, first_only)
        ):
            if "\x00" in line:
                raise ValueError("原稿にヌル文字が含まれています。")
            if not 0 <= seed + i < 2**53:
                raise ValueError("乱数の範囲を確認してください。")
            prompt = instructions or (
                voice.long_instructions if len(line) >= 50 else voice.instructions
            )
            audible = False
            if directory is None:
                pcm = synthesize_pcm(
                    engine,
                    pronounce(line),
                    i,
                    voice=voice,
                    speed=DEFAULT_SPEED,
                    seed=seed + i,
                    steady=False,
                    **({"instructions": prompt} if prompt is not None else {}),
                    style=style,
                    scopes=scopes,
                    **(
                        {"voice_caption": voice_caption}
                        if voice_caption is not None
                        else {}
                    ),
                    **({"on_chunk": send} if chunks else {}),
                )
            else:
                path = Path(directory) / "segment.wav"
                plan = replace(phrasing(None, seed + i, 1), instructions=[prompt])
                from concurrent.futures import ThreadPoolExecutor

                # Overlap the first synthesis with imports, then release the
                # thread before waiting for another line of input.
                preload = i == 0 and isinstance(engine, StreamWorker)
                startup = (
                    ThreadPoolExecutor(max_workers=1) if preload else nullcontext()
                )
                with startup as pool:
                    render(
                        [line],
                        plan,
                        DEFAULT_SPEED,
                        path,
                        voice=voice,
                        shared_engine=engine,
                        voice_caption=voice_caption,
                        style=style,
                        scopes=scopes,
                        startup_pool=pool,
                        check_articulation=True,
                        auto_pauses=auto_pauses,
                        pronounce=pronounce,
                    )
                finish_single_voice(path)
                with wave.open(str(path), "rb") as wav:
                    pcm = wav.readframes(wav.getnframes())
                path.unlink()
            if not chunks:
                send(pcm)
            elif not audible:
                raise RuntimeError("音声が空です。")
            if progress is not None:
                event = {
                    "segment": i + 1,
                    "seed": seed + i,
                    "end_frame": frames,
                    "end_char": end_char,
                }
                print("bouyomi.segment", json.dumps(event), file=progress, flush=True)


def directed_lines(text, *, v4=False):
    from io import StringIO

    lines = []
    for paragraph in text.splitlines():
        pending_text = ""
        if "<" in paragraph or "[" in paragraph:
            lines.extend(split_text(paragraph))
            continue
        for offset, chunk in sentence_input(StringIO(paragraph), stops="。？！?!"):
            pending_text += chunk
            # v4 can repeat a short greeting when it is synthesized alone.
            if (
                v4
                and len(pending_text) < 9
                and chunk.endswith("。")
                and paragraph[offset + len(chunk) :].strip()
            ):
                pending_text = pending_text[:-1] + "、"
                continue
            if v4 or len(pending_text) >= 9:
                lines.extend(split_text(pending_text))
                pending_text = ""
        lines.extend(split_text(pending_text))
    return lines


def main():
    start = perf_counter()
    if sys.argv[1:2] == ["analyze-radio"] and len(sys.argv) > 2:
        from radio import analyze

        analyze(sys.argv[2:])
        return
    if sys.argv[1:2] == ["studio"] and len(sys.argv) > 2:
        from studio import run

        run(sys.argv[2:])
        return
    if (
        sys.argv[1:2] == ["resident"]
        and len(sys.argv) == 3
        and sys.argv[2] in ("on", "off", "status", "restart")
    ):
        from resident import control

        control(sys.argv[2])
        return
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        epilog="初回は ./setup.sh、更新は bouyomi update、環境の再設定は bouyomi setup。コマンド名を読むには bouyomi -- update のように指定します。",
        description="文章を読み上げ、MP3 または WAV に保存します。通常のファイル出力は --balanced が既定です。詳細は docs/options.md、制作ツールは bouyomi studio --help を参照してください。",
    )
    src = parser.add_mutually_exclusive_group(required=True)
    identity = parser.add_mutually_exclusive_group()
    add_voice_option(identity)
    identity.add_argument(
        "--voice-caption", help="登録した声を使わず言葉で声質を指定（v5 RF・PDD）"
    )
    add_pdd_option(parser)
    parser.add_argument(
        "--profile",
        metavar="NAME",
        help="話し方を選択。standard で設定ファイルの指定を解除",
    )
    parser.add_argument(
        "--studio-dir",
        type=Path,
        help="全候補、採用理由、Studio用のタイムラインを新しいフォルダに保存",
    )
    parser.add_argument(
        "--studio-master",
        action="store_true",
        help="--studio-dir に Studio で結合した master.wav と再生位置も保存（Node.js が必要）",
    )
    parser.add_argument(
        "--candidates", type=int, choices=range(1, 9), help="区間ごとに比較する候補の数"
    )
    add_guidance_options(parser)
    parser.add_argument(
        "--audit-takes",
        action="store_true",
        help="無音・音割れ・語尾の途切れを調べ、検査で最大2回再合成",
    )
    parser.add_argument(
        "--balanced",
        action="store_true",
        help="PDD 4を8ビットで計算し、間の短い雑音と高音や語尾の震えを補正",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="PDD 4を32ビットで計算し、間の調整と高音の補正を使う。指定がなければ --balanced が既定",
    )
    parser.add_argument(
        "--repair-pauses",
        action="store_true",
        help="間や語尾の短い音を検出し、静かな部分を使って波形を作り直す",
    )
    parser.add_argument(
        "--turbo",
        action="store_true",
        help="fast-24kと8ビットの重みを使い、高音補正と読み直しを省略。既定はPDD 2（未取得なら約1.76 GBを自動取得）。標準モデルを使うには --pdd 4",
    )
    parser.add_argument(
        "--stream-chunks",
        action="store_true",
        help="turboの逐次出力で、区間の合成途中から音声を返す",
    )
    src.add_argument(
        "--stream",
        action="store_true",
        help="標準入力から1行ずつ読み、48 kHz モノラルのPCM16を標準出力へ送る",
    )
    src.add_argument(
        "--stream-first",
        action="store_true",
        help="最初だけ引用外の句点か改行で読み始め、続きは改行で区切る",
    )
    src.add_argument(
        "--stream-sentences",
        action="store_true",
        help="標準入力の引用外の句点（。）か改行で合成を始め、PCM16を順に返す",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="PDDを8ビットで計算し、間の再合成を既定で省く（声や抑揚が変わります）",
    )
    parser.add_argument(
        "--parallel",
        type=int,
        default=1,
        help="常駐しないturboのファイル合成で並列に読む行数",
    )
    parser.add_argument("--threads", type=int, help="合成器のCPUスレッド数")
    parser.add_argument(
        "--continue-lines",
        action="store_true",
        help="直前の区間の音声と読みを引き継ぐ（PDD 4・RF用、時間とメモリが増えます）",
    )
    parser.add_argument(
        "--mf-steps",
        type=int,
        choices=(4, 6),
        help="--mf の初回合成のステップ数を指定します。切れ目の確認で読み直すときは8ステップです。",
    )
    parser.add_argument(
        "--decoder",
        choices=("dena-768", "dena-384", "fast-24k"),
        help="fast-24k は24 kHzで生成し48 kHzで保存します。本人の明示的な同意がある声に限ります。",
    )
    src.add_argument(
        "--list-voices", action="store_true", help="手元にあるボイス名を一覧表示"
    )
    src.add_argument("text", nargs="?", help="読み上げる文")
    src.add_argument("-f", "--file", help="UTF-8の原稿。標準入力は -")
    src.add_argument(
        "--score",
        type=Path,
        nargs="+",
        help="保存済みの音声と元録音の類似度をJSONで表示",
    )
    dictionary = parser.add_mutually_exclusive_group()
    dictionary.add_argument(
        "--dictionary", type=Path, help="読みを追加、上書きするJSON"
    )
    dictionary.add_argument(
        "--no-dictionary", action="store_true", help="原稿の表記をそのまま合成に使う"
    )
    parser.add_argument(
        "--print-reading", action="store_true", help="合成に使う表記だけを表示"
    )
    parser.add_argument(
        "--radio-pauses",
        type=Path,
        metavar="JSON",
        help="録音から測った言いよどみ前後の間を使う",
    )
    parser.add_argument(
        "--check-reading",
        action="store_true",
        help="開発・品質検証用。音声認識で標準と gentle の読みを照合し、不一致の区間を一度読み直す",
    )
    parser.add_argument(
        "--auto-pauses",
        action=argparse.BooleanOptionalAction,
        help="通常の読み方と gentle で、30〜49文字の文の間が長いときに別の読みと比較（--full で有効、--balanced では既定で省略）",
    )
    parser.add_argument(
        "--match",
        action=argparse.BooleanOptionalAction,
        help="--mf では録音と WavLM があれば自動で声を比較。--match は比較必須、--no-match は省略",
    )
    parser.add_argument(
        "--focus", type=Path, help="--match で調整する区間を指定したJSON"
    )
    parser.add_argument(
        "--reference-dir", type=Path, help="比較用の録音を置いたフォルダ"
    )
    parser.add_argument(
        "-o", "--output", type=Path, help="新しい .mp3 または .wav のパス"
    )
    parser.add_argument(
        "--format", choices=("mp3", "wav"), help="保存形式（既定は mp3）"
    )
    reading = parser.add_mutually_exclusive_group()
    reading.add_argument(
        "--phrasing",
        type=Path,
        help="区間ごとの乱数、間、話し方、速さを指定するJSON",
    )
    reading.add_argument(
        "--seed",
        type=int,
        help="指定した乱数から区間ごとに1ずつ増やします。ファイル保存時の区間の間は0.30秒です。",
    )
    parser.add_argument(
        "--speed",
        type=float,
        help="合成時の速さ。標準は0.95倍、gentle は1.0倍、ほかの読み方は0.93倍",
    )
    parser.add_argument(
        "--scope",
        action="append",
        choices=SCOPES,
        default=[],
        help="区間全体にかける範囲タグ。複数指定すると先頭から外側に重ねます。",
    )
    parser.add_argument(
        "--instructions", help="全区間に使う話し方の指示。例「落ち着いた地声で話す。」"
    )
    delivery = parser.add_mutually_exclusive_group()
    delivery.add_argument(
        "--style", help="標準の話し方を置き換える英語タグ。例 'cheerful, gentle'"
    )
    delivery.add_argument(
        "--mode",
        choices=(*PRESETS, "gentle"),
        help="gentle はゆったりした会話、bright は弾む声、animated は戸惑う声、calm は静かな低めの声。",
    )
    parser.add_argument(
        "--steady",
        action="store_true",
        help="柔らかい声で抑揚を控えめに読む（8ステップ）",
    )
    correction = parser.add_mutually_exclusive_group()
    correction.add_argument(
        "--retake",
        action="store_true",
        help="声が細かく震える短い部分だけを最大3回読み直し、条件を満たす候補を使います。",
    )
    correction.add_argument(
        "--smooth",
        action="store_true",
        help="語尾や間を残しながら、声の高さの細かな揺れを抑えます。",
    )
    parser.add_argument(
        "--polish",
        action="store_true",
        help="通し音声の声の揺れと音色を調整し、両案を比較して保存",
    )
    parser.add_argument(
        "--reduce-hiss",
        action="store_true",
        help="発話の間の静かな部分だけ高域の雑音を抑える",
    )
    parser.add_argument("--play", action="store_true", help="保存後に再生")
    parser.add_argument(
        "--resident",
        action="store_true",
        help="PDDの合成器を次回も使う。resident on による自動適用は --turbo のみ。",
    )
    parser.add_argument(
        "--stream-progress",
        action="store_true",
        help="区間ごとの出力位置と乱数を標準エラーに通知",
    )
    parser.set_defaults(voice=None)
    args = parser.parse_args()
    explicit_voice = args.voice is not None
    if args.voice_caption is not None:
        if (
            not args.voice_caption.strip()
            or args.mf
            or args.steady
            or args.match
            or args.retake
            or args.focus
            or args.polish
            or args.score
            or args.list_voices
            or args.print_reading
        ):
            parser.error(
                "--voice-caption は RF または PDD の合成時に声質を指定してください。"
            )
        args.voice = Voice(MODEL_VOICE, gentle_instructions="ゆっくり、やさしく話す。")
    if args.profile is None and not (
        args.mode
        or args.steady
        or args.auto_pauses
        or args.score
        or args.list_voices
        or args.print_reading
        or args.style is not None
        or args.scope
        or args.instructions is not None
        or args.phrasing
    ):
        args.profile = default_profile(ROOT)
    if args.profile == "standard":
        args.profile = None
    explicit_prompt = args.style is not None or args.instructions is not None
    try:
        profile = (
            resolve_profile(ROOT, args.profile) if args.profile else Profile("", "")
        )
        if not explicit_voice and not args.voice_caption:
            from voices import default_voice, load_voice

            chosen = (
                Voice(MODEL_VOICE)
                if profile.model in ("v4", "drama")
                else profile.voice or default_voice()
            )
            args.voice = chosen
            if isinstance(chosen, str):
                args.voice = load_voice(chosen)
                args.voice.check_file()
        if profile.voice and args.voice.name != profile.voice:
            profile = replace(profile, references=None)
        validate_scopes(args.scope)
    except ValueError as exc:
        parser.error(str(exc))
    if args.instructions is not None:
        if not args.instructions.strip():
            parser.error("--instructions に話し方を指定してください。")
        if args.steady or args.mode in ("gentle", "bright"):
            parser.error(
                "--instructions は --steady、--mode gentle、bright と併用できません。"
            )
    directed = bool(args.scope or args.instructions or args.style is not None)
    args.stream = args.stream or args.stream_sentences or args.stream_first
    if (
        profile.model == "auto"
        and profile.measurements
        and not (
            args.pdd
            or args.turbo
            or args.fast
            or args.mf
            or args.balanced
            or args.full
            or args.stream
        )
    ):
        from delivery import RF_SCALES, RF_TIMES

        if any(
            getattr(args, k) is not None
            for k in (
                *RF_SCALES,
                *RF_TIMES,
                "cfg_guidance_mode",
                "speaker_kv_scale",
                "speaker_kv_max_layers",
            )
        ):
            args.rf = True
    if args.candidates:
        profile = replace(profile, candidates=args.candidates)
    studio_engine = None
    explicit_engine = (
        args.fast
        or args.turbo
        or args.balanced
        or args.full
        or args.pdd
        or args.rf
        or args.mf
        or args.decoder
        or args.match
        or args.retake
        or args.focus
        or args.continue_lines
        or args.polish
        or args.smooth
    )
    if explicit_engine and profile.model in ("v4", "drama"):
        parser.error(
            "v4 と Drama のプロファイルは他のエンジンの指定や専用オプションと併用できません。"
        )
    if not explicit_engine:
        if profile.model in ("v4", "drama"):
            from studio_engine import StudioEngine

            if (
                args.stream
                or args.voice_caption
                or args.resident
                or args.repair_pauses
                or args.threads
                or args.mf_steps
                or args.voice.name != MODEL_VOICE
            ):
                parser.error(
                    "Studio 用のモデルではファイル合成と専用の voice_file を使ってください。"
                )
            if profile.model == "drama" and args.speed is not None:
                parser.error("Drama は --speed 非対応です。")
            studio_engine = StudioEngine(profile)
            args.full = True
        elif profile.model != "auto":
            setattr(args, profile.model, True)
        elif profile.measurements and args.stream:
            args.turbo = True
    if args.studio_master and not args.studio_dir:
        parser.error("--studio-master は --studio-dir と一緒に指定してください。")
    if (args.studio_dir or args.candidates) and (
        args.stream
        or args.turbo
        or args.print_reading
        or args.list_voices
        or args.score
    ):
        parser.error("--studio-dir と --candidates は通常のファイル合成専用です。")
    if args.profile and args.mode:
        parser.error("--profile と --mode はどちらか一つを指定してください。")
    if (
        args.profile or args.audit_takes or args.rf or args.scope or args.instructions
    ) and (args.score or args.print_reading or args.list_voices):
        parser.error("プロファイル・音声検査・RF は合成専用です。")
    if args.profile and (args.steady or args.auto_pauses):
        parser.error("--profile と --steady、--auto-pauses は演技指示が競合します。")
    if args.audit_takes and (
        args.stream
        or args.turbo
        or args.match
        or args.focus
        or args.retake
        or args.steady
        or args.polish
        or args.smooth
    ):
        parser.error("--audit-takes は通常のファイル合成で指定してください。")
    if args.rf and (
        args.balanced
        or args.full
        or args.fast
        or args.turbo
        or args.resident
        or args.stream
        or args.decoder
        or args.repair_pauses
        or args.match
        or args.focus
        or args.steady
        or args.retake
        or args.polish
    ):
        parser.error("--rf は専用のモデルとデコーダーでファイルに合成します。")
    try:
        guidance = guidance_options(args)
    except ValueError as exc:
        parser.error(str(exc))
    if args.voice.name == MODEL_VOICE and any(
        key.startswith("speaker_kv_") or key == "cfg_scale_speaker" for key in guidance
    ):
        parser.error("話者の誘導には登録した声が必要です。")
    if args.stream_chunks and not (args.turbo and args.stream):
        parser.error(
            "--stream-chunks には --turbo と --stream、--stream-first、--stream-sentences のいずれかが必要です。"
        )
    if args.stream_progress and not args.stream:
        parser.error(
            "--stream-progress には --stream、--stream-first、--stream-sentences のいずれかが必要です。"
        )
    if args.stream and args.seed is not None and not 0 <= args.seed < 2**53:
        parser.error("乱数の範囲を確認してください。")
    if args.full and args.balanced:
        parser.error("--full と --balanced は併用できません。")
    model_selected = (
        args.pdd is not None
        or args.mf
        or args.rf
        or args.decoder
        or args.balanced
        or args.full
        or args.repair_pauses
        or args.continue_lines
        or args.steady
        or args.retake
        or args.focus
        or args.match
        or args.polish
        or args.smooth
        or args.score
        or args.list_voices
        or args.print_reading
    )
    private_model = None
    if not model_selected and args.voice.name == "default":
        private_model = speech_models.default_model(ROOT)
        if speech_models.is_private_pdd(private_model):
            print(f"専用 PDD 2 モデル {private_model.stem[5:17]}", file=sys.stderr)
        elif private_model:
            print(f"専用 RF モデル {private_model.stem[:12]}", file=sys.stderr)
    if not model_selected and private_model is None:
        explicit = (
            args.fast
            or args.turbo
            or args.stream
            or (directed and not args.profile)
            or args.phrasing is not None
            or args.auto_pauses is not None
            or args.check_reading
            or args.mode == "bright"
        )
        if not explicit:
            args.balanced = True
    if args.balanced:
        if (
            args.fast
            or args.turbo
            or args.pdd is not None
            or args.decoder == "dena-384"
            or args.smooth
            or args.polish
            or args.mode == "bright"
        ):
            parser.error(
                "--balanced はdena-384、速度・モデル・補正の指定や明るい演技と併用できません。"
            )
        args.pdd = 4
        args.fast = True
        args.repair_pauses = True
    if args.repair_pauses and (
        args.stream
        or args.continue_lines
        or args.mf
        or args.match
        or args.retake
        or args.steady
        or args.focus
        or args.score
        or args.print_reading
        or args.list_voices
    ):
        parser.error(
            "--repair-pauses と --balanced は独立した行のPDDファイル合成専用です。"
        )
    if args.resident and (args.score or args.print_reading or args.list_voices):
        parser.error("--resident はPDDの合成時のみ指定できます。")
    resident = args.resident or (
        args.turbo and (ROOT / "output" / ".resident").is_file()
    )
    if args.parallel < 1 or args.parallel > 256:
        parser.error("--parallel は1〜256で指定してください。")
    if args.parallel > 1 and (not args.turbo or args.stream or resident):
        parser.error(
            "並列合成には常駐しない --turbo のファイル出力を指定してください。"
        )
    if args.turbo:
        if (
            args.fast
            or args.decoder
            or args.auto_pauses
            or args.check_reading
            or args.polish
            or args.smooth
            or args.mode == "bright"
        ):
            parser.error(
                "--turbo ではデコーダーや精度の指定、読み直し、声の比較や補正は使えません。"
            )
        args.fast = True
        args.pdd = args.pdd or 2
    elif speech_models.is_private_pdd(private_model):
        args.fast = True
    if args.stream and (
        args.play
        or args.mf
        or args.mf_steps is not None
        or args.steady
        or args.match
        or args.focus
        or args.retake
        or args.smooth
        or args.polish
        or args.check_reading
        or args.continue_lines
        or args.decoder
        or (not args.turbo and args.pdd is not None)
        or args.reference_dir
        or args.output
        or args.format
        or args.mode
        or args.phrasing
        or args.reduce_hiss
        or args.print_reading
        or args.speed is not None
    ):
        parser.error(
            "--stream は標準、--fast、--turbo で使えます。声・辞書・スレッド数・--style・--scope・--instructions を指定できます。"
        )
    if args.threads is not None and args.threads < 1:
        parser.error("--threads は1以上で指定してください。")
    if (args.fast or args.continue_lines or args.threads is not None) and (
        args.score or args.print_reading or args.list_voices
    ):
        parser.error("--fast、--threads、--continue-lines は合成時のみ指定できます。")
    if (args.fast or args.continue_lines) and (
        args.mf or args.match or args.focus or args.steady or args.retake
    ):
        parser.error("--fast と --continue-lines はMFの機能と併用できません。")
    if args.continue_lines and (args.fast or args.pdd == 2):
        parser.error("--continue-lines は標準精度のPDD 4またはRFで指定してください。")
    if args.fast and args.auto_pauses is None:
        args.auto_pauses = False
    if args.mf_steps is not None and (not args.mf or args.steady):
        parser.error(
            "--mf-steps には --mf が必要です。8ステップ固定の --steady とは併用できません。"
        )
    if args.pdd is not None and (
        args.steady or args.retake or args.match or args.focus or args.list_voices
    ):
        parser.error(
            "--pdd は --steady、--retake、--match、--focus、--list-voices と併用できません。"
        )
    if args.list_voices and (args.decoder or args.mf):
        parser.error("--list-voices と --mf、--decoder は併用できません。")
    if args.radio_pauses and (
        args.stream
        or args.turbo
        or args.score
        or args.print_reading
        or args.list_voices
        or args.mf
        or args.match
        or args.focus
        or (args.phrasing and not args.profile)
        or args.polish
        or args.continue_lines
    ):
        parser.error(
            "--radio-pauses は標準、gentle、または --profile のファイル合成用です。"
        )
    if args.list_voices:
        for name in voice_names():
            print(name)
        return
    voice = args.voice
    # Older installations can have prompts saved in default.toml.
    if (
        not args.profile
        and not args.mode
        and (not explicit_voice or voice.name == "default")
    ):
        voice = replace(voice, style="", instructions=None, long_instructions=None)
    if args.profile:
        if args.style is None:
            args.style = profile.style
        args.instructions = args.instructions or profile.instructions
        args.scope = args.scope or profile.scopes
        args.auto_pauses = False
    reference_dir = (
        args.reference_dir.expanduser()
        if args.reference_dir
        else voice.references / "select"
    )
    gentle = args.mode == "gentle"
    if gentle and args.steady:
        parser.error("--mode gentle と --steady は併用できません。")
    if gentle and not voice.gentle_instructions:
        parser.error(
            f"--mode gentle には {voice.name}.toml の gentle_instructions が必要です。"
        )
    if args.mode in PRESETS:
        args.style = PRESETS[args.mode]
    if args.score and (args.dictionary or args.no_dictionary or args.print_reading):
        parser.error("--score には読み辞書や --print-reading を指定できません。")
    if (args.score or args.print_reading) and (
        args.check_reading
        or args.decoder
        or args.pdd is not None
        or args.mf
        or (args.print_reading and (args.focus or args.reference_dir))
        or args.auto_pauses is not None
        or args.style is not None
        or gentle
        or args.match is not None
        or args.polish
        or args.play
        or args.output
        or args.format
        or args.steady
        or args.smooth
        or args.retake
        or args.phrasing
        or args.seed is not None
        or args.speed is not None
    ):
        option = "--score" if args.score else "--print-reading"
        parser.error(f"{option} は合成用オプションと一緒に使えません。")
    if args.style is not None and not valid_style(args.style):
        parser.error("--style は角括弧を付けずに1行で指定してください。")
    if args.focus and not args.match:
        parser.error("--focus には --match が必要です。")
    if args.match and args.smooth:
        parser.error("--match と --smooth は併用できません。")
    other_mode = args.retake or args.steady or args.smooth or args.polish or args.mode
    style = None if args.style is None else f"[{args.style.strip()}] "
    standard = not other_mode and not directed and args.phrasing is None
    check_articulation = (standard or gentle or bool(args.profile)) and not args.focus
    radio_pauses = None
    if args.radio_pauses:
        if not check_articulation:
            parser.error(
                "--radio-pauses は標準、gentle、または --profile で指定してください。"
            )
        from filler_pauses import load_profile

        radio_pauses = load_profile(args.radio_pauses)
    if args.auto_pauses and not check_articulation:
        parser.error(
            "--auto-pauses は標準の読み方か --mode gentle で指定してください。"
        )
    if args.check_reading and not check_articulation:
        parser.error(
            "--check-reading は標準、--mode gentle、または --profile で指定してください。"
        )
    if speech_models.is_private_pdd(private_model):
        args.pdd = 2
    if args.pdd is None and not (
        args.mf or args.rf or args.steady or args.retake or args.match or args.focus
    ):
        args.pdd = DEFAULT_PDD
    if resident and args.pdd is None:
        parser.error("--resident はPDDの合成時のみ指定できます。")
    auto_match = args.match is None and args.reference_dir is None and not args.polish
    if args.match is None:
        args.match = not (
            args.score
            or other_mode
            or args.pdd is not None
            or args.rf
            or args.audit_takes
        )
    if other_mode and args.seed is None and args.phrasing is None:
        args.seed = GENTLE_SEED if gentle else 75275
    if args.decoder == "fast-24k" and (args.retake or args.match):
        parser.error(
            "fast-24k は部分読み直しに対応していません。"
            "--retake、--match を外し、MF では --no-match を指定してください。"
        )
    if args.reference_dir and not (args.score or args.match or args.polish):
        parser.error(
            "--reference-dir は --score、--match、--polish のいずれかと一緒に使ってください。"
        )
    if args.score:
        from similarity import load_speaker

        speaker = load_speaker(reference_dir)
        for path in args.score:
            print(
                json.dumps(
                    speaker.score_file(path.expanduser()),
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
        return
    pronounce = str if args.no_dictionary else default_dictionary()
    if args.dictionary:
        pronounce = Dictionary(args.dictionary.expanduser())
    if (
        speech_models.is_private_pdd(private_model)
        and not private_model.name.endswith("-plain.gguf")
        and standard
        and not args.profile
    ):
        from phrase_lift import automatic_reading

        pronounce = automatic_reading(private_model.with_suffix(".json"), pronounce)
    if args.stream:
        if sys.stdout.isatty():
            parser.error(
                "--stream の音声出力をファイルか再生コマンドへ渡してください。"
            )
        open_worker = partial(
            worker,
            voice,
            turbo=args.turbo,
            pdd=args.pdd,
            private_model=private_model,
            fast=args.fast,
            threads=args.threads,
            resident=resident,
        )
        with ExitStack() as session:
            previous = signal.signal(signal.SIGTERM, stop_stream)
            session.callback(signal.signal, signal.SIGTERM, previous)
            engine = (
                StreamWorker(open_worker)
                if resident
                else session.enter_context(closing(open_worker()))
            )
            stream_audio(
                engine,
                voice,
                pronounce,
                sys.stdin,
                sys.stdout.buffer,
                sentences=args.stream_sentences,
                first_only=args.stream_first,
                chunks=args.stream_chunks,
                turbo=args.turbo,
                auto_pauses=not directed and args.auto_pauses is not False,
                style=style,
                scopes=args.scope,
                voice_caption=args.voice_caption,
                instructions=args.instructions,
                seed=75275 if args.seed is None else args.seed,
                progress=sys.stderr if args.stream_progress else None,
            )
        return
    text = (
        args.text
        if args.text is not None
        else (
            sys.stdin.read()
            if args.file == "-"
            else Path(args.file).expanduser().read_text(encoding="utf-8-sig")
        )
    )
    v4 = studio_engine is not None and profile.model == "v4"
    adaptive = (
        v4
        or (
            profile.measurements is not None
            and not args.turbo
            and profile.model != "drama"
        )
    ) and not args.phrasing
    lines = directed_lines(text, v4=v4) if adaptive else list(split_text(text))
    if not lines or "\x00" in text:
        parser.error("読み上げる文章を入力してください。")
    if args.print_reading:
        for line in lines:
            print(pronounce(line))
        return
    if (
        args.speed is not None and (not math.isfinite(args.speed) or args.speed <= 0)
    ) or (args.seed is not None and not 0 <= args.seed <= 2**53 - len(lines)):
        parser.error("速さと乱数の範囲を確認してください。")
    plan = phrasing(args.phrasing, args.seed, len(lines))
    if (
        studio_engine
        and studio_engine.drama
        and plan.speeds
        and any(v is not None for v in plan.speeds)
    ):
        parser.error("Drama は区間ごとの speeds にも対応していません。")
    if args.instructions is not None:
        plan = replace(
            plan,
            instructions=[
                item or args.instructions
                for item in (plan.instructions or [None] * len(lines))
            ],
        )
    target = output_path(args.output, args.format, directory=voice.output)
    bright = (
        args.mode == "bright"
        and voice.high_hz is not None
        and not (
            args.phrasing
            or args.steady
            or args.smooth
            or args.retake
            or args.polish
            or args.focus
        )
    )
    if gentle:
        if plan.instructions and any(plan.instructions):
            parser.error("--mode gentle と区間ごとの instructions は併用できません。")
        plan = replace(plan, instructions=[voice.gentle_instructions] * len(lines))
    elif bright:
        plan = bright_plan(voice, lines, plan)
    elif standard and not args.profile:
        # The short-line prompt adds too many pauses to long explanations.
        plan = replace(
            plan,
            instructions=[
                voice.long_instructions if len(line) >= 50 else voice.instructions
                for line in lines
            ],
        )
    speed = args.speed or profile.speed
    if speed is None:
        speed = DEFAULT_SPEED if standard or args.profile else 1.0 if gentle else 0.93
    if args.steady and plan.instructions and any(plan.instructions):
        parser.error("区間ごとの instructions と --steady は併用できません。")
    focus = None
    if args.focus:
        from matching import read_focus

        focus = read_focus(args.focus.expanduser(), lines)
    if not studio_engine and not BINARY.is_file():
        raise FileNotFoundError(BINARY)
    from concurrent.futures import ThreadPoolExecutor
    from tempfile import TemporaryDirectory

    direction = None
    if not args.turbo and (
        args.studio_dir
        or profile.candidates > 1
        or profile.measurements
        or profile.verify_reading
    ):
        from direction import Direction

        if args.studio_dir:
            args.studio_dir = args.studio_dir.absolute()
        direction = Direction(profile, args.studio_dir)
        plan = direction.plan(
            lines,
            plan,
            speed,
            fixed_speed=args.speed is not None
            or profile.speed is not None
            or profile.model == "drama",
            manual=bool(args.phrasing),
            explicit_prompt=explicit_prompt,
        )
    reference_dir = reference_dir.absolute()
    os.chdir(ROOT)
    target.parent.mkdir(parents=True, exist_ok=True)
    with (
        TemporaryDirectory(dir=target.parent) as temp,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        pending = None
        if args.match or args.polish:
            from similarity import load_speaker

            pending = load_speaker(reference_dir, optional=auto_match, executor=pool)
        direct_mp3 = (
            args.turbo
            and target.suffix.lower() == ".mp3"
            and not args.reduce_hiss
            and direct_reply(
                lines, args.repair_pauses, args.continue_lines, args.parallel
            )
        )
        output = Path(temp) / ("voice.mp3" if direct_mp3 else "voice.wav")
        drafts = [] if args.polish else None
        duration = render(
            lines,
            plan,
            speed,
            output,
            steady=args.steady,
            decoder=args.decoder,
            pdd=args.pdd,
            private_model=private_model,
            fast=args.fast,
            turbo=args.turbo,
            resident=resident,
            repair_pauses=args.repair_pauses,
            parallel=min(args.parallel, len(lines)),
            threads=args.threads,
            continue_lines=args.continue_lines,
            mf_steps=args.mf_steps,
            guidance=guidance if args.rf else None,
            audit_takes=args.audit_takes,
            direction=direction,
            shared_engine=studio_engine,
            voice=voice,
            style=style,
            scopes=args.scope,
            voice_caption=args.voice_caption,
            bright=bright,
            smooth=args.smooth,
            retake=args.retake,
            pending_speaker=pending if args.match else None,
            drafts=drafts,
            startup_pool=pool
            if pending is None
            and studio_engine is None
            and (check_articulation or bright)
            and not args.polish
            and not args.turbo
            else None,
            focus=focus,
            check_articulation=(check_articulation or bright) and not args.turbo,
            auto_pauses=check_articulation and args.auto_pauses is not False,
            pronounce=pronounce,
            radio_pauses=radio_pauses,
            transcribe=load_transcriber(voice.whisper_prompt, prefer_haas=True)
            if args.check_reading
            else None,
        )
        speaker = pending.result() if pending is not None else None
        if args.polish:
            import numpy as np

            from polish import finish

            assert drafts is not None and speaker is not None
            output, final = finish(
                np.concatenate(drafts),
                output,
                speaker.score_file(output),
                speaker,
                write_candidate,
            )
        elif not args.turbo and (
            bright or ((not other_mode or gentle) and not args.focus)
        ):
            finish_single_voice(output, endings=args.balanced)
        if args.reduce_hiss:
            from hiss import reduce_hiss

            cleaned = Path(temp) / "cleaned.wav"
            reduce_hiss(output, cleaned)
            output = cleaned
        if target.suffix.lower() == ".mp3" and not direct_mp3:
            output = encode_mp3(output)
        if speaker is not None:
            if args.reduce_hiss or not args.polish or output.suffix == ".mp3":
                final = speaker.score_file(output)
            print(
                f"保存音声の類似度 {final['similarity']:.5f}（比較用録音{final['references']}本）",
                file=sys.stderr,
            )
        if args.studio_master:
            from studio import master

            master(args.studio_dir)
        os.link(output, target)
    print(
        f"合成音声 {duration:.2f}秒 / 保存まで {perf_counter() - start:.2f}秒",
        file=sys.stderr,
    )
    print(target, flush=True)
    if args.play:
        player = (
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error"]
            if sys.platform == "linux"
            else ["/usr/bin/afplay"]
        )
        subprocess.run([*player, str(target)], check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"{PROGRAM}: {exc}")
