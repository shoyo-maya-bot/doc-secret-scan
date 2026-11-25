# CTF・セキュリティの学習メモ

このツールの検出ルールをどう考えたかのメモです。守る側（資料から秘密情報を見つけて消す側）の話だけを書いています。

## 1. 秘密情報は「画面に見えない場所」に残る

CTF のフォレンジック問題では、Office ファイルのメタデータやコメント、隠しシートに答え（フラグ）が置かれていることがよくあります。実務の漏えいも同じ場所で起きます。

- `.docx` / `.xlsx` / `.pptx` は XML を ZIP にまとめたもの（[ECMA-376 Office Open XML](https://ecma-international.org/publications-and-standards/standards/ecma-376/)）。`unzip -l 資料.docx` で中の部品の一覧が見られます。
- 見落としやすい部品の例
  - `docProps/core.xml`・`docProps/app.xml`: 作成者・最終更新者・会社名
  - `word/comments.xml`: コメントと、その作成者
  - `word/document.xml` の `w:delText`: 変更履歴で「削除」した文字（画面では消えて見える）
  - `xl/worksheets/*.xml`: 隠しシート・隠し列も中身はそのまま
  - `ppt/notesSlides/*.xml`: 発表者用のノート
- そこで、このツールは本文より先に「どの部品を読むか」を決め、部品ごとに場所の名前（`comment 1`、`顧客一覧!D2`、`slide 3 / notes`）を付けて報告します。

## 2. 検出ルールの考え方

**「形」→「中身」→「文脈」の順に絞る**と、誤検知を減らしながら見逃しにくくできます。

| 段階 | 例 |
|---|---|
| 形（正規表現） | AWS アクセスキーは `AKIA` などで始まる 20 文字、GitHub トークンは `ghp_` などの接頭辞 |
| 中身（検査式） | カード番号は Luhn（ISO/IEC 7812）、マイナンバーは 12 桁目の検査用数字、電話番号は桁数 |
| 文脈 | 「パスワード」という見出しの隣のセル、「個人番号」という列見出し |

ほかに決めたこと:

- **接頭辞つきの形を優先する。** 既知の接頭辞を持つトークンは誤検知がほとんどないので重要度「高」。`token=...` のような汎用の書き方は「中」にし、同じ場所なら具体的なルールを残す。
- **「パスワード: 」の後ろが日本語なら拾わない。** 「パスワードは別途お送りします」のような説明文が資料には多いため、値は ASCII の文字だけに限った。伏せ字（`****`）やテンプレート（`${DB_PASSWORD}`）も除く。
- **全角は NFKC で半角にそろえる。** 「ＰＷ：ａｂｃ」も「PW:abc」と同じルールで拾える。
- **うるさいルールは既定でオフ。** 高エントロピー（ランダムな文字列らしさ）は、16 進の文字列が 1 文字あたり最大 4 ビット、Base64 が最大 6 ビットという違いを使って 4.0 をしきい値にしたが、それでも誤検知が出やすい。文書プロパティの作成者名も、ほぼすべての資料に入っているので既定ではオフ。
- **12 桁の数字は文脈を要求する。** 検査用数字は 10 個に 1 個くらいは偶然合う。最初は「4-4-4 の区切りがあれば文脈なしでも出す」にしていたが、レビューで受付番号のような 4-4-4 の数字の約 1 割が「高」で出ることを指摘され、区切りの有無にかかわらず「マイナンバー」「個人番号」が近くにあるときだけにした。
- **検査式が合っても別の番号のことがある。** JAN コード（13 桁）は Luhn とは別の検査式だが、それでも約 1 割は Luhn も通ってしまい、13 桁の Visa として出ていた。13 桁の Visa は扱わず、「商品コード」「品番」などの見出しがあればカード番号と見なさないようにした。
- **「見出し: 値」でも値でないことが多い。** 仕様書には `| password | VARCHAR(255) |`（列の型）、`password = getPassword()`（コード）、`Password: must be ...`（説明文）があふれている。どれも除外のテストを置いた。

## 3. 見つけた値を、さらに漏らさない

検査ツールの出力（CI のログ・SARIF・ベースライン）が新しい漏えい元になっては意味がありません。

- 出力は必ず伏せ字にする。最初はパスワードの先頭 1 文字・カード番号の末尾 4 桁などを見せていたが、候補の少ない値は「見えている文字と長さ」だけで総当たりの手間が大きく減るので、パスワード・電話番号・マイナンバー・カード番号は長さも出さない `********` にした。ランダムなトークンだけは、種類が分かるよう先頭と末尾を少し見せる（[OWASP Logging Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)、[CWE-532](https://cwe.mitre.org/data/definitions/532.html)）。
- ベースライン（既知の件の記録）は、最初「ファイルごとのランダムな salt をかぎにした HMAC」にしていた。だが salt が同じファイルに書いてあれば、暗証番号 4 桁は 1 万通り、携帯番号でも 1 億通りを試すだけで戻せてしまう（レビューで実際に数秒で戻された）。**salt は秘密ではない**ので、総当たりの対策にならない。
  - そこで既定は「値から何も計算しない」場所方式にした（同じ場所で値だけ変わると見逃す、という限界とひきかえ）。
  - 値の変化も追いたい場合だけ、リポジトリの外（環境変数・CI の Secret）に置いた鍵で HMAC を取る鍵方式を使う。鍵がファイルに無ければ、総当たりはできない。
- 見つけた後にやることは「資料から消す」だけでは足りない。一度共有・コミットした値は残っているものとして、**変更・無効化**する（[OWASP Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)、[GitHub: リポジトリから機密データを削除する](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)）。

## 4. 検査ツール自身を攻撃面にしない

検査ツールは「誰が作ったか分からない資料」を開くので、それ自体が狙われる前提で作りました。

- **XML の外部実体（XXE）を解決しない。** lxml のパーサーを `resolve_entities=False`・`no_network=True` で使う（[OWASP XXE Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/XML_External_Entity_Prevention_Cheat_Sheet.html)）。
- **ZIP 爆弾で止まらない。** 開く前に、部品を 1 つずつ実際に展開しながら、合計（64 MB）・部品 1 つ（32 MB）・圧縮率（100 倍）を数える。ZIP のヘッダに書かれた大きさは偽れるので、数え直すのが大事（[OWASP File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html)）。最初の版は上限が 500 MB とゆるく、展開後 150 MB の docx で 2 GB 以上のメモリを使っていた。
- **小さいのに巨大な Excel。** A1 と XFD1048576 にだけ値がある 5 KB の xlsx は、「使われている範囲」を全部なめると 170 億セルになる。実在するセルだけを回すようにした。結合範囲は openpyxl がセルを 1 つずつ作るので、開く前に XML の結合範囲の広さを数えて断る。
- **一致が多い行で止まらない。** 重なりの整理を「全部の組み合わせを比べる（O(n²)）」にしていて、一致が 2 万件ある 1 行で 11 秒、2.7 MB の 1 行 JSON で 151 秒かかっていた。開始位置の順に一度なめる方法に変え、1 ファイル 5000 件で打ち切って報告するようにした。
- **読めなかったものを「問題なし」にしない（fail-closed）。** 壊れた資料・パスワード付きの資料・上限超えで検査できなかった場合、以前は終了コード 0 だった。CI では「検査できなかった」は「安全」ではないので、終了コード 3 で止める。部品ごとに読むので、壊れたコメント 1 つで本文の検出まで消えることもない。
- **DOCTYPE を断る。** 外部実体を解決しない設定でも、内部実体の参照を挟むと「その後ろの文字が読み取りから消える」ことがある。資料の XML に DOCTYPE は要らないので、含む部品は読まない。
- **正規表現で止まらない（ReDoS）。** `a_a_a_...` のような長い 1 行で、`(?:[a-z0-9]+_)*password` 型の正規表現が途中の位置から照合をやり直し続け、極端に遅くなることがテスト中に見つかった。照合を始められる位置を「識別子の先頭」だけに絞って直し、長い細工文字列で時間を測る回帰テストを置いた（[OWASP: ReDoS](https://owasp.org/www-community/attacks/Regular_expression_Denial_of_Service_-_ReDoS)）。
- **資料由来の文字で端末を操作させない。** シート名などに ANSI エスケープや双方向制御文字が入っていても、表に出す前に `?` に置き換える（[CWE-150](https://cwe.mitre.org/data/definitions/150.html)、双方向制御文字の問題は [Trojan Source](https://trojansource.codes/) が詳しい）。
- **ネットワークに出ない。** キーが有効かどうかを外部に問い合わせる機能は、あえて付けていない（検査のたびに秘密情報を送ることになるため）。

## 5. CI と code scanning

- 結果は [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html) で出し、GitHub の code scanning に載せられるようにした（[GitHub: SARIF support for code scanning](https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning)）。ルールごとの `security-severity` で重要度の表示が決まる。
- GitHub 自体の [secret scanning](https://docs.github.com/en/code-security/secret-scanning/introduction/about-secret-scanning) は既知のキーの形に強い。このツールは「資料の中」「日本語の書き方」「個人情報」「社外秘の語」を受け持つ、という分担で考えた。

## 参考

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)（とくに [A04:2021 Insecure Design](https://owasp.org/Top10/A04_2021-Insecure_Design/) — 秘密情報を資料に書かずに済む仕組みを先に作る、という考え方）
- [CWE-798: ハードコードされた認証情報](https://cwe.mitre.org/data/definitions/798.html)・[CWE-312: 平文で保存された機密情報](https://cwe.mitre.org/data/definitions/312.html)
- IPA「[情報セキュリティ10大脅威 2025](https://www.ipa.go.jp/security/10threats/10threats2025.html)」
