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
doc-secret-scan scan .          # このリポジトリ自身の資料を検査（見つからなければ終了コード 0）
```

## 依存を更新するとき

依存の版は `pyproject.toml` と `requirements*.txt` で固定しています。`pyproject.toml` を変えたら、ロックを作り直してください。

```bash
uv pip compile pyproject.toml --universal -p 3.12 --no-header -o requirements.txt
uv pip compile pyproject.toml --extra dev --extra pdf --universal -p 3.12 --no-header -o requirements-dev.txt
```

## README のデモ画像を作り直す

```bash
pip install playwright==1.63.0   # python-docx は requirements-dev.txt に入っている
python -m playwright install chromium   # ブラウザが無いときだけ
python scripts/make_demo.py             # docs/demo.png と docs/demo-output.txt を書き出す
```

手元の Chrome を使うときは `CHROME_PATH=/path/to/chrome python scripts/make_demo.py`。

## ルールを足すとき

1. `src/doc_secret_scan/rules.py` にルールを足す（ID は `DSS` + 3 桁、説明は `_DESCRIPTIONS` に）
2. `tests/test_rules.py` に「拾うべき例」と「拾ってはいけない例」を両方書く
3. README のルール表を更新する

テストに使うキーやトークンらしき値は、本物と間違われないよう `tests/fakes.py` のように**実行時に組み立てて**ください。テスト用の Office 資料はテストの中で生成し、バイナリをリポジトリに置かないでください。
