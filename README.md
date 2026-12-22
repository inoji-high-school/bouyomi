# bouyomi

日本語の文章を音声に変換し、MP3 または WAV で保存します。

## Muse で使う手順

### 1. 次の内容を Muse に貼り付ける

```text
https://github.com/inoji-high-school/bouyomi を使って、日本語の文章を読み上げてください。
まず使用する音声を確認し、私の返事を待ってください。

音声を受け取ったら、README に沿って準備してください。
初めて使う場合は、リポジトリを取得し、音声を recordings/default/ に保存して、引数なしで ./setup.sh を実行してください。
すでに使っている場合は、README の「声を追加する」に沿って、今の声を残したまま別の名前で登録してください。

準備ができたら、bouyomi コマンドを使ってください。
今回登録した声で「こんにちは。今日はどんな一日でしたか。」と読み上げて、MP3 を送ってください。
```

### 2. Muse に音声を渡す

Muse から質問が届いたら、同じチャットで音声を渡してください。

**初回はモデルのダウンロードに時間がかかります。** 次回からは保存済みのモデルを使います。

声の登録では、BGM のない発話を優先します。使える発話が120秒に満たず、声に音楽が重なる区間があるときだけ、[BGM を自動で分離](docs/training.md#bgm-がある音源を使う)します。元の音声は変更しません。

準備が終わると、Muse から確認用の MP3 が届きます。続けて読み上げるときは、次のように文章を送ります。

```text
同じ声で「明日は朝から出かけます。」と読み上げて、MP3 を送ってください。
```

## Muse への依頼例

| 目的 | 依頼例 |
| --- | --- |
| 話す速さを変える | 同じ声で、少しゆっくり読んでください。 |
| ASMR モードで読む | 「今日も一日、お疲れさま。おやすみ。」を、耳元でささやくように読んでください。 |
| 読み方を直す | 「朝市」を「あさいち」と読んでください。 |
| 声を追加する | 今の声を残して、この音声を別の名前で登録してください。 |

[音声合成の仕組み](docs/how-it-works.md)

## irodori-cpu との違い

bouyomi は [irodori-cpu](https://github.com/nyosegawa/irodori-cpu) を使って音声を作ります。**長い音声から声の見本を選ぶときや、同じ声と読み方で何度も文章を読むとき**に、手作業を減らせます。

| やりたいこと | irodori-cpu 単体（v0.2.1） | bouyomi |
| --- | --- | --- |
| 長い音声から声を登録する | 一人の声が明瞭な区間を用意して `voice` に渡す | [声の高さの偏りを抑え、必要なときだけ BGM を分離する](docs/training.md#自動選別と調整の範囲) |
| いつもの声で読む | `say --voice` で声のファイルを指定する | 最初の声を覚え、次からは `bouyomi 'こんにちは。'` で読める |
| 人名や略語の読みをそろえる | 読ませたい表記に原稿を整える | [辞書](#辞書を更新する)に一度登録し、原稿を変えずに読みを指定できる |
| 間に入る短い雑音や語尾の震えを抑える | 合成した音を聴き、必要な箇所を編集する | 標準の `balanced` が音を調べ、該当箇所を[自動で補正する](docs/usage.md#短い雑音と語尾の震えを抑える) |
| Web アプリから音声を作る | [`serve` で OpenAI 互換の API を起動できる](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/serve.md) | 辞書や補正を使うには `bouyomi` コマンドを呼び出す |

どちらも CPU で動き、同じ合成モデルとデコーダーを使えます。[Mac での測定](docs/results.md)では、短い一文を WAV に保存する時間を比べています。

## 自分で操作したいとき

普段は `bouyomi 'おはよう。'` で標準の balanced を使えます。ラジオ風に話すときは `bouyomi --profile radio 'あの、昨日のことなんですけど。'` を使います。[演技の強さを変える方法](docs/usage.md#声の表情を変える)

[元のラジオ音源から話速・抑揚・間を測り、普通の文章に反映する](docs/radio.md)こともできます。

毎回ラジオ風にするには、`~/.config/bouyomi/config.toml` に `profile = "radio"` を書きます。今回だけ通常の声に戻すには `bouyomi --profile standard 'おはよう。'` を使います。[既定の話し方を選ぶ](docs/usage.md#既定の話し方を選ぶ)

Codex でこのリポジトリを開くと、[bouyomi 専用の SKILL.md](.agents/skills/bouyomi/SKILL.md) を使えます。たとえば「`$bouyomi` で同じ原稿を標準とラジオ風で読み、聴き比べ用の WAV を作って」と頼めます。

音声の候補を残して比較したり、効果音を検査したりするには [bouyomi studio](docs/studio.md) を使います。[上流の SKILL.md](vendor/japanese-tts-asmr/SKILL.md) と [参考資料](vendor/japanese-tts-asmr/references/) も同梱しています。

### ASMR モードでささやく

登録した声で、耳元で話すように息を混ぜて読みます。標準のセットアップだけで使えます。

```sh
bouyomi --profile asmr '今日も一日、お疲れさま。おやすみ。'
```

声の響きを残した小声には `--profile soft` を使います。[ささやきと小声を聴き比べる・最後の一言の前に間を置く](docs/usage.md#asmr-モードでささやく)

<details>
<summary>初めてのセットアップと、声の追加方法を開く</summary>

## 自分でセットアップする

- macOS（Apple Silicon）では Xcode Command Line Tools と Homebrew を用意し、`brew install uv ffmpeg@8` を実行します。
- Ubuntu 24.04 では Git、curl、[uv](https://docs.astral.sh/uv/getting-started/installation/) を用意します。セットアップ時に不足するシステムパッケージを apt で導入します。

初回はネットに接続して、モデルと辞書をダウンロードします。回線速度によっては時間がかかります。

標準の読み上げモデルは **約1.76 GB** です。辞書や Python 環境、声の登録に使うデータの容量は別に必要です。

標準の `--balanced` と `--turbo` は [Fast Decoder](docs/usage.md#fast-decoder-を試す) を使います。以前の balanced と同じデコーダーで読むには `bouyomi --balanced --decoder dena-768 'こんにちは。'` を使います。

`--turbo` を初めて使うときは、追加のモデル（約1.76 GB）を自動でダウンロードし、そのまま読み上げます。追加のダウンロードを避けたいときは `bouyomi --turbo --pdd 4 'こんにちは。'` で標準のモデルを使えます。[使い方ごとのダウンロード量](docs/setup.md#使い方ごとのダウンロード量)

Git が入っていれば、次のコマンドで bouyomi をダウンロードできます。GitHub アカウントは不要です。

```sh
git clone https://github.com/inoji-high-school/bouyomi.git
cd bouyomi
```

`recordings/default/` に音源を置いて、次のコマンドを実行します。

```sh
./setup.sh
```

セットアップが終わったら、どのフォルダからでも `bouyomi` で読み上げられます。初回に PATH の設定が必要な場合は、セットアップが `uv tool update-shell` を実行します。その場合は新しいターミナルを開くか、画面に表示された `export` コマンドを実行してください。

```sh
bouyomi 'こんにちは。今日は、どんな一日でしたか。'
```

すでに別の `bouyomi` がある場合は上書きしません。

## 声を追加する

登録名の先頭には半角英数字を使います。2文字目以降にはハイフンとアンダースコアも使えます。`none` は予約名です。

bouyomi のフォルダで、別の音声を `recordings/demo/` に入れて次を実行します。追加しても既定の声は変わりません。同じ名前で再度セットアップすると、登録済みの声を使います。

```sh
bouyomi setup --voice demo
bouyomi --list-voices
bouyomi --voice demo 'この一文だけ、別の声で。'
```

今後も使う声を変えるには `bouyomi set-default demo` を実行します。`bouyomi set-default default` で戻せます。

生成した音声は `output/` に保存されます。

</details>

<details>
<summary>読み方や保存先を変える・辞書を更新する</summary>

普段は文章だけで読み上げられます。話す速さは `--speed` で変えられます。

```sh
bouyomi 'おはよう。今日はどこに行こうか。'
bouyomi --speed 0.85 '今日はゆっくり話します。' -o example.wav
```

### 辞書を更新する

Muse に頼むときは「辞書に『朝市』を『あさいち』で追加して、次からもその辞書を使ってね」と伝えます。

自分で編集するときは、bouyomi のフォルダで `voices/words.json` を開きます。なければ新しく作ります。たとえば「朝市」が登録済みなら、カンマで区切って「日本橋」を追加します。読みを直すときは、右側のかなだけを書き換えて保存します。

```json
{
  "朝市": "あさいち",
  "日本橋": "にほんばし"
}
```

1行目で読みを確認し、2行目で音声を作ります。

```sh
bouyomi --dictionary voices/words.json --print-reading '日本橋の朝市に行きます。'
bouyomi --dictionary voices/words.json '日本橋の朝市に行きます。'
```

追加した辞書を使うときは毎回 `--dictionary voices/words.json` を付けます。[共通の辞書](config/dictionary.json)にも同じ単語があれば、追加した読みを優先します。

[辞書の詳しい使い方](docs/usage.md#単語の読みを指定する) · [台本を読む](docs/usage.md#文章や台本を読み上げる) · [balanced・full・fast・turbo の違い](docs/options.md)

</details>

<details>
<summary>途中で止まったとき・更新・読み間違いの確認</summary>

## 途中で止まったら

- Muse がダウンロードの承認を求めたら、表示された取得先と内容を確認してください。ビルドの進捗が表示されている間は、そのまま待ちます。
- Python やモデルのダウンロードに失敗したら、ネット接続と空き容量を確認してください。プロキシや証明書の設定が必要な環境では、普段の設定を引き継いで実行します。
- Ubuntu で `libopenblas.so.0` が見つからない場合は、`libopenblas-dev` のインストールが完了したか確認してください。

問題が解消したら、同じフォルダで `./setup.sh` をもう一度実行します。登録済みの声はそのまま使えます。

## 更新とテスト

`main` で `bouyomi update` を実行するとコードを更新し、登録した声を残してセットアップします。開発時は `./setup.sh --dev` の後に `uv run --locked --dev python -m unittest` を実行します。

## 読み間違いを調べる

[Haas の準備と録音から間を測る手順](docs/development.md#認識モデルを選ぶ)を参照してください。Haas を用意すると `--check-reading` で優先して使います。自分の録音に合わせて「あの」「えっと」の前後の間を調整するには `--radio-pauses` を指定します。

Whisper Small を使う場合は開発用のセットアップ後に次を実行します。

```sh
uv run --locked --dev hf download openai/whisper-small --revision 973afd24965f72e36ca33b3055d56a652f456b4d --include '*.json' --include merges.txt --include model.safetensors
bouyomi --check-reading '今日の予定をお知らせします。'
```

</details>

[目的別オプション一覧](docs/options.md) · [ドキュメント一覧](docs/README.md)

## 利用するソフトウェアとモデル

[irodori-cpu v0.2.1](https://github.com/nyosegawa/irodori-cpu/tree/v0.2.1) を [Apache License 2.0](vendor/LICENSE-irodori-cpu) の下で同梱し、ビルド時に [パッチ](patches/) を適用します。読み上げコマンドの一部は同プロジェクトの read-aloud.py を改変したものです。

利用前に [Irodori-TTS](https://huggingface.co/Aratako/Irodori-TTS-v5-Small-MF) の [ライセンス](vendor/LICENSE-Irodori-TTS)、[PDD 4step](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-4step)、[PDD 2step](https://huggingface.co/dena-ai/Irodori-TTS-v5-Small-PDD-2step)、[DeNA のデコーダー](https://huggingface.co/dena-ai/Semantic-DACVAE-Japanese-32dim-Distilled-Decoder)、[Fast Decoder](https://huggingface.co/Aratako/Semantic-DACVAE-Japanese-32dim-Fast-Decoder) の利用条件を確認してください。声の登録には [WavLM](https://huggingface.co/microsoft/wavlm-base-plus-sv) と [AST](https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593) も使います。
