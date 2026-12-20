"""Optional Stage 1 comparison. Keep predictions separate from training inputs."""
import hashlib
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from inventory import DATA, local_notes, lines, read, write
from lexicon import PROJECT as DICTIONARY, default_dictionary, distribution, register, terms
from prepare import difference, reading

SOURCE = DATA/'check/chibi-yomi'
MODEL = DATA/'check/chibi-model'
OUT = DATA/'chibi-yomi'
REVISION = '1411ef4a15374c33605bfeb0561f45c3e50770c6'
WEIGHTS = 'd76d99c3c193db5bdd3086cb1723e80fb70749fd'
HASHES = {
    'model.safetensors': 'e39c28fdb8f839eb19b36f0d000b7000e5476e68c3a26f4c409241d8578037c0',
    'config.json': '53fdf23178303f662c08dbc213bc911945bb7c558948c305a466d5aac886de1b',
}
INPUTS = [DATA/name for name in ('dataset-manifest-v1.jsonl', 'held.jsonl', 'haas.jsonl',
                                  'reading-diffs.jsonl', 'inventory.jsonl')] + [DICTIONARY]
FIXED = Path(__file__).with_name('chibi_sample.jsonl')
INPUTS.extend([FIXED, Path(__file__).with_name('chibi_review.json')])
MODES = ('plain', 'dictionary')


def fingerprints():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in INPUTS}


