"""Read the two-layer measurements and audit against the current corpus."""
from collections import Counter
from hashlib import sha256
from statistics import median
from pathlib import Path

from inventory import DATA, local_notes, lines, write
from layer0 import CORPUS, LAYER0, METADATA
from layer_bench import RESULT, SENTENCES, code, samples
from layer_trial import RUN, inputs
from prepare import difference, reading
from pronunciation import Dictionary, default_dictionary


def coverage(dictionary, rows):
    hits = Counter()
    covered = 0
    for row in rows:
        matches = [m for m in dictionary.pattern.finditer(row['text']) if m.lastgroup == 'term']
        covered += bool(matches)
        hits.update(m.layer for m in matches)
    return hits, covered


def speed(bench):
    results = []
    for name, text, record in zip(('先頭','中央','末尾'), samples(), bench['timings'], strict=True):
        if len(text) != 500 or sha256(text.encode()).hexdigest() != record['sha256']:
            raise ValueError('wrong performance sample')
        old, new = record['ns']
        if len(old) != 100 or len(new) != 100 or max(old + new) >= 10_000_000:
            raise ValueError('500 character benchmark failed')
        results.append(f'| {name} | {median(old)/1e6:.4f} | {median(new)/1e6:.4f} | {max(new)/1e6:.4f} |')
    return '\n'.join(results)


def synthesis(bench):
    records = iter(bench['audio'])
    results = []
    for sentence in SENTENCES:
        old, new = next(records), next(records)
        if (old['text'] != sentence or old['spoken'] != sentence or new['text'] != sentence
                or new['spoken'] != default_dictionary()(sentence)
                or old['mode'] != 'off' or new['mode'] != 'on'
                or any(r['frames'] <= 0 or not 0 < r['peak'] < 1 for r in (old, new))):
            raise ValueError('synthesis check failed')
        left, right = (r['frames']/r['rate'] for r in (old, new))
        results.append(f"| {sentence} | {new['spoken']} | {left:.2f} | {right:.2f} | {right-left:+.2f} |")
    return '\n'.join(results)


def compare_sources():
    """Preserve the v1 comparison, including non-ASR sources, and repeat with both layers."""
    haas = {r['id']: r['text'] for r in lines(DATA/'haas.jsonl')}
    for row in lines(DATA/'comparisons.jsonl'):
        key = row['id']
        yield dict(reference_source=row['reference_source'], **difference(
            key, reading(row['reference']), reading(haas[key])))


