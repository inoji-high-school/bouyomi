# セットアップと更新

[資料一覧](README.md) · [Muse に頼む](../README.md#muse-で使う手順) · [更新](#既存環境の更新) · [エラー別の対処](#途中で止まったら)

標準モデルだけを使う場合、GitHub アカウントは不要です。初回はネットに接続し、標準の合成モデル（約1.76 GB）と辞書などをダウンロードします。[容量の内訳](#使い方ごとのダウンロード量)

1. [Ubuntu](#linuxubuntu-2404) または [Mac](#macosapple-silicon) の準備をします。
2. [bouyomi を取得](#リポジトリの取得)し、音源を `recordings/default/` に置きます。
3. [セットアップと試し読み](#普段の読み上げ用セットアップ)を実行します。

## Linux（Ubuntu 24.04）

Git、curl、uv を用意します。

```sh
sudo apt update
sudo apt install git curl ca-certificates
```

`uv --version` が通らない場合は [uv の公式インストーラー](https://docs.astral.sh/uv/getting-started/installation/)を確認して実行します。

```sh
curl -fLsS https://astral.sh/uv/install.sh -o uv-install.sh
more uv-install.sh
sh uv-install.sh
export PATH="$HOME/.local/bin:$PATH"
uv --version
```

セットアップは一般ユーザーで実行します。FFmpeg などが足りない場合は `./setup.sh` が `sudo` を使って導入します。

<details>
<summary>sudo を使えない場合に管理者に依頼するもの</summary>

管理者に事前の導入を依頼するときは、上記に加えて次のパッケージが必要です。

```sh
sudo apt install openssh-client build-essential patch python3-dev ffmpeg libsndfile1
```

取得後に `bash patches/blas.sh` が `ON` を返す場合は、[OpenBLAS](https://www.openmathlib.org/OpenBLAS/docs/install/) の `libopenblas-dev` も必要です。

自動セットアップでも同じ判定を行います。Linux x86_64 で全論理 CPU が AVX-512F・BW・VL に対応していれば、通常は `OFF` です。

</details>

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

最初に登録する音源を `recordings/default/` の直下に置きます。空のまま進めると、声はモデルが選びます。後から音源を置いて `./setup.sh` を実行しても登録できます。

## 普段の読み上げ用セットアップ

```sh
./setup.sh
```

**初回はモデルの取得に時間がかかります。** [setup.sh](../setup.sh) は [uv](development.md#python-環境と依存の更新) で Python 3.14 の環境を作り、必要に応じて合成器をビルドします。Python の手動インストールや仮想環境の有効化は不要です。

| 確認すること | 結果 |
| --- | --- |
| 試し読み | 設定ファイルの既定値にかかわらず、試し読みは `--profile standard` を使います。標準の MP3 と高速モードの一時 WAV を検査します。「標準・高速で試し読みできました」と出たら、最後に表示された MP3 を再生します。 |
| コマンド | 新しいターミナルで `bouyomi --help` を実行します。登録先は通常 `~/.local/bin/bouyomi` です。既存のコマンドは上書きしません。 |
| 声 | `bouyomi --list-voices` で確認します。最初に登録した声が既定です。別の声は `recordings/demo/` に音源を置き、[`bouyomi setup --voice demo`](../README.md#声を追加する) で追加できます。 |

準備ができたら[文章や台本を読み上げます](usage.md#文章や台本を読み上げる)。

環境を変えずに前提条件と再ビルドの要否だけを確認するには `./setup.sh --check` を使います。モデルの取得や試し読みは行いません。

### 使い方ごとのダウンロード量

録音や比較用 WAV のない新規環境で、通常のセットアップが取得する合成モデルは **PDD 4 のみ**です。radio、expressive、soft、asmr も PDD 4 で動きます。その他の合成モデルは使うときに選びます。同じモデルを使う設定なら、2回目からは保存済みのファイルを使います。

| 使うとき | 合成モデル | 未取得の場合 |
| --- | --- | --- |
| 初回セットアップ。標準、`--full`、`--fast`、`--turbo --pdd 4` で共用 | [PDD 4](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-PDD-4step-GGUF) | 約1.76 GB |
| `--turbo` または `--pdd 2` | [PDD 2](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-PDD-2step-GGUF) | 約1.76 GB |
| `--mf`、`--match`、`--focus`、`--steady`、`--retake` | [MF](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-MF-GGUF) | 約1.65 GB |
| `--rf` | Irodori v5 RF | 約1.66 GB |

### 用途ごとに追加するもの

[Studio](studio.md) とその依存ツールは任意です。`setup.sh` は Node.js、speech.cpp、Irodori v4 系、Drama-3-Japanese を導入しません。`--dev` でもこれらは取得しません。

| 使う機能 | 追加するもの |
| --- | --- |
| `studio tts`、`studio serve` | speech.cpp。Irodori のモデル名を指定した場合は未取得なら初回に取得 |
| `studio batch`、`audit`、`assemble`、`make-voice` | Node.js 24 以上。ローカル合成・声の登録・音声認識には speech.cpp も必要 |
| Drama-3-Japanese | [GGUF と付属 JSON](../vendor/japanese-tts-asmr/references/drama3ja.md)を別途取得。Q4_K は約22.36 GB。通常の声やラジオ風の読み上げには不要 |
| `--check-reading` | [Haas または Whisper](development.md#読み間違いを調べる) を別途準備 |
| `--radio-pauses` | Haas と手元の録音から測った間のファイル |

**表に含まれない容量**

- Python 環境と読み辞書（辞書は展開後約315 MiB）にも空き容量が必要です。
- [声の登録](training.md)では PDD 4 を再利用し、音源を選ぶために AST や WavLM などを取得します。
- [BGM を分離する](training.md#bgm-がある音源を使う)ときに限り、初回に分離モデル（約67 MB）と ONNX Runtime を取得し、`models/` に保存します。
- [比較用 WAV](usage.md#録音と比較して読み上げる場合) がある環境では照合用のパッケージと WavLM も準備します。標準の PDD は読み上げ中の部分照合を行いません。
- PDD の既定のデコーダー `fast-24k` は初回に[約37 MB](https://github.com/nyosegawa/irodori-cpu/releases/tag/v0.2.1)を追加取得します。オフラインで使う場合は事前に `bin/irodori-cpu pull fast-24k` を実行します。
- PDD は波形を作るデコーダー w768 と w384 を内蔵し、変換用の一時ファイルは不要です。MF で `--decoder dena-768` または `--decoder dena-384` を指定すると、未取得のデコーダーを別途ダウンロードして変換します。

**オフラインで使う場合**は、ネットに接続しているうちに使いたい設定で一度読み上げます。

- `bouyomi --turbo 'こんにちは。'` は PDD 2 がなければ容量と進み具合を表示し、取得後に読み上げます。
- `bouyomi --turbo --pdd 4 'こんにちは。'` はセットアップ済みの標準モデルで読み上げます。

## 既存環境の更新

| 目的 | コマンド |
| --- | --- |
| 最新のコードを取得してセットアップ | `bouyomi update` |
| 音源処理や開発用の環境も更新 | `bouyomi update --dev` |
| コードはそのまま環境を再設定 | `bouyomi setup` |
| 変更せずに環境を確認 | `bouyomi setup --check` |

コマンドが見つからない場合は、取得したフォルダで `./bouyomi update` のように実行します。

更新には `main` ブランチを使います。未追跡ファイルを含む作業中の変更がある場合や、[履歴が分岐している場合](https://git-scm.com/docs/git-pull)は停止します。`git pull --ff-only origin main` を使い、変更の破棄やブランチの切り替えは行いません。

取得後はセットアップを再実行します。音源と登録済みの声は残ります。`models/` に PDD と指定のデコーダーがそろっていれば、その組み合わせを優先します。

## 登録声 default に専用の RF または PDD 2 モデルを使う

登録済みの `default` が既定の声になっている環境で使います。配布元を信頼できる場合だけ実行してください。非公開の GitHub Releases を使うには、実行先の GitHub CLI（`gh`）に配布リポジトリの読み取り権限が必要です。Ubuntu ではセットアップが未導入の `gh` を追加します。認証情報をコマンドや原稿に書かないでください。

```sh
bouyomi setup --model-release OWNER/REPO@TAG
```

RF の配布者は同じリリースに `model.gguf.gz` と `SHA256SUMS` を置きます。照合用ファイルは展開後の `sha256sum model.gguf` の出力1行です。モデル名には英数字、ハイフン、アンダースコアを使えます。ダウンロードと展開の両方に空き容量が必要です。

演技タグを自動で補わない PDD 2 を配布する場合は、同じリリースに `model.gguf.gz` と `SHA256SUMS` を置きます。照合用ファイルは次の1行です。`pdd2/` はモデルの種類を示します。アーカイブ名には付けません。展開後の本体のハッシュを使い、後ろに半角スペースを2個入れます。旧版ではこの形式を読み込めないため、先に `bouyomi update` を実行してください。

```text
<64桁のハッシュ>  pdd2/model.gguf
```

PDD 2 の配布者は、同じ非公開リポジトリにある本体と抑揚モデルを組み合わせられます。配布タグに置くファイルは、句の前後から声の上がり幅を予測する `prosody.json` と、次の形式の `SHA256SUMS` です。本体のタグには `model.gguf.gz` を置きます。最初の行は展開後の本体、次の行は JSON の SHA-256 です。各ハッシュの後は半角スペース2個です。

```text
<64桁のハッシュ>  BASE_TAG/model.gguf
<64桁のハッシュ>  prosody.json
```

PDD 2 の場合、通常と Turbo は fast-24k と int8 で動作します。抑揚モデルを組み合わせると、標準の読み上げで言い直しや高揚を予測した句にだけ演技タグを補います。演技や読み方を明示した場合は自動で補いません。配布タグを指定してください。本体だけの旧形式のタグは RF 用です。

照合後、標準と高速の試し読みが成功すると `models/default-rf.gguf` のリンクを切り替えます。登録声と辞書はそのままです。通常のセットアップでも選択を維持します。すでに起動しているストリームは次回の起動から切り替わります。

`default` の通常読み上げと `--turbo`（ストリームを含む）で専用モデルを使います。RF は PDD より発声までに時間がかかる場合があります。ほかの登録声や、`--pdd 4`、`--pdd 2`、`--rf` などで明示したモデルは変わりません。

```sh
# 標準モデルへ戻す。ダウンロード済みのファイルは残ります。
bouyomi setup --model-release off
```

## 途中で止まったら

| 症状 | 確認すること |
| --- | --- |
| `bouyomi` が見つからない | ターミナルを開き直します。必要なら `uv tool update-shell` で PATH を設定します。 |
| モデルの転送が止まった | [再取得と保存先](#その他のエラー)を確認します。 |
| Ubuntu で BLAS のエラーが出た | [OpenBLAS の必要性と導入状況](#ubuntu-で-blas-が見つからない)を確認します。 |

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

`libopenblas.so.0` を読み込めない場合も、まず Ubuntu の[パッケージ管理](https://ubuntu.com/server/docs/how-to/software/package-management/)で上記の導入が成功したか確認します。

導入後は `bouyomi setup` または `./setup.sh` を再実行します。
解決しない場合は `build/release-0.2.1/CMakeFiles/CMakeConfigureLog.yaml` の `openblas` 周辺で検索先とリンクエラーを確認します。

### その他のエラー

合成モデルの転送が途中で切れた場合は、最大3回まで自動で再試行します。配布元が途中からの再開に対応していない場合は、対象ファイルを最初から取り直します。

- **`Building praat-parselmouth` が続く**場合、Linux ARM64 では数分かかることがあります。メモリ不足で終了したら `CMAKE_BUILD_PARALLEL_LEVEL=2 ./setup.sh` を試します。
- **モデル取得に失敗した場合**はネット接続と空き容量を確認し、同じコマンドを再実行します。追加モデルはその設定で読み上げると取得を再開します。ビルドと合成は同じユーザーで行います。
  - Mac の保存先は通常 `~/Library/Caches/speech.cpp/models/` です。
  - Linux の保存先は通常 `~/.cache/speech.cpp/models/` です。
- **「比較に使う録音がありません」**と表示されたら、声の比較を指定したオプションを外すか、[比較用 WAV を用意](usage.md#録音と比較して読み上げる場合)します。
