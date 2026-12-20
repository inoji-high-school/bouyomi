"""Publish original spellings and kana separately. Audit dictionary impact without inference."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from asr_normalize import DIGIT, REVIEWS as ASR_REVIEWS, base_kana, canonical, cardinal
from inventory import DATA, lines, read
from lexicon import default_dictionary, registered
from prepare import KANA, literal_reading
from pronunciation import LAYER0, PROJECT

REVIEWS = Path(__file__).with_name('reading_text_reviews.json')
HEARD = read(REVIEWS) if REVIEWS.is_file() else {}
MANIFEST = DATA / 'dataset-manifest.jsonl'
VERSION = DATA / 'manifest-dictionary.jsonl'
ALPHABET = 'えー びー しー でぃー いー えふ じー えいち あい じぇー けー える えむ えぬ おー ぴー きゅー あーる えす てぃー ゆー ぶい だぶりゅー えっくす わい ぜっと'.split()
NONSPEECH = re.compile(r'[^ぁ-ゖーa-z0-9]')
ALNUM = re.compile('[0-9]+|[a-z]+')


def digest(value):
    data = json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def version():
    if not LAYER0.is_file():
        raise ValueError('generate Layer 0 with scripts/layer0.py first')
    files = [
        PROJECT,
        LAYER0,
        PROJECT.parents[1] / 'src/term_matcher.py',
        PROJECT.parents[1] / 'src/pronunciation.py',
        Path(__file__).with_name('lexicon.py'),
    ]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    return dict(dictionary_version='sha256:' + digest(hashes), sha256=hashes)


def dictionary_fields(original, tier, clip):
    # The dictionary can also affect case-folded comparisons and a reviewed
    # name that has no literal match. Re-evaluate the whole line, not just
    # the previous winners, so insertions and newly longer terms are visible.
    text = canonical(original, clip)[0] if tier == 'asr' else original
    spoken = default_dictionary()(text)
    applied = base_kana(text, clip if tier == 'asr' else '', '')[0]
    effect = digest([text, spoken, registered(original, comparison=True), applied])
    return dict(normalized_text=text, dictionary_text=spoken, dictionary_effect=effect)


def spell(match):
    value = match.group()
    if value.isdecimal():
        if len(value) <= 4 and not value.startswith('0'):
            return cardinal(int(value))
        return ''.join(DIGIT[int(c)] for c in value)
    return ''.join(ALPHABET[ord(c) - ord('a')] for c in value)


def kana_sentence(prepared, words):
    # Offsets of Sudachi/chibi corrections refer to the punctuation-free
    # comparison key. Project them back before expanding residual symbols.
    sentence = ''.join(x['hira'] for x in KANA.convert(prepared)).lower()
    indices = [i for i, c in enumerate(sentence) if not NONSPEECH.fullmatch(c)]
    for edit in words:
        i = edit['at']
        start, end = indices[i], indices[i + len(edit['before']) - 1] + 1
        if sentence[start:end] != edit['before']:
            raise ValueError('word correction would cross punctuation')
        sentence = sentence[:start] + edit['after'] + sentence[end:]
    residual = ALNUM.findall(sentence)
    return ALNUM.sub(spell, sentence), residual


def publish(row, audit, prediction, revision):
    clip = Path(row['path']).stem
    original = row.get('text_v1', row['text'])
    fields = dictionary_fields(original, row['tier'], clip)
    if fields['normalized_text'] != row['text']:
        raise ValueError(f'changed normalized spelling: {clip}')
    predicted = literal_reading(prediction['kana']) if prediction else ''
    prepared, _, _ = base_kana(row['text'], clip if audit else '', predicted)
    words = (
        [e for e in audit['reading_edits'] if e['rule'] == 'sudachi_chibi']
        if audit
        else []
    )
    kana, residual = kana_sentence(prepared, words)
    if clip in HEARD:
        for before, after in HEARD[clip]['spans'].items():
            if kana.count(before) != 1:
                raise ValueError(f'recheck heard span: {clip} {before}')
            kana = kana.replace(before, after)
        for token, heard in HEARD[clip].get('confirmed', {}).items():
            if residual.count(token) != 1 or heard not in kana:
                raise ValueError(f'recheck heard number: {clip} {token}')
            residual.remove(token)
    if not kana or not re.fullmatch(r'[ぁ-ゖー、。?! .〜#&%/;・,\-]+', kana):
        raise ValueError(f'non-kana input: {clip}')
    return dict(
        row,
        text=original,
        **fields,
        reading_text=kana,
        reading_review=residual,
        dictionary_version=revision,
    )


def check_reviews(rows):
    if not REVIEWS.is_file():
        raise FileNotFoundError(REVIEWS)
    expected = {key: r['sha256'] for key, r in HEARD.items()}
    actual = {
        Path(r['path']).stem: r['sha256']
        for r in lines(DATA / 'inventory.jsonl')
        if r['path'].startswith('parts/') and Path(r['path']).stem in HEARD
    }
    if actual != expected or not HEARD.keys() <= {Path(r['path']).stem for r in rows}:
        raise ValueError('stale kana sentence reviews')


def affected(rows):
    for row in rows:
        clip = Path(row['path']).stem
        refs = ASR_REVIEWS.get(clip, {}).get('kana', {}).values()
        missing = sorted(
            {v['headword'] for v in refs if 'headword' in v}
            - default_dictionary().entries.keys()
        )
        if missing:
            yield dict(
                id=row['id'],
                path=row['path'],
                split=row['split'],
                missing_headwords=missing,
            )
            continue
        fields = dictionary_fields(row['text'], row['tier'], clip)
        if fields['dictionary_effect'] != row['dictionary_effect']:
            yield dict(
                id=row['id'],
                path=row['path'],
                split=row['split'],
                before=row['dictionary_text'],
                after=fields['dictionary_text'],
            )


def report(rows):
    (revision,) = {r['dictionary_version'] for r in rows}
    verified = sum(r['tier'] == 'verified' for r in rows)
    normalized = sum(r['text'] != r['normalized_text'] for r in rows)
    applied = sum(r['normalized_text'] != r['dictionary_text'] for r in rows)
    pending = [r for r in rows if r['reading_review']]
    train = [r for r in rows if r['split'] == 'train']
    changes = sum(1 for _ in affected(rows))
    if changes:
        raise ValueError('published dictionary effects do not match current dictionary')
    return f"""## Stage 2 に渡す原表記・かな文と辞書の版

