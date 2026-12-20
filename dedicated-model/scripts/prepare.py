import hashlib
import random
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pykakasi
import soundfile as sf

from audio_audit import NOTES, event_flag
from audio_events import EVENTS, REVISION
from lexicon import registered
from history import FRAME, SET, training
from inventory import DATA, PRE, ROOT, V, lines, read, write
from recognize import CLEAR, references, targets, whisper_records

SEED = 20261220
KANA = pykakasi.kakasi()


def reading(text):
    return literal_reading(registered(text, comparison=True))


def literal_reading(text):
    kana = ''.join(x['hira'] for x in KANA.convert(unicodedata.normalize('NFKC', text)))
    return re.sub(r'[^ぁ-ゖーa-z0-9]', '', kana.lower())


def difference(key, text, heard):
    ops = SequenceMatcher(None, text, heard, autojunk=False).get_opcodes()
    return dict(id=key, text_reading=text, audio_reading=heard,
                edits=[dict(kind=op, at=i, before=text[i:j], after=heard[a:b])
                       for op, i, j, a, b in ops if op != 'equal'])


def splits(rows):
    result = {}
    for r in rows:
        group, folder, name = r['path'].split('/')
        ep = name.split('_')[0]
        if group == 'parts':
            if folder != ep:
                raise ValueError(f'inconsistent episode {name}')
        elif folder != 'seen' and result.setdefault(ep, folder) != folder:
            raise ValueError(f'conflicting verified episode {ep}')
    rng = random.Random(SEED)
    for ep in sorted({Path(r['path']).stem[:2] for r in rows} - result.keys()):
        result[ep] = rng.choices(['train', 'dev', 'test'], [8, 1, 1])[0]
    return result


