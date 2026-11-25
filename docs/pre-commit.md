# pre-commit フックで、コミットする前に止める

[pre-commit](https://pre-commit.com/) を使うと、`git commit` のたびにステージした資料だけを検査し、見つかったらコミットを止められます。

## 使い方

1. pre-commit を入れる: `pip install pre-commit`
2. 検査したいリポジトリの直下に `.pre-commit-config.yaml` を置く

```yaml
repos:
  - repo: https://github.com/shoyo-maya-bot/doc-secret-scan
    rev: <コミットの SHA（40 桁）>  # タグより SHA のほうがすり替えに強い
    hooks:
      - id: doc-secret-scan
        # 既知の件を寝かせているなら、ベースラインを渡す
        # args: [--baseline, .doc-secret-scan-baseline.json]
        # 鍵方式のベースラインなら、環境変数 DOC_SECRET_SCAN_BASELINE_KEY に鍵を置いておく
```

3. フックを有効にする: `pre-commit install`
4. 試しに全ファイルで動かす: `pre-commit run doc-secret-scan --all-files`

フックの定義は、このリポジトリの [.pre-commit-hooks.yaml](../.pre-commit-hooks.yaml) にあります。対象は `.docx` / `.xlsx` / `.pptx` / `.md` / `.txt` / `.csv` / `.tsv` / `.json` / `.yaml` です。

## 手元に入れた doc-secret-scan を使う（repo: local）

ネットワークに出たくない、または改造した版を使いたい場合は `repo: local` で書けます。

```yaml
repos:
  - repo: local
    hooks:
      - id: doc-secret-scan
        name: doc-secret-scan
        entry: doc-secret-scan scan
        language: system
        files: \.(docx|xlsx|pptx|md|txt|csv|json|ya?ml)$
```

## 見つかったとき

- 本当に秘密情報なら、資料から消してから、**そのパスワードやキーを変更・無効化**してください。一度コミットした値は履歴に残ります。
- 誤検知なら、`.doc-secret-scan.toml` の `[allowlist]` に足すか、テキストなら行に `doc-secret-scan:ignore` と書きます。
- 「読めなかったファイル」で止まった（終了コード 3）なら、資料が壊れているか、パスワード付きか、上限を超えています。中身を確かめられない資料をそのままコミットしないためです。
- どうしても今だけ通したい場合は `git commit --no-verify` で飛ばせますが、CI（[github-actions.md](github-actions.md)）でもう一度止まります。
