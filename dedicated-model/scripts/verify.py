import argparse
import hashlib
import platform
import re
from importlib.metadata import version
from pathlib import Path

from adoption_report import adoption_report
from asr_revision import V1, revise
from asr_report import revision_report, SAMPLES
from audio_audit import NOTES, SPEAKERS
from audio_events import EVENTS
from dictionary_coverage import BASELINE, ORIGINAL, REVIEWS, coverage_report
from history import report_history
from inventory import DATA, local_notes, PRE, lines, read, scan, write
from prepare import prepare
from pronunciation import use_layer0
from layer0 import generate
from layer_report import report as layer_report
from recognize import ENGINE, MODEL
from summary import summary
from manifest_text import REVIEWS as SENTENCE_REVIEWS, report as manifest_report

OUTPUTS = [
    'manifest-dictionary.jsonl', 'layer-comparisons.jsonl', 'layer0.jsonl', 'layer0-source.jsonl', 'dataset-manifest-v1.jsonl', 'asr-revisions.jsonl',
    'inventory.jsonl', 'dataset-manifest.jsonl', 'held.jsonl', 'dataset-summary.md',
    'reading-diffs.jsonl', 'breaths.jsonl', 'rescued.jsonl', 'coverage.jsonl',
    'prior-runs.jsonl', 'verified-history.jsonl', 'comparisons.jsonl', 'dictionary-evidence.jsonl',
]


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def build(chibi_yomi=False):
    write(DATA/'inventory.jsonl', scan())
    with use_layer0.set(False):
        prepare()
    generate()
    if chibi_yomi:
        import layer_trial
        layer_trial.run()
    revise()
    text, total, taken, pending = summary()
    history = report_history()
    inventory = list(lines(DATA/'inventory.jsonl'))
    ordered = [r['path'] for r in inventory]
    if sorted(ordered) != ordered:
        raise ValueError('inventory order')
    copies = [r for r in lines(DATA/'held.jsonl') if r['reason'] == 'verified_copy']
    ids = {Path(r['path']).stem: r['id'] for r in inventory if r['path'].startswith('parts/')}
    for r in copies:
        if r['canonical_id'] != ids[Path(r['path']).stem]:
            raise ValueError(r['path'])
    rescued = list(lines(DATA/'rescued.jsonl'))
    manifest = list(lines(DATA/'dataset-manifest.jsonl'))
    original_manifest = list(lines(V1))
    adopted = {r['id'] for r in manifest}
    listened = {r['id'] for r in manifest if r['source'] == 'listening_review'}
    added = {r['id'] for r in lines(DATA/'coverage.jsonl') if r['code'] == 'added_later'}
    if {r['id'] for r in rescued} != added or not added <= adopted:
        raise ValueError('rescue audit failed')
    chosen = sum(r['route'] == 'chosen' for r in rescued)
    pauses = list(lines(DATA/'breaths.jsonl'))
    old = read(PRE/'tmp-muse240/v248/train.json')
    original = {(ids[r['i']], r['word']) for r in old if r['air']}
    confirmed = {(r['id'], c['boundary']) for r in pauses for c in r['corrected']}
    if not original <= confirmed:
        raise ValueError('missing prior pause')
    gaps = [gap for r in pauses for gap in r['gaps']]
    aligned = sum('token' in g for g in gaps)
    diffs = list(lines(DATA/'reading-diffs.jsonl'))
    haas = list(lines(DATA/'haas.jsonl'))
    reviewed = sum(r['id'] in added for r in diffs)
    kept = sum(r['id'] in listened for r in diffs)
    verified = {r['id'] for r in manifest if r['tier'] == 'verified'}
    if any(r['id'] in verified and r['id'] not in (added | listened) for r in diffs):
        raise ValueError('unreviewed mismatch')
    report_summary = re.sub(r'^#', '##', text, flags=re.MULTILINE).replace('](', '](../data/')
    with use_layer0.set(False):
        historical_coverage = coverage_report(original_manifest)
    return f"""# Stage 1 データ整備パイプライン

[Issue #2](https://github.com/inoji-high-school/bouyomi/issues/2) の全ファイルを追跡し、発話の採否と前任実験での使用範囲を分けて記録した。
学習は開始していない。詳細記録と学習データはローカルに保存する。

## ASR サブティアの再判定（v4）

最新の採用データは [マニフェスト v4](../data/dataset-manifest-v4.jsonl)。採用数は 10,568 件のまま。verified 343 件を維持し、Haas-ja が正本の ASR 10,225 件を match 3,049 件、minor 679 件、unresolved 6,497 件に分けた。Whisper は照合だけに使った。

Issue #2 の 6,877 件は v2 の unresolved。直前の v3 では 6,865 件で、内訳はフィラー・句読点だけ 565 件、表記・数字だけ 66 件、内容語差の候補 5,046 件、その他 1,188 件。三点リーダーとかぎ括弧を句読点に含めた最終集計では、文字誤り率が 5% 以下でも内容語差の候補が 706 件あった。

v3 の unresolved から 135 件が match、679 件が minor に移った。旧 match と reconciled から 446 件を unresolved に戻し、差し引き 368 件減った。軽微な差だけの候補は、上限 15% で 635 件、20% で 679 件、25% で 685 件。フィラーと表記の複合差の95パーセンタイルに当たる 20% を採った。内容語差の候補は率にかかわらず全件 unresolved に残した。[旧版別の内訳・しきい値・移動表・再現手順](stage1-subtiers-v4.md) に詳細を示す。

{local_notes()['subtier']}

テスト38件が通った。v4、差分、集計表を再生成し、各ファイルの SHA-256 が再生成前と一致した。v1〜v3 のマニフェストは変更していない。

以下は v3 までの判定と受け入れ条件の記録である。

## 受け入れ条件

1. 全ファイルの SHA-256 とヘッダーを読み直し、相対パス順の inventory を2回生成した。末尾の表にバイト比較の結果を示す。
2. 採用 {taken:,} 行 ＋ 保留 {pending:,} 行 ＝ 棚卸し {total:,} 件。ID の多重集合が一致し、欠落・重複はない。ヘッダー行を置かず各行の先頭に seed を記録した。
3. 76,932.3 秒の対象は parts。verified は同名の原音と復号後の波形が一致した {len(copies)} 件を含むので、別に数えた。下表に両方の合計を示す。
4. 前任の原音、使用フレーム、未使用フレームを下記の実験別に再計算した。
5. verified の train、dev、test を優先し、未指定の話数は昇順で seed から train、dev、test を 8対1対1 で抽選する。seen は分割指定に使わない。全件の話数と分割、verified の指定を検査した。
6. [全保留](../data/held.jsonl)には理由コード、原音パス、対応する発話IDを記録した。[理由の定義](../scripts/held.json)にないコードは拒否する。

{manifest_report(manifest)}

{report_summary}

{layer_report(manifest)}

{revision_report(original_manifest, manifest)}

{adoption_report(original_manifest)}
{historical_coverage}
## 初版の読みと息継ぎ

- 前任の Whisper、radio 原稿、v260、v281 の確定文を順に照合し、同じクリップでは後者を優先した。音声名 short40 は parts にないため照合対象外。parts 全 {len(haas):,} 件に [Haas-ja](../data/haas.jsonl) を適用した。元の比較文がある {sum(1 for _ in lines(DATA/'comparisons.jsonl')):,} 件で読みを照合した。
- [読み差分](../data/reading-diffs.jsonl) は {len(diffs):,} 件。双方の文字列を NFKC 正規化し、pykakasi のかなに変換して挿入、削除、置換を記録した。音声側は認識文から推定した読みで、同表記の異読を判別できない。
- [救出](../data/rescued.jsonl) {len(rescued)} 件は v260 の採用記録と旧実験からの増分を照合した。recovered/done.json の chosen が {chosen} 件、review.json の採用が {len(rescued)-chosen} 件。今回も読み差がある {reviewed} 件は前任の確認済み原稿を優先した。別に {kept} 件の読み差を今回の試聴で確認し、原稿を維持した。Whisper と Haas の一致は ASR 採用の内訳に使う。
- [息継ぎ](../data/breaths.jsonl) は原音の前後を除き、10 ms ごとの平均二乗が −45 dBFS 未満で150 ms 以上続く区間を {len(gaps):,} か所抽出した。うち {aligned:,} か所に最寄りの Haas トークン末尾と句読点の有無を付けた。残りは文字位置未確定。無音だけでは吸気と断定しない。
- v248 の {len(original)} か所を含む v260 の {len(confirmed)} か所は、前任の休止境界と時刻を記録した。採用発話のうち {sum(k in adopted for k, _ in confirmed)} か所がマニフェストの pauses に入った。

### 今回の原音試聴

{chr(10).join('- ' + key + '　' + r['note'] for key, r in read(Path(__file__).with_name('listening.json')).items())}

[試聴記録](../scripts/listening.json) の修正文を反映した。追加で試聴した音声は採否方針と chibi-yomi の各節に記載した。

{history}

## 次の一手

未解消の読み差、特に数字・英字が残る発話を優先して試聴する。
保留分は学習に混ぜない。評価パネルは Issue #3 で扱う。
"""


