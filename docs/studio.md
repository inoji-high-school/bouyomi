# bouyomi studio で音声を作る

普段の一言やストリームには [通常の読み上げ](usage.md) を使います。Studio では [japanese-tts-asmr](../vendor/japanese-tts-asmr/SKILL.md) の制作ツールと speech.cpp を呼び出します。`studio batch` と `studio tts` は渡した条件を使います。普段の辞書・話者・演技設定を使う場合は、[通常の合成から Studio に渡す方法](radio.md#studio-で仕上げる)を参照してください。

## 準備する

- `tts` と `serve` は speech.cpp を使います。環境変数 `BOUYOMI_SPEECH`、`bin/haas/speech`、PATH 上の `speech` の順で選びます。[Mac での準備](development.md#読み間違いを調べる)を参照してください。
- `batch`、`audit`、`make-voice`、`assemble` は Node.js 24 以上を使います。npm パッケージの導入は不要です。ローカル合成と ASR（音声認識）には speech.cpp も必要です。モデル名を指定すると初回に取得することがあります。
- `./bouyomi studio --help` で一覧を表示できます。各コマンドの `--help` も使えます。以下はリポジトリのルートで実行します。自分で確認した JSON と新しい保存先を使ってください。同じ出力先を再利用すると、以前の結果が上書きされることがあります。

## 普段の辞書と登録声で生成から結合まで行う

speech.cpp、Node.js 24 以上、読みの照合用の Haas を用意します。既定の合成モデルは Irodori v5 PDD4 です。出力先には新しいフォルダを指定してください。出力には原稿とローカルの声ファイルのパスが残ります。

```sh
./bouyomi studio render --out-dir output/talk '今日は、ちょっと面白いことがあったんですよ。みなさんはどうですか？'
./bouyomi studio render --script examples/studio-mix.json --out-dir output/mix
```

- `--profile` を省くと既定の設定を使います。台本では行の指定、`defaults`、プロファイルの順に優先します。明示的なタグがある行には表情タグを追加しません。
- [台本例](../examples/studio-mix.json)の `continue_from` は最初の声を最後の区間にも引き継ぎます。`crossfade_ms` は直前の音声に重ねる長さです。同じ行に `gap_ms` は書けません。
- 息だけの区間には `nonverbal: true` を指定してください。認識器が言葉を拾った候補は不合格になります。息の自然さは試聴で判断してください。
- `render` は上流の batch と同じく、検査に合格した最初の候補を採用します。全区間の合格後に発話の高音を補正し、`selected/` の音声を結合します。候補と合否は `takes/`、編集用の設定は `timeline.json`、完成音声は `master.wav`、再生位置は `positions.json` です。声の類似度や語尾を比較して選ぶ場合は[通常の合成と --studio-master](radio.md#studio-で仕上げる)を使います。
- 同じ Mac で起動したサーバーには `--server "http://127.0.0.1:$PORT"` を渡します。サーバーに同名の声を `--add-voice` で登録してください。HTTP では声ファイルを送らず、台本でモデル名を省くとサーバーのモデルを使います。

[任意モデルの設定](radio.md#任意のモデルで合成する)を追加すると、`./bouyomi studio render --profile drama --out-dir output/drama-talk '今日は少し早く帰れました。'` のように指定できます。v4 と Drama ではローカル合成を使います。台本の `continue_from`、`voice_caption`、モデルの切り替えは使えません。Drama は `speed` にも非対応です。元の WAV は `takes/` に残し、結合用のコピーは 48 kHz にそろえます。`nonverbal` の区間では、無音の短縮と高音補正を省きます。

## 生成した候補を比べて仕上げる

```sh
./bouyomi studio batch examples/radio.json --out-dir output/radio-takes
./bouyomi studio audit output/radio-takes/candidates --asr haas-ja-v1.5
./bouyomi studio assemble examples/radio-timeline.json --out output/master.wav --timeline output/timeline.json
```

[合成例](../examples/radio.json)の `defaults` に共通条件、各行に個別の条件を書きます。`continue_from` で合格済みの任意の区間を参照できます。参照が12秒を超えた場合は、切り出す末尾に対応する `continuation_text` を指定するか、`continuation_max_sec` を調整します。

`candidates/` に各候補、`summary.json` に採否・乱数・試行回数が残ります。失敗した区間があれば、結合前に原因を確認してください。`--max-retries` は初回を含む試行回数です。原稿との照合を採否に使う場合は batch に `--asr haas-ja-v1.5` を付けます。

[結合例](../examples/radio-timeline.json)では2区間目を30ミリ秒重ね、音量を1 dB下げ、最後の区間の前に450ミリ秒の間を置きます。クリップのパスは JSON の場所からの相対パスです。出力のタイムラインには各区間の開始・終了時刻と全体のピークが入ります。

## 話者や演技を変える

```sh
./bouyomi --profile expressive 'あのね、[soft breathy chuckle]ちょっと聞いて。'
./bouyomi --profile soft 'ねえ、[soft inhale]まだ起きてる？'
./bouyomi --rf --voice-caption '落ち着いた低めの声' --profile radio --cfg-min-t-tag 0.6 --cfg-scale-tag 6 'こんばんは。'
./bouyomi studio make-voice --model irodori-tts-v5-pdd4 --out output/demo.voice.gguf ref.wav
```

参照には利用許可のある音声を使います。既存の声を Studio で使う場合、対応するモデルで作った声のファイルを JSON の `voice_file`、登録名を `voice` に指定します。HTTP の場合はサーバー側で `--add-voice` を使います。

息や笑いを検査するときは発話と区間を分け、JSON に `"nonverbal": true` と `"asr": "haas-ja-v1.5"` を設定します。認識器が言葉を拾った候補は不合格です。実際の発話の有無や自然さは聴いて確認してください。[息遣いの例](../vendor/japanese-tts-asmr/references/asmr.md)も参照できます。

```sh
./bouyomi studio audit output/breath.wav --nonverbal --asr haas-ja-v1.5
```

## 他のモデルを使う

```sh
./bouyomi studio tts irodori-tts-mf:q4_k --voice none --seed 31 -o output/v4.wav -- 'おはようございます。'
M="$HOME/Models/drama-3-japanese/Drama-35B-A3B-Japanese-v3-Q4_K.gguf"
./bouyomi studio tts "$M" --voice none --seed 42 -o output/drama.wav -- '[穏やかな成人女性の声。][囁き]今日もお疲れさま。'
```

[Drama-3-Japanese の手順](../vendor/japanese-tts-asmr/references/drama3ja.md)に沿って GGUF と同名の `.gguf.json` を並べてください。組み込み名 `drama-3` は別のモデルです。モデル本体は同梱していません。[日本語タグ](../vendor/japanese-tts-asmr/references/drama3ja-tags.md)を使います。モデルごとの利用条件を確認してください。

## ローカル HTTP で合成する

```sh
./bouyomi studio serve irodori-tts-v5-pdd4 --host 127.0.0.1 --port 0
```

表示された URL のポート番号を使って別のターミナルから実行します。URL には `/v1` を含めません。[HTTP 用の例](../examples/radio-http.json)ではモデル名を省いて、サーバーが読み込んだモデルを使います。

```sh
./bouyomi studio batch examples/radio-http.json --server "http://127.0.0.1:$PORT" --out-dir output/http-takes
```

終了時はサーバーを起動したターミナルで Ctrl+C を押します。外部サーバーを指定すると原稿と引き継ぎ音声が送信されます。非公開の素材はローカルで扱ってください。

## 同梱元

[shino369/japanese-tts-asmr の 46c1167](https://github.com/shino369/japanese-tts-asmr/tree/46c116756d04e2525079e5cc15556b9484f1edb8) から SKILL.md、参考資料、実行用スクリプト、例、[MIT ライセンス](../vendor/japanese-tts-asmr/LICENSE)を収録しています。エージェントへの自動登録やグローバル設定の変更は行いません。
