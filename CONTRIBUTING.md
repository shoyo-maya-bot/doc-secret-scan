# 開発の手引き

## 準備

```bash
python3.12 -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install --no-deps -e .
```

## 手元での確認（CI と同じ）

```bash
ruff check .
ruff format --check .
pytest
doc-secret-scan scan -c .github/self-scan.toml .   # このリポジトリ自身の資料を検査（見つからなければ終了コード 0）
```

## 依存を更新するとき

依存の版は `pyproject.toml` と `requirements*.txt` で固定しています。`pyproject.toml` を変えたら、ロックを作り直してください。

```bash
uv pip compile pyproject.toml --universal -p 3.12 --no-header -o requirements.txt
uv pip compile pyproject.toml --extra dev --extra pdf --universal -p 3.12 --no-header -o requirements-dev.txt
```

`.github/self-scan.toml` は、デモ用にわざと値（架空）を入れた `examples/demo/` を外すための設定です。`-c` を付けずに `doc-secret-scan scan .` とすると、デモの 6 件が見つかって終了コード 1 になります。

## README のデモ（examples/demo/ と docs/demo.gif）を作り直す

```bash
python scripts/make_demo_docs.py        # examples/demo/ の架空の資料を作る（python-docx・python-pptx は requirements-dev.txt に入っている）
pip install playwright==1.63.0
python -m playwright install chromium   # ブラウザが無いときだけ
python scripts/make_demo.py             # 実際に検査して docs/demo.gif と examples/demo/output.log・output.sarif を書き出す（ffmpeg が必要）
pytest tests/test_demo_examples.py      # 件数と、出力に元の値が出ていないことを確かめる
```

手元の Chrome を使うときは `CHROME_PATH=/path/to/chrome python scripts/make_demo.py`、ffmpeg の場所は `FFMPEG=...` で指定できます。資料の中身を変えたら、`tests/test_demo_examples.py` の期待値と README のデモ節の表も合わせてください。

## ルールを足すとき

1. `src/doc_secret_scan/rules.py` にルールを足す（ID は `DSS` + 3 桁、説明は `_DESCRIPTIONS` に）
2. `tests/test_rules.py` に「拾うべき例」と「拾ってはいけない例」を両方書く
3. README のルール表を更新する

テストに使うキーやトークンらしき値は、本物と間違われないよう `tests/fakes.py` のように**実行時に組み立てて**ください。テスト用の Office 資料はテストの中で生成し、バイナリをリポジトリに置かないでください（例外は README のデモ用の `examples/demo/` だけで、`scripts/make_demo_docs.py` から作ります）。
