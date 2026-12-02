# doc-secret-scan

**Excel・Word・PowerPoint の資料に紛れたパスワード・API キー・個人情報・社外秘の語を、セル・コメント・ヘッダ・スライドのノート・文書のプロパティまで開いて見つける CLI。** 見つけた値は伏せ字で出し、GitHub Actions で PR ごとに検査して code scanning（SARIF）に載せられます。

## デモ

![端末で doc-secret-scan examples/demo/ を実行した様子。架空の見積書（Excel）・議事録（Word）・提案書（PowerPoint）から、パスワード 3 件・API キー風の値・メールアドレス・電話番号の 6 件が、ファイルと場所（隠しシート、セルのコメント、Word のコメント、スライドのノート）つきで一覧になり、値はすべて伏せ字で表示される。続けて SARIF に書き出し、その中でも値が伏せ字になっていることを見せる](docs/demo.gif)

この例の資料と出力は [examples/demo/](examples/demo/) にあります。

| 資料（すべて架空） | 仕込んだもの | 見つけた場所 |
|---|---|---|
| `見積書.xlsx` | **隠しシート**の表の DB パスワード、**セルのコメント**の API キー風の値 | `sheet2 (hidden)!C2`・`sheet1!E8 (comment)` |
| `議事録.docx` | 本文の先方担当のメールアドレス・携帯電話番号、**Word のコメント**のパスワード | `paragraph 5`・`comment 1` |
| `提案書.pptx` | 「社外秘」と書いた**スライドのノート**のデモ環境のパスワード | `slide 2 / notes` |

一方、「検証環境のパスワードは、当日口頭でお伝えする。」という説明文や、文書用のドメインのアドレス `info@example.com` は拾いません（許可リストで除外 1 件）。

- 表の出力: [examples/demo/output.log](examples/demo/output.log)、SARIF: [examples/demo/output.sarif](examples/demo/output.sarif)
- 資料は `python scripts/make_demo_docs.py`、GIF と出力は `python scripts/make_demo.py` で作り直せます（実際に検査した出力を Playwright で 1 コマずつ撮り、ffmpeg で GIF に。下の帯の説明文だけ字幕として足しています）。
- 値は本物のサービスのキーの形に合わせていません。メールは予約済みのドメイン（`.example`）、電話番号は `090-0000-xxxx` です。
- `examples/demo/` は CI での「このリポジトリ自身の検査」から外し（[.github/self-scan.toml](.github/self-scan.toml)）、代わりに期待どおり 6 件見つかることをテスト（`tests/test_demo_examples.py`）で確かめています。

## 課題

