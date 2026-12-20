"""Use the synthesis dictionary's matcher without running synthesis or number expansion."""
from functools import lru_cache
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from pronunciation import PROJECT, default_dictionary, reading_key


@lru_cache(maxsize=1)
def folded_readings(dictionary):
    readings = {}
    for word, kana in dictionary.entries.items():
        if word.isascii() and word.isalpha():
            readings.setdefault(word.lower(), set()).add(kana)
    return {word: next(iter(values)) for word, values in readings.items() if len(values) == 1}


def registered(text, *, native=(), comparison=False):
    dictionary = default_dictionary()

    def replace(match):
        word = match.group()
        if comparison and match.lastgroup is None and word.isalpha():
            return folded_readings(dictionary).get(word.lower(), word)
        if match.lastgroup != 'term':
            return word
        key = match.key
        return word if key in native else dictionary.entries[key]

    return dictionary.pattern.sub(replace, text)


def terms(text):
    return [m.key for m in default_dictionary().pattern.finditer(text)
            if m.lastgroup == 'term']


def register(reader):
    native, literal = {}, {}
    dictionary = default_dictionary()
    for word, kana in dictionary.entries.items():
        try:
            reader.add_word(word, kana)
        except ValueError:
            literal[word] = kana
        else:
            native[word] = kana

    def apply(text):
        return registered(text, native=native)

    for word, kana in dictionary.entries.items():
        if reader.prepare(apply(word)) != kana:
            raise ValueError(f'dictionary override failed: {word}')
    return apply, dict(add_word=native, literal=literal)


def distribution(reader, apply, routes):
    dictionary = default_dictionary()
    for word, kana in dictionary.entries.items():
        speech = dictionary(word)
        comparison = reading_key(registered(word))
        prepared = reader.prepare(apply(word))
        if speech != kana or comparison != reading_key(kana) or registered(word) != kana or prepared != kana:
            raise ValueError(f'inconsistent reading for {word}')
        yield dict(word=word, kana=kana, synthesis=speech, comparison=comparison,
                   raw_comparison=reading_key(word),
                   stage1=registered(word), chibi_input=prepared,
                   route='add_word' if word in routes['add_word'] else 'literal')


def report(audit):
    native = sum(r['route'] == 'add_word' for r in audit)
    different = [r['word'] for r in audit if r['raw_comparison'] != r['comparison']]
    return f"""## 初版での辞書の統合（Layer 1 のみ）

[config/dictionary.json](../../config/dictionary.json) を合成と同じ default_dictionary で読み込む。
Stage 1 は原稿、Whisper、Haas の全てで、登録語をかなに置き換えてから読みを比較する。
既存の単語境界、全角と半角、長い語の優先、URL・タグの除外を共用する。

[全見出しの照合結果](../data/chibi-yomi/distribution.jsonl) では {len(audit)} 語で合成前の置換、辞書適用後の reading_key、Stage 1 の置換、chibi-yomi への入力が登録読みに一致した。
chibi-yomi は {native} 語を add_word に登録し、未対応の {len(audit)-native} 語を事前置換した。
生の見出しを直接 reading_key に渡した場合と異なる語は {len(different)} 件（{'、'.join(different)}）。
初版の試行は文字列変換まで。現在の照合関数と固定文の実合成は2層辞書の節に示した。
chibi-yomi は既定オフで、予測結果は採否に使わない。"""
