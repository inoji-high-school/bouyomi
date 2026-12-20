"""Rank clips for listening. No speaker score is an adoption rule."""
import sys

import numpy as np

from inventory import DATA, ROOT, lines, write

sys.path.insert(0, str(DATA.parents[1]/'src'))
from similarity import REVISION, Speaker, read_audio


def rank():
    import torch

    torch.set_num_threads(1)
    rows = list(lines(DATA/'inventory.jsonl'))
    refs = [ROOT/r['path'] for r in rows if r['path'].startswith('verified/train/')]
    speaker = Speaker(refs)
    speaker.model.to('mps')
    clips = [r for r in rows if r['path'].startswith('parts/') and not r.get('error')]
    width = 3*48000
    with torch.inference_mode():
        for i in range(0, len(clips), 8):
            batch = clips[i:i+8]
            windows = []
            for r in batch:
                x = read_audio(ROOT/r['path'])
                if len(x) < width:
                    x = np.resize(x, width)
                windows.extend((x[:width], x[-width:]))
            samples = speaker.to_16k(torch.from_numpy(np.stack(windows))).numpy()
            inputs = speaker.processor(list(samples), sampling_rate=16000, return_tensors='pt')
            output = speaker.model(**inputs.to('mps')).embeddings.cpu()
            if not torch.isfinite(output).all() or (output.norm(dim=1) == 0).any():
                raise ValueError(batch[0]['path'])
            scores = torch.nn.functional.normalize(output, dim=1) @ speaker.references.T
            means = scores.mean(dim=1).reshape(-1, 2).tolist()
            for row, (first, last) in zip(batch, means, strict=True):
                yield dict(id=row['id'], sha256=row['sha256'], first=first, last=last)
            if i % 256 == 0:
                print(i+len(batch), len(clips), flush=True)


if __name__ == '__main__':
    print(REVISION, flush=True)
    pending = DATA/'check/speakers.pending'
    pending.parent.mkdir(exist_ok=True)
    write(pending, rank())
    pending.replace(DATA/'speaker-audit.jsonl')
