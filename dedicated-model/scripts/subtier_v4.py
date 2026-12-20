"""Version only the ASR decision. Keep all transcript and dictionary fields intact."""

from collections import Counter
from fractions import Fraction

from inventory import DATA, lines, write
from subtier_profile import PROFILE, SOURCE, cer, profile

OUTPUT = DATA / 'dataset-manifest-v4.jsonl'
LIMIT = Fraction(1, 5)
MATCH = {'identical', 'punctuation', 'width', 'orthography', 'number', 'spelling'}
MINOR = {'filler', 'grammar', 'filler_and_spelling'}


def decide(d):
    if d.get('content_delta') or d['category'] == 'content':
        return 'unresolved', 'content'
    rule = d['rule']
    if rule in MATCH:
        return 'match', rule
    if rule in MINOR:
        if cer(d) <= LIMIT:
            return 'minor', rule
        return 'unresolved', 'high_cer'
    return 'unresolved', rule


def classify(rows, diagnostics):
    records = iter(diagnostics)
    for row in rows:
        if row['tier'] == 'verified':
            yield row
            continue
        d = next(records, None)
        if (
            row['tier'] != 'asr'
            or not d
            or (row['id'], row['asr_subtier']) != (d['id'], d['v3'])
        ):
            raise ValueError('misaligned v3 decision')
        tier, reason = decide(d)
        yield dict(
            row,
            previous_asr_subtier=d['v3'],
            previous_asr_reason=row['asr_reason'],
            asr_subtier_version='v4',
            asr_subtier=tier,
            asr_reason=reason,
            comparison_rule=d['rule'],
            cer_errors=d['errors'],
            cer_length=d['length'],
        )
    if next(records, None) is not None:
        raise ValueError('unused diagnostics')


if __name__ == '__main__':
    rows = list(lines(SOURCE))
    records = list(profile(rows))
    if records != list(lines(PROFILE)):
        raise ValueError('stale diagnostics: rerun subtier_profile.py first')
    result = list(classify(rows, records))
    write(OUTPUT, result)
    print(
        Counter(
            (r['previous_asr_subtier'], r['asr_subtier'])
            for r in result
            if r['tier'] == 'asr'
        )
    )
    print(Counter(r.get('asr_reason') for r in result))
