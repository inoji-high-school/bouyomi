---
name: bouyomi
description: bouyomi で日本語を読み上げるとき、登録声の読みや間を直すとき、ラジオ音源から話し方を測るとき、または Irodori・Drama の聴き比べや Studio での ASMR 制作に使う。
---

# bouyomi で音声を作る

このファイルから3階層上のリポジトリ直下で `./bouyomi` を使う。別のインストール先にある同名のコマンドと混ぜない。初回は[セットアップ](../../../docs/setup.md)、声の登録は[録音の準備](../../../docs/training.md)を参照する。

## 依頼に合わせて選ぶ

| 依頼 | 操作 |
| --- | --- |
| いつもの声で読む | `./bouyomi 'おはよう。'` で既定の声と話し方を使う。声を指定されたら `--list-voices` で ID を確認し、今回だけ `--voice ID` を付ける。 |
| 読みを直す | `./bouyomi --print-reading 'TTSで日本語を読みます。'` で辞書適用後の文を確認する。合成専用の `--profile` は外す。[追加辞書](../../../docs/usage.md)を試す場合は確認と合成の両方に同じ `--dictionary` を渡す。 |
| ラジオ風に読む・ささやく | `--profile radio` または `--profile asmr`。声を残した小声は `--profile asmr --scope soft`。録音の特徴を使う場合は下の測定手順へ進む。 |
| 声質や語尾が近い候補を探す | 通常のファイル合成に `--candidates 3 --studio-dir 新規保存先` を付ける。ストリームと turbo では候補を比較できない。 |
| 台本に息や効果音を入れて結合する | [Studio の手順](../../../docs/studio.md)と[台本例](../../../examples/studio-mix.json)を読み、`./bouyomi studio render --script 台本.json --out-dir 新規保存先` を使う。各区間で検査に通った最初の候補を採用する。 |

単発の試聴では既定の声や設定を書き換えない。録音、学習データ、声ファイル、原稿やパスを含む制作物はローカルに保つ。

## 元のラジオに話し方を近づける

1. [設定例](../../../config/profile.example.toml)と実際の設定を照合する。指定した `--profile`、`config/local.toml`、`~/.config/bouyomi/config.toml` の順に選択を確認する。組み込みの `radio` だけでは録音を参照しない。
2. 対象の録音から作った `measurements` があれば再利用する。なければ[音源の測定手順](../../../docs/radio.md)に沿い、利用許可のある単独発話を `./bouyomi analyze-radio` で測る。音楽や他の話者が混ざる区間を避ける。測定値は話速・抑揚・間の目安で、声の登録は別に必要。
3. 測定値を指定したプロファイルで合成する。話速の自動調整を試すときは速度を固定しない。声の比較には `references`、読みの照合には `verify_reading` と対応するモデルが必要。長い無音が気になる場合だけ `compact_pauses` を試す。
4. `takes.json` の採否と警告を確認し、調整後の `selected-*.wav` と完成音声を元音源と聴き比べる。全候補に警告があっても出力されることがある。通常合成で選んだ区間を結合するなら `--studio-dir` に `--studio-master` を加える。

## 同じ原稿で聴き比べる

標準とラジオ風を比べる例。ユーザーの原稿があれば差し替える。長文では同じ原稿ファイルを `-f` で渡す。

```sh
out=$(mktemp -d "${TMPDIR:-/tmp}/bouyomi.XXXXXX") || exit 1
text='昨日、駅まで歩いていたんですけど。みなさんはどうですか？'
for profile in standard radio; do
  ./bouyomi --profile "$profile" --seed 75275 --format wav -o "$out/$profile.wav" "$text" || exit 1
done
printf '%s\n' "$out"
```

この例は話し方の比較。モデルを比べる場合は[任意モデルの設定](../../../docs/radio.md)で実際のモデルと声を確認し、原稿・話者・演技条件を可能な限りそろえる。プロファイル名だけでモデルを断定しない。

- [デコーダーを聴き比べる](../../../docs/usage.md#fast-decoder-を試す)ときは、同じ声・原稿・乱数で `--balanced`（既定の `fast-24k`）と `--balanced --decoder dena-768` を比べる。どちらも保存時は 48 kHz。`--fast` は計算精度の指定で、デコーダーの指定とは別。Studio の `render`、RF、v4、Drama にこの指定を渡さない。
- 通常は Irodori v5 を使える。v4 と Drama は任意で、標準のセットアップには含まれない。未導入の Drama を通常の読み上げのために取得しない。
- v4 と Drama はローカルの speech.cpp を使う。登録済みの v5 の声は自動で渡らない。同じ声で比べるには各モデルに対応した `voice_file` を確認する。Drama は GGUF と付属 JSON が必要で、速度指定には対応しない。
- Studio の `render` は登録声や辞書を使う。直接 `batch` や `tts` を呼ぶ場合は必要な条件を明示する。上流スクリプトの詳細だけを[同梱の資料](../../../vendor/japanese-tts-asmr/SKILL.md)で確認する。

完成ファイルが再生可能か確かめ、保存先と生成条件を対応づけて返す。読み抜け、語尾の切れ、間、息の入り方について、実際に聴いた印象と自動検査の結果を分ける。試聴できなかった場合はその範囲を伝える。
