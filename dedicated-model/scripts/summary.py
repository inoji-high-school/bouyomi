import hashlib
from collections import Counter, defaultdict
from math import fsum
from pathlib import Path

from asr_revision import AUDIT, SUBTIERS, V1, compare, predictions, project
from manifest_text import VERSION, publish, version
from inventory import DATA, lines, read
from pronunciation import use_layer0
from prepare import SEED, indexed, reading


ASR_TIERS = ('whisper_match', 'whisper_disagree')


def seconds(rows):
    return fsum(r['seconds'] for r in rows if r['seconds'] is not None)


def duration(rows):
    total = seconds(rows)
    hours, rest = divmod(round(total * 100), 360000)
    minutes, centis = divmod(rest, 6000)
    return f'{hours}時間{minutes}分{centis/100:.2f}秒（{total:,.2f} 秒）'


def validate(inventory, adopted, held, reasons):
    records = adopted + held
    original = {r['id']: r for r in inventory}
    if len(original) != len(inventory) or Counter(r['id'] for r in records) != Counter(original.keys()):
        raise ValueError('duplicate, missing or unexpected ID')
    episodes = defaultdict(set)
    for status, rows in [('adopted', adopted), ('held', held)]:
        for r in rows:
            src = original[r['id']]
            path = src['path']
            group, folder, name = path.split('/')
            ep = folder if group == 'parts' else name.split('_')[0]
            if (hashlib.sha256(path.encode()).hexdigest() != r['id'] or r['path'] != path
                    or r['episode'] != ep or r['seed'] != SEED or r['split'] not in ('train', 'dev', 'test')):
                raise ValueError(f'invalid identity or split: {path}')
            if group == 'verified' and folder != 'seen' and folder != r['split']:
                raise ValueError(f'verified conflict: {path}')
            episodes[ep].add(r['split'])
            if r['status'] != status or (status == 'held' and r['reason'] not in reasons):
                raise ValueError(f'invalid status or reason: {path}')
            if status == 'adopted' and (r['reason'] is not None or not r['reading'] or not r['text']
                                        or group != 'parts'):
                raise ValueError(f'invalid adoption: {path}')
            if status == 'held':
                valid_tier = r['tier'] == 'held' and r['asr_tier'] is None
            elif r['tier'] == 'verified':
                valid_tier = r['asr_tier'] is None and r['source'] not in ('haas', 'whisper')
            else:
                valid_tier = r['tier'] == 'asr' and r['asr_tier'] in ASR_TIERS and r['source'] == 'haas'
            if not valid_tier:
                raise ValueError(f'invalid tier: {path}')
            if src.get('error'):
                if r['reason'] != src['error']:
                    raise ValueError(f'untracked error: {path}')
                continue
            if r['start'] != 0 or not (r['end'] == r['seconds'] == src['seconds'] == src['frames']/src['rate']):
                raise ValueError(f'duration mismatch: {path}')
    leaks = [ep for ep, assigned in episodes.items() if len(assigned) > 1]
    if leaks:
        raise ValueError(f'episode leakage: {leaks}')
    return len(episodes), len(leaks)


def check_asr(adopted, recognition, comparisons):
    for row in adopted:
        if row['tier'] != 'asr':
            continue
        key = row['id']
        result = recognition[key]
        heard = reading(result['text'])
        comparison = comparisons.get(key, {})
        whisper = reading(comparison.get('whisper_text') or '')
        expected = 'haas_only'
        if whisper:
            expected = 'whisper_match' if heard == whisper else 'whisper_disagree'
        if (result['stop'] != 'complete' or result['text'] != row['text']
                or heard != row['reading'] or row['asr_tier'] != expected):
            raise ValueError(f'invalid ASR evidence: {row["path"]}')


