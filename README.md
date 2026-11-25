# doc-secret-scan

**Excel・Word・PowerPoint の資料に紛れたパスワード・API キー・個人情報・社外秘の語を、セル・コメント・ヘッダ・スライドのノート・文書のプロパティまで開いて見つける CLI。** 見つけた値は伏せ字で出し、GitHub Actions で PR ごとに検査して code scanning（SARIF）に載せられます。

## デモ

![架空の社内資料（Word の手順書と Excel の顧客台帳）を検査した端末の画面。パスワード・AWS キー・Slack トークン・マイナンバー・カード番号・取引先名などが、ファイルと場所と伏せ字の値つきで一覧になっている](docs/demo.png)

架空の「サーバー移行手順書.docx」と「顧客管理台帳.xlsx」を作って検査した、実際の出力です。Word のコメントに残ったトークン、表の「パスワード」欄、Excel の**隠しシート**の Slack トークン、文書プロパティの会社名まで拾っています。一方、「パスワードは当日、口頭でお伝えします。」という説明文や、検査用数字が合わない 12 桁は拾いません。

- 画像は `python scripts/make_demo.py` で作り直せます（資料の生成 → 検査 → Playwright で撮影）。
- 同じ内容のテキスト版: [docs/demo-output.txt](docs/demo-output.txt)

## 課題

