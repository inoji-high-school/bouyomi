from collections import Counter
from hashlib import sha256
from pathlib import Path

from asr_normalize import REVIEWS
from asr_revision import AUDIT, SUBTIERS
from dictionary_coverage import BASELINE
from inventory import DATA, local_notes, lines, read
from lexicon import terms
from summary import seconds
from whisper_compare import MODEL, REV, OUT

SAMPLES = Path(__file__).with_name('asr_samples.json')


def sample_report(rows):
    table = []
    samples = read(SAMPLES)
    checked = matched = 0
    for clip, item in samples.items():
        r = rows[clip]
        if r['sha256'] != item['sha256']:
            raise ValueError(f'stale sample: {clip}')
        targets = item['heard']
        checked += len(targets)
        hits = sum(t in r['reading'] for t in targets)
        matched += hits
        table.append(f"| {clip} | {item['initial']} | {r['asr_subtier']} | {'、'.join(targets)} | {hits}/{len(targets)} |")
    return f"""### 原音で確認した修正箇所

自動修正で読みが変わった発話を試聴前のサブティア別に ID 昇順で選んだ。既存照合分から各4件を取り、追加照合分から個別補正前の各2件を加えた。
[試聴記録](../scripts/asr_samples.json) の {len(samples)} 件で聞き取った対象 {checked} か所のうち、{matched} か所でその読みを修正後のかな列に確認した。
発話全体の正解率ではない。試聴後の個別修正も含むため独立した評価には使えない。

| 原音 | 試聴前 | 最終 | 聞き取った読み | 一致 |
|---|---|---|---|---:|
{chr(10).join(table)}

{local_notes()['asr']}"""