def tier_summary(adopted, pending, copies):
    groups = [('verified', [r for r in adopted if r['tier'] == 'verified']),
              ('asr 合計', [r for r in adopted if r['tier'] == 'asr'])]
    groups.extend((name, [r for r in adopted if r['asr_tier'] == name]) for name in ASR_TIERS)
    groups.extend(('サブティア ' + name, [r for r in adopted if r.get('asr_subtier') == name])
                  for name in SUBTIERS)
    groups.extend([('held 合計', pending + copies), ('held 原音', pending), ('held 検証用 WAV', copies)])
    table = ['## 採用段階', '',
             'Whisper 照合とサブティアはそれぞれ asr 合計の内訳。検証用 WAV は重複のため別掲した。', '',
             '| 段階または内訳 | 件 | 秒 | train 件 | train 秒 | dev 件 | dev 秒 | test 件 | test 秒 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for label, rows in groups:
        cells = [label, str(len(rows)), f'{seconds(rows):.2f}']
        for split in ('train', 'dev', 'test'):
            subset = [r for r in rows if r['split'] == split]
            cells.extend([str(len(subset)), f'{seconds(subset):.2f}'])
        table.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(table)


def summary():
    inventory = list(lines(DATA/'inventory.jsonl'))
    adopted = list(lines(DATA/'dataset-manifest.jsonl'))
    held = list(lines(DATA/'held.jsonl'))
    reasons = read(Path(__file__).with_name('held.json'))
    episodes, leaks = validate(inventory, adopted, held, reasons)
    original = list(lines(V1))
    with use_layer0.set(False):
        check_asr(original, {r['id']: r for r in lines(DATA/'haas.jsonl')},
              {r['id']: r for r in lines(DATA/'comparisons.jsonl')})
    audit = indexed(AUDIT, [r['id'] for r in original if r['tier'] == 'asr'])
    stamp, = lines(VERSION)
    if stamp != version():
        raise ValueError('stale manifest dictionary')
    chibi = predictions()
    for old, new in zip(original, adopted, strict=True):
        detail = audit.get(old['id'])
        if detail:
            expected = compare(old, detail, detail['whisper_text'])
            if any(detail[k] != v for k, v in expected.items()):
                raise ValueError(f"invalid comparison: {old['path']}")
        prediction = chibi[old['id']][1] if chibi else None
        if (old['text'] != new['text'] or
                publish(project(old, detail), detail, prediction, stamp['dictionary_version']) != new):
            raise ValueError(f"invalid v3 manifest: {old['path']}")
    records = adopted + held
    excluded = [r for r in held if r['path'].startswith('verified/')]
    pending = [r for r in held if r['path'].startswith('parts/')]
    parts = adopted + pending
    delta = abs(seconds(parts) - 76932.3)
    unknown = sum(r['seconds'] is None for r in records)
    text = f"""# Stage 1 集計

seed は {SEED}。秒数は丸める前に合算した。時間不明の {unknown} 件は秒数に含めない。

- [採用](dataset-manifest.jsonl) {len(adopted):,} 件、{duration(adopted)}
- [保留](held.jsonl) {len(held):,} 件、{duration(held)}
- parts の保留 {len(pending):,} 件、{duration(pending)}
- parts の合計 {len(parts):,} 件、{duration(parts)}。Issue #2 の基準との差は {delta:.3f} 秒。
- verified の別計上 {len(excluded)} 件、{duration(excluded)}
- [棚卸し](inventory.jsonl) 全体 {len(records):,} 件、{duration(records)}

{tier_summary(adopted, pending, excluded)}

## 分割

{episodes} 話を照合し、複数分割にまたがる話数は {leaks} 件。

| 分割 | 採用件 | 採用秒 | parts 保留件 | parts 保留秒 | verified 保留件 | verified 保留秒 | 全件 | 全秒 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|"""
    for split in ('train', 'dev', 'test'):
        values = []
        for source in (adopted, pending, excluded, records):
            group = [r for r in source if r['split'] == split]
            values.append(f'{len(group)} | {seconds(group):.2f}')
        text += f"\n| {split} | " + " | ".join(values) + " |"
    text += """

## verified の元フォルダ

| フォルダ | 件 | 秒 |
|---|---:|---:|"""
    for folder in sorted({r['path'].split('/')[1] for r in excluded}):
        group = [r for r in excluded if r['path'].split('/')[1] == folder]
        text += f'\n| {folder} | {len(group)} | {seconds(group):.2f} |'
    text += """

## 保留理由

| コード | 意味 | 件 | 秒 |
|---|---|---:|---:|"""
    for code in sorted({r['reason'] for r in held}):
        rows = [r for r in held if r['reason'] == code]
        text += f'\n| {code} | {reasons[code]} | {len(rows)} | {seconds(rows):.2f} |'
    (DATA/'dataset-summary.md').write_text(text + '\n')
    if unknown or delta > 1:
        raise ValueError('unaccounted duration, inspect held.jsonl')
    return text, len(inventory), len(adopted), len(held)


if __name__ == '__main__':
    summary()
