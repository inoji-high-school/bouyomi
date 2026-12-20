"""Compare the same adopted text against the pre-expansion and current dictionaries."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from inventory import DATA, lines, read, write
from lexicon import default_dictionary

SNAPSHOT = DATA/'baseline'
BASELINE = DATA/'dictionary-baseline.jsonl'
ORIGINAL = DATA/'dictionary-origin.json'
REVIEWS = Path(__file__).with_name('dictionary_reviews.json')
EVIDENCE = DATA/'dictionary-evidence.jsonl'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def historical():
    """Only needed when reconstructing the immutable pre-change measurement."""
    def previous(name):
        return lines(SNAPSHOT / (name+'.jsonl'))

    diffs = {r['id'] for r in previous('reading-diffs')}
    candidates = {r['id'] for r in previous('chibi-yomi/candidates') if r['mode'] == 'plain'}
    inputs = {r['id']: r for r in previous('chibi-yomi/inputs')}
    for row in previous('dataset-manifest'):
        key = row['id']
        if row['text'] != inputs[key]['text']:
            raise ValueError('old chibi input mismatch')
        yield dict(id=key, text_sha256=digest(row['text']), reading_sha256=digest(row['reading']),
                   terms=inputs[key]['terms'], tier=row['tier'], diff=key in diffs,
                   candidate=key in candidates, asr_tier=row['asr_tier'])


def matches(text):
    for m in default_dictionary().pattern.finditer(text):
        if m.lastgroup == 'term':
            yield m.key, m.start(), m.end()


def audit(rows, baseline):
    locations = defaultdict(list)
    changed = shifts = 0
    for row, old in zip(rows, baseline, strict=True):
        if (row['id'] != old['id'] or digest(row['text']) != old['text_sha256']
                or row['tier'] != old['tier']):
            raise ValueError(f"dictionary comparison corpus changed: {row['path']}")
        changed += digest(row['reading']) != old['reading_sha256']
        shifts += row['asr_tier'] != old['asr_tier']
        for word, start, end in matches(row['text']):
            locations[word].append(dict(id=row['id'], path=row['path'], start=start, end=end,
                                        tier=row['tier'], prior_diff=old['diff'],
                                        prior_chibi_candidate=old['candidate']))
    return locations, changed, shifts


def evidence(locations, reviews, hashes):
    entries = default_dictionary().curated
    existing = set(read(ORIGINAL)['headwords'])
    if reviews.keys() != entries.keys() - existing or not existing <= entries.keys():
        raise ValueError('each additional headword requires a review')
    for word, kana in entries.items():
        hits = locations.get(word, [])
        review = reviews.get(word)
        if review:
            clip = review['clip']
            if not any(Path(h['path']).stem == clip and hashes[h['id']] == review['sha256']
                       for h in hits):
                raise ValueError(f'unattested word or changed audio: {word}')
        yield dict(word=word, kana=kana, review=review, count=len(hits),
                   utterances=len({h['id'] for h in hits}), occurrences=hits)


def coverage_report(rows):
    baseline = list(lines(BASELINE))
    reviews = read(REVIEWS)
    hashes = {r['id']: r['sha256'] for r in lines(DATA/'inventory.jsonl') if 'sha256' in r}
    locations, changed, shifts = audit(rows, baseline)
    records = list(evidence(locations, reviews, hashes))
    write(EVIDENCE, records)
    old_counts = Counter(w for row in baseline for w in row['terms'])
    prior_rows = sum(bool(r['terms']) for r in baseline)
    current_rows = len({h['id'] for hits in locations.values() for h in hits})
    total = sum(r['count'] for r in records)
    previous = len(records) - len(reviews)
    diffs = {r['id'] for r in lines(DATA/'reading-diffs.jsonl')}
    old_diffs = {r['id'] for r in baseline if r['diff']}
    table = []
    for r in records:
        review = r['review']
        category = review['category'] if review else '既存'
        source = review['clip'] if review else '旧辞書'
        table.append(f"| {r['word']} | {r['kana']} | {category} | {r['count']} | {r['utterances']} | {source} |")
    return f"""## コーパスからの訂正辞書拡充（ASR 本文修正前）

[変更前の記録](../data/dictionary-baseline.jsonl) は 辞書拡充前の採用マニフェストと照合結果から抽出した。
採用 {len(rows):,} 件の ID、本文の SHA-256、検証済み／ASR の区分が前後で一致することを確認した。
合成と同じ見出し判定で、重なる箇所は長い語を優先し、同じ発話内の繰り返しも出現回数に含めた。

| 指標 | 更新前 | 更新後 |
|---|---:|---:|
| 登録語数 | {previous} | {len(records)} |
| 出現した異なり語数 | {len(old_counts)} | {len(locations)} |
| 延べ出現回数 | {sum(old_counts.values()):,} | {total:,} |
| 1語以上を含む発話数 | {prior_rows:,} | {current_rows:,} |
| 採用発話に占める割合 | {prior_rows/len(rows):.2%} | {current_rows/len(rows):.2%} |

- [試聴した出典](../scripts/dictionary_reviews.json) がある {len(reviews)} 語を追加した。本人の名前は名乗りや紹介で聞こえた読みを ASR の各表記に付けた。漢字の正式表記を保証するものではない。
- 「キレキレ」単独の置換を避け、番組の宛先やポスター、過去回などに限定した。「共食い」は読み差分と原音で「ともぐい」を確認した。旧版の chibi-yomi 候補から「耳に入って」「2004年」を原音と照合した。
- 大文字 SNS は既存の合成テストで原表記を保つため未登録。小文字 sns は登録した。合成と出現数の集計は大文字・小文字を区別した。Stage 1 の読み比較に限り、未登録の英字単語は大小を無視して読みが一意に定まる場合に限って同一視した。
- マニフェストの読みが変わったのは {changed:,} 件。Whisper との一致区分が変わったのは {shifts} 件。辞書適用だけで原稿と一致しても検証済みには昇格させない。
- 旧版の読み差分 {len(old_diffs):,} 件のうち {len(old_diffs-diffs)} 件で差が消え、別の {len(diffs-old_diffs)} 件で差が生じた。現在は {len(diffs):,} 件。表記差を含むため、増減から発音精度は判断できない。
- [全出現位置](../data/dictionary-evidence.jsonl) の start と end は本文の先頭を 0 とする文字位置で、end は範囲外。旧版の読み差分・chibi-yomi 候補の印は発話単位で、該当語自体の誤読を示すものではない。試聴は各追加語の代表例で行った。
- 合成にも使われる正本を更新した。合成音の聴感は未測定。旧版の記録を復元する場合はdata/baseline に旧版の入力を保存した環境で `"$PY" -B scripts/dictionary_coverage.py --baseline` を実行する。

### 見出しごとの読みと根拠

| 見出し | 読み | 分類 | 延べ回数 | 発話数 | 試聴した原音または出典 |
|---|---|---|---:|---:|---|
{chr(10).join(table)}
"""


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', action='store_true')
    if parser.parse_args().baseline:
        raw = (SNAPSHOT/'config/dictionary.json').read_bytes()
        metadata = dict(sha256=hashlib.sha256(raw).hexdigest(), headwords=list(json.loads(raw)))
        ORIGINAL.write_text(json.dumps(metadata, ensure_ascii=False, indent=2)+'\n')
        write(BASELINE, historical())
    from pronunciation import use_layer0
    with use_layer0.set(False):
        print(coverage_report(list(lines(DATA/'dataset-manifest-v1.jsonl'))))
