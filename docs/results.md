# irodori-cpu と bouyomi の読み上げ時間

Apple M5 の Mac で「こんにちは。今日は、どんな一日でしたか。」を WAV に保存しました。**短文を1回ずつコマンドで読む場合、どちらの設定でも irodori-cpu 単体が先に保存を終えました。** [声の登録や辞書、補正の違い](../README.md#irodori-cpu-との違い)も選ぶ目安になります。

## 起動から WAV の保存まで

各6回の中央値です。かっこ内は最小値〜最大値で、単位はミリ秒です。1,000ミリ秒が1秒です。

| 合成の設定 | irodori-cpu v0.2.0 の `say` | bouyomi 同梱の合成器の `say` | `bouyomi` コマンド |
| --- | ---: | ---: | ---: |
| PDD 4・w768 | 412（405〜427） | 410（394〜421） | `--balanced` 565（557〜643） |
| PDD 2・w384 | 315（305〜325） | 265（262〜277） | `--turbo` 368（367〜386） |

- **合成器の差**は左の数値2列で比べます。同じ `say` に同じ引数を渡すと、[パッチ](how-it-works.md#パッチで何を変えているの)を当てた合成器は PDD 2 で約50ミリ秒短縮しました。PDD 4 の差は測定のばらつきの範囲です。
- **普段の待ち時間**は一番右の列です。Python の起動、辞書の適用、音声の保存処理も含みます。標準の `--balanced` では短い雑音や高音の震えも補正します。
- 生成された音声は両方の `say` が3.88秒、`bouyomi` が3.64秒でした。同じ設定を繰り返すと音声データは一致しましたが、列をまたぐと波形は異なりました。声の似かたや自然さはこの測定では評価していません。

## 測定条件

[同梱ソース](../vendor/irodori-cpu-0.2.0.tar.gz)をそのままビルドしたものと、[build.sh](../build.sh) でビルドしたものを使いました。どちらも Release ビルドです。モデルは取得済みの Q8_0 形式で、声は未登録、8ビット計算、8スレッド、話速0.95倍、乱数75275でそろえました。

設定ごとに3コマンドを各1回慣らした後、実行順を入れ替え、全6通りの順番で1回ずつ測りました。毎回新しいプロセスを起動し、保存先を変え、起動直前から終了までを Python の `time.perf_counter()` で測りました。ダウンロード、常駐時の待ち時間、長文や Muse 上の速度は測定に含みません。

## 手元で試す

セットアップ済みで声を登録していない環境を使います。次の例では CMake で無改造の合成器を一時フォルダに作ります。モデルが手元になければ `pull` が取得するので、計測は取得後に始めます。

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
