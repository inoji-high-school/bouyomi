from collections import Counter

from audio_audit import audio_report
from inventory import DATA, lines
from summary import seconds


def adoption_report(manifest):
    baseline = list(lines(DATA/'adoption-baseline.jsonl'))
    previous = {r['id']: r['previous_reason'] for r in baseline}
    records = manifest + list(lines(DATA/'held.jsonl'))
    if Counter(r['id'] for r in records) != Counter(r['id'] for r in baseline):
        raise ValueError('different inventory from the Stage 1 baseline')
    parts = [r for r in records if r['path'].startswith('parts/')]
    old = [r for r in parts if previous[r['id']] is None]
    added = [r for r in manifest if previous[r['id']] is not None]
    removed = [r for r in old if r['tier'] == 'held']
    asr = [r for r in manifest if r['tier'] == 'asr']
    haas = {r['id']: r['text'] for r in lines(DATA/'haas.jsonl')}
    mismatches = sum(r['source'] != 'haas' or r['text'] != haas[r['id']] for r in asr)
    if mismatches:
        raise ValueError('ASR text must come from Haas-ja')
    changes = []
    for reason in sorted({previous[r['id']] for r in parts}, key=str):
        rows = [r for r in parts if previous[r['id']] == reason]
        counts = Counter(r['tier'] for r in rows)
        changes.append(f"| {reason or '採用'} | {len(rows)} | {counts['verified']} | {counts['asr']} | "
                       f"{counts['held']} | {seconds([r for r in rows if r['tier'] != 'held']):.2f} |")
    return f"""## 採否方針の変更と段階別の利用

[変更前の採否](../data/adoption-baseline.jsonl) は 旧版の採用・保留を ID ごとに記録した。
採用は {len(old):,} 件（{seconds(old):,.2f} 秒）から {len(manifest):,} 件（{seconds(manifest):,.2f} 秒）になった。
新規採用 {len(added):,} 件（{seconds(added):,.2f} 秒）、採用から保留への移動 {len(removed):,} 件（{seconds(removed):,.2f} 秒）。
以下は parts のみ。段階ごとの件数と秒数は上の「採用段階」に示した。

| 前回の状態・理由 | 件 | 検証済み | ASR 採用 | 保留 | 現在の採用秒 |
|---|---:|---:|---:|---:|---:|
{chr(10).join(changes)}

### [初版マニフェスト](../data/dataset-manifest-v1.jsonl) の採否と追加照合前の区分

- status が adopted かつ split が train の行だけを将来の学習候補とする。dev と test は評価に残す。
- tier が verified なら前任の確定文と時刻付き Haas の読みが一致したか、試聴・救出記録がある。全件を今回試聴した意味ではない。
- tier が asr の {len(asr):,} 件は Haas-ja を正本とする。source が haas であることと初版の text が認識文に句読点まで一致することを全件照合し、不一致は {mismatches} 件だった。Whisper は ASR 採用の可否や本文の決定に使わない。
- asr_tier の whisper_match と whisper_disagree は原音の波形ハッシュを照合した Whisper と正規化読みが一致・不一致だったもの。初版の haas_only は今回すべて追加照合した。別の原稿がある場合もある。
- [比較元](../data/comparisons.jsonl) には元の原稿と読み、取得できた Whisper の文と読みを残した。Haas と同じ文を独立した裏付けにはしない。
- tier が held の行は held.jsonl に理由つきで残した。ASR 以外では asr_tier は null。重みと投入順は未設定。学習は開始していない。

表記差、言い直し、原稿不足だけでは保留しない。使用できる認識文も確認済み原稿もない場合は理由を記録して保留する。

{audio_report()}
"""
