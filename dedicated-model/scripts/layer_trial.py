"""Optional chibi-yomi inference on the frozen v2 corpus, with both layers."""
from chibi_trial import load_model
from inventory import DATA, lines, write
from layer0 import CORPUS, LAYER0, sha
from lexicon import PROJECT, distribution, register

PREDICTIONS = DATA/'layer-chibi.jsonl'
RUN = DATA/'layer-chibi-run.jsonl'


def inputs():
    return {p.name: sha(p) for p in [CORPUS, PROJECT, LAYER0]}


def run():
    snapshot = inputs()
    readers, info = load_model()
    reader = readers['dictionary']
    apply, routes = register(reader)
    checks = list(distribution(reader, apply, routes))
    results = []
    for i, row in enumerate(lines(CORPUS)):
        prepared = apply(row['text'])
        (_, _, kana, _), = reader.read_tokens([prepared])
        results.append(dict(id=row['id'], kana=kana))
        if i % 2000 == 0:
            print(i, flush=True)
    if snapshot != inputs():
        raise ValueError('layered dictionary changed during inference')
    write(PREDICTIONS, results)
    write(RUN, [dict(inputs=snapshot, model=info, checked=len(checks), rows=len(results),
                     routes={key:len(values) for key,values in routes.items()}, sha256=sha(PREDICTIONS))])


if __name__ == '__main__':
    run()
