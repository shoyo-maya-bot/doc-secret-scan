"""README のデモに使う架空の資料を examples/demo/ に作る。

作るもの（会社・人・値はすべて架空）:
    見積書.xlsx  隠しシートに DB のパスワード、セルのコメントに API キー風の文字列
    議事録.docx  本文に先方担当のメールアドレス風・携帯電話番号風、Word のコメントにパスワード
    提案書.pptx  スライドのノートに「社外秘」のメモとデモ環境のパスワード

値はどれも本物のサービスのキーの形（AKIA… / ghp_… など）に合わせていない。
メールは予約済みのドメイン（.example / example.com）、電話番号は 090-0000-xxxx。

使い方（リポジトリの直下で。python-docx・python-pptx は requirements-dev.txt に入っている）:
    python scripts/make_demo_docs.py            # examples/demo/ に書き出す
    python scripts/make_demo_docs.py 出力先      # 別のフォルダに書き出す

同じ中身なら何度作っても同じバイト列になるよう、ZIP の日時と文書の作成日時を固定している。
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / "examples" / "demo"

# ZIP の中の日時と、文書プロパティの作成・更新日時（固定）
FIXED_ZIP_TIME = (2026, 12, 1, 9, 0, 0)
FIXED_W3CDTF = "2026-12-01T09:00:00Z"

COMPANY = "架空株式会社"
DB_PASSWORD = "Kakuu#Quote-2026"
API_KEY = "kk_demo_7Qm2Vx9Lp4Rt8Wz3"  # 本物のどのサービスの形でもない
MEETING_PASSWORD = "Kensho#0412"
NOTE_PASSWORD = "Teian-Demo#2026"
CONTACT_EMAIL = "hanako.kakuu@kakuu-corp.example"
CONTACT_PHONE = "090-0000-4821"
PUBLIC_EMAIL = "info@example.com"  # 文書用ドメインなので既定で拾わない（許可リスト）

# 検査で拾われるはずの元の値（テストで「出力に元の値が出ていない」ことを確かめるのに使う）
SECRET_VALUES = (
    DB_PASSWORD,
    API_KEY,
    MEETING_PASSWORD,
    NOTE_PASSWORD,
    CONTACT_EMAIL,
    CONTACT_PHONE,
)

FILES = ("見積書.xlsx", "議事録.docx", "提案書.pptx")


def _normalize(path: Path) -> None:
    """ZIP の日時・文書の作成日時を固定して、作るたびに中身が変わらないようにする。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/core.xml":
                text = data.decode("utf-8")
                text = re.sub(
                    r"(<dcterms:(created|modified)\b[^>]*>)[^<]*(</dcterms:\2>)",
                    rf"\g<1>{FIXED_W3CDTF}\g<3>",
                    text,
                )
                data = text.encode("utf-8")
            elif item.filename.startswith("word/comments"):
                # Word のコメントには書いた日時（w:date）が入る
                text = data.decode("utf-8")
                text = re.sub(r'(\sw:date=")[^"]*(")', rf"\g<1>{FIXED_W3CDTF}\g<2>", text)
                data = text.encode("utf-8")
            info = zipfile.ZipInfo(item.filename, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            dst.writestr(info, data, compresslevel=9)
    tmp.replace(path)


def make_xlsx(path: Path) -> None:
    import openpyxl
    from openpyxl.comments import Comment

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "見積書"
    ws["A1"] = "御見積書"
    ws["A3"] = f"{COMPANY} 御中"
    ws["A4"] = "件名: 見積管理システム 導入"
    ws.append([])
    ws.append(["品名", "数量", "単価", "金額", "備考"])
    ws.append(["見積管理システム ライセンス", 10, 12000, 120000, ""])
    ws.append(["初期設定・データ移行", 1, 300000, 300000, ""])
    ws.append(["外部 API 連携オプション", 1, 80000, 80000, "連携先の設定は当社で実施"])
    ws.append(["合計", "", "", 500000, ""])
    # 画面ではセルの右上の小さな三角でしか分からないコメント
    ws["E8"].comment = Comment(f"連携用の APIキー: {API_KEY}（本番と同じ）", "見本 次郎")

    # 非表示のシート（シートの一覧に出ない）
    hidden = wb.create_sheet("接続設定")
    hidden.sheet_state = "hidden"
    hidden.append(["接続先", "ユーザー", "パスワード"])
    hidden.append(["db01.kakuu-corp.example", "quote_app", DB_PASSWORD])

    wb.properties.creator = "見本 次郎"
    wb.properties.lastModifiedBy = "見本 次郎"
    wb.save(str(path))
    _normalize(path)


def make_docx(path: Path) -> None:
    import docx

    d = docx.Document()
    d.core_properties.author = "見本 次郎"
    d.core_properties.last_modified_by = "見本 次郎"
    d.sections[0].header.paragraphs[0].text = "社外秘"
    d.add_heading("定例会議 議事録（第 12 回）", level=1)
    d.add_paragraph("日時: 2026 年 11 月 20 日 14:00〜15:00")
    d.add_paragraph(f"出席: {COMPANY} 営業部 架空 花子 様 / 当社 見本 次郎")
    d.add_heading("1. 連絡先の確認", level=2)
    d.add_paragraph(f"先方担当の連絡先: {CONTACT_EMAIL} / {CONTACT_PHONE}（携帯）")
    d.add_paragraph(f"資料の送付先: {PUBLIC_EMAIL}（代表）")
    d.add_heading("2. 検証環境", level=2)
    p = d.add_paragraph("検証環境のパスワードは、当日口頭でお伝えする。")  # これは拾わない
    d.add_comment(p.runs, text=f"メモ: パスワード: {MEETING_PASSWORD}", author="見本 次郎")
    d.add_heading("3. 次回", level=2)
    d.add_paragraph("12 月 4 日（金）に見積の最終版を提出する。")
    d.save(str(path))
    _normalize(path)


def make_pptx(path: Path) -> None:
    import pptx

    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "見積管理システム 導入のご提案"
    s1.placeholders[1].text = f"{COMPANY} 御中 / 2026 年 12 月"

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "導入スケジュール"
    body = s2.placeholders[1].text_frame
    body.text = "1 月: 要件の確認"
    for line in ("2 月: データ移行・連携の設定", "3 月: 本番開始"):
        body.add_paragraph().text = line
    # 発表者だけが見るノート
    s2.notes_slide.notes_text_frame.text = (
        f"【社外秘】値引きは 15% まで。デモ環境 ID: demo-admin / password: {NOTE_PASSWORD}"
    )

    prs.core_properties.author = "見本 次郎"
    prs.core_properties.last_modified_by = "見本 次郎"
    prs.core_properties.revision = 1
    prs.save(str(path))
    _normalize(path)


def make_documents(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    xlsx, docx_, pptx_ = (folder / name for name in FILES)
    make_xlsx(xlsx)
    make_docx(docx_)
    make_pptx(pptx_)
    return [xlsx, docx_, pptx_]


def main(argv: list[str]) -> None:
    out = Path(argv[0]) if argv else DEMO_DIR
    for p in make_documents(out):
        print(f"書き出しました: {p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}")


if __name__ == "__main__":
    main(sys.argv[1:])
