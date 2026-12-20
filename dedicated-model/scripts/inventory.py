import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

DATA = Path(__file__).resolve().parents[1] / 'data'


def local_path(key):
    config = DATA / 'paths.json'
    if not config.exists():
        return DATA / 'inputs' / key
    return Path(json.loads(config.read_text())[key]).expanduser()


ROOT = local_path('ROOT')
PRE = local_path('PRE')
V = local_path('V')


def local_notes():
    return read(DATA / 'report-notes.json')


def read(path):
    return json.loads(path.read_text())


def lines(path):
    with path.open() as f:
        for line in f:
            yield json.loads(line)


def write(path, rows):
    with TemporaryDirectory(dir=path.parent) as folder:
        pending = Path(folder)/path.name
        with pending.open('w') as f:
            for row in rows:
                print(json.dumps(row, ensure_ascii=False, separators=(',', ':')), file=f)
        pending.replace(path)


def scan():
    files = []
    for folder, suffix in [('parts', '.flac'), ('verified', '.wav')]:
        for parent in (ROOT / folder).iterdir():
            if parent.is_dir():
                files.extend(p for p in parent.iterdir() if p.suffix.lower() == suffix)
    for p in sorted(files):
        path = p.relative_to(ROOT).as_posix()
        row = dict(id=hashlib.sha256(path.encode()).hexdigest(), path=path)
        try:
            row['bytes'] = p.stat().st_size
            with p.open('rb') as f:
                row['sha256'] = hashlib.file_digest(f, 'sha256').hexdigest()
            info = sf.info(p)
            row.update(frames=info.frames, rate=info.samplerate, channels=info.channels,
                       seconds=info.frames / info.samplerate)
        except (OSError, RuntimeError) as exc:
            row.update(error='audio_error', detail=str(exc))
        yield row


if __name__ == '__main__':
    DATA.mkdir(exist_ok=True)
    write(DATA / 'inventory.jsonl', scan())
