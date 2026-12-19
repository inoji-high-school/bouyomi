# セットアップと更新

[資料一覧](README.md)

[使い方に戻る](../README.md) · [Mac](#macosapple-silicon) · [Linux](#linuxubuntu-2404) · [更新](#既存環境の更新) · [困ったとき](#途中で止まったら)

GitHub アカウントは不要です。すでに使っている人は[更新手順](#既存環境の更新)へ進みます。

1. [Linux](#linuxubuntu-2404) または [Mac](#macosapple-silicon) の準備をします。
2. [bouyomi を取得](#リポジトリの取得)します。
3. 音源を `recordings/default/` に置いて [`./setup.sh`](#普段の読み上げ用セットアップ) を実行します。
4. [Muse に頼む場合](../README.md)は、README の依頼文を使えます。

## Linux（Ubuntu 24.04）

Git、curl、uv を用意します。

```sh
sudo apt update
sudo apt install git curl ca-certificates
```

FFmpeg などは `./setup.sh` が不足分を調べて導入します。スクリプト自体は一般ユーザーで実行します。管理者に事前の導入を依頼する場合は、次のパッケージも対象です。

```sh
sudo apt install build-essential patch python3-dev ffmpeg libsndfile1
```

`bash patches/blas.sh` が `ON` を返す Ubuntu では [OpenBLAS](https://www.openmathlib.org/OpenBLAS/docs/install/) の `libopenblas-dev` も必要です。自動セットアップはこの判定も行います。Linux x86_64 ですべての論理 CPU が AVX-512F・BW・VL に対応する場合は、通常 `OFF` になります。

`uv --version` が通らない場合は [uv の公式インストーラー](https://docs.astral.sh/uv/getting-started/installation/)を確認して実行します。

```sh
curl -fLsS https://astral.sh/uv/install.sh -o uv-install.sh
more uv-install.sh
sh uv-install.sh
export PATH="$HOME/.local/bin:$PATH"
uv --version
```

## macOS（Apple Silicon）

Xcode Command Line Tools と Homebrew を用意します。行列計算には macOS の Accelerate を使います。

```sh
brew install uv ffmpeg@8
export PATH="$(brew --prefix ffmpeg@8)/bin:$PATH"
```

## リポジトリの取得

```sh
git clone https://github.com/inoji-high-school/bouyomi.git
cd bouyomi
```

初めて使う声の音源を `recordings/default/` の直下に置きます。空のまま進めると、声はモデルが選びます。後からでも録音を置いて同じコマンドで登録できます。

## 普段の読み上げ用セットアップ

初回はモデルのダウンロードに時間がかかります。PDD とデコーダーの取得中に転送が切れた場合は、同じ実行中に最大3回、途中からの再取得を試みます。配布元が途中からの取得に対応していない場合は、対象ファイルを最初から取り直します。

```sh
./setup.sh
```

[setup.sh](../setup.sh) は Python 3.14 の環境を整え、必要に応じてビルドします。標準の MP3 と高速モードの一時 WAV を検査します。「標準・高速で試し読みできました」と MP3 の保存先が表示されたら、[読み上げ](usage.md#文章や台本を読み上げる)に進めます。

### 使い方ごとのダウンロード量

合成モデルは次のタイミングで自動取得します。同じモデルを使う設定なら、2回目からは保存済みのファイルを使います。

| 使うとき | 合成モデル | 未取得の場合 |
| --- | --- | --- |
| 初回セットアップ。標準、`--full`、`--fast`、`--turbo --pdd 4` で共用 | [PDD 4](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-PDD-4step-GGUF) | 約1.76 GB |
| `--turbo` または `--pdd 2` | [PDD 2](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-PDD-2step-GGUF) | 約1.76 GB |
| `--mf`、`--match`、`--focus`、`--steady`、`--retake` | [MF](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-MF-GGUF) | 約1.65 GB |

PDD には波形を作るデコーダーが2種類（w768 と w384）入っています。変換用の一時ファイルは不要です。MF で `--decoder` を指定したときは、選んだデコーダーが手元になければ別途取得して変換します。

読み辞書（展開後約315 MiB）や Python 環境、[声の登録](training.md)に使うモデルは表の容量に含みません。声の見本を作るときも PDD 4 を使います。

**オフラインで使う場合**は、ネットに接続できるうちに使いたい設定で一度読み上げてください。たとえば `bouyomi --turbo 'こんにちは。'` と実行すると、取得量と進み具合を表示し、取得後に読み上げます。標準モデルだけで済ませる場合は `bouyomi --turbo --pdd 4 'こんにちは。'` を使えます。

Python の手動インストールや仮想環境の有効化は不要です。[依存関係の管理](development.md#python-環境と依存の更新)には uv を使います。

セットアップが成功すると、既存のコマンドがない場合は `~/.local/bin/bouyomi` にリンクを作ります。必要に応じて `uv tool update-shell` で PATH を設定します。新しいターミナルで `bouyomi --help` を試してください。

すでにあるコマンドは上書きしません。

初回に登録した声が既定になります。[別の声を追加する](../README.md#声を追加する)ときは、別名のフォルダに録音を置き、たとえば `bouyomi setup --voice demo` を実行します。

[比較用 WAV](usage.md#録音と比較して読み上げる場合) がある場合だけ、声を比べるためのパッケージとモデルも用意します。標準の PDD では録音との部分照合は行いません。

`./setup.sh --check` は環境を変えずに前提条件と再ビルドの要否を調べます。モデルの取得や試し読みは行いません。

## 既存環境の更新

**更新は `bouyomi update`** です。録音の処理や開発も行う場合は `bouyomi update --dev` を使います。コマンドが見つからない場合はリポジトリのルートで `./bouyomi update` を実行します。

- 更新時は登録先のリポジトリが `main` で、未追跡ファイルを含め作業中の変更がないことを確認します。[git pull --ff-only origin main](https://git-scm.com/docs/git-pull) で履歴が分岐していれば止まります。変更を自動で破棄したり、ブランチを切り替えたりはしません。
- 更新後は同じセットアップを実行します。録音や登録済みの声はそのまま使えます。`models/` に PDD と指定のデコーダーがそろっていれば、その組み合わせを優先します。
- コードを更新せず環境を整え直すには `bouyomi setup`、変更なしで前提条件だけ見るには `bouyomi setup --check` を使います。

## 途中で止まったら

### Ubuntu で BLAS が見つからない

Ubuntu で必要なパッケージは `bash patches/blas.sh` の結果で変わります。`OFF` なら OpenBLAS は不要です。

`ON` で `Could NOT find BLAS` や `OpenBLAS and cblas.h are required` が出たら、開発用パッケージを確認します。

```sh
dpkg-query -W -f='${Status}\n' libopenblas-dev
```

`install ok installed` と表示されなければ、次のパッケージを導入します。

```sh
sudo apt update
sudo apt install libopenblas-dev
```

`libopenblas.so.0` を読み込めない場合も、まず Ubuntu の[パッケージ管理](https://ubuntu.com/server/docs/how-to/software/package-management/)で上記の導入が成功したか確認します。導入後は `bouyomi setup` または `./setup.sh` を再実行します。解決しない場合は `build/release-0.2.0/CMakeFiles/CMakeConfigureLog.yaml` の `openblas` 周辺で検索先とリンクエラーを確認します。

### その他のエラー

- **`Building praat-parselmouth` が続く**場合、Linux ARM64 では数分かかることがあります。メモリ不足で終了したら `CMAKE_BUILD_PARALLEL_LEVEL=2 ./setup.sh` を試します。
- **モデル取得に失敗**したら、ネット接続と空き容量を確認し、失敗したコマンドを再実行します。追加モデルはその設定で読み上げると取得を再開します。保存先は通常 macOS が `~/Library/Caches/speech.cpp/models/`、Linux が `~/.cache/speech.cpp/models/` です。ビルドと合成は同じユーザーで行います。
- **「比較に使う録音がありません」**と表示されたら、声の比較を指定したオプションを外すか、[比較用 WAV を用意](usage.md#録音と比較して読み上げる場合)します。