def revision_report(original, manifest):
    by_id = {r['id']: r for r in lines(AUDIT)}
    rows = [r for r in manifest if r['tier'] == 'asr']
    by_clip = {Path(r['path']).stem: by_id[r['id']] for r in rows}
    earlier = {r['id']: r['asr_tier'] for r in lines(BASELINE)}
    before = Counter(earlier[r['id']] for r in rows)
    after = Counter(r['asr_tier'] for r in rows)
    old = Counter(r['previous_tier'] for r in by_id.values())
    moved = []
    for tier in ('haas_only', 'whisper_match', 'whisper_disagree', '辞書拡充前の不一致（再掲）'):
        group = [r for r in rows if (earlier[r['id']] == 'whisper_disagree' if tier.startswith('辞書')
                                     else by_id[r['id']]['previous_tier'] == tier)]
        counts = Counter(r['asr_subtier'] for r in group)
        changes = sum(r['reading_v1'] != r['reading'] for r in group)
        moved.append(f"| {tier} | {len(group):,} | {changes:,} | "
                     f"{sum(r['asr_tier']=='whisper_match' for r in group):,} | "
                     + ' | '.join(f'{counts[t]:,}' for t in SUBTIERS) + ' |')
    text = [r for r in rows if r['normalized_text'] != r['text_v1']]
    kana = [r for r in rows if r['reading'] != r['reading_v1']]
    both = sum(r['normalized_text'] != r['text_v1'] for r in kana)
    edited = [r for r in rows if r['normalized_text'] != r['text_v1'] or r['reading'] != r['reading_v1']]
    disagreement = [r for r in rows if r['asr_tier'] == 'whisper_disagree']
    reasons = Counter(r['asr_reason'] for r in rows)
    rules = Counter(e['rule'] for r in by_id.values() for e in r['text_edits'])
    edits = [e for r in by_id.values() for e in r['reading_edits']]
    cache = DATA/'layer-chibi.jsonl'
    fingerprint = sha256(cache.read_bytes()).hexdigest() if cache.exists() else '未使用'
    additions = list(lines(OUT))
    names = sum(any('headword' in v for v in r['kana'].values()) for r in REVIEWS.values())
    matches = sum(r['asr_subtier']=='reconciled' for r in disagreement)
    return f"""## Haas-ja 採用文と読みの改訂

[ASR 初版](../data/asr-v1.jsonl) の {len(rows):,} 件を全件保持した。採否、分割、時刻、休止情報は変更していない。
[採用マニフェスト](../data/dataset-manifest.jsonl) の ASR 行は source が haas、text_version が haas_v3。text と text_v1 は Haas-ja 原文、reading_v1 は初版の照合用読み。修正後の表記が normalized_text、照合用読みが reading。
[修正履歴](../data/asr-revisions.jsonl) は同一 ID で結合できる。text_edits と reading_edits は配列順に、その時点の文字列の先頭を0とする at で before を after に置換する。全件で初版からの再生を検査した。

| 修正対象 | 発話数 | 編集操作数 |
|---|---:|---:|
| 表記 | {len(text):,} | {sum(rules.values()):,} |
| 読み | {len(kana):,} | {len(edits):,} |
| うち読みだけ | {len(kana)-both:,} | — |
| 表記と読みの両方 | {both:,} | — |
| いずれか | {len(edited):,}（{seconds(edited):,.2f} 秒） | — |

- 正本は [辞書](../../config/dictionary.json)。ABS、≠ME、≒JOY、番組名の文脈があるケレケレなどに限定して表記をそろえた。表記編集の内訳は {'、'.join(f'{k} {v}' for k,v in sorted(rules.items()))}。同じ範囲の境界調整も別操作に数えた。
- 2層辞書で数えた全採用文の登録語は初版 {sum(len(terms(r['text'])) for r in original):,} 回、改訂版 {sum(len(terms(r['normalized_text'])) for r in manifest):,} 回。誤表記を含む長い見出しは表記修正で一致しなくなることもある。辞書自体の拡充効果は後節で同じ初版本文に固定して比較した。
- [個別試聴](../scripts/asr_listening.json) の {len(REVIEWS)} 件は原音 SHA-256 を確認した。うち {names} 件の人名は漢字を決めず読みを登録語から取得した。{local_notes()['name']}
- 数字と助数詞は規則の候補が chibi-yomi の予測にもある場合に変換し、一般語は Sudachi と予測が同じ箇所で同じ修正を支持した {sum(e['rule']=='sudachi_chibi' for e in edits):,} 操作を反映した。英数字の残る発話は {sum(bool(r['unresolved_symbols']) for r in by_id.values()):,} 件。読みはかな中心の比較用表現で、音素列ではない。
- chibi-yomi の推論は任意。今回は改訂版 v2 に対する2層辞書あり予測を固定して再利用した（SHA-256 `{fingerprint}`）。予測なしでは予測を要する規則を適用しない。Whisper は修正文や読みの生成に渡さない。

### 全件の Whisper 照合とサブティア

[追加照合](../data/whisper-additions.jsonl) は haas_only {old['haas_only']:,} 件中 {len(additions):,} 件。既存 {len(rows)-len(additions):,} 件と合わせて2層辞書による原文の読みで whisper_match {after['whisper_match']:,} 件、whisper_disagree {after['whisper_disagree']:,} 件、haas_only {after['haas_only']} 件。
辞書拡充前の不一致 {before['whisper_disagree']:,} 件と拡充後の初版 {old['whisper_disagree']:,} 件を別に集計した。表の「原文一致」は asr_tier の内数で、右端3列が asr_subtier の内訳。

| 元の区分 | 件数 | 読み修正 | 原文一致 | match | reconciled | unresolved |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(moved)}

1. match は Haas 原文と Whisper の2層辞書適用後の読みが一致し、改訂後に英数字が残らない発話。読みの正しさは保証しない。
2. reconciled は原文不一致のうち修正後の全文読みが Whisper の読みと一致した {matches:,} 件。うち {sum(r['asr_subtier']=='reconciled' and r['reading_v1']!=r['reading'] for r in disagreement)} 件は Haas 側の読みが変わり、残りは比較側の正規化で一致した。Whisper 側は原文の読みか、共通の表記・数詞規則を適用した読みを使う。Haas 側の個別試聴と予測は転用しない。
3. unresolved は下位の採用候補。asr_reason の優先順に whisper_empty {reasons['whisper_empty']:,} 件、non_kana {reasons['non_kana']:,} 件、remaining_mismatch {reasons['remaining_mismatch']:,} 件。原文不一致のうち {sum(r['reading']!=r['reading_v1'] for r in disagreement):,} 件で読みを修正したが、一部だけ直っても差が残る場合は下位に置いた。

追加推論は {MODEL} の `{REV}`、日本語、温度0、シード42、前発話の引き継ぎなし。48 kHz モノラル原音を16 kHz に変換し前後に 1,600／2,400 サンプルを足した。再開時はチェックポイントを照合する。保存済みの追加結果を使う通常の再集計では次のコマンドは不要。

```sh
HF_HUB_OFFLINE=1 "$WHISPER_PYTHON" -B scripts/whisper_compare.py
```

{sample_report(by_clip)}"""
