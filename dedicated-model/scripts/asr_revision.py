"""Derive Stage 1 v3 from frozen Haas transcripts. Comparison is downstream of edits."""
from pathlib import Path

from asr_normalize import REVIEW_FILE, REVIEWS, base_kana, canonical, normalize, replay
from inventory import DATA, lines, write
from prepare import indexed, reading
from manifest_text import VERSION, check_reviews, publish, version
from whisper_compare import ORIGINAL, OUT, REV

V1 = DATA/'dataset-manifest-v1.jsonl'
FINAL = DATA/'dataset-manifest.jsonl'
AUDIT = DATA/'asr-revisions.jsonl'
SUBTIERS = ('match', 'reconciled', 'unresolved')


def compare(row, corrected, whisper_text):
    raw = reading(whisper_text)
    # No clip-specific overrides or Haas-derived predictions on the Whisper side.
    normalized = base_kana(canonical(whisper_text)[0])[1]
    haas = reading(row['text'])
    match = bool(raw) and haas == raw
    tier = 'whisper_match' if match else 'whisper_disagree'
    reason = None
    if not raw:
        reason = 'whisper_empty'
    elif corrected['unresolved_symbols']:
        reason = 'non_kana'
    elif not match and corrected['reading'] not in (raw, normalized):
        reason = 'remaining_mismatch'
    subtier = 'unresolved' if reason else ('match' if match else 'reconciled')
    return dict(asr_tier=tier, asr_subtier=subtier, asr_reason=reason,
                haas_reading=haas, whisper_text=whisper_text, whisper_reading=raw, whisper_normalized=normalized)


def project(row, audit):
    if row['tier'] != 'asr':
        return row
    if (row['id'] != audit['id'] or row['asr_tier'] != audit['previous_tier']
            or replay(row['text'], audit['text_edits']) != audit['text']
            or replay(row['reading'], audit['reading_edits']) != audit['reading']):
        raise ValueError(f"invalid ASR revision: {row['path']}")
    fields = ('text', 'reading', 'asr_tier', 'asr_subtier', 'asr_reason')
    return dict(row, text_v1=row['text'], reading_v1=row['reading'], text_version='haas_v3',
                **{k: audit[k] for k in fields})


def predictions():
    from layer_trial import CORPUS, PREDICTIONS, RUN, inputs, sha
    if not PREDICTIONS.exists():
        return {}
    info, = lines(RUN)
    if info['inputs'] != inputs() or info['sha256'] != sha(PREDICTIONS):
        raise ValueError('stale layered chibi-yomi trial')
    corpus = list(lines(CORPUS))
    outputs = indexed(PREDICTIONS, [r['id'] for r in corpus])
    return {r['id']: (r, outputs[r['id']]) for r in corpus}


def revise():
    if not REVIEW_FILE.is_file():
        raise FileNotFoundError(REVIEW_FILE)
    stamp = version()
    rows = list(lines(V1))
    check_reviews(rows)
    sources = {r['id']: r['sha256'] for r in lines(DATA/'inventory.jsonl')}
    asr = [r for r in rows if r['tier'] == 'asr']
    frozen = indexed(ORIGINAL, [r['id'] for r in asr])
    prior = {r['id']: r for r in lines(DATA/'comparisons.jsonl')}
    added = indexed(OUT, [r['id'] for r in asr if r['asr_tier'] == 'haas_only'])
    chibi = predictions()
    audit = {}
    reviewed = set()
    for r in asr:
        key = r['id']
        clip = Path(r['path']).stem
        if frozen[key] != {k: r[k] for k in ('id', 'path', 'text', 'reading', 'asr_tier')}:
            raise ValueError(f'changed Haas baseline: {clip}')
        if clip in REVIEWS:
            if REVIEWS[clip]['sha256'] != sources[key]:
                raise ValueError(f'stale review: {clip}')
            reviewed.add(clip)
        prediction = None
        if chibi:
            inp, prediction = chibi[key]
            if inp['text_v1'] != r['text'] or inp['path'] != r['path']:
                raise ValueError(f'stale chibi prediction: {clip}')
        result = normalize(r, prediction)
        if chibi and result['text'] != inp['text']:
            raise ValueError(f'changed prediction input: {clip}')
        if key in added:
            record = added[key]
            if record['revision'] != REV or record['sha256'] != sources[key]:
                raise ValueError(f'stale Whisper inference: {clip}')
            other = record['text']
        else:
            other = prior[key]['whisper_text']
        audit[key] = dict(result, previous_tier=r['asr_tier'], sha256=sources[key],
                          chibi=bool(prediction), **compare(r, result, other))
    if reviewed != REVIEWS.keys():
        raise ValueError('orphaned ASR reviews')
    final = []
    for r in rows:
        detail = audit.get(r['id'])
        prediction = chibi[r['id']][1] if chibi else None
        final.append(publish(project(r, detail), detail, prediction, stamp['dictionary_version']))
    if stamp != version():
        raise ValueError('dictionary changed during revision')
    write(VERSION, [stamp])
    write(AUDIT, audit.values())
    write(FINAL, final)


if __name__ == '__main__':
    revise()
