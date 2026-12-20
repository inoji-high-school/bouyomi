"""Compare Haas and Whisper without using a CER threshold or changing the manifest."""

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from fractions import Fraction

from asr_normalize import canonical
from inventory import DATA, lines, write
from pronunciation import tokenizer

SOURCE = DATA / 'dataset-manifest.jsonl'
PROFILE = DATA / 'subtier-diffs-v4.jsonl'
HISTORY = DATA / 'dataset-manifest-v2.jsonl'
CATEGORIES = ('filler_punctuation', 'orthography_number', 'content', 'other')
BOUNDARY = re.compile(r'([、。!?「」…,\s]+)')
FILLER = re.compile(
    r'あの[ーぉ]*|その[ーぉ]*|えっとー*|えー+と?|あー+|ま[あぁー]*|あっ?|えっ?|うーん|なんか'
)
ABBREVIATION = re.compile(
    r'(?<![a-zA-Z0-9_])(?:x|sns|mc|fm|am|abs|bgm|cd|dvd|nhk|tbs|tv|iphone|youtube|line)(?![a-zA-Z0-9_])',
    re.I,
)
KANJI = re.compile('[一-龯々]')
NUMBER = re.compile('[一二三四五六七八九十百千万〇零]+')
COUNTS = re.compile(
    r'([一二三四五六七八九])(?:つ|人|回|冊|個|本|歳|分|時間|年|枚|曲|番|日目|か月)\Z'
)
DIGITS = str.maketrans('一二三四五六七八九', '123456789')


def distance(a, b):
    """Unit-cost Levenshtein distance, with a single rolling row."""
    if a == b:
        return 0
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (x != y)))
    return row[-1]


def clean(text):
    # Never collapse two numbers (or two Latin identifiers) across a boundary.
    return BOUNDARY.sub(
        lambda m: (
            ' '
            if m.start()
            and m.end() < len(text)
            and all(
                (c.isascii() and c.isalnum()) or NUMBER.fullmatch(c)
                for c in (text[m.start() - 1], text[m.end()])
            )
            else ''
        ),
        text,
    )


def fillers(text, other):
    # Leave aligned words in place even if only one side has commas.
    aligned = set()
    for i, _, n in SequenceMatcher(
        None, clean(text), other, autojunk=False
    ).get_matching_blocks():
        aligned.update(range(i, i + n))
    # A comma-delimited あの can be a hesitation. Never remove あの人
    # or an attached demonstrative. Keep なんか when it may mean 何か.
    parts = BOUNDARY.split(text)
    dropped = []
    for i in range(0, len(parts), 2):
        word = parts[i]
        if not FILLER.fullmatch(word) or len(parts) == 1:
            continue
        following = parts[i + 2] if i + 2 < len(parts) else ''
        pos = len(clean(''.join(parts[:i]))) + sum(map(len, dropped))
        if all(j in aligned for j in range(pos, pos + len(word))):
            continue
        if not following and word not in (
            'あの',
            'えっと',
            'えー',
            'あのー',
            'まあ',
            'まぁ',
        ):
            continue
        if word in ('あの', 'その', 'なんか') and following:
            first = tokenizer().tokenize(following)[0]
            if first.part_of_speech()[0] in ('名詞', '代名詞', '接頭辞'):
                continue
            if word == 'なんか' and first.part_of_speech()[0] not in (
                '副詞',
                '感動詞',
                '接続詞',
                '連体詞',
            ):
                continue
        if word in ('えっ', 'え', 'あっ', 'あ') and following.startswith(
            ('と', 'って')
        ):
            continue
        dropped.append(word)
        parts[i] = ''
    return clean(''.join(parts)), dropped


def spelling(text):
    # Context-limited program and group variants already used by Stage 1.
    text = canonical(text)[0]
    text = ABBREVIATION.sub(lambda m: m.group().lower(), text)
    for before, after in [
        ('受け付け中', '受付中'),
        ('はがき', 'ハガキ'),
        ('ラジオネコ', 'ラジオ猫'),
    ]:
        text = text.replace(before, after)
    return text


def numbers(text):
    # Only numerical tokens or a single digit followed by a counter.
    result = []
    for t in tokenizer().tokenize(text):
        s = t.surface()
        if (
            NUMBER.fullmatch(s)
            and t.part_of_speech()[1] == '数詞'
            and t.normalized_form().isdigit()
        ):
            s = t.normalized_form()
        elif t.part_of_speech()[1] != '固有名詞' and COUNTS.match(s):
            s = s[0].translate(DIGITS) + s[1:]
        result.append(s)
    return ''.join(result)


def tokens(text):
    return [
        (t.surface(), t.normalized_form(), t.reading_form(), *t.part_of_speech()[:2])
        for t in tokenizer().tokenize(text)
    ]


def same(a, b):
    if a[0] == b[0]:
        return True
    # A reading alone is insufficient: e.g. 橋 and 箸. Never fold different
    # names, or two different kanji spellings on the strength of a homophone.
    return (
        a[1:] == b[1:]
        and a[4] != '固有名詞'
        and not (KANJI.search(a[0]) and KANJI.search(b[0]))
        and not re.search('[0-9A-Za-z]', a[0] + b[0])
    )


def equivalent(a, b):
    return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))


def content(seq):
    return [
        t
        for t in seq
        if t[3] not in ('助詞', '助動詞', '補助記号', '空白', '感動詞', '接続詞')
    ]


