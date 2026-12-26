"""Choose one local delivery cue for a paired PDD 2 model."""

import json
import math
import re

MARKS = re.compile("[、。!?！？]")
REPAIR = re.compile(r"([一-龥ァ-ヶ]{2,6})[をがはに]\1[にをがは]")
LIFT = "[excited, pitch lifts]"


def load_predictor(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("weights"), dict):
        raise TypeError("抑揚モデルの形式が不正です。")
    values = [data.get("mean"), *data["weights"].values()]
    if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
        raise ValueError("抑揚モデルの係数が不正です。")
    return data


def predicted_lift(model, text, index):
    left, right = text[:index], text[index + 1 :]
    keys = [text[index]]
    keys.extend("L" + left[-n:] for n in (1, 2, 3) if n <= len(left))
    keys.extend("R" + right[:n] for n in (1, 2, 3) if n <= len(right))
    if left[-1] == right[0]:
        keys.append("repeat")
    return model["mean"] + sum(model["weights"].get(key, 0) for key in keys)


def reading_length(phrase):
    if len(phrase) > 30 or not re.search("[一-龥]", phrase):
        return len(phrase)
    from pronunciation import tokenizer

    return sum(len(word.reading_form()) for word in tokenizer().tokenize(phrase))


def direct(model, text, reading):
    if "[" in reading or "<" in reading:
        return reading
    repair = REPAIR.search(text)
    marks = list(MARKS.finditer(text))
    candidates = []
    for n, mark in enumerate(marks):
        j = mark.start()
        if j == 0 or (repair and j < repair.end()):
            continue
        if len(re.split("[、。]", text[j + 1 :], maxsplit=1)[0]) >= 4:
            candidates.append((predicted_lift(model, text, j), n))
    if not candidates:
        return reading
    score, n = max(candidates)
    spoken = list(MARKS.finditer(reading))
    if len(spoken) > len(marks):
        spoken = [
            m
            for m in spoken
            if not (
                m.group() == "、"
                and reading[m.start() - 1 : m.start()] == reading[m.end() : m.end() + 1]
            )
        ]
    if [m.group() for m in marks] != [m.group() for m in spoken]:
        return reading
    start = spoken[n].end()
    before, after = reading[:start], reading[start:]
    if repair:
        repeat = REPAIR.search(before)
        if not repeat:
            return reading
        cut = repeat.start() + len(repeat[1]) + 1
        before = (
            before[:cut]
            + "……<emphasis>"
            + before[cut : repeat.end()]
            + "</emphasis>"
            + before[repeat.end() :]
        )
        after = re.sub(r"^([^、。]{2,7}?の)(?=.{3})", r"<fast>\1</fast>", after)
    elif score < 2.25 or not 10 <= reading_length(after) <= 30:
        return reading
    return before + LIFT + after


def automatic_reading(path, pronounce):
    model = load_predictor(path)
    return lambda text: direct(model, text, pronounce(text))