- IPA「[情報セキュリティ10大脅威 2025](https://www.ipa.go.jp/security/10threats/10threats2025.html)」の組織編では、10 位に「不注意による情報漏えい等の被害」が入っています。設定手順書に書いたままのパスワード、顧客台帳の個人番号、提案書のノートに残った取引先名など、**資料経由の漏えいは「うっかり」で起きます**。
- `.docx` / `.xlsx` / `.pptx` は XML を ZIP にまとめた形式（Office Open XML）なので、ファイルをそのまま `grep` しても中の文字は見えません。テキスト向けの秘密情報スキャナをそのまま当てても、資料の中身には届きにくいのが実情です。
- さらに Office には、画面では気づきにくい場所がたくさんあります（コメント・隠しシート・ヘッダ/フッタ・スライドのノート・変更履歴で消した文字・作成者や会社名のプロパティ）。

資料を共有フォルダやリポジトリに置く前に、**同じルールで機械的に確かめる**ためのツールとして作りました。

## 解き方と特徴

- **見落としやすい場所まで開く**
  - Word: 本文・表・テキストボックス・ヘッダ/フッタ・脚注/文末脚注・コメント（と作成者）・**変更履歴で消した文字**
  - Excel: 全シートのセル（**隠しシート**も）・数式・セルのコメント・ヘッダ/フッタ・ハイパーリンク先・図形の文字・シート名
  - PowerPoint: 図形（グループの中も）・表・**スライドのノート**・コメント・スライドマスター/レイアウト
  - 共通: 文書のプロパティ（作成者・最終更新者・タイトル・会社名・管理者・独自プロパティ）
  - テキスト: `.md` / `.txt` / `.csv` / `.tsv` / `.json` / `.yaml`（UTF-8・UTF-16・Shift_JIS を自動判定）、PDF は任意（`pypdf` を入れたとき）
- **形だけでなく中身でも確かめる**
  - カード番号は国際ブランドの番号の頭・桁数と **Luhn チェック**、マイナンバーらしき 12 桁は**検査用数字**が合うものだけ。
  - パスワードは「`パスワード: …`」「`password=…`」「`パスワードは … です`」などの書き方に加え、**表の見出し（左隣のセル・列の見出し）が「パスワード」**の値も拾います。伏せ字（`****`）・テンプレート（`${...}`）・日本語の説明文は除きます。
  - 全角の「：」「ＰＷ」「０９０」も NFKC 正規化で同じルールに乗せます。
  - 同じ場所を複数のルールが拾ったら、より具体的なルール（例: GitHub トークン ＞ 汎用の「token=」）を残します。
- **値をそのまま出さない**: 表・JSON・SARIF のどれにも元の値は入りません（例: `AKIA************9D`、カード番号は末尾 4 桁だけ）。ベースラインにも値は保存せず、salt つき HMAC-SHA256 だけを残します。
- **誤検知を消す・既知の件を寝かせる**: 設定ファイルの許可リスト（パス・値・正規表現・ルールごと）と、ベースライン（既知の件を記録して新しい分だけ出す）。
- **社外秘の語**: 社名・案件名・案件コードなど、利用者が設定ファイルに書いた語や正規表現も検出します。
- **CI に載せやすい**: 出力は表・JSON・SARIF 2.1.0。終了コードは `0`=なし／`1`=見つかった／`2`=使い方の誤り。
- **検査ツール自身を安全側に**: ZIP の展開後サイズを先に確かめる（ZIP 爆弾対策）、XML の外部実体を解決しない、細工した長い行で正規表現が止まらない（ReDoS の回帰テストつき）、資料由来の制御文字（ANSI エスケープ・双方向制御）は端末に出さない、ネットワークに出ない。

ルールをどう考えたか（「形 → 中身 → 文脈」の順に絞る、値を漏らさない出力など）は [docs/learning-notes.md](docs/learning-notes.md)（CTF・セキュリティの学習メモ）にまとめています。

## 使い方

Python 3.12 以上。

```bash
# 取得（公開後）
git clone https://github.com/shoyo-maya-bot/doc-secret-scan.git
cd doc-secret-scan
python -m venv .venv && . .venv/bin/activate   # Windows は .venv\Scripts\activate
pip install -r requirements.txt && pip install --no-deps -e .
# PDF も読むなら
pip install pypdf==7.1.1
```

```bash
doc-secret-scan scan 資料/                      # 表で出す（scan は省略可）
doc-secret-scan scan -f json -o result.json .   # JSON
doc-secret-scan scan -f sarif -o result.sarif --exit-zero .   # SARIF（code scanning 用）
doc-secret-scan scan --min-severity high .      # 重要度「高」だけ
doc-secret-scan scan --metadata --entropy .     # 既定オフのルールも使う
doc-secret-scan baseline .                      # 今ある件をベースラインに記録
doc-secret-scan scan -b .doc-secret-scan-baseline.json .   # 新しい分だけ出す
doc-secret-scan rules                           # ルールの一覧
```

| 終了コード | 意味 |
|---|---|
| 0 | 見つからなかった（または `--exit-zero`） |
| 1 | 見つかった |
| 2 | 使い方の誤り（引数・設定ファイル・ベースラインの誤り、存在しないパス） |

### 設定ファイル（`.doc-secret-scan.toml`）

今いるフォルダの `.doc-secret-scan.toml` を自動で読みます（`-c` で指定も可）。全項目の例は [examples/doc-secret-scan.toml](examples/doc-secret-scan.toml)。

```toml
[[terms]]                 # 社外に出してはいけない語（例は架空）
name = "取引先名"
term = "くもまど商会"
severity = "high"

[[terms]]
name = "案件コード"
pattern = 'ASAGI-\d{4}'

[allowlist]
paths = ["docs/samples/**"]          # このパスは見ない
values = ["Sample-Pass-0000"]         # マニュアルに載せた見本の値

[[allowlist.entries]]                 # ルールとパスを組み合わせて許可
rules = ["DSS310"]
paths = ["会社案内/*.pptx"]
reason = "代表電話番号は公開情報"
```

### ルール

| ID | 内容 | 重要度 | 既定 |
|---|---|---|---|
| DSS100 | パスワード（書き方・表の見出し） | high | on |
| DSS102 | URL に埋め込まれたパスワード | high | on |
| DSS110 | 秘密の値（API キー・client_secret など、汎用） | medium | on |
| DSS200 / 201 | AWS アクセスキー ID / シークレットアクセスキー | high | on |
| DSS210 / 211 | GitHub / GitLab トークン | high | on |
| DSS220 / 221 | Slack トークン / Webhook URL | high | on |
| DSS230 / 240 | Google API キー / Stripe シークレットキー | high | on |
| DSS250 / 251 | OpenAI / Anthropic API キー | high | on |
| DSS260 | 秘密鍵（PEM の見出し） | high | on |
| DSS270 | JWT | medium | on |
| DSS280 | Azure ストレージのアカウントキー | high | on |
| DSS300 | メールアドレス（example.com などは既定で除外） | low | on |
| DSS310 | 日本の電話番号 | low | on |
| DSS320 | マイナンバー（検査用数字が合うもの） | high | on |
| DSS330 | カード番号（Luhn・ブランドが合うもの） | high | on |
| DSS400 | 社外秘の語（`[[terms]]`） | 設定による | 語を書いたとき |
| DSS410 | 文書プロパティの作成者・会社名など | low | off（`--metadata`） |
| DSS500 | ランダムな文字列（高エントロピー） | low | off（`--entropy`） |

行・セルに `doc-secret-scan:ignore` と書くと、その行・セルは検査しません。

### GitHub Actions・pre-commit

- PR ごとに変わった資料だけを検査し、結果を code scanning に載せる例: [docs/github-actions.md](docs/github-actions.md)
- コミット前に止める pre-commit フックの例: [docs/pre-commit.md](docs/pre-commit.md)

## 構成図と技術

```mermaid
flowchart LR
  A[ファイル / フォルダ<br>--files-from] --> B[探索<br>除外パス・ロックファイル除外]
  B --> C{拡張子}
  C -->|docx / xlsx / pptx| D[Office 読み取り<br>ZIP 爆弾チェック・XML]
  C -->|md / txt / json / yaml| E[テキスト読み取り<br>文字コード判定]
  C -->|csv / tsv| F[CSV 読み取り<br>列見出しつき]
  C -->|pdf 任意| G[pypdf]
  D & E & F & G --> H[TextChunk<br>文字・場所・左隣・列見出し]
  H --> I[NFKC 正規化]
  I --> J[ルール<br>正規表現 + Luhn / 検査用数字 / 桁数]
  J --> K[重なりの整理<br>具体的なルールを優先]
  K --> L[許可リスト]
  L --> M[ベースライン<br>HMAC で照合]
  M --> N[伏せ字にして出力<br>表 / JSON / SARIF]
  N --> O[終了コード 0 / 1 / 2]
```

- Python 3.12（標準ライブラリの `argparse`・`tomllib`・`csv`・`hmac`・`unicodedata`）
- 資料の読み取り: [python-docx](https://pypi.org/project/python-docx/)・[openpyxl](https://pypi.org/project/openpyxl/)・[python-pptx](https://pypi.org/project/python-pptx/)（と、その依存の lxml）。PDF は任意で [pypdf](https://pypi.org/project/pypdf/)
- 開発: pytest・ruff。デモ画像の撮影だけ Playwright
- 依存の版は `pyproject.toml` と `requirements*.txt` で固定。GitHub Actions はコミットの SHA で固定

## 進み具合

| 機能 | 状態 |
|---|---|
| docx / xlsx / pptx の本文・表・コメント・ヘッダ/フッタ・ノート・図形・プロパティ | できている |
| md / txt / csv / tsv / json / yaml（UTF-8・UTF-16・Shift_JIS） | できている |
| PDF（文字を持つもの） | できている（任意の依存） |
| パスワード・既知のキー/トークン・個人情報・社外秘の語・高エントロピー | できている |
| 表・JSON・SARIF 出力、終了コード | できている |
| 許可リスト・ベースライン・行内の無視指定 | できている |
| GitHub Actions・pre-commit の例 | できている（このリポジトリ公開前のため、実際の PR では未確認） |
| 旧形式（.doc / .xls / .ppt）、マクロ付き（.docm / .xlsm / .pptm） | まだ |
| 画像の中の文字（スクリーンショットに写ったパスワードなど） | まだ（OCR なし） |
| 資料に埋め込まれた別の資料（Word の中の Excel など） | まだ |

### できていないこと・限界

- **正規表現と検査式による判定なので、誤検知も見逃しもあります。** 例: パスワードは ASCII 文字だけのものを対象にしています。見出しの語は「パスワード」「暗証番号」「パスコード」「password」「pwd」「PIN」などの決まった呼び方だけで、独自の呼び方は拾えません。
- 見つけたキーが**本当に有効かは確かめません**（ネットワークに出ないため）。
- パスワードで保護された Office ファイル・PDF は読めず、「読めなかったファイル」として報告されます（終了コードには影響しません）。
- Excel のグラフ・ピボットテーブル・名前の定義・入力規則、Word の SmartArt やグラフの文字は読みません。
- 列見出しとして使うのは 1 行目だけです。
- SARIF の位置は、Office 資料では「ファイルと中の場所（例: `顧客一覧!D2`）」までです。GitHub の画面では行番号の強調はされません。
- 全角文字を NFKC で変換した行では、列番号を出しません（ずれるため）。

## AI の使い方の記録

- 設計・実装・テスト・文書・デモ画像の作成は **Claude Code** で行いました。
- テスト用の Office 資料はテストの中で毎回生成し（バイナリは置かない）、キーらしき値も実行時に組み立てています（本物ではありません）。
- lint・テスト・README のコマンドは手元で実行して確かめました。別のエージェントによるレビューは、公開前に行う予定です。

## ライセンス

[MIT](LICENSE)