def silences(audio, rate):
    step = rate // 100
    frames = audio[:len(audio)//step*step].reshape(-1, step)
    quiet = np.mean(frames**2, axis=1) < 10**(-45/10)
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    for a, b in edges.reshape(-1, 2):
        if a and b < len(frames) and b-a >= 15:
            yield (a/100, b/100)


def candidates(gaps, result):
    tokens = result.get('tokens', [])
    for a, b in gaps:
        gap = dict(start=a, end=b, decision='candidate')
        if tokens:
            i = min(range(len(tokens)), key=lambda j: abs(tokens[j]['end']-(a+b)/2))
            gap.update(token=i, offset=round(tokens[i]['end']-(a+b)/2, 4),
                       boundary=any(t['text'] in ('、', '。', '！', '？') for t in tokens[i:i+2]),
                       context=''.join(t['text'] for t in tokens[max(0,i-2):i+1]) + '|' +
                               ''.join(t['text'] for t in tokens[i+1:i+4]))
        yield gap


def corrections():
    confirmed = defaultdict(list)
    for row in read(V/'extended/train.json'):
        if row['air']:
            confirmed[row['i']].append(dict(start=round(row['a']*FRAME, 6),
                                             end=round(row['b']*FRAME, 6),
                                             boundary=row['word'], source='v260'))
    return confirmed


def audio_reason(scores, review):
    if review:
        return review['reason']
    if event_flag(scores):
        raise ValueError('audio review required')
    return None


def assign(row, result, verified_text, heard, whisper, reason):
    row.update(tier='held', asr_tier=None, status='held', reason=reason)
    if reason:
        return
    if verified_text:
        row.update(tier='verified', status='adopted')
        return
    if result['stop'] != 'complete':
        row['reason'] = 'haas_incomplete'
    elif not heard:
        row['reason'] = 'unintelligible'
    else:
        if not whisper:
            agreement = 'haas_only'
        elif heard == whisper:
            agreement = 'whisper_match'
        else:
            agreement = 'whisper_disagree'
        row.update(tier='asr', asr_tier=agreement, status='adopted', source='haas',
                   text=result['text'], reading=heard)


def indexed(path, expected_ids):
    records = list(lines(path))
    if [r['id'] for r in records] != expected_ids:
        raise ValueError(f'{path.name} IDs differ from inventory')
    return {r['id']: r for r in records}


def prepare():
    rows = list(lines(DATA/'inventory.jsonl'))
    groups = splits(rows)
    refs = references()
    ids = [r['id'] for r in targets()]
    recognition = indexed(DATA/'haas.jsonl', ids)
    events = indexed(EVENTS, ids)
    whisper = whisper_records()
    decisions = read(Path(__file__).with_name('listening.json'))
    audio_reviews = read(NOTES)
    screens = {r['id']: r for folder in [CLEAR, CLEAR/'transfer/v28', CLEAR/'transfer/v236', PRE/'tmp-muse257']
               for r in lines(folder/'screen.jsonl')}
    old = {r['id']: r for name in ['words', 'extra'] for r in lines(V/(name+'.jsonl'))}
    listened = {k: r['note'] for k, r in old.items()}
    review = read(V/'review.json')
    rescued = training(V/'extended', 'mixed').keys() - training(SET, 'alignment').keys()
    chosen = {r['id'] for r in read(V/'recovered/done.json')['chosen']}
    if rescued != chosen | {k for k, v in review.items() if v == '採用'}:
        raise ValueError('rescue decisions do not match the train manifests')
    pauses = corrections()
    reasons = read(Path(__file__).with_name('held.json'))
    for key in decisions:
        if key not in refs:
            raise ValueError(f'unknown listening record {key}')
    pcm = {}
    comparisons = []
    diffs, breaths, recoveries, manifest = [], [], [], []
    for r in rows:
        key = Path(r['path']).stem
        ep = key[:2]
        row = dict(seed=SEED, id=r['id'], path=r['path'], episode=ep, split=groups[ep],
                   start=0, end=r.get('seconds'), seconds=r.get('seconds'), text=None, reading=None)
        reason = r.get('error')
        result = recognition.get(r['id'], {})
        verified_text = False
        heard = whisper_reading = None
        if result and result['sha256'] != r['sha256']:
            raise ValueError(f'stale Haas record: {key}')
        if not reason:
            try:
                audio, rate = sf.read(ROOT/r['path'], dtype='float32')
                if rate != r['rate'] or len(audio) != r['frames'] or audio.ndim != 1:
                    raise ValueError(f'audio format changed: {key}')
                digest = hashlib.sha256(audio.tobytes()).hexdigest()
            except (OSError, RuntimeError) as exc:
                reason = 'audio_error'
                row['detail'] = str(exc)
        if not reason and r['path'].startswith('verified/'):
            row['canonical_id'], original = pcm.get(key, (None, None))
            reason = 'verified_copy' if original == digest else 'verified_variant'
        if not reason:
            pcm[key] = (r['id'], digest)
            timed = result.get('stop') == 'complete' and result.get('tokens') and all(
                t.get('start') is not None and t.get('end') is not None
                and 0 <= t['start'] <= t['end'] for t in result['tokens'])
            gaps = list(candidates(silences(audio, rate), result if timed else {}))
            if gaps or key in pauses:
                breaths.append(dict(id=r['id'], gaps=gaps, corrected=pauses.get(key, [])))
            event = events[r['id']]
            if event['sha256'] != r['sha256'] or event['revision'] != REVISION:
                raise ValueError(f'stale audio scores: {key}')
            audio_review = audio_reviews.get(key)
            if audio_review:
                if audio_review['sha256'] != r['sha256']:
                    raise ValueError(f'stale audio review: {key}')
                row['audio_review'] = audio_review['note']
            reason = audio_reason(event['scores'], audio_review)
            heard = reading(result['text'])
            row.update(timed=bool(timed), pauses=pauses.get(key, []))
            previous = whisper.get(key)
            if previous and previous['sha'] != digest:
                raise ValueError(f'stale Whisper source: {key}')
            if previous:
                whisper_reading = reading(previous['text'])
            reference = refs.get(key)
            source, text, expected = reference or (None, None, None)
            if any(h and h != digest for h in (expected, screens.get(key, {}).get('sha'))):
                raise ValueError(f'stale reference: {key}')
            decision = decisions.get(key, {})
            if decision:
                if decision['sha256'] != r['sha256']:
                    raise ValueError(f'listening source changed: {key}')
                row['listening'] = decision['note']
                if 'approved_text' in decision:
                    if result['text'] != decision['haas']:
                        raise ValueError(f'Haas changed since listening: {key}')
                    row['original_text'] = text
                    text = decision['approved_text']
                    source = 'listening_review'
            if key in rescued:
                prior = old[key]
                if prior['sha'] != digest:
                    raise ValueError(f'stale rescue record: {key}')
                source = 'haas_review'
                recoveries.append(dict(id=r['id'], clip=key, before=prior['old'],
                                       haas=prior['text'], corrected=text, note=prior['note'],
                                       route='chosen' if key in chosen else 'review'))
            elif key in review or listened.get(key, '').startswith('保留'):
                row['prior_note'] = review.get(key) or listened[key]
            if text:
                expected_reading = reading(text)
                row.update(source=source, text=text, reading=expected_reading)
                if heard and expected_reading != heard:
                    diffs.append(difference(r['id'], expected_reading, heard))
                verified_text = source in ('listening_review', 'haas_review') or (
                    source != 'whisper' and timed and expected_reading == heard and bool(heard)
                    # A dictionary correction alone is not independent confirmation.
                    and literal_reading(text) == literal_reading(result['text']))
                comparisons.append(dict(id=r['id'], reference_source=source, reference=text,
                                        reference_reading=expected_reading, haas_reading=heard,
                                        whisper_text=previous['text'] if previous else None,
                                        whisper_reading=whisper_reading))
        assign(row, result, verified_text, heard, whisper_reading, reason)
        reason = row['reason']
        if reason and reason not in reasons:
            raise ValueError(f'unknown reason: {reason}')
        manifest.append(row)
    write(DATA/'comparisons.jsonl', comparisons)
    write(DATA/'reading-diffs.jsonl', diffs)
    write(DATA/'breaths.jsonl', breaths)
    write(DATA/'rescued.jsonl', recoveries)
    write(DATA/'dataset-manifest-v1.jsonl', (r for r in manifest if r['status'] == 'adopted'))
    write(DATA/'held.jsonl', (r for r in manifest if r['status'] == 'held'))


if __name__ == '__main__':
    from pronunciation import use_layer0
    with use_layer0.set(False):
        prepare()
