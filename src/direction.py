"""Direct a sequence of plain sentences and compare alternate performances."""

import json
import math
import re
from dataclasses import replace
from difflib import SequenceMatcher
from functools import partial

import numpy as np

from delivery import audit_take
from pronunciation import TAG, reading_key
from prosody import pauses
from radio import RATE, ending_group, measure
from retake import HOP, QUIET, envelope
from retake import measure as pitch
from similarity import load_speaker


def targets(path):
    if path is None:
        return {}
    data = json.loads(path.read_text())
    try:
        if not isinstance(data, dict) or "overall" not in data:
            raise ValueError
        for row in data.values():
            for key in ("rate", "span", "hz", "gap", "silence"):
                if not math.isfinite(row[key]) or row[key] < 0:
                    raise ValueError
            if (
                not row["rate"]
                or not row["hz"]
                or len(row["contour"]) != 6
                or not all(math.isfinite(x) for x in row["contour"])
            ):
                raise ValueError
            if not 0 <= row.get("breath_p90", 0) <= 1:
                raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"analyze-radio の出力を確認してください。{path}") from exc
    return data


def mood(text):
    if re.search("悲し|寂し|つらい|ごめん|申し訳|不安|残念|心配|お悔やみ", text):
        return "calm", "低めに、静かに寄り添う。", ""
    if re.search("[？?]|ですか。?$|ますか。?$", text):
        return "question", "相手に問いかけ、答えを待つ。", ""
    if re.search("えっと|あのね|うーん|……", text):
        return "calm", "少し言葉を探しながら。", "brief pause"
    if re.search("笑っちゃ|思わず笑|ふふっ", text):
        return "lively", "笑みを含ませる。", "soft breathy chuckle"
    if re.search("よかった|ほっとし|安心し", text):
        return "calm", "ほっと息を抜く。", "soft sigh"
    if re.search("嬉し|うれし|楽しみ|びっくり|すごい|[！!]", text):
        return "lively", "少し弾んだ声で。", ""
    return "overall", "自然な地声で。", ""


def extra_voice(audio, last_word):
    # Haas can place the final word boundary inside the following pause.
    # Require another voiced run after a gap and beyond its 80 ms time grid.
    return any(
        b / 100 > last_word + 0.08 and pitch(audio[b * HOP :]) is not None
        for _, b in pauses(audio)
    )


def distance(row, target):
    if row is None:
        return 10.0
    if not target:
        return 6 * max(0, row["silence"] - 0.3) + sum(
            max(0, gap - 0.8) for gap in row["gaps"]
        )
    return float(
        abs(12 * math.log2(row["hz"] / target["hz"]))
        + 0.5 * abs(row["span"] - target["span"])
        + np.mean(np.abs(np.subtract(row["contour"], target["contour"])))
        + 8 * abs(math.log(row["rate"] / target["rate"]))
        + 6 * abs(row["silence"] - target["silence"])
    )