- IPA「[情報セキュリティ10大脅威 2025](https://www.ipa.go.jp/security/10threats/10threats2025.html)」の組織編では、10 位に「不注意による情報漏えい等」が入っています。設定手順書に書いたままのパスワード、顧客台帳の個人番号、提案書のノートに残った取引先名など、**資料経由の漏えいは「うっかり」で起きます**。
- `.docx` / `.xlsx` / `.pptx` は XML を ZIP にまとめた形式（Office Open XML）なので、ファイルをそのまま `grep` しても中の文字は見えません。テキスト向けの秘密情報スキャナをそのまま当てても、資料の中身には届きにくいのが実情です。
- さらに Office には、画面では気づきにくい場所がたくさんあります（コメント・隠しシート・ヘッダ/フッタ・スライドのノート・変更履歴で消した文字・作成者や会社名のプロパティ）。

資料を共有フォルダやリポジトリに置く前に、**同じルールで機械的に確かめる**ためのツールとして作りました。

## 解き方と特徴

- **見落としやすい場所まで開く**
  - Word: 本文・表（入れ子・横結合も）・テキストボックス・ヘッダ/フッタ・脚注/文末脚注・コメント（と作成者）・**変更履歴で消した文字**・フィールドコード・画像の代替テキスト・リンク先・グラフ
  - Excel: 全シートのセル（**隠しシート**も）・数式と、その**最後に計算された値**・結合セル・セルのコメント・ヘッダ/フッタ・リンク先・図形の文字と代替テキスト・グラフ・シート名
  - PowerPoint: 図形（グループの中も）・表・**スライドのノート**・コメント（新形式の返信も）・代替テキスト・リンク先・グラフ・スライドマスター/レイアウト・非表示のスライド
  - 共通: 文書のプロパティ（作成者・最終更新者・タイトル・会社名・管理者・独自プロパティ）
  - テキスト: `.md` / `.txt` / `.csv` / `.tsv` / `.json` / `.yaml`（UTF-8・Shift_JIS、BOM つきの UTF-16、BOM なしでも英数字の多い UTF-16 を自動判定）、PDF は任意（`pypdf` を入れたとき）
  - シート名・独自プロパティ名・図形の名前は結果の「場所」に出さず、`sheet2 (hidden)!B1`・`slide 3 / shape 2` のように番号で示します（名前そのものに秘密が書かれていることがあるため。名前も検査はします）。
- **形だけでなく中身でも確かめる**
  - カード番号は国際ブランドの番号の頭・桁数と **Luhn チェック**が合うものだけ（JAN コードと見分けられない 13 桁と、「商品コード」「品番」などの見出しがあるものは除く）。
  - マイナンバーらしき 12 桁は、**検査用数字**が合い、かつ近くに「マイナンバー」「個人番号」があるものだけ（受付番号などの 4-4-4 の数字を拾わないため）。
  - パスワードは「`パスワード: …`」「`password=…`」「`パスワードは「…」です`」「`パスワード【…】`」などの書き方に加え、**表の見出し（左隣のセル・結合セル・列の見出し）が「パスワード」**の値も拾います。伏せ字（`****`）・テンプレート（`${...}`）・日本語の説明文・仕様書の列の型（`VARCHAR(255)`）・関数呼び出し（`getPassword()`）・英語の説明文（`must be ...`）は除きます。
  - 全角の「：」「ＰＷ」「０９０」も NFKC 正規化で同じルールに乗せます。
  - 同じ場所を複数のルールが拾ったら、より具体的なルール（例: GitHub トークン ＞ 汎用の「token=」）を残します。
- **値をそのまま出さない**: 表・JSON・SARIF・ベースラインのどれにも元の値は入りません。候補が少なく総当たりで戻せる値（パスワード・電話番号・マイナンバー・カード番号）は長さも出さずに `********`、ランダムなトークンは種類が分かるよう `AKIA************9D` のように一部だけ見せます。
- **ベースラインから値を戻せない**: 既定では値から何も計算せず「ルール・ファイル・場所」だけを記録します。環境変数 `DOC_SECRET_SCAN_BASELINE_KEY` に鍵を置いたときだけ、鍵つき HMAC で値の変化も追います（鍵はファイルに書きません）。
- **誤検知を消す・既知の件を寝かせる**: 設定ファイルの許可リスト（パス・値・正規表現・ルールごと）と、ベースライン（既知の件を記録して新しい分だけ出す）。
- **社外秘の語**: 社名・案件名・案件コードなど、利用者が設定ファイルに書いた語や正規表現も検出します。
- **CI に載せやすい**: 出力は表・JSON・SARIF 2.1.0。終了コードは `0`=なし／`1`=見つかった／`2`=使い方の誤り／`3`=読めなかったファイルがある（読めなかった資料を「問題なし」にしない）。
- **検査ツール自身を安全側に**（細工した資料での上限はテストで確かめています）
  - Office 資料は開く前に、部品を実際に展開しながら合計 64 MB・部品 1 つ 32 MB・圧縮率 100 倍を超えないか確かめる（ZIP 爆弾対策。ヘッダの大きさは偽れるため数え直す）
  - DOCTYPE / ENTITY を含む XML は読まない。Excel はセル数と結合範囲の広さを先に数える（端と端に値があるだけの小さな xlsx でメモリを使い切らない）
  - 1 行に一致がとても多くても線形時間で整理し、1 ファイル 5000 件で打ち切ってエラーとして報告する。細工した長い行で正規表現が止まらない（ReDoS の回帰テストつき）
  - 壊れた部品があっても、ほかの部品は読み続ける（それまでの検出は残す）
  - 資料由来の制御文字（ANSI エスケープ・双方向制御）は、表にも標準エラーにも出さない。ネットワークに出ない

ルールをどう考えたか（「形 → 中身 → 文脈」の順に絞る、値を漏らさない出力など）は [docs/learning-notes.md](docs/learning-notes.md)（CTF・セキュリティの学習メモ）にまとめています。

## 使い方

Python 3.12 以上。

```bash
# 取得（公開後）
git clone https://github.com/shoyo-maya-bot/doc-secret-scan.git
cd doc-secret-scan
python -m venv .venv && . .venv/bin/activate   # Windows は .venv\Scripts\activate
pip install -r requirements.txt && pip install --no-deps -e .   # 依存は openpyxl と lxml だけ
# PDF も読むなら
pip install pypdf==7.1.1
```

```bash
doc-secret-scan scan 資料/                      # 表で出す（scan は省略可）
doc-secret-scan scan -f json -o result.json .   # JSON
doc-secret-scan scan -f sarif -o result.sarif --exit-zero .   # SARIF（code scanning 用）
doc-secret-scan scan --min-severity high .      # 重要度「高」だけ
doc-secret-scan scan --metadata --entropy .     # 既定オフのルールも使う
doc-secret-scan baseline .                      # 今ある件をベースラインに記録（値は記録しない）
doc-secret-scan scan -b .doc-secret-scan-baseline.json .   # 新しい分だけ出す
doc-secret-scan rules                           # ルールの一覧
```

| 終了コード | 意味 |
|---|---|
| 0 | 見つからなかった（または `--exit-zero`） |
| 1 | 見つかった |
| 2 | 使い方の誤り（引数・設定ファイル・ベースラインの誤り、引数で指定したパスが存在しない） |
| 3 | 見つからなかったが、読めなかったファイル・部品がある（壊れた資料・パスワード付きの資料・上限超え・`--files-from` に書いた存在しないファイルなど）。`--ignore-errors` で 0 にできます |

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
| DSS320 | マイナンバー（検査用数字が合い、近くに「個人番号」など） | high | on |
| DSS330 | カード番号（Luhn・ブランドが合うもの、13 桁と商品コードは除く） | high | on |
| DSS400 | 社外秘の語（`[[terms]]`） | 設定による | 語を書いたとき |
| DSS410 | 文書プロパティの作成者・会社名など | low | off（`--metadata`） |
| DSS500 | ランダムな文字列（高エントロピー） | low | off（`--entropy`） |

行・セルに `doc-secret-scan:ignore` と書くと、その行・セルは検査しません。CI で PR を出した人にこの指定で検査を止めさせたくない場合は `--no-inline-ignore` を付けます（設定では `[scan] inline_ignore = false`）。

`[scan] exclude` / `extend_exclude` は、フォルダをたどるときだけでなく、直接指定したファイル（pre-commit・`--files-from`）にも当てます。

### GitHub Actions・pre-commit

- PR ごとに変わった資料だけを検査し、結果を code scanning に載せる例: [docs/github-actions.md](docs/github-actions.md)
- コミット前に止める pre-commit フックの例: [docs/pre-commit.md](docs/pre-commit.md)

## 構成図と技術

```mermaid
flowchart LR
  A[ファイル / フォルダ<br>--files-from] --> B[探索<br>除外パス・ロックファイル除外]
  B --> C{拡張子}
  C -->|docx / xlsx / pptx| Z[開く前の検査<br>展開後サイズ・圧縮率<br>DOCTYPE・セル数]
  Z --> D[Office 読み取り<br>部品ごと・壊れた部品は飛ばす]
  C -->|md / txt / json / yaml| E[テキスト読み取り<br>文字コード判定]
  C -->|csv / tsv| F[CSV 読み取り<br>列見出しつき]
  C -->|pdf 任意| G[pypdf]
  D & E & F & G --> H[TextChunk<br>文字・場所・左隣・列見出し]
  H --> I[NFKC 正規化]
  I --> J[ルール<br>正規表現 + Luhn / 検査用数字 / 桁数]
  J --> K[重なりの整理<br>具体的なルールを優先]
  K --> L[許可リスト]
  L --> M[ベースライン<br>場所 or 鍵つき HMAC で照合]
  M --> N[伏せ字にして出力<br>表 / JSON / SARIF]
  N --> O[終了コード 0 / 1 / 2 / 3]
```

- Python 3.12（標準ライブラリの `argparse`・`tomllib`・`csv`・`hmac`・`unicodedata`）
- 資料の読み取り: Word・PowerPoint は ZIP の中の XML を [lxml](https://pypi.org/project/lxml/) で直接読み、Excel は [openpyxl](https://pypi.org/project/openpyxl/)。PDF は任意で [pypdf](https://pypi.org/project/pypdf/)
- 開発: pytest・ruff。テスト用・デモ用の資料づくりに [python-docx](https://pypi.org/project/python-docx/)・[python-pptx](https://pypi.org/project/python-pptx/)。デモ GIF の撮影だけ Playwright と ffmpeg
- 依存の版は `pyproject.toml` と `requirements*.txt` で固定。GitHub Actions はコミットの SHA で固定

## 進み具合

| 機能 | 状態 |
|---|---|
| docx / xlsx / pptx の本文・表・コメント・ヘッダ/フッタ・ノート・図形・代替テキスト・リンク・グラフ・プロパティ | できている |
| 細工した資料への上限（ZIP 爆弾・巨大な結合範囲・一致の多い行・DOCTYPE） | できている（テストつき） |
| md / txt / csv / tsv / json / yaml（UTF-8・UTF-16・Shift_JIS） | できている |
| PDF（文字を持つもの） | できている（任意の依存） |
| パスワード・既知のキー/トークン・個人情報・社外秘の語・高エントロピー | できている |
| 表・JSON・SARIF 出力、終了コード | できている |
| 許可リスト・ベースライン（場所方式 / 鍵方式）・行内の無視指定 | できている |
| GitHub Actions・pre-commit の例 | できている（このリポジトリ公開前のため、実際の PR では未確認） |
| 旧形式（.doc / .xls / .ppt）、マクロ付き（.docm / .xlsm / .pptm） | まだ |
| 画像の中の文字（スクリーンショットに写ったパスワードなど） | まだ（OCR なし） |
| 資料に埋め込まれた別の資料（Word の中の Excel など） | まだ |

### できていないこと・限界

- **正規表現と検査式による判定なので、誤検知も見逃しもあります。** 例: パスワードは ASCII 文字だけのものを対象にしています。見出しの語は「パスワード」「暗証番号」「パスコード」「password」「pwd」「PIN」などの決まった呼び方だけで、独自の呼び方は拾えません。
- 見つけたキーが**本当に有効かは確かめません**（ネットワークに出ないため）。
- パスワードで保護された Office ファイル・PDF は読めず、「読めなかったファイル」として報告されます（終了コード 3）。
- Excel のピボットテーブル・名前の定義・入力規則、Word / PowerPoint の SmartArt の文字は読みません。
- 上限（展開後 64 MB・セル 100 万個など）を超える大きな資料は読まずに「読めなかったファイル」にします。`[scan] max_uncompressed_mb` / `max_cells` で広げられます。
- ベースラインを場所方式（既定）で使うと、同じ場所で値だけ変わった場合は新しい検出として出ません。値の変化も追いたい場合は鍵方式（`DOC_SECRET_SCAN_BASELINE_KEY`）を使ってください。
- PDF の上限は pypdf に任せています（ファイルの大きさの上限だけは共通）。
- 列見出しとして使うのは 1 行目だけです。
- SARIF の位置は、Office 資料では「ファイルと中の場所（例: `sheet1!D2`）」までです。GitHub の画面では行番号の強調はされません。
- 全角文字を NFKC で変換した行では、列番号を出しません（ずれるため）。

## AI の使い方の記録

- 設計・実装・テスト・文書・デモ GIF の作成は **Claude Code** で行いました。
- テスト用の Office 資料はテストの中で毎回生成し、キーらしき値も実行時に組み立てています（本物ではありません）。リポジトリに置いているバイナリの資料は、README のデモ用の `examples/demo/` だけです（生成スクリプトから作り直せます）。
- lint・テスト・README のコマンドは手元で実行して確かめました。
- 制作の文脈を持たない別のエージェントが敵対的レビューを行い、指摘（ZIP 爆弾・巨大なシート・一致の多い行での停止、ベースラインからの値の復元、読めない資料の見落とし、誤検知・見逃しなど）を、再現テストを先に書いてから直しました。

## ライセンス

[MIT](LICENSE)
