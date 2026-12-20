"""Regenerate the v4 report tables from row-level comparisons and decisions."""

from collections import Counter
from fractions import Fraction
from hashlib import sha256
from math import ceil, fsum

from inventory import lines
from subtier_profile import CATEGORIES, PROFILE, SOURCE, cer
from subtier_v4 import MINOR, OUTPUT, classify

TIERS = ('match', 'minor', 'unresolved')
REPORT = OUTPUT.parents[1] / 'reports/stage1-subtiers-v4.md'


def table(header, rows):
    def line(cells):
        return (
            '| '
            + ' | '.join(f'{v:,}' if isinstance(v, int) else str(v) for v in cells)
            + ' |'
        )

    return '\n'.join(
        [line(header), line(['---'] + ['---:'] * (len(header) - 1)), *map(line, rows)]
    )


def report():
    ds = list(lines(PROFILE))
    rows = list(lines(OUTPUT))
    if list(classify(lines(SOURCE), ds)) != rows:
        raise ValueError('v4 output differs from decisions')
    old = [d for d in ds if d['v3'] == 'unresolved']
    groups = []
    moves = []
    for v in ('v2', 'v3'):
        cats = Counter(d['category'] for d in ds if d[v] == 'unresolved')
        groups.append([v, *[cats[c] for c in CATEGORIES], cats.total()])
        for tier in ('match', 'reconciled', 'unresolved'):
            counts = Counter(
                r['asr_subtier']
                for d, r in zip(
                    ds, (r for r in rows if r['tier'] == 'asr'), strict=True
                )
                if d[v] == tier
            )
            moves.append([v + ' ' + tier, *[counts[t] for t in TIERS], counts.total()])
    distribution = []
    for label, subset in [
        ('全件', old),
        ('内容語差', [d for d in old if d['category'] == 'content']),
        ('軽微候補', [d for d in old if d['rule'] in MINOR]),
        ('フィラー', [d for d in old if d['rule'] == 'filler']),
        ('フィラーと表記', [d for d in old if d['rule'] == 'filler_and_spelling']),
        ('語尾・縮約等', [d for d in old if d['rule'] == 'grammar']),
    ]:
        values = sorted(map(cer, subset))
        n = len(values)
        distribution.append(
            [
                label,
                n,
                *[
                    f'{float(values[ceil(n * p / 100) - 1]):.2%}'
                    for p in (25, 50, 75, 95)
                ],
                *[
                    sum(x <= Fraction(p, 100) for x in values)
                    for p in (5, 10, 15, 20, 25)
                ],
            ]
        )
    split = []
    for tier in ('verified', *TIERS, '合計'):
        subset = [
            r for r in rows if tier == '合計' or r.get('asr_subtier', r['tier']) == tier
        ]
        counts = Counter(r['split'] for r in subset)
        split.append(
            [
                tier,
                *[counts[s] for s in ('train', 'dev', 'test')],
                len(subset),
                f'{fsum(r["seconds"] for r in subset):,.1f}',
                sum(bool(r['reading_review']) for r in subset),
            ]
        )
    reasons = Counter(
        r['asr_reason'] for r in rows if r.get('asr_subtier') == 'unresolved'
    )
    return f"""# Stage 1 サブティア再判定 v4

## 先に調べた旧 unresolved の差分

{table(['版', 'フィラー・句読点のみ', '表記・数字のみ', '内容語差の候補', 'その他', '合計'], groups)}

v2 と v3 の ID・採否・比較用表記を照合し、各版で unresolved だった行を抽出した。同じ行を異なる版で数えているため、2行は合算しない。その他には表記も完全に同じ行、フィラーと表記の複合差、語尾や縮約、軽微と確定できない差を含む。

## 文字誤り率と境界の選択

{table(['v3 内訳', '件数', 'P25', '中央値', 'P75', 'P95', '≤5%', '≤10%', '≤15%', '≤20%', '≤25%'], distribution)}

Haas-ja の訂正済み表記と照合用 Whisper を NFKC 正規化し、空白・句読点・かぎ括弧・三点リーダーを除いた。英数字や漢数字の間の区切りは空白1字に保ち、小数点も残した。フィラーや漢数字の変換前に、挿入・削除・置換各1の編集距離を Haas 側の文字数で割った。これは認識器間の差で、正解文に対する精度は測っていない。分位点は昇順の切り上げ順位。判定では分数を丸めない。

軽微候補のうち、フィラーと表記が重なる群の P95 に合わせて上限を20%とした。表の各上限列は累積件数。軽微候補の下3行はその内訳。低率でも内容語差の候補が多いため、率だけでは昇格させない。

## 判定と移動

- match は一致、句読点、幅、同値の数詞、限定した表記ゆれ。Sudachi の正規形・読み・品詞が一致するかな交じりの表記を許す。異なる漢字同士や固有名詞を同音だけで統合しない。
- minor は独立したフィラー、終助詞「ね」、限定した語尾の伸びや「ている／てる」などを除くと実質一致し、上限以内の行。Stage 2 の中間重み用に分けた。重みの設定や学習は行っていない。
- unresolved は内容語差の候補 {reasons['content']:,} 件、助詞・否定など軽微と証明できない差 {reasons['unexplained']:,} 件、軽微候補の上限超過 {reasons['high_cer']:,} 件。後二者は内容語の誤りが確定した件数には含めない。

許可した変換で一致しない場合、助詞・助動詞・補助記号・空白・感動詞・接続詞を除いた語列を順序付きで比較する。差が残れば旧段階を問わず unresolved に固定する。形態素の分割や表記の曖昧さも差に含まれるため、これは機械判定である。

{table(['移動元', *TIERS, '計'], moves)}

## 採用行の分割

{table(['区分', 'train', 'dev', 'test', '合計', '秒', '読み要確認'], split)}

読み要確認は内数。照合の一致と読みの確定は別に扱う。v4 の asr_subtier を参照し、旧照合信号 asr_tier と区別する。previous_asr_subtier と previous_asr_reason に v3 の判定を残した。cer_errors と cer_length が率の分子と分母。照合で Haas 原文、訂正済み表記、読み適用文、辞書版、分割を変更していない。

## 再計算

dedicated-model で scripts/subtier_profile.py、scripts/subtier_v4.py、scripts/subtier_report.py を順に Python で実行する。前者は haas.jsonl、comparisons.jsonl、whisper-additions.jsonl、asr-revisions.jsonl と照合し、[全行の差分](../data/subtier-diffs-v4.jsonl) に分類と判定根拠を記録する。後続は差分や出力が再計算と異なれば停止する。

- [入力 v3](../data/dataset-manifest.jsonl) SHA-256 `{sha256(SOURCE.read_bytes()).hexdigest()}`
- [出力 v4](../data/dataset-manifest-v4.jsonl) SHA-256 `{sha256(OUTPUT.read_bytes()).hexdigest()}`
"""


if __name__ == '__main__':
    REPORT.write_text(report())
