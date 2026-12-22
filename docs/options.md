# 目的別に選ぶ bouyomi のオプション

[資料一覧](README.md) · [読み上げの詳しい設定](usage.md) · [声ができる仕組み](how-it-works.md)

`bouyomi 'こんにちは。'` で MP3 を保存します。文章の前にオプションを足すと、声や話速、保存形式を変えられます。

| 目的 | 参照先 |
| --- | --- |
| 読み上げる | [話速と生成時間](#話す速さとできあがるまでの時間) · [声の切り替え](#声を登録する切り替える) · [台本と保存先](#台本を読む保存する) |
| 聞こえ方を調整する | [読み方と表情](#読み方や表情を変える) · [間と雑音](#間や雑音を整える) · [録音との比較](#モデルを選ぶ録音と比べる) |
| アプリで使う | [逐次出力・常駐・並列処理](#返答を順に再生するcpu-の使い方を調整する) |

## 話す速さと、できあがるまでの時間

「ゆっくり話してほしい」なら `--speed` を使います。「返事を早く受け取りたい」なら合成方法を選びます。このふたつは組み合わせられます。

```sh
bouyomi --speed 0.85 'ゆっくり、お話しします。'
bouyomi --turbo --speed 0.85 'すぐに作って、ゆっくり読みます。'
```

| ファイルに保存するとき | こんなときに | 音の特徴を作る計算 | 波形に戻すデコーダー | 間や語尾の処理 |
| --- | --- | --- | --- | --- |
| 指定なし、または `--balanced` | 普段の会話やお知らせ | PDD 4、8ビット | fast-24k | 短い雑音と高音・語尾の震えを補正 |
| `--full` | 長い間を見直したい | PDD 4、32ビット | fast-24k | 条件に合う文で別の読みを試し、高音を補正 |
| `--fast` | 高音の補正だけ残したい | PDD 4、8ビット | fast-24k | 間の再合成を省き、高音を補正 |
| `--turbo` | 短い返事を急いで作りたい | PDD 2、8ビット | fast-24k | 高音補正と読み直しを省略 |

`--turbo` と `--pdd 2` は初めて使うときに PDD 2（約1.76 GB）を自動取得します。`--turbo --pdd 4` はセットアップ済みの PDD 4 と fast-24k で読み上げます。[MF を含む取得量とオフラインでの準備](setup.md#使い方ごとのダウンロード量)

標準の話速は0.95倍です。同じ文でも計算方法によって抑揚や音色が変わります。[同じ条件で聴き比べる例](how-it-works.md#同じ一文で違いを聴く)もあります。

声・辞書・話速・保存先だけを変えても、ファイル出力には balanced が適用されます。

<details>
<summary>ほかの指定を加えたときの balanced の扱い</summary>

モデルや演技を指定すると、その設定を優先します。たとえば `--pdd 4` を単独で付けると、同じ4ステップでも32ビット計算に変わります。

- `--balanced` と `--full` は同時に指定できません。4種類のうち一つを選んでください。
- `--balanced` では `--decoder fast-24k`（既定）と `--decoder dena-768`（従来版）を選べます。
- `--balanced` は `--decoder dena-384`、`--pdd`、`--mode bright`、`--continue-lines`、ストリーム出力などと併用できません。
- `--mf`、`--style`、`--scope`、`--instructions`、`--phrasing`、`--mode bright`、`--check-reading`、間の自動調整の明示指定などでは、暗黙の balanced は適用されません。`--profile` に `--style`、`--scope`、`--instructions` を重ねる場合は balanced を維持します。

</details>

## 声を登録する・切り替える

| コマンド | できること |
| --- | --- |
| `./setup.sh` | 初回に `recordings/default/` の音源を取り込む |
| `bouyomi setup --voice demo` | `recordings/demo/` から声を追加。登録済みの声は上書きしない |
| `bouyomi --list-voices` | 登録名を確認する |
| `bouyomi --voice demo 'おはよう。'` | 今回だけ声を替える |
| `bouyomi set-default demo` | 次回から使う声を替える |
| `bouyomi setup --check` | 環境を変更せず、必要なツールやビルドの要否を確認する |
| `bouyomi setup --dev` | テストや詳しい調整に必要なパッケージを用意する |
| `bouyomi update` | main のコードと環境を更新する。開発用は `bouyomi update --dev` |
| `-h`、`--help` | コマンドの使い方を表示する |

詳しくは[セットアップ](setup.md)と[声の登録](training.md)へ。

## 台本を読む・保存する

```sh
bouyomi -f examples/coffee.txt -o coffee.wav
```

| 指定 | 使い方 |
| --- | --- |
| `-f`、`--file` | UTF-8 の台本を読む。`-f -` は標準入力 |
| `-o`、`--output` | 保存先を未使用のファイル名で指定。末尾は `.wav` か `.mp3` |
| `--format wav` | ファイル名を自動で付けて WAV に保存。既定は `mp3` |
| `--play` | 保存後に再生する |

## 読み方や表情を変える

| 指定 | 使い方 |
| --- | --- |
| `--print-reading` | 辞書を適用した文章だけを表示する |
| `--dictionary words.json`、`--no-dictionary` | [単語の読み](usage.md#単語の読みを指定する)を追加するか、辞書を使わずに読む |
| `--check-reading` | [Whisper の準備](development.md#読み間違いを調べる)後、生成音声を文字に戻して比べ、不一致の区間を一度読み直す |
| `--speed 1.05` | 数字が大きいほど速く話す |
| `--mode` | 弾む `bright`、戸惑う `animated`、落ち着いた `calm`、ゆったりした `gentle`。登録した声で gentle を使うには [声ごとの設定](usage.md#ゆったりした会話を読む)が必要 |
| `--studio-dir DIR` | [候補と編集用のタイムライン](radio.md)を新規保存 |
| `--studio-master` | `--studio-dir` に採用音声を結合した master.wav と再生位置を保存。Node.js 24 以上が必要 |
| `--candidates N` | 通常のファイル合成で区間ごとに1〜8候補を比較 |
| `--profile` | [独自プロファイル](radio.md) または  [standard・radio・expressive・soft・asmr](usage.md#既定の話し方を選ぶ)。速度の既定は0.95倍。`--mode`、`--steady`、`--auto-pauses` と併用不可 |
| `--rf` | Irodori v5 RF でファイルに合成。PDD・MF・balanced・高速化・常駐・ストリームと併用不可 |
| `--voice-caption '落ち着いた低めの声'` | PDD または RF で声質を指定。登録済みの既定の声を使わない。`--voice` と併用不可 |
| `--cfg-scale-tag`、`--cfg-scale-speaker`、`--cfg-scale-instructions`、`--cfg-scale-text`、`--cfg-scale-voice-caption` | RF でタグ、登録した声、演技指示、文章、声質の説明に対する誘導の強さを指定 |
| `--cfg-min-t`、`--cfg-max-t`、`--cfg-min-t-tag`、`--cfg-min-t-instructions`、`--cfg-min-t-voice-caption` | RF の誘導を適用する時間範囲。モデル内部の時刻で0〜1。再生位置の秒数とは別 |
| `--cfg-guidance-mode` | RF の誘導の計算方法。`independent` または `alternating` |
| `--speaker-kv-scale`、`--speaker-kv-min-t`、`--speaker-kv-max-layers` | RF で登録した声の情報にかける倍率、開始時刻、適用する層数の上限 |
| `--audit-takes` | 保存前に各区間の音を検査。ストリーム、turbo、録音との比較、部分読み直し、steady、polish、smooth と併用不可 |
| `--scope whisper` | 分割後の各区間を範囲タグで囲む。複数指定可。[タグと使用例](usage.md#声の表情を変える) |
| `--instructions '低めの地声で話す。'` | 全区間の話し方を指定。`--steady`、`--mode gentle`、`--mode bright` と併用不可 |
| `--style 'cheerful, gentle'` | 英語のタグで話し方を指定。`--mode` とどちらか一つ |
| `--seed 75275` | 音の変化を決める乱数の出発点を固定して比べる |
| `--phrasing reading.json` | [区間ごとに間や速さを指定](usage.md#区間ごとに話し方と速さを変える)。`--seed` と併用不可 |
| `--continue-lines` | [前の区間の読みと音声を引き継ぐ](usage.md#前の台詞を引き継ぐ)。32ビットの PDD 4 または RF |

## 間や雑音を整える

| 指定 | 何が変わるか |
| --- | --- |
| `--repair-pauses` | 間や語尾の短い音を周囲の静かな音で補う。balanced に含まれる |
| `--auto-pauses`、`--no-auto-pauses` | 30〜49文字の文で長い間を検出したとき、別の読みと比べるかを選ぶ。通常の読み方と gentle が対象 |
| `--reduce-hiss` | [発話の合間の「シャー」という高い雑音を弱める](usage.md#持続するシャーという音を抑える) |
| `--steady` | 抑揚を抑えた柔らかい声で読む。MF の8ステップ固定 |
| `--retake` | 震える短い部分だけ最大3回読み直す |
| `--smooth` | 語尾や間を残して細かな揺れを抑える |
| `--polish` | 通し音声を調整して比較する。比較用の録音と WavLM が必要 |

## モデルを選ぶ・録音と比べる

| 指定 | 使い方 |
| --- | --- |
| `--pdd 2`、`--pdd 4` | 音の特徴を作るステップ数を選ぶ。`--turbo --pdd 4` なら fast-24k のまま4ステップにできる |
| `--decoder dena-768`、`--decoder dena-384`、[`--decoder fast-24k`](usage.md#fast-decoder-を試す) | 波形に戻す部分を選ぶ。PDD の既定は `fast-24k`。balanced は `dena-768` も選択可。turbo は固定 |
| `--mf`、`--mf-steps 4` | 部分読み直しに対応する MF を選ぶ。通常は6ステップ。[読み方](usage.md#標準ボイスで読み上げる)に応じて `--mf-steps 4` または `--mf-steps 6` を `--mf` に追加 |
| `--match`、`--no-match` | MF で[録音との照合](usage.md#録音と比較して読み上げる場合)を必須にするか、省く |
| `--focus focus.json` | `--match` で比べる区間を絞る |
| `--reference-dir` | `--match`、`--polish`、`--score` に使う録音フォルダを指定 |
| `--score sample.wav` | 保存した音声と比較用録音の声の近さを数値で確認する |

## 返答を順に再生する・CPU の使い方を調整する

[逐次出力の実例](usage.md#起動したまま1行ずつ受け取る) · [中断と再開](usage.md#途中で止めて再開する) · [常駐の仕組み](resident.md)

| 指定 | 使い方 |
| --- | --- |
| `--resident` | 合成器をメモリに残して次回も使う。`bouyomi resident on` は turbo の自動常駐、`status` で確認、`off` で停止 |
| `--threads 4` | 合成に使う CPU スレッド数を指定する |
| `--parallel 2` | 常駐しない turbo のファイル出力で複数行を並行して読む。1〜256 かつスレッド数以下 |
| `--stream` | 標準入力を1行ずつ読み、48 kHz モノラルの PCM16（ヘッダーなしの音声）を順に返す |
| `--stream-first`、`--stream-sentences` | 引用の外の句点でも区切る。最初だけ区切るか、毎回区切るかを選ぶ |
| `--stream-chunks` | turbo で区間の合成が終わる前から音声を返す |
| `--stream-progress` | 出力位置と乱数を標準エラーに通知する |

ストリーム出力は標準精度（32ビット）、`--fast`、`--turbo` から選びます。話速は0.95倍固定です。`--speed` と `--balanced` は指定できません。
