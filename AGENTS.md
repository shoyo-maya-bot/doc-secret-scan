# AGENTS.md（AI エージェント向けの作業メモ）

## 構成

- `src/doc_secret_scan/`
  - `cli.py` — コマンド（scan / baseline / rules）。終了コード 0=なし・1=見つかった・2=使い方の誤り・3=読めなかったファイルがある
  - `scanner.py` — ファイル探索・ルールの適用・重なりの整理・許可リスト
  - `extractors/` — 形式ごとの読み取り（`office.py`・`text.py`・`pdf.py`）。どれも `TextChunk`（文字・場所・左隣・列見出し）を返す。部品が読めないときは `kind="error"` の印を返して続ける
    - `office.py` — `check_archive()` で開く前に上限（展開後サイズ・圧縮率・DOCTYPE・セル数）を確かめる。Word・PowerPoint は ZIP の XML を lxml で直接、Excel は openpyxl（実在セルだけ回す）
  - `models.py` — `Limits`（上限の既定値）・`Finding` など
  - `rules.py` — 検出ルール（ID `DSS***`）。入力は NFKC 正規化済みの文字
  - `validators.py` — Luhn・マイナンバーの検査用数字・電話番号の桁数・エントロピー・伏せ字
  - `config.py` — `.doc-secret-scan.toml` の読み込み（知らない項目はエラー）
  - `baseline.py` — ベースライン。既定は場所方式（値から何も計算しない）、`DOC_SECRET_SCAN_BASELINE_KEY` があれば鍵つき HMAC。salt を同じファイルに置く方式に戻さない
  - `reporters.py` — 表・JSON・SARIF
- `tests/` — pytest。Office 資料は `conftest.py` などで毎回生成する。キーらしき値は `fakes.py` で実行時に組み立てる。`test_limits.py` は細工した資料でのメモリ・時間の上限、`test_review_fixes.py` はレビュー指摘の再現テスト
- `scripts/make_demo_docs.py` — README のデモ用の架空の資料を `examples/demo/` に作る（日時を固定して、作り直しても中身が変わらない）
- `scripts/make_demo.py` — `examples/demo/` を実際に検査し、`docs/demo.gif`（Playwright で撮影 → ffmpeg）と `examples/demo/output.log`・`output.sarif` を書き出す
- `docs/` — Actions・pre-commit の例、学習メモ、デモ GIF
- `examples/` — 設定ファイルとワークフローの例。`examples/demo/` はデモ用にわざと値（架空）を入れた資料と、その検査結果。CI の自己検査からは `.github/self-scan.toml` で外し、`tests/test_demo_examples.py` で件数を確かめる

## 確認コマンド

```bash
ruff check . && ruff format --check . && pytest && doc-secret-scan scan -c .github/self-scan.toml .
```

## やってはいけないこと

- 見つけた値をそのまま出力・ログ・ベースラインに書く（必ず `mask()` を通す。`Finding.to_dict()` に `value` を入れない）。シート名・独自プロパティ名・図形名を「場所」に入れる
- 上限（`Limits`）を外す・読めなかったファイルを終了コード 0 にする（fail-open）
- 全件の組み合わせを比べる（O(n²)）処理や、入れ子の量指定子で後戻りが爆発する正規表現を足す（`test_limits.py`・`test_no_catastrophic_backtracking` を通す）
- 本物のキー・トークン・個人情報、実在の会社名・個人名をテストや文書に書く（例はすべて架空。キーらしき値は文字列を分けて組み立てる）
- バイナリの Office 資料をリポジトリに置く（テストの中で生成する。例外は `examples/demo/` だけで、`scripts/make_demo_docs.py` から作る。手で編集しない）
- 外部ネットワークや有料 API を呼ぶ機能を足す（キーの有効性確認も含む）
- 依存を版の固定なしで足す（`pyproject.toml` に `==`、`requirements*.txt` を作り直す）。GitHub Actions は SHA で固定する
- push・PR・リポジトリ設定の変更を勝手に行う