def changed_words(a, b):
    left, right = content(a), content(b)
    if equivalent(left, right):
        return []
    x, y = [[t[0] for t in side] for side in (left, right)]
    return [
        [x[i:j], y[k:l]]
        for op, i, j, k, l in SequenceMatcher(None, x, y, autojunk=False).get_opcodes()
        if op != 'equal'
    ]


def contraction(text):
    # Only contracted auxiliary ている/でいる following a verb, never a
    # lexical verb such as 捨てる. Permit final ね, not arbitrary particles.
    text = re.sub(
        r'(?<=です)[ー〜]+$|(?<=ます)[ー〜]+$|(?<=ですよ)[ー〜]+$|(?<=ですね)[ー〜]+$',
        '',
        text,
    )
    ts = tokens(text)
    result = []
    for i, t in enumerate(ts):
        if i and t[0] == 'ね' and t[4] == '終助詞':
            continue
        if t[0] in ('まあ', 'まぁ') and t[3] in ('副詞', '感動詞'):
            result.append('まあ')
            continue
        if (
            i
            and ts[i - 1][3] == '動詞'
            and t[3] == '助動詞'
            and t[0] in ('てる', 'でる')
        ):
            result.append(t[0][0] + 'いる')
        else:
            result.append(t[0])
    return ''.join(result)


def compare_forms(a, b):
    a, b = numbers(a), numbers(b)
    if a == b:
        return 'number'
    if equivalent(tokens(a), tokens(b)):
        return 'orthography'
    return None


def analyze(haas, whisper):
    surfaces = [
        unicodedata.normalize('NFKC', s).replace('...', '…') for s in (haas, whisper)
    ]
    a, b = map(clean, surfaces)
    result = dict(errors=distance(a, b), length=len(a))
    if not a or not b:
        return dict(result, category='other', rule='empty')
    if a == b:
        if clean(haas.replace('...', '…')) != clean(whisper.replace('...', '…')):
            return dict(result, category='orthography_number', rule='width')
        if haas == whisper:
            return dict(result, category='other', rule='identical')
        return dict(result, category='filler_punctuation', rule='punctuation')
    sa, sb = map(spelling, surfaces)
    ca, cb = map(clean, (sa, sb))
    rule = 'spelling' if ca == cb else compare_forms(ca, cb)
    if rule:
        return dict(result, category='orthography_number', rule=rule)
    fa, ha = fillers(sa, cb)
    fb, wh = fillers(sb, ca)
    result.update(haas_fillers=ha, whisper_fillers=wh)
    # Keep fillers that both recognizers transcribe, even if only one adds
    # surrounding commas. Do not treat an arbitrary substring as a filler.
    for x, y in ((fa, cb), (ca, fb), (fa, fb)):
        if not x or not y or (x == ca and y == cb):
            continue
        if x == y:
            if (a, b) != (ca, cb):
                return dict(result, category='other', rule='filler_and_spelling')
            return dict(result, category='filler_punctuation', rule='filler')
        if compare_forms(x, y):
            return dict(result, category='other', rule='filler_and_spelling')
    ga, gb = contraction(fa), contraction(fb)
    if ga and gb and compare_forms(ga, gb):
        return dict(result, category='other', rule='grammar')
    delta = changed_words(tokens(numbers(fa)), tokens(numbers(fb)))
    if delta:
        return dict(result, category='content', rule='content', content_delta=delta)
    return dict(result, category='other', rule='unexplained')


def profile(rows):
    prior = {}
    for old, now in zip(lines(HISTORY), rows, strict=True):
        if (old['id'], old['tier'], old['text']) != (
            now['id'],
            now['tier'],
            now['normalized_text'],
        ):
            raise ValueError('changed historical corpus')
        prior[now['id']] = old.get('asr_subtier')
    if len(prior) != len(rows):
        raise ValueError('duplicate ID')
    original = {r['id']: r for r in lines(DATA / 'haas.jsonl')}
    whisper = {
        r['id']: r['whisper_text']
        for r in lines(DATA / 'comparisons.jsonl')
        if r['whisper_text']
    }
    for r in lines(DATA / 'whisper-additions.jsonl'):
        if r['id'] in whisper or r['sha256'] != original[r['id']]['sha256']:
            raise ValueError('conflicting Whisper input')
        whisper[r['id']] = r['text']
    asr = [r for r in rows if r['tier'] == 'asr']
    for row, audit in zip(asr, lines(DATA / 'asr-revisions.jsonl'), strict=True):
        key = row['id']
        if (
            audit['id'] != key
            or audit['sha256'] != original[key]['sha256']
            or row['text'] != original[key]['text']
            or audit['text'] != row['normalized_text']
            or audit['whisper_text'] != whisper[key]
            or audit['asr_subtier'] != row['asr_subtier']
        ):
            raise ValueError(f'stale ASR input: {key}')
        yield dict(
            id=key,
            v2=prior[key],
            v3=row['asr_subtier'],
            **analyze(row['normalized_text'], whisper[key]),
        )


def cer(r):
    return Fraction(r['errors'], max(1, r['length']))


if __name__ == '__main__':
    rows = list(lines(SOURCE))
    records = list(profile(rows))
    write(PROFILE, records)
    for key in ('v2', 'v3'):
        old = [r for r in records if r[key] == 'unresolved']
        print(
            key,
            len(old),
            Counter(r['category'] for r in old),
            Counter(r['rule'] for r in old),
        )