class Direction:
    def __init__(self, profile, folder):
        self.profile = profile
        self.data = targets(profile.measurements)
        self.folder = folder
        self.speaker = load_speaker(profile.references) if profile.references else None
        self.rows = []
        self.timeline = []
        self.last_hz = None
        if folder:
            folder.mkdir(parents=True, exist_ok=False)

    def plan(
        self,
        lines,
        plan,
        speed,
        *,
        fixed_speed=False,
        manual=False,
        explicit_prompt=False,
    ):
        self.auto_gap = bool(self.data) and not manual
        self.trailing = 0
        self.goals = []
        prompts = []
        speeds = []
        self.events = [""] * len(lines)
        gaps = plan.pauses.copy()
        previous = None
        last_event = -3
        for i, line in enumerate(lines):
            kind, cue, event = mood(line)
            goal = self.data.get(kind, self.data.get("overall"))
            if kind == "overall" and not manual:
                ending = self.data.get(ending_group(line))
                if goal and ending:
                    goal = {**goal, "contour": ending["contour"]}
            self.goals.append(goal)
            if not goal or manual:
                continue
            if i and previous == "question":
                cue = "直前の問いを受けて、" + cue
            elif i and previous == kind:
                cue = "前の話の調子を保ち、" + cue
            if i:
                gap = goal["gap"] * (1.3 if previous == "question" else 1)
                gaps[i] = round(RATE * np.clip(gap, 0.12, 0.65))
                if (
                    not event
                    and len(re.sub(TAG, "", lines[i - 1])) >= 32
                    and goal.get("breath_p90", 0) >= 0.01
                ):
                    event = "soft inhale"
            if (
                not self.profile.events
                or re.search(TAG, line)
                or i - last_event < 2
                or explicit_prompt
            ):
                event = ""
            if event:
                last_event = i
            self.events[i] = event
            prompt = (
                plan.instructions[i] if plan.instructions else self.profile.instructions
            )
            prompts.append(
                prompt
                if explicit_prompt
                else f"{prompt}{cue}音程の幅は約{goal['span']:.1f}半音。"
            )
            factor = np.clip(goal["rate"] / 7.0, 0.9, 1.12)
            speeds.append(speed if fixed_speed else float(speed * factor))
            previous = kind
        self.adapt = not (fixed_speed or manual)
        if not prompts:
            return plan
        return replace(plan, pauses=gaps, instructions=prompts, speeds=speeds)

    def compact(self, i, audio):
        """Shorten only the near-silent middle of a pause, never voiced frames."""
        if not self.profile.compact_pauses or not self.auto_gap:
            return audio
        from filler_pauses import quiet_edit

        goal = self.goals[i]
        if not goal or not goal.get("gap_count"):
            return audio
        limit = round(goal["gap"] * RATE / HOP)
        pieces = []
        start = 0
        for a, b in pauses(audio):
            if b - a <= limit:
                continue
            pieces.extend(
                (
                    audio[start : a * HOP],
                    quiet_edit(audio[a * HOP : b * HOP], limit - (b - a)),
                )
            )
            start = b * HOP
        return np.concatenate([*pieces, audio[start:]]) if pieces else audio

    def choose(self, i, spoken, first, seed, generate, speed):
        import soundfile as sf

        import haas

        target = self.goals[i]
        expected = reading_key(re.sub(TAG, "", spoken))
        takes = []
        next_speed = speed
        for n in range(self.profile.candidates):
            current = (seed + n * 10007) % 2**53
            synth = partial(generate, seed=current, speed=next_speed)
            x = first if n == 0 else synth()
            issue = audit_take(x, RATE)
            if self.folder:
                sf.write(self.folder / f"{i + 1}-{n + 1}.wav", x, RATE)
            if not len(x) or not np.isfinite(x).all() or np.max(np.abs(x)) < 0.001:
                continue
            preview = self.compact(i, x)
            row = measure(preview, re.sub(TAG, "", spoken))
            score = distance(row, target)
            similarity = None
            if self.speaker and len(x) >= RATE and np.max(np.abs(x)) >= 0.006:
                similarity = self.speaker.score(x)

            if row and self.last_hz:
                score += 0.25 * abs(12 * math.log2(row["hz"] / self.last_hz))
            error = 0.0
            if self.profile.verify_reading and expected:
                if self.profile.model == "v4":
                    words = haas.transcribe(preview, timestamps=True)
                    actual = reading_key("".join(word for _, word in words))
                    if (
                        not issue
                        and words
                        and actual == expected
                        and not re.search(TAG, spoken)
                        and extra_voice(preview, words[-1][0])
                    ):
                        issue = "読み終えた後に別の有声音があります"
                else:
                    actual = reading_key(haas.transcribe(preview))
                error = (
                    1 - SequenceMatcher(None, expected, actual, autojunk=False).ratio()
                )
            score += 20 * error
            record: dict = {
                "line": i + 1,
                "take": n + 1,
                "seed": current,
                "speed": None if self.profile.model == "drama" else next_speed,
                "issue": issue,
                "pause_removed_ms": round((len(x) - len(preview)) * 1000 / RATE),
                "similarity": similarity,
                "reading_error": error if self.profile.verify_reading else None,
                "acoustic": row,
                "score": score,
            }
            self.rows.append(record)
            takes.append(
                ((bool(issue), error > 0.15, error > 0), x, current, synth, record)
            )
            if self.adapt and row and target:
                next_speed = float(
                    np.clip(
                        next_speed * (target["rate"] / row["rate"]) ** 0.65,
                        speed * 0.88,
                        speed * 1.12,
                    )
                )
        if not takes:
            raise RuntimeError(f"{i + 1}区間目で有効な音声を生成できませんでした。")
        # Compare speaker scores only when all takes have enough audio for WavLM.
        if all(t[-1]["similarity"] is not None for t in takes):
            for take in takes:
                record = take[-1]
                record["score"] += 40 * (1 - record["similarity"])
        _, x, current, synth, winner = min(
            takes, key=lambda take: (take[0], take[-1]["score"])
        )
        winner["selected"] = True
        if winner["acoustic"]:
            self.last_hz = winner["acoustic"]["hz"]
        return x, current, synth

    @property
    def preserve_edges(self):
        """Measured gaps count both quiet edges. Manual gaps add to them."""
        return bool(self.data)

    def padding(self, i, audio, planned):
        """Count quiet edges toward the measured pause without cutting breaths."""
        if not self.auto_gap:
            return planned
        active = np.flatnonzero(envelope(audio) >= QUIET)
        if not active.size:
            self.trailing = 0
            return planned
        leading = int(active[0]) * HOP
        padding = max(0, planned - self.trailing - leading) if i else planned
        self.trailing = len(audio) - (int(active[-1]) + 1) * HOP
        return padding

    def save(self, i, audio, gap):
        import soundfile as sf

        if self.folder:
            name = f"selected-{i + 1}.wav"
            sf.write(self.folder / name, audio, RATE)
            self.timeline.append(
                {"id": str(i + 1), "file": name, "gap_ms": round(1000 * gap / RATE)}
            )

    def finish(self):
        if self.folder:
            for name, data in (
                ("timeline", {"sample_rate": RATE, "clips": self.timeline}),
                ("takes", self.rows),
            ):
                (self.folder / f"{name}.json").write_text(
                    json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
                )
