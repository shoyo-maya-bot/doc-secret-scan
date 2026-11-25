# AGENTS.md（AI エージェント向けの作業メモ）

## 構成

- `src/doc_secret_scan/`
  - `cli.py` — コマンド（scan / baseline / rules）。終了コード 0=なし・1=見つかった・2=使い方の誤り
  - `scanner.py` — ファイル探索・ルールの適用・重なりの整理・許可リスト
  - `extractors/` — 形式ごとの読み取り（`office.py`・`text.py`・`pdf.py`）。どれも `TextChunk`（文字・場所・左隣・列見出し）を返す
  - `rules.py` — 検出ルール（ID `DSS***`）。入力は NFKC 正規化済みの文字
  - `validators.py` — Luhn・マイナンバーの検査用数字・電話番号の桁数・エントロピー・伏せ字
  - `config.py` — `.doc-secret-scan.toml` の読み込み（知らない項目はエラー）
  - `baseline.py` — ベースライン（値は保存せず HMAC だけ）
  - `reporters.py` — 表・JSON・SARIF
- `tests/` — pytest。Office 資料は `conftest.py` で毎回生成する。キーらしき値は `fakes.py` で実行時に組み立てる
- `scripts/make_demo.py` — README のデモ画像（Playwright）
- `docs/` — Actions・pre-commit の例、学習メモ、デモ画像
- `examples/` — 設定ファイルとワークフローの例

## 確認コマンド

```bash
ruff check . && ruff format --check . && pytest && doc-secret-scan scan .
```

## やってはいけないこと

- 見つけた値をそのまま出力・ログ・ベースラインに書く（必ず `mask()` を通す。`Finding.to_dict()` に `value` を入れない）
- 本物のキー・トークン・個人情報、実在の会社名・個人名をテストや文書に書く（例はすべて架空。キーらしき値は文字列を分けて組み立てる）
- バイナリの Office 資料をリポジトリに置く（テストの中で生成する）
- 外部ネットワークや有料 API を呼ぶ機能を足す（キーの有効性確認も含む）
- 依存を版の固定なしで足す（`pyproject.toml` に `==`、`requirements*.txt` を作り直す）。GitHub Actions は SHA で固定する
- push・PR・リポジトリ設定の変更を勝手に行う
