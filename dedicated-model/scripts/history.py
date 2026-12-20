from collections import Counter
from pathlib import Path

import numpy as np

from inventory import DATA, PRE, V, lines, read, write

SET = PRE / 'tmp-muse257/set420'
FRAME = 256 / 24000


def training(folder, version):
    return {r['i']: r for r in read(folder/version/'data/items.json') if r['split'] == 'train'}


RUNS = [PRE/'tmp-muse240/v248', SET.parent/'set160', SET]


def coverage(parts, run=SET):
    old = training(run, 'alignment')
    extended = training(V/'extended', 'mixed')
    with np.load(SET.with_name(run.name+'-coverage.npz')) as counts:
        if set(counts.files) != old.keys() or not old.keys() <= extended.keys():
            raise ValueError(f'coverage IDs do not match {run.name}')
        for key in sorted(extended):
            r = parts[key]
            if key not in old:
                yield dict(id=r['id'], clip=key, code='added_later', seconds=r['seconds'])
                continue
            hits = counts[key]
            if len(hits) != old[key]['frames'] or (hits < 0).any():
                raise ValueError(f'invalid frame counts for {key}')
            used = int(np.count_nonzero(hits))
            code = 'never_sampled' if not used else 'fully_sampled' if used == len(hits) else 'partial_crop'
            yield dict(id=r['id'], clip=key, code=code, seconds=r['seconds'],
                       frames=len(hits), used_frames=used, missed_frames=len(hits)-used,
                       repeated_frames=int(hits.sum())-used)


def history(parts):
    runs = {p.name: list(coverage(parts, p)) for p in RUNS}
    rows = runs[SET.name]
    write(DATA/'coverage.jsonl', rows)
    old = [r for r in rows if r['code'] != 'added_later']
    used = sum(r['used_frames'] for r in old)
    total = sum(r['frames'] for r in old)
    seconds = sum(r['seconds'] for r in old)
    details = []
    for code, count in sorted(Counter(r['code'] for r in rows).items()):
        subset = [r for r in rows if r['code'] == code]
        missed = sum(r.get('missed_frames', 0) for r in subset)
        loss = f'{missed*FRAME:.3f}' if code != 'added_later' else '対象外'
        details.append(f"| {code} | {count} | {sum(r['seconds'] for r in subset):.2f} | {loss} |")
    comparison = []
    for name, records in runs.items():
        audio = [r for r in records if r['code'] != 'added_later']
        used_s = sum(r['used_frames'] for r in audio)*FRAME
        missing_s = sum(r['missed_frames'] for r in audio)*FRAME
        comparison.append(f"| {name} | {len(audio)} | {sum(r['seconds'] for r in audio):.2f} | "
                          f"{used_s:.3f} | {missing_s:.3f} |")
    write(DATA/'prior-runs.jsonl', (dict(run=name, **r) for name, records in runs.items()
                                   for r in records if r['code'] != 'added_later'))
    return f"""## 前任の約27分を再計算

tmp-muse240/v248、tmp-muse257/set160、set420 の各 alignment/data/items.json と
tmp-muse257 内の同名の -coverage.npz を照合した。各行は別実験で、足し合わせない。

| [実験](../data/prior-runs.jsonl) | train 件 | 原音秒 | 使用秒 | 未使用秒 |
|---|---:|---:|---:|---:|
{chr(10).join(comparison)}

tmp-muse257/set420/alignment/data/items.json の train と set420-coverage.npz のキー・フレーム長が全件一致した。
replay.py に従い、各フレームの使用回数が正なら一度だけ数えた。1フレームは256サンプル、24,000 Hz。

- 原音 {len(old)} 件、{seconds:.2f} 秒。特徴量 {total:,} フレーム、{total*FRAME:.3f} 秒。フレーム換算と原音の差は {total*FRAME-seconds:+.3f} 秒。
- 使用 {used:,} フレーム、{used*FRAME:.3f} 秒（{used*FRAME/60:.2f} 分）。未使用 {total-used:,} フレーム、{(total-used)*FRAME:.3f} 秒。
- 未使用分は一度も選ばれなかった発話と、ランダム切り出しの範囲外に残った区間。個々の抽出順は回数配列から特定できなかった。重複して選ばれた延べ {sum(r["repeated_frames"] for r in old):,} フレームを使用時間から除いた。
- v260/extended/mixed の train は {len(rows)} 件、原音 {sum(r['seconds'] for r in rows):.2f} 秒。後から加えた発話は旧実験の損失に含めない。v260 のフレーム別使用量は特定できなかった。

| [区分別明細](../data/coverage.jsonl) | 件 | 原音秒 | 未使用秒 |
|---|---:|---:|---:|
""" + '\n'.join(details)


def verified_history(inventory):
    splits = {r['i']: r['split'] for r in read(SET/'alignment/data/items.json')}
    coverage_by_key = {r['clip']: r for r in lines(DATA/'coverage.jsonl')}
    rows = []
    for r in inventory:
        if not r['path'].startswith('verified/'):
            continue
        key = Path(r['path']).stem
        old = coverage_by_key.get(key, {})
        code = old.get('code', 'dev_reference' if splits.get(key) == 'dev' else 'not_in_set420')
        rows.append(dict(id=r['id'], path=r['path'], seconds=r['seconds'], code=code,
                         used_frames=old.get('used_frames'), missed_frames=old.get('missed_frames')))
    write(DATA/'verified-history.jsonl', rows)
    table = ['### verified と set420 の対応', '',
             'ファイル名の話数とクリップ番号を照合した。使用時間は対応する parts の値で、上の集計に含まれる。',
             'dev_reference は評価用。not_in_set420 は当該台帳に記載がなく、選外になった理由は特定できなかった。',
             '', '| [対応表](../data/verified-history.jsonl) | 件 | WAV 秒 | 対応する使用秒 |',
             '|---|---:|---:|---:|']
    for code in sorted({r['code'] for r in rows}):
        group = [r for r in rows if r['code'] == code]
        used = sum(r['used_frames'] or 0 for r in group)
        value = '対象外' if group[0]['used_frames'] is None else f'{used*FRAME:.3f}'
        table.append(f"| {code} | {len(group)} | {sum(r['seconds'] for r in group):.2f} | {value} |")
    return '\n'.join(table)


def report_history():
    inventory = list(lines(DATA/'inventory.jsonl'))
    parts = {Path(r['path']).stem: r for r in inventory if r['path'].startswith('parts/')}
    return history(parts) + '\n\n' + verified_history(inventory)


if __name__ == '__main__':
    print(report_history())