def report(manifest):
    source, = lines(METADATA)
    bench, = lines(RESULT)
    if bench['inputs'] != inputs() or bench['code'] != code():
        raise ValueError('refresh layer_bench.py for changed dictionary or matcher')
    previous = list(lines(CORPUS))
    pairs = list(zip(previous, manifest, strict=True))
    if any((a['id'], a['tier'], a['split'], a['text']) !=
           (b['id'], b['tier'], b['split'], b['normalized_text']) for a,b in pairs):
        raise ValueError('not the same adoption corpus')
    base = list(lines(LAYER0))
    dictionary = default_dictionary()
    curated = Dictionary(base={})
    old, old_rows = coverage(curated, previous)
    new, new_rows = coverage(dictionary, previous)
    if old[1] != new[1] or len(base) != source['words']:
        raise ValueError('layer priority or source count changed')
    collisions = [r for r in base if r['word'] in dictionary.curated]
    conflicts = [r for r in collisions if dictionary.curated[r['word']] != r['kana']]
    if any(dictionary(r['word']) != dictionary.curated[r['word']] for r in collisions):
        raise ValueError('Layer 1 must win')
    comparisons = list(compare_sources())
    write(DATA/'layer-comparisons.jsonl', comparisons)
    current = sum(bool(r['edits']) for r in comparisons)
    prior_ids = {r['id'] for r in lines(DATA/'reading-diffs.jsonl')}
    prior = len(prior_ids)
    current_ids = {r['id'] for r in comparisons if r['edits']}
    changed_clips = {Path(r['path']).stem for r in manifest
                     if r['id'] in prior_ids ^ current_ids}
    if changed_clips != set(local_notes()['changed']):
        raise ValueError('refresh listening notes for changed comparisons')
    changed = sum(a['reading'] != b['reading'] for a,b in pairs)
    shifts = sum(a.get('asr_subtier') != b.get('asr_subtier') for a,b in pairs)
    trial = '2層の任意推論は未実行。'
    if (DATA/'layer-chibi.jsonl').exists():
        run, = lines(RUN)
        routes = run['routes']
        if run['checked'] != len(dictionary.entries) or run['rows'] != len(previous):
            raise ValueError('incomplete chibi-yomi trial')
        trial = (f"[chibi-yomi の実測](../data/layer-chibi-run.jsonl) では全 {run['checked']:,} 見出しで合成・照合・モデル入力の読みを検査した。"
                 f"add_word は {routes['add_word']:,} 語、事前置換は {routes['literal']:,} 語。採用全 {run['rows']:,} 件で再推論した。")
    return f"""## Issue #7　2層辞書の受け入れ結果

[詳細設計](https://github.com/inoji-high-school/bouyomi/issues/7#issuecomment-7884350703) に従い、合成、読み照合、chibi-yomi は default_dictionary() を共用する。ファイルは初回利用時に読み、そのプロセス内で再利用する。

### 1. 取り込みとカバー範囲

[導入前の採用マニフェスト v2](../data/dataset-manifest-v2.jsonl) の検証済みと ASR 採用、計 {len(previous):,} 件の本文と読みを SudachiPy {source['sudachipy']} で分割した。
Layer 0 の全 {len(base):,} 語は {source['source']} から取得した。長さが2文字以上で、漢字を含む名詞または英字のみの名詞のうち、辞書の完全一致検索でカタカナの読みが一意に定まったものだけを登録した。未知語、複数読み、かなだけの語、英字識別子の一部は除いた。
生成物は表記・読み・出典・本文と読みの形態素別出現数・合計を持つ。読み欄だけで見つかった語は {sum(not r['text_count'] for r in base)} 語。

同じ本文に両条件の置換規則を適用し、重複を解消した見出しを数えた。1発話の複数出現を含む。初版の登録語数は表記修正前の値で、後節に別掲した。

| 指標 | Layer 1 のみ | 2層 |
|---|---:|---:|
| 有効な見出し | {len(curated.entries):,} | {len(dictionary.entries):,} |
| Layer 1 の出現 | {old[1]:,} | {new[1]:,} |
| Layer 0 の出現 | 0 | {new[0]:,} |
| 延べ出現回数 | {old.total():,} | {new.total():,} |
| 1語以上ある発話 | {old_rows:,}（{old_rows/len(previous):.2%}） | {new_rows:,}（{new_rows/len(previous):.2%}） |

ASR は Haas-ja を正本としたまま2層で読みを再計算した。v2 から読みが変わった発話は {changed:,} 件、サブティアが移った発話は {shifts:,} 件。数字と助数詞の扱い、試聴済み「一目見て」の読みも補ったため、辞書だけの精度変化とはいえない。
検証済みの確定文は維持した。[原稿等との再照合](../data/layer-comparisons.jsonl) では {len(comparisons):,} 件中、差のある発話が {prior:,} 件から {current:,} 件になった。採否を自動で変更しない。

読み差が消えた {len(prior_ids-current_ids)} 件と新しく差が出た {len(current_ids-prior_ids)} 件を原音で確認した。

{local_notes()['layers']}

{trial}

### 2. 500字の置換時間

採用本文を行順に連結して各500字を取った。両条件で Aho-Corasick を使用し、辞書構築を除いて各10回の予熱後に順番を交互に変えて各100回測った。[実測値](../data/layer-bench.jsonl) はナノ秒。全試行が10 ms未満だった。

| 位置 | 導入前の中央値 ms | 導入後の中央値 ms | 導入後の最大 ms |
|---|---:|---:|---:|
{speed(bench)}

### 3. 優先順位

[置換エンジン](../../src/term_matcher.py) は一走査で候補を集め、タグや URL を保護し、Layer 1 を先に確保する。同層内では左端から最長一致。英字は単語境界に限定する。日本語の生成語は形態素の途中を切らず、数の直後は助数詞処理に残す。「思い出して」の一部を名詞「思い出」と読ませない。
両層の同一見出し {len(collisions)} 語、うち異読 {len(conflicts)} 語のすべてで Layer 1 が勝った。iphone は「アイフォーン」より「アイフォン」を優先した。[テスト](../scripts/test_layers.py) でも Layer 0 に別読みを仕込み、長い語との重なりと MAIL 内の AI を検査した。
[Layer 1 の出典](../data/dictionary-evidence.jsonl) は引き続き追加語の試聴と出現を必須とする。

### 4. 固定文の実合成

モデル標準声、irodori-cpu 0.2.0、PDD 4、dena-768、seed 42。辞書なしは --no-dictionary を使用した。4本とも有限値の音声が最後まで再生でき、試聴で語の脱落や明らかな読み違いは聞かなかった。間や語の長さに差がある。2文から全体の発音精度は推定しない。

| 原文（辞書なし） | 2層での合成入力 | なし 秒 | あり 秒 | 差 秒 |
|---|---|---:|---:|---:|
{synthesis(bench)}

### 5. 出典・ライセンスと再生成

[SudachiDict](https://github.com/WorksApplications/SudachiDict) のインストール済み Full 版で同梱の LEGAL と LICENSE-2.0.txt を確認した。[Apache License 2.0 第4条](https://www.apache.org/licenses/LICENSE-2.0#redistribution) は条件付きで再配布を認める。ライセンスの同梱、変更の明示、関係する権利表示と該当する NOTICE の保持が必要。LEGAL には UniDic の再配布条件と NEologd 由来の表示もある。再配布時は同梱資料一式を維持する。
採用語と出現頻度が音声コーパスの情報を含むため、生成物 data/layer0.jsonl は Git 管理外とした。[生成コード](../scripts/layer0.py) と [出典・ハッシュ](../data/layer0-source.jsonl) を正本とする。未生成なら Layer 1 のみを使う。

dedicated-model で `"$PY" -B scripts/layer0.py` を実行後、利用プロセスを再起動する。推論を更新するときは `"$PY" -B scripts/layer_trial.py`、計測は `"$PY" -B scripts/layer_bench.py` を使う。今回は同一の src と既存の実行バイナリ・モデルを組み合わせ、--cli data/check/synth/bouyomi を指定した。音声ファイルは Git 管理外。"""