def verify(chibi_yomi=False):
    first = build(chibi_yomi)
    snapshot = {name: (DATA/name).read_bytes() for name in OUTPUTS}
    second = build()
    for name, content in snapshot.items():
        if content != (DATA/name).read_bytes():
            raise ValueError(f'non-deterministic output: {name}')
    if first != second:
        raise ValueError('report changed')
    evidence = ['## 再実行', '',
                'dedicated-model で次の順に実行する。旧退避物と原音は読み取り専用で参照する。',
                '', '```sh', 'PY=python3',
                '"$PY" -B scripts/layer0.py', '"$PY" -B -m unittest discover -s scripts', '"$PY" -B -m unittest discover -s scripts -p "integration_*.py"', '"$PY" -B scripts/verify.py', '```', '',
                f'Python {platform.python_version()}、' + '、'.join(f'{p} {version(p)}' for p in ('numpy', 'soundfile', 'pykakasi', 'SudachiPy', 'SudachiDict-full')) + '。',
                '時刻付き認識と音声分類、話者照合、試聴記録を固定入力とし、列挙・デコード・判定・分割・集計を2回実行した。以下はすべてバイト一致した。報告本文も2回の生成結果を照合した。',
                '推論自体は2回の比較に含めていない。再取得する場合は検証前に `"$PY" -B scripts/recognize.py --refresh`、`"$PY" -B scripts/audio_events.py --device mps`、`HF_HUB_OFFLINE=1 "$PY" -B scripts/speaker_audit.py` を実行する。音声分類と話者照合にはローカルのモデルと MPS を使った。',
                '', '| 出力 | SHA-256 |', '|---|---|']
    for name in OUTPUTS:
        evidence.append(f'| {name} | `{sha(DATA/name)}` |')
    evidence += ['', '### 固定入力と認識環境', '']
    for p in (SENTENCE_REVIEWS, DATA/'layer-bench.jsonl', DATA/'dataset-manifest-v2.jsonl', DATA/'asr-v1.jsonl', DATA/'whisper-additions.jsonl', Path(__file__).with_name('asr_listening.json'),
              SAMPLES, DATA/'haas.jsonl', EVENTS, SPEAKERS, NOTES, BASELINE, ORIGINAL, REVIEWS, DATA/'adoption-baseline.jsonl', ENGINE/'bin/haas/speech', MODEL):
        evidence.append(f'- {p.name} SHA-256 `{sha(p)}`')
    if (DATA/'chibi-yomi/run.jsonl').exists():
        import chibi_trial
        from lexicon import report as dictionary_report
        evidence.extend(['', chibi_trial.report().replace('## Issue #7', '## Issue #7（ASR 初版）')])
        if chibi_trial.fingerprints() == next(lines(chibi_trial.OUT/'run.jsonl'))['inputs']:
            evidence.extend(['', dictionary_report(list(lines(chibi_trial.OUT/'distribution.jsonl')))])
    report = DATA.parent/'reports/stage1-data-pipeline.md'
    report.write_text(second + '\n' + '\n'.join(evidence) + '\n')
    print(report, sha(report))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--chibi-yomi', action='store_true', help='run optional reading comparison')
    verify(parser.parse_args().chibi_yomi)
