"""Rebuild local vocabulary from the frozen, pre-import Stage 1 corpus."""
import hashlib
import re
from collections import Counter
from importlib.metadata import distribution, version

from sudachipy import Dictionary as Sudachi

from inventory import DATA, lines, write
from lexicon import PROJECT
from pronunciation import LAYER0, default_dictionary

CORPUS = DATA/'dataset-manifest-v2.jsonl'
METADATA = DATA/'layer0-source.jsonl'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def extract(rows, db, source):
    counts = Counter()
    tokenizer = db.tokenizer()
    for row in rows:
        if row['status'] != 'adopted' or row['tier'] not in ('asr', 'verified'):
            raise ValueError('not an adopted utterance')
        for field in ('text', 'reading'):
            for token in tokenizer.tokenize(row[field]):
                word = token.surface()
                if (token.is_oov() or len(word) < 2 or token.part_of_speech()[0] != '名詞'
                        or not re.fullmatch('[一-龯々ぁ-ゖァ-ヺー]+|[A-Za-z]+', word)
                        or not re.search('[一-龯A-Za-z]', word)):
                    continue
                if word.isascii():
                    text = row[field]
                    if ((token.begin() and re.fullmatch('[a-zA-Z0-9_ａ-ｚＡ-Ｚ０-９＿]', text[token.begin()-1]))
                            or re.match('[a-zA-Z0-9_ａ-ｚＡ-Ｚ０-９＿]', text[token.end():])):
                        continue
                counts[word, field] += 1
    for word in sorted({word for word, _ in counts}):
        readings = {m.reading_form() for m in db.lookup(word) if not m.is_oov()}
        if len(readings) != 1:
            continue
        kana, = readings
        if not re.fullmatch('[ァ-ヺー]+', kana):
            continue
        text = counts[word, 'text']
        reading = counts[word, 'reading']
        yield dict(word=word, kana=kana, source=source, count=text+reading,
                   text_count=text, reading_count=reading)


def generate():
    package = distribution('SudachiDict-full')
    resources = package.locate_file('sudachidict_full/resources')
    if package.version != '20261015' or version('SudachiPy') != '0.7.0':
        raise ValueError('recheck the source license and pinned package versions')
    source = f'SudachiDict-full {package.version}'
    rows = list(lines(CORPUS))
    db = Sudachi(dict='full')
    entries = list(extract(rows, db, source))
    if not entries:
        raise ValueError('empty Layer 0')
    write(LAYER0, entries)
    default_dictionary.cache_clear()
    write(METADATA, [dict(source=source, sudachipy=version('SudachiPy'),
                          license=package.metadata['License'], url=package.metadata['Home-page'],
                          files={name: sha(resources/name) for name in ('system.dic','LEGAL','LICENSE-2.0.txt')},
                          corpus=CORPUS.name, corpus_sha256=sha(CORPUS), adopted=len(rows),
                          curated=sha(PROJECT), output=sha(LAYER0), words=len(entries))])
    print(source, len(entries), sha(LAYER0))


if __name__ == '__main__':
    generate()
