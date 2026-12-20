"""Cache audio-event evidence for Stage 1 without loading the synthesis pipeline."""
import argparse
import json

import soundfile as sf

from inventory import DATA, ROOT, lines

MODEL = 'MIT/ast-finetuned-audioset-10-10-0.4593'
REVISION = 'f826b80d28226b62986cc218e5cec390b1096902'
LABELS = ('Speech', 'Music', 'Singing', 'Laughter')
EVENTS = DATA/'audio-events.jsonl'


def classify(device, limit):
    import torch
    from scipy.signal import resample_poly
    from transformers import ASTFeatureExtractor, ASTForAudioClassification

    torch.set_num_threads(1)
    options = dict(revision=REVISION, local_files_only=True)
    processor = ASTFeatureExtractor.from_pretrained(MODEL, **options)
    model = ASTForAudioClassification.from_pretrained(MODEL, **options).eval().to(device)
    indices = [model.config.label2id[label] for label in LABELS]
    rows = [r for r in lines(DATA/'inventory.jsonl')
            if r['path'].startswith('parts/') and not r.get('error')][:limit]
    for i in range(0, len(rows), 8):
        batch = rows[i:i+8]
        waves = []
        for r in batch:
            audio, rate = sf.read(ROOT/r['path'], dtype='float32')
            if rate != 48000 or audio.ndim != 1:
                raise ValueError(r['path'])
            waves.append(resample_poly(audio, 1, 3))
        inputs = processor(waves, sampling_rate=16000, return_tensors='pt')
        with torch.inference_mode():
            scores = model(**inputs.to(device)).logits.sigmoid().cpu()[:, indices].tolist()
        for row, values in zip(batch, scores, strict=True):
            yield dict(id=row['id'], sha256=row['sha256'], revision=REVISION, device=device,
                       scores=dict(zip(LABELS, values, strict=True)))
        if i % 256 == 0:
            print(i+len(batch), len(rows), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['cpu', 'mps'], default='mps')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    pending = DATA/'check/events.pending'
    pending.parent.mkdir(exist_ok=True)
    with pending.open('w') as output:
        for result in classify(args.device, args.limit):
            print(json.dumps(result, separators=(',', ':')), file=output)
    if args.limit is None:
        pending.replace(EVENTS)
