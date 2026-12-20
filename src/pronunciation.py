"""Resolve spellings for synthesis without rewriting the script used for direction."""

import json
import re
import unicodedata
from contextvars import ContextVar
from datetime import date
from functools import cache
from pathlib import Path

from term_matcher import Matcher

PROJECT = Path(__file__).resolve().parents[1] / "config/dictionary.json"
TAG = r"\[[^\]\n]*\]|<[^>\n]*>"
KEEP = (
    TAG
    + r"|https?://[!-~≠≒＝ａ-ｚＡ-Ｚ０-９＿－]+"
    + r"|[a-zA-Z0-9_.+ａ-ｚＡ-Ｚ０-９＿－-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]+"
)
WORD_CHAR = r"[a-zA-Z0-9_ａ-ｚＡ-Ｚ０-９＿]"
NUMBER_PAIR = (
    r"(?<![a-zA-Zａ-ｚＡ-Ｚ_＿\d.．/／])(?<!\d[,，])"
    r"(?P<left>[0-9０-９]{1,4})(?P<separator>[〜～/／])(?P<right>[0-9０-９]{1,4})"
    r"(?![a-zA-Zａ-ｚＡ-Ｚ_＿\d.．/／])(?![,，]\d)"
)
RANGE_UNIT = re.compile(
    r"(?:名様|人分|人組|(?:時間|日|分|秒)[前後]|時間|日間|週間|分間|年間|[人名本匹冊個台枚組回件円年月日時分秒歳%％])(?![一-龥])"
)
DATE_CONTEXT = re.compile(
    r"(?:日付|公開日|配信日|収録日|開催日|開演日|予定日|発売日|誕生日|締め?切り?|期限|期日)[はがのを]? *$"
)


def _number_pair(match):
    left, separator, right = match.group("left", "separator", "right")
    line = match.string
    if separator in "〜～":
        if RANGE_UNIT.match(line, match.end()):
            return f"{left}から{right}"
    else:
        prefix = line[: match.start()]
        if re.search(r"分数[のはがで]? *$", prefix) and int(right) != 0:
            return f"{right}分の{left}"
        if DATE_CONTEXT.search(prefix) and len(left) <= 2 and len(right) <= 2:
            # No year was specified, so allow February 29.
            try:
                day = date(2000, int(left), int(right))
            except ValueError:
                return match.group()
            return f"{day.month}月{day.day}日"
    return match.group()


@cache
def tokenizer():
    from sudachipy import Dictionary

    return Dictionary(dict="full").tokenizer()


def _public_reading(word):
    tokens = tokenizer().tokenize(word)
    if len(tokens) == 1 and tokens[0].part_of_speech()[1] == "固有名詞":
        kana = tokens[0].reading_form()
        if re.fullmatch("[ァ-ヺー]+", kana):
            return kana
    return word


def _entries(pairs):
    entries = {}
    for word, kana in pairs:
        if not word.strip() or word in entries or re.search(r"[\r\n\x00]", word):
            raise ValueError(f"辞書の見出しが空、不正、または重複しています。{word!r}")
        if not isinstance(kana, str) or not re.fullmatch("[ぁ-ゖァ-ヺー]+", kana):
            raise ValueError(
                f"「{word}」の読みはひらがなかカタカナで指定してください。"
            )
        entries[word] = kana
    return entries


def _load(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_entries)
    if not isinstance(data, dict) or not data:
        raise ValueError(
            f"辞書は単語と読みを組にしたJSONオブジェクトで指定してください。{path}"
        )
    return data


LAYER0 = PROJECT.parents[1] / "dedicated-model/data/layer0.jsonl"
SPECIAL = re.compile(
    rf"(?P<keep>{KEEP})|(?P<numbers>{NUMBER_PAIR})|"
    rf"(?<!{WORD_CHAR})[a-zA-Z][a-zA-Z0-9]+(?!{WORD_CHAR})"
)
use_layer0 = ContextVar("use_layer0", default=True)


def _literal(word):
    pattern = re.escape(word)
    if re.fullmatch(WORD_CHAR, word[0]):
        pattern = rf"(?<!{WORD_CHAR})" + pattern
    if re.fullmatch(WORD_CHAR, word[-1]):
        pattern += rf"(?!{WORD_CHAR})"
    return pattern


def generated_entries():
    if not LAYER0.exists():
        return {}
    with LAYER0.open(encoding="utf8") as f:
        return _entries((r["word"], r["kana"]) for r in map(json.loads, f))


def _boundaries(text):
    return {0, *(token.end() for token in tokenizer().tokenize(text))}


class Dictionary:
    def __init__(self, extra=None, *, base=None):
        self.curated = _load(PROJECT)
        if extra is not None:
            self.curated.update(_load(extra))
        if base is None:
            base = generated_entries() if use_layer0.get() else {}
        self.entries = base | self.curated
        self.pattern = Matcher((base, self.curated), SPECIAL, WORD_CHAR, _boundaries)

    def __call__(self, line):
        return self.pattern.sub(self._replace, line)

    def _replace(self, match):
        word = match.group()
        if match.lastgroup == "keep":
            return word
        if match.lastgroup == "term":
            return self.entries[match.key]
        if match.lastgroup == "numbers":
            return _number_pair(match)
        return _public_reading(word)


@cache
def _dictionary(enabled):
    return Dictionary(base=generated_entries() if enabled else {})


def default_dictionary():
    return _dictionary(use_layer0.get())


default_dictionary.cache_clear = _dictionary.cache_clear


def transcript_spelling(text):
    """Whisper sometimes spells the group names in English."""
    text = unicodedata.normalize("NFKC", re.sub(TAG, "", text))
    for english, name in (
        ("not equal me", "≠ME"),
        ("nearly equal joy", "≒JOY"),
        ("equal love", "＝LOVE"),
    ):
        kana = default_dictionary().entries.get(name)
        if not kana:
            continue
        for variant in (english, english.replace(" ", "")):
            text = re.sub(_literal(variant), kana, text, flags=re.IGNORECASE)
        text = re.sub(_literal(unicodedata.normalize("NFKC", name)), kana, text)
    return text


def reading_key(text):
    dictionary = default_dictionary()
    spelling = dictionary.pattern.sub(
        lambda m: dictionary.entries[m.key] if m.lastgroup == "term" else m.group(),
        transcript_spelling(text),
    )
    return "".join(
        c
        for token in tokenizer().tokenize(spelling)
        if any(ch.isalnum() for ch in token.surface())
        for c in ("ワタシ" if token.surface() == "私" else token.reading_form().lower())
        if c.isalnum()
    )
