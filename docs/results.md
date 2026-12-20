# irodori-cpu と bouyomi の読み上げ時間

[資料一覧](README.md) · [機能の比較](../README.md#irodori-cpu-との違い) · [Fast Decoder の使い方](usage.md#fast-decoder-を試す)

## balanced で間の短い雑音を直して保存する時間

2026年12月20日、Apple M5 の Mac（macOS 27.0.1）で「こんにちは。今日は、どんな一日でしたか。」を読み上げました。[Issue #8](https://github.com/inoji-high-school/bouyomi/issues/8) で `--balanced` の既定を fast-24k に替えました。従来の設定も `--balanced --decoder dena-768` で使えます。

| デコーダー | 間の直し方 | 起動から WAV 保存後の終了まで（ミリ秒、各6回の中央値と最小〜最大） |
| --- | --- | ---: |
| fast-24k | bouyomi が同じ行の静かな波形を重ねる | 849（732〜907） |
| dena-768 | irodori-cpu が該当箇所を再デコードする | 902（724〜957） |

中央値の差は53ミリ秒でした。どちらも試行ごとのばらつきのほうが大きく、この一文で安定した短縮は確認できません。別に fast-24k を1回 `cProfile` で調べると、Python 内の701ミリ秒のうち、worker への合成依頼から応答までが563ミリ秒、高音・語尾の補正が94ミリ秒でした。

- 同梱の irodori-cpu v0.2.1 を `./build.sh --build-only` で Release ビルドしました。声は未登録、公開 PDD 4（Q8_0）、int8、8スレッド、話速0.95倍、乱数75275です。モデルは取得済みで、常駐は使いません。ほかのアプリも動いていました。
- 各1回慣らし、組ごとに先に実行するデコーダーを入れ替えました。毎回別のファイルに保存し、プロセスの起動直前から終了までを `time.perf_counter()` で測りました。波形の検査は計測後です。
- 全試行で48 kHz、モノラル、16ビット、3.64秒の WAV を保存できました。同じデコーダーの音声データは毎回一致しました。デコーダー指定を省いた場合も fast-24k 指定時と一致しました。
- dena-768 は[変更前の 0000aba](https://github.com/inoji-high-school/bouyomi/commit/0000aba547611b050f99ced00ef3761561309a5a) の balanced と比べました。上の一文と「こんにちは。」「次の駅です。」を改行でつないだ原稿で、それぞれ WAV 全体が一致しました。

### 静かな区間に加えた試験音の変化

公開モデルで8種類の文を乱数や話し方の指示を変えて延べ428行合成しました。自然に生じた反跳音で修正条件に合う例はありませんでした。そこで、上の一文の fast-24k 出力に、反跳音を模した正弦波を加えました。保存音量の調整と高音補正を行う前の波形です。

| 試験条件 | 修正前 | 修正後 |
| --- | ---: | ---: |
| 800〜835ミリ秒のピーク（5ミリ秒ごとの平均二乗を dBFS に換算した最大値） | −36.99 dBFS | −101.85 dBFS |

試験音は800ミリ秒から15ミリ秒間、1 kHz、振幅0.02です。[上流の検出条件](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/src/synthesizer.cpp)に沿って、発声が続く場合や借りる区間が静かでない場合は修正を見送ります。波形を重ねた後もピークが10 dB 以上下がることを確かめてから差し替えます。今回、795〜840ミリ秒の外側は全サンプルが一致しました。試験音を加えない元の行も全サンプルが一致しました。

[測定スクリプト](../bench/measure_repair.py)は、未使用の出力先に各試行の WAV と試験音の修正前後（`before.wav`、`after.wav`）を保存します。生成音声は Git に含めません。

```bash
.venv/bin/python bench/measure_repair.py build/repair-check
```

自然発生した反跳音の除去率と発声の誤検出率は、正解を付けた音声がないため未測定です。VM の本番の声を使った速度と聴感は Muse が確認します。

## Fast Decoder で一文を保存する時間（既定の切り替え前）

この節は [e90d186](https://github.com/inoji-high-school/bouyomi/tree/e90d186) 時点の設定です。従来のデコーダーを再現する場合は、この版を使ってください。

2026年12月20日、Apple M5 の Mac で「こんにちは。今日は、どんな一日でしたか。」を読み上げました。比較するデコーダーだけを変えるため、bouyomi では `--fast --pdd 2` または `--fast --pdd 4` を指定しました。

起動から WAV の保存を終えて終了するまでの実時間です。単位はミリ秒で、各6回の中央値（最小値〜最大値）を示します。

| bouyomi（irodori-cpu v0.2.1） | `--fast` と従来のデコーダー | `--fast --decoder fast-24k` | 参考・普段の設定 |
| --- | ---: | ---: | ---: |
| PDD 2 | w384 454（418〜576） | 412（396〜436） | `--turbo` 345（331〜376） |
| PDD 4 | w768 510（507〜592） | 464（456〜470） | `--balanced` 483（475〜488） |

`--turbo` と `--balanced` は重みの保持や補正も違います。[設定の違い](options.md)を含む待ち時間として見てください。

| 同梱パッチ適用後の `say` | v0.2.0 従来 | v0.2.1 従来 | v0.2.1 Fast Decoder |
| --- | ---: | ---: | ---: |
| PDD 2・従来は w384 | 262（239〜296） | 249（238〜304） | 236（217〜257） |
| PDD 4・従来は w768 | 342（341〜370） | 344（337〜350） | 290（287〜306） |

この一文では PDD 4 で Fast Decoder を使うと、bouyomi の保存までの中央値が46ミリ秒短くなりました。v0.2.1 の `say` が報告した波形生成時間の中央値は63ミリ秒から11ミリ秒になりました。音の特徴を作るサンプリングには両方とも約181ミリ秒かかっています。

PDD 2 では w384 と Fast Decoder の測定範囲が重なり、安定して速くなるとは言えません。bouyomi で最も早く保存できたのは `--turbo` でした。

音声の長さは `say` が3.88秒、bouyomi が3.64秒でした。全試行で WAV のサンプリングレートと音声データを確認しました。同じ設定で繰り返した音声は一致し、従来のデコーダーを使った `say` は両モデルとも v0.2.0 と v0.2.1 で音声データが一致しました。

### 告知の約2.2倍は何を比べた数字か

[Issue #6](https://github.com/inoji-high-school/bouyomi/issues/6) が引用した[告知](https://x.com/gyakuse/status/2134521095617491028)の倍率と一致するのは、[上流の速度表](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/README.md#精度と速度)の PDD 2 で `original` を `fast-24k` に替えた場合です。AWS c8a.xlarge（AMD EPYC 9R45）で、同じ声の20文（144.6秒分）を Q8_0・int8 の worker に送り、モデル読み込みを除いて3回測った中央値です。

- 4スレッドでは1秒あたりに作れる音声が29.1秒から65.1秒になり、約2.2倍です。同条件の w384 は62.0秒です。
- Muse を想定した2スレッド・CPU 上限150%では12.2秒から29.1秒で約2.4倍です。w384 は27.2秒です。[上流の説明](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/accuracy.md#fast-decoder-の速度と聞き取りの誤り)では、最初の音が届くまでの時間は w384 のほうが短くなっています。

### モデルと出力の互換性

- [v0.2.1 の差分](https://github.com/nyosegawa/irodori-cpu/compare/v0.2.0...v0.2.1)で Fast Decoder の処理と重みの取得が加わりました。PDD 2 と PDD 4 の量子化済み GGUF（Q8_0）はそのまま使えます。手元で変換した PDD と外部の w384、w768 でも従来の `say` が動き、同じ PDD に Fast Decoder を組み合わせても生成できました。
- `fast-24k` は w384、w768 と切り替えて使います。波形に戻す処理が異なり、DeNA のデコーダー用 GGUF は Fast Decoder の重みとして流用できません。初回は[公式の取得処理](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/tools/models.cpp#L165-L207)が約37 MB を検証して `fast-24k.gguf` に変換します。[Fast Decoder 自体は常に f32](https://github.com/nyosegawa/irodori-cpu/blob/v0.2.1/docs/options.md#音声を作る-decoder-を選ぶ)です。
- [リリースノート](https://github.com/nyosegawa/irodori-cpu/releases/tag/v0.2.1)どおり、Fast Decoder の `say` は24 kHz、worker を使う bouyomi は48 kHz でした。従来の出力はどちらも48 kHz です。MF でも `--mf --no-match --decoder fast-24k` で生成できました。

PDD 2 では常駐 worker の再利用と w384 への切り替えも確認しました。各デコーダーの音声データは常駐なしの同じ設定と一致しました。別途、Mac で合成した音声を `voice --next` で一括登録し、その GGUF を使って Fast Decoder で生成できました。

### 今回の測定条件と再現手順

- macOS 27.0.1、Release ビルド、計測時の声は未登録。公開 Q8_0、int8 指定、8スレッド、話速0.95倍、乱数75275。同梱した [v0.2.1](../vendor/irodori-cpu-0.2.1.tar.gz) と旧版はそれぞれ現行の [build.sh](../build.sh) と [34c0a3c](https://github.com/inoji-high-school/bouyomi/tree/34c0a3c) のビルド手順で作りました（どちらも `./build.sh --build-only`）。
- 表の行ごとに3コマンドを各1回慣らし、全6通りの順番で実行。毎回別の出力先で、Python の `time.perf_counter()` を使ってプロセス起動直前から終了までを測りました。対象モデルは取得済みです。ほかのアプリも動作し、PDD 2 の測定中は PDD 4 の取得が並行していました。
- 本番の声での速度、声の似かた、自然さは未測定です。本番の声ファイルは VM にだけあり、Muse が確認します。常駐時の速度と長文の生成時間も、今回は一文ごとの起動と保存を比べたため未測定です。

```bash
tmp=$(mktemp -d)
text='こんにちは。今日は、どんな一日でしたか。'
common=(--speed 0.95 --threads 8 --seed 75275)
model=$(bin/irodori-cpu pull irodori-tts-v5-pdd2)
bin/irodori-cpu pull fast-24k
say=(say "$model" --voice none --precision int8 --text "$text" "${common[@]}")
time bin/irodori-cpu "${say[@]}" --codec-decoder w384-48k -o "$tmp/old.wav"
time bin/irodori-cpu "${say[@]}" --codec-decoder fast-24k -o "$tmp/new.wav"
time ./bouyomi --fast --pdd 2 --decoder dena-384 "${common[@]}" "$text" -o "$tmp/dena.wav"
time ./bouyomi --fast --pdd 2 --decoder fast-24k "${common[@]}" "$text" -o "$tmp/fast.wav"
time ./bouyomi --turbo "${common[@]}" "$text" -o "$tmp/turbo.wav"
```

PDD 4 では `pdd2` を `pdd4`、`--pdd 2` を `--pdd 4`、幅384を768、`--turbo` を `--balanced` に替えます。旧版の比較では従来の `say` と同じ引数で実行ファイルだけを替えます。

## 過去の測定（v0.2.0）

以下の測定と再現手順は [v0.2.0 同梱時の bouyomi](https://github.com/inoji-high-school/bouyomi/tree/34c0a3c) が対象です。

Apple M5 の Mac で「こんにちは。今日は、どんな一日でしたか。」を WAV に保存しました。この一文では、どちらの設定でも irodori-cpu 単体が先に保存を終えました。

### 起動から WAV の保存まで

単位はミリ秒（1,000ミリ秒で1秒）です。各6回の中央値と、かっこ内に最小値〜最大値を示します。

| 合成の設定 | irodori-cpu v0.2.0 の `say` | bouyomi 同梱の合成器の `say` | `bouyomi` コマンド |
| --- | ---: | ---: | ---: |
| PDD 4・w768 | 412（405〜427） | 410（394〜421） | `--balanced` 565（557〜643） |
| PDD 2・w384 | 315（305〜325） | 265（262〜277） | `--turbo` 368（367〜386） |

- **合成器だけを比べる場合**は、2つの `say` 列を見ます。同じ引数で [パッチ](how-it-works.md#パッチで何を変えているの)適用後の時間は PDD 2 で約50ミリ秒短くなりました。PDD 4 の差はばらつきの範囲です。
- **普段の待ち時間**は右端です。Python の起動、辞書の適用、保存処理を含みます。`--balanced` では短い雑音や高音の震えも補正します。

生成した音声は両方の `say` が3.88秒、`bouyomi` が3.64秒でした。各列で同じ設定を繰り返した音声データは一致しましたが、列をまたぐと波形は異なりました。声の似かたや自然さは評価していません。

### 測定条件

| 項目 | 条件 |
| --- | --- |
| 合成器 | [同梱ソース](https://github.com/inoji-high-school/bouyomi/blob/34c0a3c/vendor/irodori-cpu-0.2.0.tar.gz)をそのままビルドしたものと [build.sh](https://github.com/inoji-high-school/bouyomi/blob/34c0a3c/build.sh) でビルドしたもの。両方とも Release |
| モデルと声 | 取得済みの Q8_0、声は未登録 |
| 共通設定 | 8ビット計算、8スレッド、話速0.95倍、乱数75275 |
| 試行順 | 設定ごとに3コマンドを各1回慣らし、全6通りの順番で1回ずつ実行 |
| 計測範囲 | 毎回新しいプロセスと保存先を使い、起動直前から終了までを Python の `time.perf_counter()` で測定 |
| 対象外 | ダウンロード、常駐時の待ち時間、長文、Muse 上での速度 |

### 手元で試す

セットアップ済みで声を登録していない環境を使います。次の例では CMake で無改造の合成器を一時フォルダに作ります。モデルが手元になければ `pull` が取得するので、計測は取得後に始めます。

<details>
<summary>Bash で3コマンドを各1回ずつ測る</summary>

```bash
tmp=$(mktemp -d)
tar -xzf vendor/irodori-cpu-0.2.0.tar.gz -C "$tmp"
uvx --from cmake==4.5.1 cmake -S "$tmp/irodori-cpu-0.2.0" -B "$tmp/build" -DCMAKE_BUILD_TYPE=Release
uvx --from cmake==4.5.1 cmake --build "$tmp/build" -j 4 --target irodori-cpu

text='こんにちは。今日は、どんな一日でしたか。'
model=$(bin/irodori-cpu pull irodori-tts-v5-pdd4)
common=(--speed 0.95 --threads 8 --seed 75275)
say=(say "$model" --text "$text" --codec-decoder w768-48k --precision int8 --voice none)

time "$tmp/build/irodori-cpu" "${say[@]}" "${common[@]}" -o "$tmp/base.wav"
time bin/irodori-cpu "${say[@]}" "${common[@]}" -o "$tmp/patched.wav"
time ./bouyomi --balanced "${common[@]}" "$text" -o "$tmp/balanced.wav"
```

PDD 2 で試す場合は、モデル名の `pdd4` を `pdd2`、`w768-48k` を `w384-48k`、`--balanced` を `--turbo` に替え、出力先も変えます。上の例は各1回です。繰り返し測る場合は `time` の実時間を記録します。

</details>
