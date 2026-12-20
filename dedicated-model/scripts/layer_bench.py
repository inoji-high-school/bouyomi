"""Collect measurements separately from deterministic verification."""
import argparse
import hashlib
import subprocess
from tempfile import mkdtemp
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import numpy as np
import soundfile as sf

from inventory import DATA, lines, write
from layer_trial import inputs
from layer0 import CORPUS, sha
from pronunciation import Dictionary, default_dictionary

RESULT = DATA/'layer-bench.jsonl'
SENTENCES = ('東京から秋田駅前まで、一緒に音楽を楽しみましょう。',
             '今日はラジオ猫と一緒に、番組の感想を紹介します。')


def samples():
    text = ''.join(r['text'] for r in lines(CORPUS))
    return [text[:500], text[len(text)//2:len(text)//2+500], text[-500:]]


def measurements():
    dictionaries = [Dictionary(base={}), default_dictionary()]
    for text in samples():
        assert len(text) == 500
        times = [[], []]
        for i in range(110):
            for j in (i%2, 1-i%2):
                d = dictionaries[j]
                start = perf_counter_ns()
                d(text)
                elapsed = perf_counter_ns()-start
                if i >= 10:
                    times[j].append(elapsed)
        yield dict(sha256=hashlib.sha256(text.encode()).hexdigest(), ns=times)


def synthesize(cli):
    (DATA/'check').mkdir(exist_ok=True)
    folder = Path(mkdtemp(dir=DATA/'check',prefix='layer-audio-'))
    print(folder)
    for i, text in enumerate(SENTENCES, 1):
        for mode, flags in [('off',['--no-dictionary']),('on',[])]:
            wav = folder/f'{mode}{i}.wav'
            spoken = subprocess.check_output([cli,'--print-reading',*flags,text],text=True).strip()
            if spoken != (text if mode=='off' else default_dictionary()(text)):
                raise ValueError('CLI dictionary differs from the Stage 1 dictionary')
            subprocess.run([cli,'--seed','42','--pdd','4','--decoder','dena-768',*flags,
                            '-o',wav,text], check=True)
            x, rate = sf.read(wav)
            if not len(x) or not np.isfinite(x).all() or np.max(np.abs(x)) < 0.001:
                raise ValueError(wav)
            yield dict(text=text, mode=mode, spoken=spoken, frames=len(x), rate=rate,
                       peak=float(np.max(np.abs(x))), sha256=sha(wav))


def code():
    src = DATA.parents[1]/'src'
    return {p.name:sha(p) for p in [src/'pronunciation.py',src/'term_matcher.py']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--cli', default='../bouyomi')
    args = parser.parse_args()
    audio = list(synthesize(args.cli))
    timings = list(measurements())
    write(RESULT, [dict(inputs=inputs(), code=code(), timings=timings, audio=audio)])
    for row in timings:
        print([(median(t)/1e6, max(t)/1e6) for t in row['ns']])
