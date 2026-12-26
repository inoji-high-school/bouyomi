# 見本を自分で選んで声を作る

[資料一覧](README.md) · [使い方に戻る](../README.md) · [ファイル配置](#声ごとにファイルを分ける) · [見本の作成](#新しい声を作る) · [抑揚の調整](#話し方を調整する)

録音をまとめて渡すなら[自動作成](training.md)へ進みます。ここでは、聴き比べて選んだ発話だけで新しい声 `demo` を作ります。登録済みの声はそのまま残ります。

[通常のセットアップ](setup.md#普段の読み上げ用セットアップ)で、選んだ録音を [Irodori-CPU の `voice`](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/options.md) に渡せます。合成モデルの重みは変わりません。

## 声ごとにファイルを分ける

[声の名前の条件](training.md#入力できる録音)を確認します。既存の名前は `./bouyomi --list-voices` で確認できます。

| 場所 | 用途 |
| --- | --- |
| `voices/demo.gguf` | 合成に使う声の見本。追加の声に必要なファイルはこれだけ |
| `voices/demo.toml` | 話し方や発音検証に使う語句の設定。任意 |
| `recordings/demo/` | 切り出す前の録音 |
| `output/demo/reference/` | 見本の作成に選んだ WAV |
| `output/demo/references/select/` | 声の比較に使う WAV。[MF の自動照合](usage.md#録音と比較して読み上げる場合)にも使用。標準の PDD は自動照合しない |
| `output/demo/references/check/` | 候補を選んだ後に別の録音で効果を調べるための WAV |

`recordings/` と `output/` は Git の対象外です。追加した GGUF と TOML も既定では手元だけに残ります。

別の環境でも同じ声を使うには、GGUF と、設定した場合は同名の TOML を同じ配置で用意します。比較を再現する場合は `select/` の録音もそろえます。

## 新しい声を作る

音声編集ソフトで、一人の声がはっきり聞こえる自然な発話を選びます。BGM、効果音、別の人の声が重なる区間は避けます。

- **形式**　48 kHz・モノラルの WAV
- **長さ**　合計120秒以内、かつ符号化後3,000フレーム以内

1. リポジトリのルートで `mkdir -p output/demo/reference` を実行します。
2. 選んだ区間を `output/demo/reference/001.wav` などの名前で保存します。
3. 未使用の名前で声の見本を作り、試し読みします。

```sh
model=$(.venv/bin/python -I src/speech_models.py) &&
  bin/irodori-cpu voice --model "$model" output/demo/reference/*.wav voices/demo.gguf
./bouyomi --list-voices
./bouyomi --voice demo 'こんにちは。'
```

## 同じ声の別の見本を比べる

`demo` を残し、新しく選んだ WAV だけを `output/demo-v2/reference/` に置きます。`demo-v2` が未使用であることを確認して実行します。

```sh
model=$(.venv/bin/python -I src/speech_models.py) &&
  bin/irodori-cpu voice --model "$model" output/demo-v2/reference/*.wav voices/demo-v2.gguf
if test -f voices/demo.toml; then cp voices/demo.toml voices/demo-v2.toml; fi
for id in demo demo-v2; do
  ./bouyomi --voice "$id" --seed 75275 --speed 1 --no-match \
    'あの、こっちだよ。少しだけ待ってね。' -o "output/$id-test.wav"
done
```

この短文では見本を使えるか確認します。声の近さを判断するときは、同じ長い台本を両方の声で読み、原音と聴き比べます。台詞ごとの演技指示は加えず、同じ話し方、乱数、速さを使います。

採用した方を `--voice` で指定します。手動で作った声を今後も使う場合は `bouyomi set-default demo` を実行します。

## 話し方を調整する

標準プロファイルで声を省略すると、保存したタグと短文・長文の指示は付きません。`--voice default` も同じです。別の声を `--voice demo` と明示して話し方を指定するには、必要な項目だけを `voices/demo.toml` に書きます。省いた項目には[共通の初期値](../src/voices.py)を使います。追加の声にほかの声の設定は引き継がれません。

```toml
style = "calm"
instructions = "落ち着いて、ゆっくりと話す。"
long_instructions = "言葉の区切りを意識して、聞き取りやすく話す。"
gentle_instructions = "ゆっくり、やさしく話す。"
shorter_pause = "間を短めにして話す。"
expressive = "自然な抑揚で語りかける。"
whisper_prompt = "喫茶店、商店街。"
```

| 項目 | 使う場面 |
| --- | --- |
| `style` | 話し方のタグ。角括弧は付けない |
| `instructions`、`long_instructions` | 区間が49文字以下なら前者、50文字以上なら後者。各項目を `false` にするとその指示を省く |
| `gentle_instructions` | [`--mode gentle`](usage.md#ゆったりした会話を読む) の指示。使用する声の TOML に書く |
| `shorter_pause`、`expressive` | 間の自動調整で読み直すとき |
| `high_hz` | 見本の有声音の高さの90パーセンタイル。[明るい読みの比較](usage.md#標準ボイスで読み上げる)で使う。自動作成時に保存されるため手入力は不要 |
| `bright_instructions` | `high_hz` がある声の[明るい呼びかけ](training.md#明るい呼びかけを育てる)専用。省略時は `expressive` |
| `whisper_prompt` | [開発時の読み間違いの確認](development.md#読み間違いを調べる)専用。短い用語リストだけを指定し、台本全体は入れない |

設定を保存したら、もう一度 `./bouyomi --voice demo 'こんにちは。'` を実行します。再ビルドは不要です。

| 気になるところ | 最初に試すこと | 確認する台詞 |
| --- | --- | --- |
| 声が上ずる | `instructions` だけを「低めのやさしい声で話す。」に替える | 名乗りと高い呼びかけ。語尾が平らになっていないか |
| たどたどしさが足りない | 「少し考えながら、間をとって話す。」を試す | 言いよどみのある文。息継ぎと不自然な無音を区別する |
| 長い文だけ早口になる | `long_instructions` を変える | 改行せず50〜100文字にした文。末尾の駆け足や脱落を聴く |
| 自動調整で間が詰まる | 同じ原稿で `--full` と `--full --no-auto-pauses` を比較し、必要なら `shorter_pause` を変える | [間の調整対象](voice.md#文の途中の間を自動で調整する)になる文 |
| 固有名詞を読み違える | [`--print-reading` と辞書](usage.md#単語の読みを指定する)を確認 | 対象の単語と似た表記を別々に試す |

同じ GGUF で設定だけを比べるなら、変更前後で同じ `--voice demo --seed 75275 --speed 1 --no-match` と原稿を使い、保存先を変えます。

`--mode`、`--style`、`--phrasing` は[標準の読み方と条件が変わる](usage.md#標準ボイスで読み上げる)ため、最初は省きます。

## 録音が増えたら

- MF での補正候補の比較に使う録音は [`output/demo/references/select/`](usage.md#録音と比較して読み上げる場合) に置き、`./setup.sh` を再実行します。評価専用の `check/` とは収録単位を分けます。
- 見本を作る音源と評価する音源は収録単位で分け、同じ原稿で比較します。
