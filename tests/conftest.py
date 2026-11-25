"""テスト用の Office 資料は、毎回ここで python-docx / openpyxl / python-pptx から作る。

リポジトリにバイナリの資料は置かない。中身はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import docx
import openpyxl
import pptx
import pytest
from openpyxl.comments import Comment
from pptx.util import Inches

import fakes


def make_docx(path: Path) -> Path:
    d = docx.Document()
    d.core_properties.author = "山田 太郎"
    d.core_properties.last_modified_by = "架空 花子"
    d.add_heading("サーバー作業手順（架空）", level=1)
    p = d.add_paragraph("作業用の管理者パスワード：Kumo-Admin-2026")
    d.add_paragraph("パスワードは別途メールでお送りします。")
    d.add_paragraph(f"CI のキー {fakes.AWS_KEY_ID} は後で消す")
    t = d.add_table(rows=3, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "項目", "値"
    t.cell(1, 0).text, t.cell(1, 1).text = "ログイン ID", "ops-admin"
    t.cell(2, 0).text, t.cell(2, 1).text = "パスワード", "Blue-Sky-77"
    sec = d.sections[0]
    sec.header.paragraphs[0].text = "社外秘 くもまど商会 向け"
    sec.footer.paragraphs[0].text = "問い合わせ hanako@kumomado.example"
    d.add_comment(p.runs, text=f"このトークン {fakes.GITHUB_TOKEN} も使える", author="架空 次郎")
    d.save(str(path))
    fakes.set_company(path, "株式会社くもまど商会")
    return path


def make_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "顧客一覧"
    ws.append(["氏名", "メール", "電話", "個人番号", "カード", "パスワード"])
    ws.append(["架空 一郎", "ichiro@kumomado.example", "090-0000-5678", int(fakes.MY_NUMBER),
               fakes.CARD_VISA, "Ichiro#2026"])  # fmt: skip
    ws.append(["架空 二郎", "jiro@example.com", "03-0000-1234", 123456789012, "", "********"])
    ws["A2"].comment = Comment("本人確認済み。連絡は ichiro@kumomado.example へ", "架空 花子")
    ws.oddHeader.center.text = "案件 ASAGI-2026 社外秘"
    hidden = wb.create_sheet("設定")
    hidden.sheet_state = "hidden"
    hidden["A1"], hidden["B1"] = "slack", fakes.SLACK_TOKEN
    wb.properties.creator = "山田 太郎"
    wb.save(str(path))
    return path


def make_pptx(path: Path) -> Path:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "提案資料（架空）"
    s1.placeholders[1].text = "くもまど商会様 向け"
    s1.notes_slide.notes_text_frame.text = "デモ環境の password: Demo-Pass-99"
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    box = s2.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    box.text_frame.text = f"Webhook: {fakes.SLACK_WEBHOOK}"
    group = s2.shapes.add_group_shape()
    inner = group.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1))
    inner.text_frame.text = "担当 taro@kumomado.example"
    tbl = s2.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(4), Inches(1)).table
    tbl.cell(0, 0).text, tbl.cell(0, 1).text = "API キー", "メモ"
    tbl.cell(1, 0).text, tbl.cell(1, 1).text = fakes.GOOGLE_KEY, "検証用"
    prs.core_properties.author = "山田 太郎"
    prs.save(str(path))
    return path


@pytest.fixture
def docx_file(tmp_path: Path) -> Path:
    return make_docx(tmp_path / "手順書.docx")


@pytest.fixture
def xlsx_file(tmp_path: Path) -> Path:
    return make_xlsx(tmp_path / "顧客一覧.xlsx")


@pytest.fixture
def pptx_file(tmp_path: Path) -> Path:
    return make_pptx(tmp_path / "提案.pptx")


@pytest.fixture
def sample_dir(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    make_docx(root / "docs" / "手順書.docx")
    make_xlsx(root / "docs" / "顧客一覧.xlsx")
    (root / "README.md").write_text(
        "# 説明\n問い合わせは info@example.com まで\n", encoding="utf-8"
    )
    (root / "docs" / "clean.txt").write_text("何も問題のないメモ\n", encoding="utf-8")
    return root


@pytest.fixture
def clean_dir(tmp_path: Path) -> Path:
    root = tmp_path / "clean"
    root.mkdir()
    (root / "a.md").write_text("# 見出し\nパスワードは別途お知らせします。\n", encoding="utf-8")
    d = docx.Document()
    d.add_paragraph("きれいな文書")
    d.save(str(root / "b.docx"))
    return root
