import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

from inventory import DATA, local_path, PRE, ROOT, V, lines, read, write

CLEAR = local_path('CLEAR')
ENGINE = local_path('ENGINE')
MODEL = ENGINE / 'models/Haas-629M-ja-v1.5-Q8_0.gguf'


def whisper_records():
    rows = {}
    for folder in [CLEAR, CLEAR/'transfer/v28', CLEAR/'transfer/v236', PRE/'tmp-muse257']:
        for r in lines(folder/'asr-large.jsonl'):
            rows[r['id']] = r
    return rows


def references():
    refs = {key: ('whisper', r['text'], r['sha']) for key, r in whisper_records().items()}
    for path in sorted(CLEAR.glob('radio-*.jsonl')):
        for r in lines(path):
            refs[Path(r['audio']).stem] = (path.name, r['text'], None)
    for r in read(V/'extended/mixed/data/items.json'):
        refs[r['i']] = ('v260', r['text'], None)
    for r in read(V.parent/'v281/lines.json'):
        refs[r['id']] = ('v281', r['text'], r['sha'])
    return refs


def batch(rows):
    with TemporaryDirectory(dir=DATA) as tmp:
        files = []
        for r in rows:
            audio, rate = sf.read(ROOT/r['path'], dtype='float32')
            wav = Path(tmp)/(r['id']+'.wav')
            sf.write(wav, audio, rate, subtype='PCM_24')
            files.append(str(wav))
        cmd = [str(ENGINE/'bin/haas/speech'), 'asr', str(MODEL), '--device', 'cpu',
               '--format', 'json', '--transcript-mode', 'verbatim', '--timestamps']
        proc = subprocess.run(cmd + files, capture_output=True, text=True)
        if proc.returncode not in (0, 3):
            raise RuntimeError(proc.stderr)
        for r, line in zip(rows, proc.stdout.splitlines(), strict=True):
            result = json.loads(line)
            if Path(result['file']).stem != r['id']:
                raise ValueError(f"unexpected Haas file: {result['file']}")
            yield dict(id=r['id'], sha256=r['sha256'], text=result['text'],
                       stop=result['stop'], tokens=result.get('tokens', []))


def targets():
    return [r for r in lines(DATA/'inventory.jsonl')
            if 'error' not in r and r['path'].startswith('parts/')]


def recognize(refresh=False):
    rows = targets()
    output = DATA/'haas.jsonl'
    checkpoint = DATA/'check/expanded.jsonl'
    checkpoint.parent.mkdir(exist_ok=True)
    cache = {}
    if not refresh:
        for path in (output, checkpoint):
            if not path.exists():
                continue
            for r in lines(path):
                cache[r['id']] = r
    missing = [r for r in rows if cache.get(r['id'], {}).get('sha256') != r['sha256']]
    if missing:
        with checkpoint.open('w' if refresh else 'a') as f:
            for i in range(0, len(missing), 32):
                results = list(batch(missing[i:i+32]))
                for result in results:
                    cache[result['id']] = result
                    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')), file=f)
                f.flush()
                print(i+len(results), len(missing), flush=True)
    pending = output.with_suffix('.pending')
    write(pending, (cache[r['id']] for r in rows))
    pending.replace(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--refresh', action='store_true', help='ignore all cached inference results')
    recognize(parser.parse_args().refresh)
