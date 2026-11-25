# GitHub Actions で PR ごとに資料を検査する

自分のリポジトリに置いた資料（Word・Excel・PowerPoint・Markdown など）を、PR を出すたびに検査する例です。
ワークフローの全文は [examples/workflows/doc-secret-scan.yml](../examples/workflows/doc-secret-scan.yml) にあります。

## やっていること

1. PR の元（base）との差分から、**追加・変更されたファイルだけ**を `changed.txt` に書き出す
2. `doc-secret-scan scan --files-from changed.txt --format sarif` で検査し、SARIF を作る
3. 同じ結果を表にして、ジョブの Summary に貼る（値は伏せ字）
4. SARIF を `github/codeql-action/upload-sarif` で code scanning に載せる（Security タブと PR に表示）
5. 見つかっていたら（終了コード 1）、最後の手順でジョブを失敗にする

```yaml
- name: PR で変わったファイルを一覧にする
  env:
    BASE_SHA: ${{ github.event.pull_request.base.sha }}
  run: git -c core.quotepath=false diff --name-only --diff-filter=ACMR "$BASE_SHA"...HEAD > changed.txt

- name: 検査する
  id: scan
  run: |
    set +e
    doc-secret-scan scan --files-from changed.txt --format sarif --output doc-secret-scan.sarif
    echo "code=$?" >> "$GITHUB_OUTPUT"
```

## 使うときに決めること

- **入れる版**: 例では `pip install "doc-secret-scan @ git+https://github.com/shoyo-maya-bot/doc-secret-scan@<SHA>"` としています。`<SHA>` には使いたいコミットの 40 桁の SHA を書いてください（タグやブランチ名より、すり替えに強い）。
- **アクションの版**: `actions/checkout` などはコミットの SHA で固定しています（`# v7.0.1` は人が読むための注記）。Dependabot の `github-actions` を有効にしておくと、更新の PR が届きます。
- **設定ファイル**: リポジトリの直下に `.doc-secret-scan.toml` を置くと、そのまま読まれます。社外秘の語（`[[terms]]`）は、語そのものがリポジトリに残ることに注意してください。語を公開したくない場合は、リポジトリの Secrets に TOML を入れ、手順の中でファイルに書き出してから `-c` で渡す方法があります。
- **既知の件**: 過去の資料をすぐには直せない場合は、手元で `doc-secret-scan baseline .` を実行して `.doc-secret-scan-baseline.json` をコミットし、検査の手順に `-b .doc-secret-scan-baseline.json` を足します。値は保存されず、salt つきの HMAC だけが入ります。

## 注意

- **SARIF のアップロードには `security-events: write` が要ります。** フォーク元からの PR では、この権限が付かないためアップロードに失敗します（検査とジョブの失敗判定は動きます）。
- code scanning は、公開リポジトリでは無料で使えます。非公開リポジトリでは GitHub の Code Security（旧 Advanced Security）の契約が必要です。使えない場合は、アップロードの手順を外して、Summary と終了コードだけで運用できます。
- Office 資料はバイナリなので、code scanning の画面ではファイル単位の表示になります。資料の中の場所（例: `顧客一覧!D2`、`slide 3 / notes`）はメッセージに書いています。
- 日本語のファイル名を扱うため、`git -c core.quotepath=false` を付けています。付けないと `"\343\201\202.docx"` のような表記になり、ファイルが見つかりません。
- 差分の一覧が空（資料の変更がない PR）のときは、何も検査せずに終了コード 0 で終わります。

## リポジトリ全体を定期的に検査したいとき

`on: schedule` で週 1 回などに起動し、`--files-from` の代わりに `doc-secret-scan scan --format sarif --output doc-secret-scan.sarif .` とします。
