# irodori-cpu と bouyomi の読み上げ時間

[資料一覧](README.md) · [機能の比較](../README.md#irodori-cpu-との違い) · [再現手順](#手元で試す)

Apple M5 の Mac で「こんにちは。今日は、どんな一日でしたか。」を WAV に保存しました。この一文では、どちらの設定でも irodori-cpu 単体が先に保存を終えました。

## 起動から WAV の保存まで

単位はミリ秒（1,000ミリ秒で1秒）です。各6回の中央値と、かっこ内に最小値〜最大値を示します。

| 合成の設定 | irodori-cpu v0.2.0 の `say` | bouyomi 同梱の合成器の `say` | `bouyomi` コマンド |
| --- | ---: | ---: | ---: |
| PDD 4・w768 | 412（405〜427） | 410（394〜421） | `--balanced` 565（557〜643） |
| PDD 2・w384 | 315（305〜325） | 265（262〜277） | `--turbo` 368（367〜386） |

- **合成器だけを比べる場合**は、2つの `say` 列を見ます。同じ引数で [パッチ](how-it-works.md#パッチで何を変えているの)適用後の時間は PDD 2 で約50ミリ秒短くなりました。PDD 4 の差はばらつきの範囲です。
- **普段の待ち時間**は右端です。Python の起動、辞書の適用、保存処理を含みます。`--balanced` では短い雑音や高音の震えも補正します。

生成した音声は両方の `say` が3.88秒、`bouyomi` が3.64秒でした。各列で同じ設定を繰り返した音声データは一致しましたが、列をまたぐと波形は異なりました。声の似かたや自然さは評価していません。

## 測定条件

| 項目 | 条件 |
| --- | --- |
| 合成器 | [同梱ソース](../vendor/irodori-cpu-0.2.0.tar.gz)をそのままビルドしたものと [build.sh](../build.sh) でビルドしたもの。両方とも Release |
| モデルと声 | 取得済みの Q8_0、声は未登録 |
| 共通設定 | 8ビット計算、8スレッド、話速0.95倍、乱数75275 |
| 試行順 | 設定ごとに3コマンドを各1回慣らし、全6通りの順番で1回ずつ実行 |
| 計測範囲 | 毎回新しいプロセスと保存先を使い、起動直前から終了までを Python の `time.perf_counter()` で測定 |
| 対象外 | ダウンロード、常駐時の待ち時間、長文、Muse 上での速度 |

## 手元で試す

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
