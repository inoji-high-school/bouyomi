# Stage 1 音声データ整備

音声を棚卸しし、原稿のある発話と Haas-ja の認識文を使う発話を分ける。Whisper は照合用、chibi-yomi は任意の読み比較用。学習は行わない。

[集計結果](reports/stage1-summary.md) と [訂正辞書](../config/dictionary.json) を公開対象とする。発話単位の結果、原音、辞書の出典、試聴メモ、詳細報告はローカルで管理する。辞書は Layer 1 を優先し、ローカルに生成した Layer 0 がある場合だけ併用する。

## データなしでのテスト

Python 3.14、numpy、soundfile、pykakasi、SudachiPy 0.7.0、SudachiDict-full 20261015 を使った。dedicated-model で次を実行する。

```sh
python -B -m unittest discover -s scripts
```

## ローカルでの再計算

この処理は既存の音源と前段の成果物に依存する。公開ファイルだけで元のコーパスを復元することはできない。

- data/paths.json に ROOT（音源）、PRE（前任の成果物）、V（確定原稿）、CLEAR（既存照合結果）、ENGINE（Haas 実行環境）の各パスを指定する。設定がないときは data/inputs/ 以下の同名ディレクトリを参照する。
- data/ に固定入力と中間出力を置く。data/baseline/ に辞書拡充前の入力、data/normalization.json に個別の数字規則、data/report-notes.json に試聴記録を置く。scripts/ の個別レビュー JSON と標本 JSONL も非公開の入力になる。
- scripts/verify.py は v3 までの出力と詳細報告を再生成する。旧版を保存する場合は実行前に別途退避する。
- v4 のみを再計算するときは v2、v3 と照合元を用意し、以下を順に実行する。最後のコマンドはコーパスを使う統合テスト。

```sh
python -B scripts/subtier_profile.py
python -B scripts/subtier_v4.py
python -B scripts/subtier_report.py
python -B -m unittest discover -s scripts -p 'integration_*.py'
```
