# ラジオ音源の話し方を普段の読み上げに使う

手元の録音から、声の高さ、声の上下幅、発話を5等分したときの高さと語尾、話速、間の長さと割合を測ります。事前に[登録した声](training.md)と組み合わせます。モデルの追加学習はありません。

## 録音を測る

本人の同意がある音源を使ってください。できるだけ音楽・ゲストの声・重なった発話が少ない録音を選びます。以下は登録した声の ID が `default` の場合です。音声の書き起こしには [Haas](development.md#読み間違いを調べる)、話者の照合には比較用の WAV と [WavLM](https://huggingface.co/microsoft/wavlm-base-plus-sv) を用意します。

```sh
./bouyomi analyze-radio recordings/default/program.wav \
  --references output/default/references/select -o output/show.json
```

- 音源1本、または WAV・FLAC のフォルダを渡せます。最大10秒ごとに、可能なら間で区切ります。比較用 WAV は48 kHzモノラルです。`--references` は先頭と末尾の各最大3秒の類似度がともに0.82以上の区間を採用します。話者の完全な分離はできません。一人で話す部分を選別済みなら省略できます。
- すでに短く切り出した48 kHzモノラルの録音と読みがあれば、JSONL も使えます。1行の例は `{"path":"clips/1.flac","reading_text":"きょうははれですか","question":true}` です。相対パスは JSONL の場所から指定します。読みを渡せば Haas は不要です。`split` があれば `train`、`status` があれば `adopted` だけが対象です。
- [Praat / Parselmouth](https://parselmouth.readthedocs.io/en/stable/api_reference.html) で基本周波数を測ります。話速は読みの小書き仮名を考慮し、180ミリ秒以上の内部の間を除いた毎秒のモーラ数で近似します。3区間以上で全体の中央値を保存し、質問、抑揚の小さい下位3分の1、大きい上位3分の1は各5件以上あると個別に保存します。「ね」「です」「ですよ」「ました」「ます」「けど」で終わる録音が各5件以上あれば、語尾別にも集計します。集計ファイルは録音や原稿を含みません。既存のファイルは上書きしません。
- 任意の `--events` は [AST](https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593) の Breathing、Sigh、Gasp の最大スコアの90パーセンタイルを保存します。長い文の次に息を入れるかを決める目安です。息の位置や回数までは特定できません。開発用の依存とモデルのローカルキャッシュが必要です。初回だけ次のコマンドでモデルを用意できます。

```sh
.venv/bin/python -c 'from huggingface_hub import snapshot_download; snapshot_download("MIT/ast-finetuned-audioset-10-10-0.4593", revision="f826b80d28226b62986cc218e5cec390b1096902", allow_patterns=["config.json","preprocessor_config.json","model.safetensors"])'
```

## 毎回の読み上げに使う

次の例は `config/local.toml` に保存します。設定内の相対パスは TOML ファイルの場所から解決します。測定結果や比較用の録音は非公開で管理してください。

```toml
profile = "show"

[profiles.show]
base = "radio"
model = "auto"
voice = "default"
measurements = "../output/show.json"
references = "../output/default/references/select"
candidates = 3
verify_reading = true
events = true
```

```sh
./bouyomi '昨日の帰りに、小さな本屋さんを見つけました。最近、どんな本を読みましたか？'
./bouyomi --profile radio '同じ声でいつものラジオ風に。'
./bouyomi --profile asmr 'そろそろ、休みましょうか。'
```

- `base` は radio、soft、expressive、asmr から選び、`instructions`、`style`、`scopes`、`speed` を上書きできます。`--speed` または設定の `speed` を指定すると速さを固定します。手動の区間指定を優先するには `--profile show --phrasing ...` を使います。
- `measurements` がある通常のファイル合成では文を区切り、語句・疑問符・直前の文をもとに、話す調子と間を決めます。通常の文では、同じ語尾の集計があれば、その高さの推移に近い候補を優先します。区間をつなぐ際は、前後の音声にある静かな部分を測り、間が足りない分だけ無音を足します。測定付きの通常合成では、区間の両端を切らずに残します。手動の `--phrasing` では指定した秒数をそのまま足します。笑いやためらい、吐息を指示するタグは `events = false` で止められます。指示した音が必ず出るわけではありません。
- `candidates` は1〜8（既定1）です。増やすと合成にも時間がかかります。候補ごとに乱数を変え、実測した話速を次の候補に反映します。波形検査の結果と読みの一致を優先し、韻律の差や声の類似度を比べます。v4 で読みを照合するときは、最後の単語の後に間を置いて再び声が入る候補も避けます。検査に通る候補がなければ警告のある候補を採用する場合があります。`verify_reading` を省くと Haas による照合を、`references` を省くと WavLM による比較を省きます。1秒未満の候補がある区間では全候補で声の比較を外します。採点は自然さの目安です。
- `model = "auto"` の測定付きプロファイルは通常 balanced、ストリームでは turbo、RF 専用の誘導を指定すると RF を選びます。balanced、full、mf、rf、turbo も指定できます。明示した合成オプションが優先です。turbo とストリームは声・基本の演技設定を使い、区間ごとの自動演出と候補比較は省きます。

通常の `--balanced` では PDD 4 と `fast-24k` を使います。24 kHz で生成し、48 kHz に変換した波形から間の短い雑音を補正して各候補を採点します。`--balanced --decoder dena-768` では合成器側で補正します。どちらも録音に合わせた無音の短縮とは独立しています。Studio の `render`、v4、Drama は別の合成器を使います。

## 録音に合わせて長い無音を短くする

`measurements` があるプロファイルで `compact_pauses = true` を指定します。既定では無効です。発話中の間が録音の中央値を超えた場合、振幅が 0.001 未満の静かな部分だけを短くします。声の速度や音程は変えません。息や背景音があると間が長めに残ります。測定した間がない場合と `--phrasing` を使う場合は短縮しません。

`--studio-dir` の各候補 WAV は調整前の音声です。`takes.json` の `pause_removed_ms` は候補ごとの短縮量です。採用後の音声は `selected-*.wav` で確認できます。

## Studio で仕上げる

通常の候補選びから結合まで一度に行うには、Node.js 24 以上を用意し、次のように指定します。

```sh
./bouyomi --studio-dir output/show-production --studio-master -o output/show-regular.wav '今朝はちょっと早く起きました。みなさんはどうですか？'
```

通常の WAV に加え、指定フォルダに Studio が採用区間を結合した `master.wav` と、各区間の時刻を記録した `positions.json` を保存します。Studio の音声には通常出力の全体補正や末尾の余白は入りません。

結合前に音量や間を編集する場合は、次の手順で `timeline.json` を編集してから結合します。

```sh
./bouyomi --studio-dir output/show-takes --candidates 3 -o output/show.wav '今日は少し早く着きました。コーヒーでも飲みませんか？'
./bouyomi studio assemble output/show-takes/timeline.json --out output/master.wav
```

新しいフォルダに候補の WAV、採点結果 `takes.json`、区間の最終音声 `selected-*.wav`、[Studio](studio.md) 用の `timeline.json` が残ります。採点は区間の読み直しや全体の仕上げ前に行います。Studio で結合した音は末尾の余白や全体の補正で通常出力と異なることがあります。

## 任意のモデルで合成する

Irodori v4 と Drama は任意です。次の設定を同じファイルに追加し、`--profile classic` または `--profile drama` で選びます。通常のセットアップでは取得しません。

```toml
[profiles.classic]
base = "radio"
model = "v4"
# voice_file = "../voices/default.gguf"
# measurements = "../output/show.json"
# compact_pauses = true
# verify_reading = true
# candidates = 3

[profiles.drama]
base = "radio"
model = "drama"
# voice_file = "../output/drama.voice.gguf"
# measurements = "../output/show.json"
# compact_pauses = true
gguf = "~/Models/drama-3-japanese/Drama-35B-A3B-Japanese-v3-Q4_K.gguf"
```

両方とも [speech.cpp の準備](studio.md) が必要です。v4 は `gguf` を省くと初回利用時に `irodori-tts-mf:q4_k` を使います。登録した v5 の声は自動で渡しません。モデル対応の声を `voice_file` で明示してください。v4 は絵文字、Drama は日本語タグに変換できる演技だけを渡します。Drama は速度指定に非対応で、声ファイルがない場合だけ日本語の演技指示を先頭に添えます。候補ごとにモデルを読み込むため、大きなモデルでは待ち時間が長くなります。



録音から作った Irodori の声は v4.1 と v5 で共有できます。特定のモデル専用に学習した埋め込みは対象外です。v4 では短い挨拶を単独で読むと繰り返すことがあるため、同じ行の次の文と読点でつなぎます。区切りを残すには改行してください。

Drama 用の声は、使用許可のある録音と、その録音どおりの書き起こしから別に作ります。声を作ったら上の `voice_file` のコメントを外します。間も調整する場合は `measurements` と `compact_pauses` を有効にしてください。

```sh
M="$HOME/Models/drama-3-japanese/Drama-35B-A3B-Japanese-v3-Q4_K.gguf"
./bouyomi studio make-voice --model "$M" --out output/drama.voice.gguf --transcript '録音で実際に話した内容' reference.wav
./bouyomi --profile drama '今日は少し早く帰れました。'
```

Drama は通常の文章分割を使い、大きなモデルを文ごとに読み込む回数を抑えます。音声ファイルを指定した場合、声質の指示文は付けません。演技には対応するインラインタグを使います。v4 と Drama のプロファイルに別エンジンのオプションを重ねるとエラーになります。
