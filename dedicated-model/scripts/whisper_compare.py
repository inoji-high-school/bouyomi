"""Offline comparison only. Do not pass Haas text to the recognizer."""
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from inventory import DATA, ROOT, lines, write

REV = '49e6aa286ad60c14352c404340ded53710378a11'
MODEL = 'mlx-community/whisper-large-v3-mlx'
WEIGHTS = '05ff791ce3630fae47e7c51004e9666204d786246ec07cac6110af768099b40d'
OUT = DATA/'whisper-additions.jsonl'
ORIGINAL = DATA/'asr-v1.jsonl'


def main():
    import mlx.core as mx
    import mlx_whisper
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    from huggingface_hub import snapshot_download

    mx.random.seed(42)
    model = snapshot_download(MODEL, revision=REV, local_files_only=True)
    with (Path(model)/'weights.npz').open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != WEIGHTS:
            raise ValueError('Whisper checkpoint mismatch')
    versions = {p: version(p) for p in ('mlx-whisper', 'mlx', 'numpy', 'scipy', 'soundfile')}
    print(versions, flush=True)
    rows = [r for r in lines(ORIGINAL) if r['asr_tier'] == 'haas_only']
    sources = {r['id']: r for r in lines(DATA/'inventory.jsonl')}
    pending = DATA/'check/whisper.pending'
    pending.parent.mkdir(exist_ok=True)
    done = list(lines(pending)) if pending.exists() else []
    for i, r in enumerate(done):
        if (r['id'] != rows[i]['id'] or r['sha256'] != sources[r['id']]['sha256']
                or r['revision'] != REV or r['versions'] != versions):
            raise ValueError('invalid checkpoint')
    with pending.open('a', buffering=1) as f:
        for i, r in enumerate(rows[len(done):], len(done)+1):
            src = sources[r['id']]
            path = ROOT/src['path']
            if hashlib.sha256(path.read_bytes()).hexdigest() != src['sha256']:
                raise ValueError(src['path'])
            x, rate = sf.read(path, dtype='float32')
            if rate != 48000 or x.ndim != 1:
                raise ValueError(src['path'])
            clip = np.pad(resample_poly(x, 1, 3), (1600, 2400))
            result = mlx_whisper.transcribe(clip, path_or_hf_repo=model, verbose=None,
                                             language='ja', temperature=0, condition_on_previous_text=False)
            segments = result['segments']
            item = dict(id=r['id'], sha256=src['sha256'], sha=hashlib.sha256(x.tobytes()).hexdigest(),
                        text=result['text'].strip(), revision=REV, versions=versions,
                        min_logprob=min((s['avg_logprob'] for s in segments), default=None),
                        max_silence=max((s['no_speech_prob'] for s in segments), default=None))
            print(json.dumps(item, ensure_ascii=False, separators=(',', ':')), file=f)
            if i in (1, 10) or i % 100 == 0:
                print(i, len(rows), flush=True)
    write(OUT, lines(pending))
    print('done', len(rows))


if __name__ == '__main__':
    main()