def load_model():
    import tomllib

    def git(*args):
        return subprocess.check_output(['git', '-C', SOURCE, *args], text=True).strip()

    if git('rev-parse', 'HEAD') != REVISION or git('status', '--porcelain', '--', 'src', 'pyproject.toml'):
        raise ValueError('unexpected chibi-yomi checkout')
    for name, expected in HASHES.items():
        if hashlib.sha256((MODEL/name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'unexpected checkpoint: {name}')
    sys.path.insert(0, str(SOURCE/'src'))
    import chibi_yomi
    import torch

    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    readers = {m: chibi_yomi.load(MODEL, device='cpu') for m in MODES}
    package = tomllib.loads((SOURCE/'pyproject.toml').read_text())['project']
    return readers, dict(version=package['version'], revision=REVISION, model=WEIGHTS,
                        sha256=HASHES, torch=torch.__version__, safetensors=version('safetensors'))


def sample():
    fixed = {r['id'] for r in lines(FIXED)}
    adopted = sorted(lines(DATA/'dataset-manifest-v1.jsonl'), key=lambda r: r['id'])
    extra = [r for r in lines(DATA/'held.jsonl') if r['id'] in fixed]
    haas = {r['id']: r['text'] for r in lines(DATA/'haas.jsonl')}
    old = {r['id'] for r in lines(DATA/'reading-diffs.jsonl')}
    inventory = {r['id']: r['sha256'] for r in lines(DATA/'inventory.jsonl')}
    rows = []
    for r in adopted + extra:
        key = r['id']
        rows.append(dict(id=key, sample=key in fixed, path=r['path'], sha256=inventory[key],
                         status=r['status'], tier=r['tier'],
                         text=r['text'], baseline=r['reading'], baseline_diff=key in old,
                         haas=haas[key], heard=reading(haas[key]),
                         terms=terms(r['text'])))
    if not fixed <= {r['id'] for r in rows}:
        raise ValueError('fixed chibi-yomi sample has missing inputs')
    return rows, default_dictionary().entries


def compare(reader, rows, apply):
    from chibi_yomi.text import layer1

    predictions = []
    for row in rows:
        (prepared, tokens, kana, long), = reader.read_tokens([apply(row['text'])])
        error = None
        try:
            symbols, pitch = layer1(prepared, tokens, long)
        except ValueError as exc:
            # A predicted phrase can start with a long vowel. Keep the actual kana.
            symbols, pitch = [], []
            error = str(exc)
        edits = difference(row['id'], reading(kana), row['heard'])['edits']
        predictions.append(dict(id=row['id'], prepared=prepared, kana=kana, tokens=tokens,
                                symbols=symbols, pitch=pitch, layer1_error=error,
                                reason='chibi_haas_mismatch' if edits else None, edits=edits))
    return predictions


def run():
    start = perf_counter_ns()
    rows, _ = sample()
    readers, info = load_model()
    override, routes = register(readers['dictionary'])
    audit = list(distribution(readers['dictionary'], override, routes))
    transforms = {'plain': str, 'dictionary': override}
    fixed = [r for r in rows if r['sample']]
    setup = perf_counter_ns() - start
    reviews = read(Path(__file__).with_name('chibi_review.json'))
    results, times = {}, []
    for i in range(5):
        for mode in (MODES if i % 2 == 0 else reversed(MODES)):
            for scope, subset in [('all', rows), ('sample', fixed)]:
                if scope == 'all' and i >= 2:
                    continue
                start = perf_counter_ns()
                predictions = compare(readers[mode], subset, transforms[mode])
                times.append(dict(run=i+1, mode=mode, scope=scope, elapsed_ns=perf_counter_ns()-start))
                print('chibi-yomi', i+1, mode, scope, len(predictions), flush=True)
                if scope == 'all':
                    expected = results.setdefault(mode, predictions)
                else:
                    expected = [p for p, r in zip(results[mode], rows, strict=True) if r['sample']]
                if predictions != expected:
                    raise ValueError(f'inconsistent predictions: {mode}')
    candidates = []
    for mode, predictions in results.items():
        for row, prediction in zip(rows, predictions, strict=True):
            if prediction['edits']:
                review = reviews.get(Path(row['path']).stem)
                if not row['sample']:
                    review = dict(verdict='unreviewed', note=None)
                elif not review or review['sha256'] != row['sha256'] or review['kana'] != prediction['kana']:
                    raise ValueError(f"review required: {row['path']}")
                candidates.append(dict(mode=mode, sample=row['sample'], **prediction, baseline_diff=row['baseline_diff'],
                                       terms=row['terms'], verdict=review['verdict'], note=review['note']))
    OUT.mkdir(exist_ok=True)
    write(OUT/'distribution.jsonl', audit)
    write(OUT/'inputs.jsonl', rows)
    for mode, predictions in results.items():
        write(OUT/(mode+'.jsonl'), predictions)
    write(OUT/'candidates.jsonl', candidates)
    write(OUT/'run.jsonl', [dict(inputs=fingerprints(), routes=routes, **info)])
    write(OUT/'timings.jsonl', [dict(setup_ns=setup), *times])


def report():
    info, = lines(OUT/'run.jsonl')
    if info['inputs'] != fingerprints():
        return '## Issue #7 chibi-yomi\n\n入力が試行時と異なるため、既存の数値は掲載しない。'
    rows = list(lines(OUT/'inputs.jsonl'))
    candidates = list(lines(OUT/'candidates.jsonl'))
    header, *times = lines(OUT/'timings.jsonl')
    predictions = [list(lines(OUT/(m+'.jsonl'))) for m in MODES]
    missing = [sum(bool(p.get('layer1_error')) for p in preds) for preds in predictions]
    errors = sorted({p['layer1_error'] for preds in predictions for p in preds if p.get('layer1_error')})
    changed_kana = changed_tokens = 0
    for r, left, right in zip(rows, *predictions, strict=True):
        if r['id'] != left['id'] or r['id'] != right['id']:
            raise ValueError('misaligned comparison')
        changed_kana += left['kana'] != right['kana']
        changed_tokens += left['tokens'] != right['tokens']
    sample_ids = {r['id'] for r in rows if r['sample']}
    adopted = {r['id'] for r in rows if r['status'] == 'adopted'}
    verified = {r['id'] for r in rows if r['tier'] == 'verified'}
    summary = []
    for mode in MODES:
        found = [r for r in candidates if r['mode'] == mode]
        fixed = [r for r in found if r['id'] in sample_ids]
        hits = [r for r in fixed if r['verdict'] == 'fix_reading']
        summary.append(f"| {mode} | {sum(r['id'] in adopted for r in found)} | "
                       f"{sum(r['id'] in verified for r in found)} | {sum(r['id'] in adopted-verified for r in found)} | "
                       f"{len(fixed)} | {len(hits)} | {sum(not r['baseline_diff'] for r in hits)} |")
    timing = []
    for scope in ('sample', 'all'):
        for mode in MODES:
            ms = [t['elapsed_ns']/1e6 for t in times if t['scope'] == scope and t['mode'] == mode]
            timing.append(f'| {scope} | {mode} | {len(ms)} | {median(ms):.2f} | {min(ms):.2f} | {max(ms):.2f} |')
    routes = info['routes']
    return f"""## Issue #7　chibi-yomi による追加照合

固定標本では辞書追加は要修正箇所の検出に効かなかった。全入力で両条件の読みが変わった発話は {changed_kana} 件。
辞書なし・ありとも比較先は拡充済みの辞書を適用した Haas の読み。chibi-yomi は任意実行のままで、予測を採否や合成に使わない。

### 比較方法と結果

[入力](../data/chibi-yomi/inputs.jsonl) は採用全 {len(adopted):,} 件と固定標本のうち保留の {len(sample_ids-adopted)} 件。
採用内で登録語を含む発話は {sum(bool(r['terms']) for r in rows if r['status'] == 'adopted')} 件。
[固定標本](../scripts/chibi_sample.jsonl) は前回の採用ID昇順先頭と「はてなブログ」の計 {len(sample_ids)} 件を維持した。
ASR 採用では予測の入力文も Haas なので、差は同じ文の読み付けの差を示す。独立した書き起こしによる検証には数えない。

[辞書なし](../data/chibi-yomi/plain.jsonl) は初期状態。[辞書あり](../data/chibi-yomi/dictionary.jsonl) は
[訂正辞書](../../config/dictionary.json) の {len(routes['add_word'])} 語を add_word で登録し、API が扱えない {len(routes['literal'])} 語をモデル入力前に登録読みに置換した。
全見出しを単独入力して登録読みと照合した。両条件とも付属英語辞書は使っていない。

予測カナと Haas 認識文を既存の reading 関数で正規化した。
差があれば [候補](../data/chibi-yomi/candidates.jsonl) に chibi_haas_mismatch と編集位置を記録し、複数差分も発話単位で数えた。
固定標本の候補はすべて原音、既存差分、登録語と照合した。旧版で要修正とした語を辞書に加えたため、この標本は独立した評価用ではない。既存読みの個別修正が必要な場合だけ fix_reading と数えた。
標本外は unreviewed で、的中数は未測定。見逃し率も未測定。

| 条件 | 採用全体の候補 | 検証済みの候補 | ASR 採用の候補 | 固定標本の候補 | 同要修正 | うち既存差分なし |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(summary)}

{local_notes()['chibi']}
- アクセント付き tokens が変わったのは {changed_tokens} 件。「はてな／ブログ」の区切りが辞書ありで消えた。symbols と pitch は Stage 2 の補助ラベル候補だが、原音の基本周波数との一致は未測定。正解ラベルには使わない。

### 音素・ピッチ変換の失敗

辞書拡充前の初回は長音記号の前に母音がないという変換エラーで中断した。再実行では、公式の read_tokens で予測カナとアクセント記号を取得してから layer1 で音素とピッチに変換した。
変換できなかった発話は辞書なし {missing[0]} 件、辞書あり {missing[1]} 件。該当行では symbols と pitch を空配列にし、layer1_error にエラー原文（{'、'.join(errors)}）を残した。
予測カナは改変せずに照合した。採否には影響しない。計時表には完走した試行のみを含めた。

### 追加時間と再現方法

[計時レコード](../data/chibi-yomi/timings.jsonl) は CPU 1 スレッド、条件の順番を交互にして測定した。
入力読込、重み検証、両モデル準備、辞書登録の合計は初回 {header['setup_ns']/1e6:.2f} ms。
以下は辞書適用、発話ごとの推論、正規化、差分抽出の経過時間。ファイル出力は含めない。
sample は固定標本、all は全入力。計時値は再現性の比較から除き、各回の推論と差分の一致を検査した。

| 範囲 | 条件 | 回 | 中央値 ms | 最短 ms | 最長 ms |
|---|---|---:|---:|---:|---:|
{chr(10).join(timing)}

[公式コード {info['version']}](https://github.com/simulacra-inc/chibi-yomi/tree/{info['revision']}) を data/check/chibi-yomi に、
[固定重み](https://huggingface.co/simulacra-inc/chibi-yomi/tree/{info['model']}) の model.safetensors と config.json を data/check/chibi-model に配置する。
重みの SHA-256 は `{info['sha256']['model.safetensors']}`。[実行記録](../data/chibi-yomi/run.jsonl) に環境と入力ハッシュを保存した。
初版を再測定する場合は dedicated-model で `"$PY" -B scripts/chibi_trial.py`、2層版の推論には `"$PY" -B scripts/verify.py --chibi-yomi` を使う。通常実行は推論せず保存済みの試行を集計する。
試行データはローカルに保存した。"""


if __name__ == '__main__':
    from pronunciation import use_layer0
    with use_layer0.set(False):
        run()