[Issue #4 の指定箇所](https://github.com/inoji-high-school/bouyomi/issues/4#issuecomment-7884394272) に従い、[採用マニフェスト](../data/dataset-manifest.jsonl) の全 {len(rows):,} 行（検証済み {verified:,}、ASR 採用 {len(rows) - verified:,}）で次の項目を検査した。保留は別ファイル。音声パス、分割、採否は維持し、学習は開始していない。

| 項目 | 用途 |
|---|---|
| text | 表示用の元表記。検証済みは確定原稿、ASR は句読点を含めて Haas-ja 原文。初版と全行照合した。 |
| normalized_text | 以前の text にあたる補正後の表記。原表記と異なるのは {normalized:,} 行。 |
| dictionary_text | normalized_text に合成と共通の2層辞書を適用した中間文。置換等で表記が変わったのは {applied:,} 行。 |
| reading_text | **学習入力に使うかな文**。同じ2層辞書と Stage 1 の読み補正を適用し、句読点を残した。 |
| reading | 過去の照合・監査用の比較キー。学習用には使わない。 |
| reading_review | 英数字を機械的にかなにした箇所の要確認トークン。空でも全文試聴済みを意味しない。 |
| dictionary_version | 両層のファイルと共通置換コードの SHA-256 をまとめた版。 |
| dictionary_effect | その行の表記補正・合成置換・照合・個別の読み参照を含む適用結果の SHA-256。 |

train {len(train):,} 行中、要確認トークンが残るのは {sum(bool(r['reading_review']) for r in train):,} 行。全分割では {len(pending):,} 行（うち ASR 下位 {sum(r.get('asr_subtier') == 'unresolved' for r in pending):,} 行）。残った英字は文字名、数字は4桁以内の整数または先頭ゼロ・長い番号の桁読みによる仮読みで、発音の正解扱いはできない。辞書への追加はしていない。[原音を再確認した {len(HEARD)} 件](../scripts/reading_text_reviews.json) は原音ハッシュと該当部分を照合して、かな文に反映した。

[辞書の版と構成ファイル](../data/manifest-dictionary.jsonl) は `{revision}`。同じ版での作り直し候補は {changes} 件だった。
辞書更新後、旧マニフェストを再生成する前に dedicated-model で `"$PY" -B scripts/manifest_text.py` を実行する。保存した旧版を使う場合は `--manifest` で指定できる。[差分抽出](../scripts/manifest_text.py) は全原文に現在の辞書を再適用する。版が変わっても行の適用結果が変わらなければ除外し、追加・削除・最長一致の交代を検出する。標準出力は対象 ID・パス・分割と置換前後の文または欠落した参照語の JSONL、標準エラーは新旧版と件数。推論の再実行やファイルの書き換えはしない。"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=MANIFEST)
    args = parser.parse_args()
    rows = list(lines(args.manifest))
    (old,) = {r['dictionary_version'] for r in rows}
    current = version()['dictionary_version']
    changed = list(affected(rows))
    if current != version()['dictionary_version']:
        raise ValueError('dictionary changed during scan')
    for row in changed:
        print(json.dumps(row, ensure_ascii=False))
    print(
        json.dumps(
            dict(previous=old, current=current, rows=len(rows), affected=len(changed))
        ),
        file=sys.stderr,
    )


if __name__ == '__main__':
    main()
