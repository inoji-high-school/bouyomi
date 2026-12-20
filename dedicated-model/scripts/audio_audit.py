"""Check listening coverage against the archived audio and screening results."""
from collections import Counter
from pathlib import Path

from audio_events import EVENTS, MODEL, REVISION
from inventory import DATA, local_notes, lines, read

SPEAKERS = DATA/'speaker-audit.jsonl'
NOTES = Path(__file__).with_name('audio_review.json')


def event_flag(scores):
    return scores['Speech'] < 0.3 or any(scores[k] >= 0.1 for k in ('Music', 'Laughter', 'Singing'))


def speaker_flag(row):
    a, b = row['first'], row['last']
    return min(a, b) < 0.60 or abs(a-b) > 0.30


def audio_report():
    inventory = list(lines(DATA/'inventory.jsonl'))
    originals = [r for r in inventory if r['path'].startswith('parts/') and not r.get('error')]
    refs = sum(r['path'].startswith('verified/train/') for r in inventory)
    notes = read(NOTES)
    events, speakers = set(), set()
    for src, event, speaker in zip(originals, lines(EVENTS), lines(SPEAKERS), strict=True):
        key = Path(src['path']).stem
        if any(src[k] != e[k] for k in ('id', 'sha256') for e in (event, speaker)):
            raise ValueError(f'audio evidence mismatch: {key}')
        if event['revision'] != REVISION:
            raise ValueError(f'wrong event model: {key}')
        if event_flag(event['scores']):
            events.add(key)
        if speaker_flag(speaker):
            speakers.add(key)
        if key in notes and (notes[key]['sha256'] != src['sha256'] or not notes[key]['note']):
            raise ValueError(f'stale review: {key}')
    if notes.keys() - {Path(r['path']).stem for r in originals}:
        raise ValueError('unknown review ID')
    flagged = events | speakers
    if flagged - notes.keys():
        raise ValueError(f'listen before deciding: {sorted(flagged - notes.keys())}')
    reasons = Counter(v['reason'] for v in notes.values())
    selected = local_notes()['selected']
    examples = [f"- {key}　{notes[key]['note']}" for key in selected if key in notes]
    return f"""### 音楽・笑い・話者の確認

原音 {len(originals):,} 件を次の方法で調べ、候補の和集合 {len(flagged)} 件をすべて試聴した。前任の保留や前後の会話などを含めた[試聴記録](../scripts/audio_review.json)は {len(notes)} 件。
うち {reasons[None]} 件は音声面で保留する必要がないと判断した。スコアだけで採否は決めていない。

- [音声分類](../data/audio-events.jsonl) は {MODEL} の {REVISION} を使用。Music、Laughter、Singing のいずれかが 0.1 以上、または Speech が 0.3 未満の {len(events)} 件を抽出した。
- [話者照合](../data/speaker-audit.jsonl) は src/similarity.py の microsoft/wavlm-base-plus-sv（feb593a6c23c1cc3d9510425c29b0a14d2b07b1e）を使用。冒頭と末尾の各3秒（短い音声は反復）を verified/train の {refs} 件と比較した。平均コサイン類似度が一方でも 0.60 未満、または前後差が 0.30 を超える {len(speakers)} 件を抽出した。
- これらは試聴箇所を絞るための目安。短い笑い、物音、声の高さの変化だけで本文が明瞭なら残した。全編の話者分離はしておらず、別の声や音楽が残る可能性がある。

{chr(10).join(examples)}"""
