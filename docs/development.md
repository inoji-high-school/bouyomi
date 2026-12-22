# bouyomi の開発と音声の検証

[資料一覧](README.md) · [使い方に戻る](../README.md)

普段の読み上げや初回の声の登録は [セットアップ](setup.md) を参照してください。ここではリポジトリのルートからコマンドを実行します。

| 目的 | 読む順番 |
| --- | --- |
| 変更を確かめる | [準備](#開発用のセットアップ) → [テストと試し読み](#テストと試し読み) → [コードの検査](#コードの検査と依存の更新) |
| 読みや音色を調べる | [読み間違い](#読み間違いを調べる) · [デコーダー](#軽量デコーダーの動作確認) · [PDD](#pdd-4ステップ版を試す) |
| 合成器を変更する | [ビルド](#合成エンジンを再ビルドする) · [同時実行のメモリ](#同時に2件読み上げるときのメモリを確認する) · [連続読み上げ](#続けて読み上げるときの高速化) · [声の見本の処理](#声の見本を処理するときの高速化) |

## ファイルの置き場所

| 作業 | 使う場所 |
| --- | --- |
| 読み上げを変更する | [src/](../src/)。起動は [bouyomi](../bouyomi)、音声合成は [speak.py](../src/speak.py) |
| [合成の仕組み](voice.md)を調べる | `src/reread.py` は切れ目と間の確認、`src/prosody.py` は高さや間の測定、`src/stability.py` は高音補正を担当 |
| 読みを変える | [config/dictionary.json](../config/dictionary.json) は全ボイス共通。台本別に `--dictionary` で追加 |
| [声を追加・調整する](add-voice.md) | `voices/<ID>.gguf` と任意の `voices/<ID>.toml`。元の録音は非公開の `recordings/<ID>/` |
| テストする | [tests/runtime/](../tests/runtime/) と [tests/evaluation/](../tests/evaluation/)。合成したテスト信号は [signals.py](../tests/runtime/signals.py) |
| [録音から自動で声を作る](training.md) | [train_voice.py](../bench/train_voice.py) が録音を分け、見本と指示を選んで登録。比較結果は `output/<入力ID>/training/` |
| 合成にかかる時間を測る | [irodori-cpu と同じ条件で比べる手順](results.md) |
| ビルドを変更する | [vendor/](../vendor/) に同梱ソースとライセンス、[patches/](../patches/) に C++ の変更。生成先は `build/` と `bin/` |

## 開発用のセットアップ

初めての場合は [OS ごとの準備](setup.md)と[リポジトリの取得](setup.md#リポジトリの取得)まで進めます。リポジトリのルートで次を実行します。

```sh
./setup.sh --dev
```

初回も更新時もこのコマンドで読み上げとテストを準備できます。`./setup.sh` の事前実行は不要です。既存環境では同じ `.venv` に不足分を追加します。

<details>
<summary>通常と開発用のセットアップで取得するもの</summary>

[pyproject.toml](../pyproject.toml) に定義した [uv の依存グループ](https://docs.astral.sh/uv/concepts/projects/dependencies/#dependency-groups)で、インストールするパッケージを分けています。

| 実行方法 | 新しい環境に入るもの |
| --- | --- |
| `./setup.sh`（音源なし） | 合成、読み辞書、間と高音の補正に使うパッケージ |
| `./setup.sh` で比較用録音あり | 上記に加えて `match` グループ。PyTorch などを使って声を比較 |
| `./setup.sh` で初回の音源あり | 登録時に開発用の依存パッケージも取得 |
| `./setup.sh --dev` | 読み上げ用と `dev` グループ。`dev` は `match` と評価用の `pykakasi` を含む |

- 声を登録するときや `output/<ID>/references/select/` に比較用 WAV があるときは、WavLM を取得します。
- Whisper は[読み間違いを調べる](#読み間違いを調べる)ときに別途取得します。
- セットアップでは [`uv sync --inexact`](https://docs.astral.sh/uv/concepts/projects/sync/#handling-of-extraneous-packages) で導入済みの追加パッケージを残します。

</details>

### Python 環境と依存の更新

Python 3.14 と依存パッケージは uv がリポジトリ直下の `.venv` に用意します。`source .venv/bin/activate` やシステムへの `pip install` は不要です。

`UV_PROJECT_ENVIRONMENT` を別の場所に設定している場合は、このプロジェクトでの作業前に `unset UV_PROJECT_ENVIRONMENT` を実行してください。

- `pyproject.toml` の [`default-groups = []`](https://docs.astral.sh/uv/concepts/projects/dependencies/#default-groups) で通常の `uv run` に開発用依存を追加しません。評価とテストには `uv run --locked --dev` を使います。
- セットアップと開発コマンドの [`--locked`](https://docs.astral.sh/uv/concepts/projects/sync/#checking-if-the-lockfile-is-up-to-date) は依存定義と `uv.lock` が一致しないと停止します。通常の `bouyomi` は準備済みの Python を直接起動します。ただし[未取得のモデル](setup.md#使い方ごとのダウンロード量)は使用時にダウンロードします。
- Ubuntu の x86_64 と ARM64 で声を照合する場合は、[uv の PyTorch 導入手順](https://docs.astral.sh/uv/guides/integration/pytorch/)に沿って torch と torchaudio の取得先を CPU 版に指定しています。
- Linux で `uv sync --locked --group dev --dry-run` を実行すると、初回導入予定のパッケージを確認できます。
- 依存を追加するときは用途に合わせて `uv add`、`uv add --group match`、`uv add --dev` を使います。
- 定義を直接編集した場合は `uv lock` で解決し、`uv lock --check` とテストを通して、定義とロックファイルの差分を一緒に確認します。

## テストと試し読み

単体テストには比較用の録音も Whisper のモデルも不要です。

```sh
uv run --locked --dev python -m unittest
```

リポジトリのルートで `tests/runtime/` と `tests/evaluation/` の両方を確認します。特定のファイルだけを試す場合は次のように指定します。

```sh
uv run --locked --dev python -m unittest tests.runtime.test_speak
```

`OK` と表示されたら、次は辞書を通した文と音声を確かめます。

```sh
./bouyomi --print-reading 'TTSで日本語を読みます。'
./bouyomi 'TTSで日本語を読みます。'
```

1行目は「ティーティーエスで日本語を読みます。」と表示します。2行目で保存した MP3 を聴き、実際の発音を確認します。

[声の比較に使う録音](add-voice.md#声ごとにファイルを分ける)は、候補を選ぶ `select/` と結果を確認する `check/` に分けます。録音や原稿、生成音声、認識結果は Git に追加しません。

## コードの検査と依存の更新

ローカルでコードを検査するときは、[開発用のセットアップ](#開発用のセットアップ)後に次を実行します。

```sh
uv lock --check
uv pip check
uv run --locked --dev ruff check src bench tests
uv run --locked --dev ruff format --check src bench tests
uv run --locked --dev ty check src bench tests
```

[Ruff](https://docs.astral.sh/ruff/integrations/) でコードと書式、[ty](https://docs.astral.sh/ty/reference/configuration/) で型を検査します。ty では型情報のない Praat 拡張と別環境の MLX Whisper の未解決インポートを許容しています。

## 読み間違いを調べる

| 確かめたいこと | 使うもの | 音声認識 |
| --- | --- | --- |
| 辞書が「TTS」をどう変換したか | [`--print-reading`](usage.md#単語の読みを指定する) で合成前の文を表示 | 不要 |
| 声が手元の録音にどれだけ似ているか | [`--match`](usage.md#録音と比較して読み上げる場合) で声を比較 | 不要 |
| 実際に発音した言葉が原稿の読みと合うか | `--check-reading` で合成後の音声を書き起こして照合 | 必要 |

`--check-reading` は任意の検証です。通常の読み方と `--mode gentle` で使えます。声質や抑揚は音声を聴いて確認してください。

### 認識モデルを選ぶ

`--check-reading` は次のモデルファイルがあれば [Haas-ja-v1.5](https://github.com/nyosegawa/speech.cpp/blob/v0.20.0/docs/models/haas.md) を使います。なければ Whisper Small を使います。通常の読み上げにはどちらも不要です。

Apple Silicon の Mac で Haas を準備する場合は、[speech.cpp v0.20.0](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.20.0) の macOS arm64 Metal 版を取得します。配布元の `SHA256SUMS` と照合し、展開した `speech` と `libspeech.4.dylib` を `bin/haas/` に置きます。

```sh
bin/haas/speech pull haas-ja-v1.5
```

出力された GGUF を `models/Haas-629M-ja-v1.5-Q8_0.gguf` に置きます。シンボリックリンクでも使えます。リンク切れや認識エラーがあれば処理は止まります。Haas は言いよどみを残す `verbatim` を使い、原稿や声ごとの Whisper 用の語彙を渡しません。

Whisper を使う場合は、開発用のセットアップ後に [Whisper Small](https://huggingface.co/openai/whisper-small) を取得します。

```sh
uv run --locked --dev hf download openai/whisper-small --revision 973afd24965f72e36ca33b3055d56a652f456b4d \
  --include '*.json' --include merges.txt --include model.safetensors
```

### 読み上げながら照合する

認識器を固定する場合はコマンドの前に `BOUYOMI_ASR=whisper` または `BOUYOMI_ASR=haas` を付けます。これは `--check-reading` だけに効きます。

**検証時**は標準の読み方に `--check-reading` を付けます。次の例は比較用の録音がない環境でも動きます。認識は手元で行い、その分だけ処理時間が増えます。

```sh
./bouyomi --check-reading -f examples/coffee.txt
```

[読みの照合処理](../src/reading_check.py) は区間ごとに次のように判定します。

| 条件 | 処理 |
| --- | --- |
| 比較できる文字がない、または音声が30秒を超える | 照合を省き、元の音声を残す |
| 読みが一致する | そのまま採用する |
| 読みが一致しない | 声と速さを保ち、乱数を変えて一度だけ読み直す |
| 読み直した区間全体の読みが一致し、長さが元の80〜120% | 読み直しを採用する。それ以外は元の音声を残す |

不一致の記録には原文、辞書適用後の文、認識結果、乱数、採否が含まれます。原稿を含むため Git の管理対象外です。

- 声の登録なし　`output/reading-errors.jsonl`
- 登録済みの声　`output/<ID>/reading-errors.jsonl`

**不一致があったら、まず音声を聴いてください。**

上の [喫茶店の台本](../examples/coffee.txt) では、冒頭の「あのね」が聞こえていても、Whisper が「今日は」から書き起こすことがありました。この場合、辞書の修正は不要です。実際に誤読した単語だけを辞書に追加してください。自動登録はしません。

### 保存した録音を話者ごとに確認する

Haas を準備して、30秒以内の WAV を指定します。1ファイルごとにファイル名と認識結果を JSON で表示します。声の登録や録音の編集は行いません。

```sh
.venv/bin/python bench/transcribe_haas.py take.wav
.venv/bin/python bench/transcribe_haas.py --speaker sample.wav take.wav
```

`sample.wav` には対象の人だけが話す0.5〜30秒の音声を使います。本人が話していない録音でも別人の発言を返すことがあります。素材を選ぶときは元の音声を聴いてください。出力には非公開の発言が含まれることがあります。


### 言いよどみの前後にある間を録音に近づける

Haas を準備し、話者が一人で話す48 kHzモノラルの WAV を用意します。1ファイルは30秒以内です。次の例では、録音を `recordings/default/` に入れています。

```sh
mkdir -p output
.venv/bin/python bench/measure_pauses.py recordings/default/*.wav -o output/pauses.json
./bouyomi --radio-pauses output/pauses.json 'あの、明日もここで待ってますね。'
```

測定ファイルには「あの」「えっと」の直前と直後を分けて、間の長さを10ミリ秒単位で保存します。既存ファイルは上書きしません。間を測れた例が同じ語の同じ側に3件以上あるときだけ、その中央値を使います。

標準、gentle、または `--profile` のファイル合成で使えます。原稿で独立した語を探し、Haas の句読点の時刻と波形上の間が対応する場所で、中央値との差の半分だけ静かな部分を伸縮します。変更は1か所につき最大100ミリ秒です。30秒を超える区間や十分な静けさがない場所は変えません。語や間を新たに挿入する処理はありません。指定を省くと通常の合成に戻ります。

### 数字や英語の読みをカナで確かめる

漢字や数字に戻すと読みの違いが分からない場合は、別途 [Kana Whisper](https://huggingface.co/sbintuitions/kana-whisper/tree/88ecb3d79c5846cb4fcf76f4107b84c8fa2acd82)（約3.2 GB）で照合できます。カナ認識はセットアップと `--check-reading` の対象外です。

<details>
<summary>短い WAV をカナに書き起こす例</summary>

先に正解の読みを決め、30秒以内の48 kHz モノラル音声を用意します。

```sh
uv run --locked --dev hf download sbintuitions/kana-whisper \
  --revision 88ecb3d79c5846cb4fcf76f4107b84c8fa2acd82 \
  --include '*.json' merges.txt model.safetensors --local-dir models/kana-whisper
./bouyomi '公開日は7/20です。' -o output/date.wav
uv run --locked --dev python - output/date.wav <<'PYTHON'
import sys
import soundfile as sf

sys.path.insert(0, "src")
from reading_check import load_transcriber

transcribe = load_transcriber("", local_model="models/kana-whisper")
for i, path in enumerate(sys.argv[1:], 1):
    audio, rate = sf.read(path)
    if rate != 48000 or audio.ndim != 1 or not 0 < len(audio) <= 30 * rate:
        raise ValueError(path)
    print(i, transcribe(audio))
PYTHON
```

WAV のパスを複数並べると、入力順に番号とカナを表示します。認識はローカルで行い、原稿も辞書も渡しません。認識結果が割れたら音声を聴いて確かめます。辞書や採用した音声は変わりません。

</details>

## 合成エンジンを再ビルドする

合成モデルを取得せずにビルドと計算テストだけを行うには `./build.sh --build-only` を実行します。

`./setup.sh --check` で再ビルドの要否を確認できます。`./setup.sh` は実行ファイルや必要な生成物がない場合と、次の入力が実行ファイルより新しい場合に再ビルドします。

- 同梱ソースのアーカイブ、`build.sh`
- `patches/blas.sh`、`patches/blas.cpp`、`patches/*.patch`

[Irodori-CPU 0.2.1](https://github.com/nyosegawa/irodori-cpu/tree/v0.2.1) の同梱ソースに行列計算、部分読み直し、話者の計算結果の再利用、デコーダーの切り替えに使うパッチを当て、`uv tool run` で CMake 4.5.1 を取得します。

Ubuntu では [OpenBLAS の開発用パッケージ](setup.md#ubuntu-で-blas-が見つからない) が必要かを [CPU の判定](../patches/blas.sh) で決めます。

| 環境 | 合成器の行列計算 |
| --- | --- |
| Linux x86_64 で全論理 CPU が AVX-512F・BW・VL に対応 | `avx512_skx_fit` が32ビット浮動小数点と8ビットの両方を処理 |
| 判定できない Linux、上記以外の Ubuntu（ARM64 を含む） | OpenBLAS |
| macOS | Accelerate |

AVX-512 の条件を満たすときは [CMake のオプション](https://cmake.org/cmake/help/v4.5/command/option.html) `IRODORI_USE_BLAS` を `OFF` にして BLAS の実装、登録、リンクを外します。

比較のために OpenBLAS を強制する場合は、セットアップ時から `IRODORI_KERNELS=openblas` を指定します。指定を外してセットアップし直すと自動判定に戻ります。

Ubuntu のセットアップでは [readelf -d](https://sourceware.org/binutils/docs/binutils/readelf.html) で実行ファイルの依存を調べ、CPU の条件と一致しない場合も再ビルドします。対象は合成エンジンです。NumPy や SciPy が独自に使うライブラリには影響しません。

### モデルも準備してビルドする

```sh
CMAKE_BUILD_PARALLEL_LEVEL=4 ./build.sh
bin/irodori-cpu --version
```

ビルド時の計算テストが `ok` で終わり、標準モデルが利用でき、`irodori-cpu 0.2.1` と表示されることを確認します。

## 同時に2件読み上げるときのメモリを確認する

[stream.patch](../patches/stream.patch) により、各プロセスは同じ GGUF ファイルを読み取り専用でマップし、必要な線形層の重みだけを展開します。

- 同時に使う重みは別々の領域に置き、次の層で領域を再利用します。
- モデル、精度、ステップ数、同時起動数は変わりません。
- 長文では重みの再展開が増え、CPU によっては時間が延びます。

2件を同時に試すには、次のコマンドを変更前後で実行します。出力先は毎回別です。両方の終了コードが 0 で、同じ環境の変更前後で各 WAV の SHA-256 が一致するかを確認します。

```bash
out=$(mktemp -d) || exit 1
./bouyomi 'ねえ、明日もここで待ち合わせしよっか。' -o "$out/a.wav" & a=$!
./bouyomi 'あのね、ちょっとだけ、うれしかったんです。' -o "$out/b.wav" & b=$!
wait "$a" && echo 'A OK'
wait "$b" && echo 'B OK'
shasum -a 256 "$out"/*.wav
```

### Linux での測り方

Linux で合計を測るときは、試行ごとに新しい cgroup で両方を実行し、`memory.peak` と `memory.events` の `oom_kill` を記録します。各プロセスの最大 RSS を足すと、共有されたページを重複して数えます。

モデルを別の処理が先に読んでいると、共有ページは[最初に確保した cgroup に計上されます](https://docs.kernel.org/admin-guide/cgroup-v2.html#memory-ownership)。初回起動の必要量を調べるときは、モデルのページがメモリに残っていない状態で始めます。初回と再利用時は別々に記録してください。

## 軽量デコーダーの動作確認

デコーダーは音の特徴を波形に戻す部分です。デコーダーだけを切り替えると、特徴を生成するモデルを固定したまま音色と処理時間を比べられます。

| [speech_models.py](../src/speech_models.py) が選ぶ構成 | 合成器に渡す指定 |
| --- | --- |
| [Fast Decoder](usage.md#fast-decoder-を試す) を指定した場合 | `--codec-decoder fast-24k`。PDD は `models/pdd2.gguf` または `models/pdd4.gguf` があれば単独で使い、なければ取得。MF は従来どおり取得 |
| DeNA のデコーダーを使い、変換済みの PDD を取得した場合 | [内蔵デコーダー](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/options.md)を `--codec-decoder w768-48k` または `--codec-decoder w384-48k` で選択 |
| `models/` に PDD と指定のデコーダーがそろう場合、または MF で DeNA のデコーダーを指定した場合 | [decoder.patch](../patches/decoder.patch) で `worker` と `say` に追加した `--decoder` で外部 GGUF を開く |

モデルの[取得時のパッチ](../patches/model-download.patch) は転送中断時に最大3回再試行します。進捗は標準エラーに出し、音声や保存先と区別します。

[MF に外部デコーダーを指定する](usage.md#波形の生成を速くする)と、未取得の場合は `patches/decoder.py` が [DeNA の固定リビジョン](https://huggingface.co/dena-ai/Semantic-DACVAE-Japanese-32dim-Distilled-Decoder/tree/6f0939ff6f9b87319d0d813390e1b08f8cdf64b1) から重みを取得します。

変換スクリプトは取得時と GGUF 変換後の SHA-256 を照合し、直接実行して既存ファイルが異なる場合は上書きせず停止します。変換用の依存関係は `uv run --no-project` で分離しています。

最初の行で MF と外部デコーダーを準備します。比較には2行目の `say` を使い、同じ文と乱数でもう一度、`--decoder models/dena-768.gguf` を外して出力先を変えます。

`--voice none` で参照音声を省きます。表示される `codec` は波形生成の所要時間です。実際の待ち時間には起動や保存も含まれます。

```sh
./bouyomi --mf --decoder dena-768 --no-match 'こんにちは。'
bin/irodori-cpu say irodori-tts-v5-mf --decoder models/dena-768.gguf --precision f32 --voice none --threads 8 --steps 6 --seed 83621 --text 'こんにちは。' -o output/test-dena.wav
```

## PDD 4ステップ版を試す

[DeNA の PDD 4ステップ版](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-4step/tree/a18e2a2f21398e3b870af86110804d551a6d216c)は、音声の特徴を生成する部分（DiT）を置き換えます。

[0.2.1のサンプラー](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/src/sampler.cpp)がモデルからステップ数を読み取ります。PDDには `--steps` を指定しません。

`pdd.patch` は、このプロジェクトで変換したGGUFに `pdd_intervals` がない場合に、変換時と同じく1ステップにつき1区間として扱います。

普段の `./bouyomi` ではこのモデルと `fast-24k` を使います。従来の w768 は `--balanced --decoder dena-768` で選べます。

[PDD 2ステップ版](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-2step/tree/13233a00063cfd5fd7b8252fcc9a489771fba70e) は `./bouyomi --pdd 2 'こんにちは。'` で初めて使うときに取得します。

### 4ステップ版を別名で変換する

通常のセットアップでは変換済みの4ステップ版を取得します。手動変換の検証に限り、次の手順を使います。

<details>
<summary>別名で変換し、参照音声なしで試す（入力ファイルは合計約6.4 GB）</summary>

1. 通常のセットアップ後、[v5 Small の Q8_0](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-GGUF/blob/2ee8d8a2446038ea34ef09d55f5c0ad51251af33/Irodori-TTS-1.3B-v5-Q8_0.gguf) と [PDD の重み](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-4step/blob/a18e2a2f21398e3b870af86110804d551a6d216c/model.safetensors) を用意します。合計約6.4 GBです。最初のファイルは名前に `MF` がない方です。
2. ファイルの場所を指定します。変換時に両方の SHA-256 を照合します。変換先には新しい名前を使ってください。
3. モデル内蔵のデコーダーで試し、必要なら前節の `--decoder models/dena-768.gguf` も加えて比較します。

```sh
./build.sh --build-only
mkdir -p models output
uv run --locked --dev --with gguf==0.19.0 python patches/pdd.py \
  /path/to/Irodori-TTS-1.3B-v5-Q8_0.gguf /path/to/model.safetensors models/test-pdd4.gguf
bin/irodori-cpu say models/test-pdd4.gguf --voice none --threads 8 --precision f32 \
  --seed 83621 --text 'あの、駅を出たら、右に曲がってくださいね。' -o output/test-pdd.wav
```

`worker` にも同じファイルを渡せます。モデルに応じて4または2ステップ固定で、各ステップに対応する出力を選びます。ガイダンスの強さを変えるオプションと部分的な再生成は使えません。

改善候補の評価ではモデルごとに基準音声を生成し直してください。モデル間で比較するときは、同じ台詞でも読み方や声が変わり得ます。

</details>

## 続けて読み上げるときの高速化

処理を追うときは、まず変更の影響が出る箇所を選んでください。

| 調べたいこと | 実装 |
| --- | --- |
| 同じ台詞や声を何度も使う | [計算結果の再利用](#同じワーカーで再利用する計算) |
| 長い音声を補正する | [高音補正のメモリと精度](#高音補正のメモリと精度) |
| MP3 や WAV を直接保存する | [turbo の保存処理](#turbo-の保存処理) |
| ワーカーの使用メモリが変わる | [8ビットの重みを保持する条件](#8ビットの重みを保持する条件) |

### 同じワーカーで再利用する計算

[DeNA の実装例](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-4step/blob/a18e2a2f21398e3b870af86110804d551a6d216c/README.md)では、同じ文の各ステップで条件の計算結果を使い回します。

- ここではさらに、`voice-kv.patch` が声の見本から作った特徴量を比較し、同一なら次の文でも話者のキーと値（注意機構の入力）を使い回します。
- 本文と話し方についても、各層のキーと値を再利用します。
- 保持するのはワーカーごとに各1件です。
- 各入力のトークン数か特徴量が変わると、その部分だけ再計算します。
- 位置に依存する前文や乱数で変わるノイズは共有しません。

[音声合成で層の計算を省く研究](https://arxiv.org/abs/2509.08696)では、ステップ数が少ない場合に品質が下がる例があります。

- 対象は F5-TTS です。
- ここでは層を省かず、同じ入力の計算だけを再利用します。
- 4ステップ版の出力は各ステップ専用なので、設定を8に変えても8ステップ版にはなりません。

`conditions.patch` は、直前の本文のトークン列と計算結果を保持し、話し方の指示は上流のキャッシュで最大8件保持します。

- 同じ指示で別の文を読むときは指示の計算を省き、同じ文で乱数を替えるときは本文の計算も省きます。
- 保存済みの結果がないときだけ、その部分を計算します。
- ワーカーが終了すると両方とも消えます。

音声波形や乱数は毎回処理します。

- 新しいプロセスで1文だけ読む場合には、この再利用による短縮はありません。
- 再利用の確認では、同じワーカーに異なる文と指示を交互に渡し、変更前後で音声が一致することを確認します。

`patches/worker.patch` は[上流の通信手順](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/worker.md)で直前の音声を送り、同じリクエストに辞書適用後の読みを添えます。

- 高音の補正は保存直前に行います。

### 高音補正のメモリと精度

`src/stability.py` の `correct_flutter_file` は、合成器が出した一時 WAV（48 kHz、モノラル、PCM16）を開きます。

- full は Praat が直接読み、balanced は前後各30サンプルを含めて最大4秒ずつ読み込み、16 kHzに変換します。
- 各ブロックは余白を除くと191,940サンプルで、3で割り切れるため次のブロックでも間引く位置がずれません。
- この幅は [SciPy 1.18.1 の resample_poly](https://github.com/scipy/scipy/blob/v1.18.1/scipy/signal/_signaltools.py#L4044) が3分の1への変換で使うフィルターの片側に相当します。
- SciPy 更新時は、区切りをまたぐ入力でも一括変換と一致するかを `tests/runtime/test_stability.py` で確認します。

<details>
<summary>周期性を比較するときのフィルターと精度の確認</summary>

補正前後の周期性を比較する4秒以内の48 kHz倍精度波形は、[SciPy 1.18.1のフィルター設計](https://github.com/scipy/scipy/blob/v1.18.1/scipy/signal/_signaltools.py#L4044)と同じ61タップのカイザー窓（β=5）を適用します。

- 前後に30点ずつゼロを足し、NumPy 2.5.5 の [sliding_window_view](https://numpy.org/doc/2.5/reference/generated/numpy.lib.stride_tricks.sliding_window_view.html) で61点の窓を作ります。
- 3点ごとに窓を選んでから [行列とベクトルの積](https://numpy.org/doc/2.5/reference/generated/numpy.matmul.html) を計算します。
- 長い区間は余分な配列を抑えるため resample_poly を使います。
- 環境や依存を変える際は tests/runtime/test_stability.py で一括処理と数値が一致するかを確認します。

</details>

声の高さは全体を一度に測ります。

- 補正候補の前後に余白を付け、近接する候補はまとめて声の周期性を確認します。
- 採用した範囲だけを [SoundFile の seek と write](https://python-soundfile.readthedocs.io/en/latest/#soundfile.SoundFile.seek) で書き戻します。

### turbo の保存処理

turbo で1区間を直接保存するときと、複数行を `--repair-pauses` 付きで逐次保存するとき、`src/speak.py` は合成リクエストに `file_gain` を付けます。

- `patches/file-gain.patch` は[上流の worker](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/tools/worker.cpp) がPCM16に変換した後、倍率をfloat32で掛けて負の無限大方向に丸めます。
- 複数行のときは `repair_pauses=trim` で切り出した行全体を一度に受け取り、倍率を掛ける前に行の両端240サンプルだけをフェードします。
- 末尾のフェードが送信単位をまたいでも行内の位置を使います。
- Pythonは受け取った順に指定された行間を挿入して[一時WAVに書き込みます](https://docs.python.org/3.14/library/wave.html#wave.Wave_write.writeframesraw)。
- 複数行で補正を省く場合、前の台詞を引き継ぐ場合、並列合成、ストリームは対象外です。
- 更新時は `bash build.sh --build-only` で合成器も作り直します。

上記の直接保存でMP3を選び、ノイズ低減を行わない場合は、48 kHzモノラルの [s16le](https://ffmpeg.org/ffmpeg-formats.html#Raw-PCM-demuxers) を [FFmpegの標準入力](https://ffmpeg.org/ffmpeg-protocols.html#pipe) に渡します。

- 一時WAVを作らず、合成中からlibmp3lameの128 kbpsで圧縮します。
- 出力先は一時ファイルです。
- [Popenのコンテキスト管理](https://docs.python.org/3.14/library/subprocess.html#subprocess.Popen)で入力を閉じ、FFmpegの終了コードが0で合成も成功したときだけ目的のパスにリンクします。

### 8ビットの重みを保持する条件

turbo、balanced、`--fast --repair-pauses`、常駐する int8 の合成器では `patches/packed-int8.patch` で、[上流の重みの保持方法](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/src/linear.cpp)を各ステップで繰り返す8種類の線形層に使います。

- 話者やテキストの条件は投影結果を再利用するため、変換した重みを常駐させません。
- 子プロセスに `BOUYOMI_PACK_INT8=1` を渡し、変換後に元ファイルの該当ページを解放します。
- 常駐せず間の修正も指定しない `--fast`、常駐合成器が使用中のときの追加プロセスは、層ごとに作業領域を再利用します。

## 声の見本を処理するときの高速化

Accelerate と OpenBLAS を使う経路では、[blas.cpp](../patches/blas.cpp) が注意機構のヘッドごとにキーと値を連続した領域に集め、同じ計算の中で再利用します。

- 対象は1ヘッド64要素で、問い合わせが8行以上の場合です。
- 加算の順序は標準実装にそろえています。
- ARM64では [Neon](https://arm-software.github.io/acle/neon_intrinsics/advsimd.html) で8要素ずつQ8の重みを展開し、半精度に丸めます。

[blas-check.patch](../patches/blas-check.patch) はビルド時にQ8の変換結果と注意機構の出力を検査します。

- `Q8 conversion ok` と `attention dim 64 minimum SNR inf dB` を確認してください。
- 実際のWAVの一致は別途、同じ端末で原稿と乱数をそろえて確認します。
- AVX-512 専用経路はこの変更の対象外です。

`speaker-rope.patch` は、声の見本の中で音が現れる位置を表す回転角（RoPE）の正弦と余弦を、読み込みごとに一度計算します。

- 同じ位置と次元に使う値は全層で共通です。
- これは同梱の irodori-cpu 0.2.1 の `src/dit.cpp` と同じ計算方法です。

`patches/blas.cpp` では、SwiGLU とシグモイドゲートの計算を16,384要素ずつに分けます。

- 各要素は独立していて、元の計算関数をそのまま呼びます。
- ビルド時に `parallel gates ok` が出ると、並列処理と逐次処理が区切りの前後を含む5種類の長さで一致したことを確認できます。
- これは Accelerate または OpenBLAS が選ばれた場合の検査です。

### 拡散モデルの作業領域を確認する

[dit-workspace.patch](../patches/dit-workspace.patch) は、1つの合成器内で保持する拡散モデルの作業配列を8本から5本に減らします。

- [上流の計算順](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/src/dit.cpp#L272-L305) に沿い、初層の全分岐が同じキーと値を読み終わってから、その領域を後段のゲートと線形変換に使います。
- 条件のキーと値は別に保持します。
- 変調の作業配列も、変調を終えたあとに注意機構の出力に使います。

注意機構の射影でだけ `OutputSize::Prefix` を使います。

- 出力先が必要な長さより大きい場合は先頭の必要な範囲だけに書き込みます。
- 分岐数や文の長さが変わるので、注意機構は行数で範囲を指定します。
- 後段のSwiGLUは配列の長さを使うため、出力の要素数にそろえます。

確認時は短文、長文、同じ短文の順に同一のworkerで合成し、各文のPCMを変更前と比較します。

- 長文の直後と短文に戻った直後の両方で、Macでは `vmmap -summary PID` の Physical footprint、Linuxでは合成器の `/proc/PID/smaps_rollup` の Pss を記録します。
- 指標が異なるので別々に比較します。
