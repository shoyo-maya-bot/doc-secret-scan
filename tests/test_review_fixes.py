"""独立レビューの指摘（中・低）の再現テスト。"""

from __future__ import annotations

import io
import json
import random
import zipfile
from pathlib import Path

import docx
import openpyxl
import pptx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from doc_secret_scan.cli import main
from doc_secret_scan.config import parse_config
from doc_secret_scan.models import Finding, ScanError, ScanResult, Severity
from doc_secret_scan.reporters import render_sarif, render_table
from doc_secret_scan.scanner import scan_paths
from doc_secret_scan.validators import luhn_valid
from test_rules import ids

import fakes


def scan(path: Path, data: dict | None = None) -> ScanResult:
    return scan_paths([path], parse_config(data or {}), base=path.parent)


def add_part(path: Path, name: str, data: str, replace: bool = False) -> None:
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            if replace and item.filename == name:
                continue
            dst.writestr(item, src.read(item.filename))
        dst.writestr(name, data)
    tmp.replace(path)


def edit_part(path: Path, name: str, fn) -> None:
    with zipfile.ZipFile(path) as zf:
        text = zf.read(name).decode("utf-8")
    add_part(path, name, fn(text), replace=True)


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(*args, cwd=None):
        if cwd is not None:
            monkeypatch.chdir(cwd)
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return _run


# --- 中 5: 読めなかったものを「問題なし」にしない -------------------------------


def _docx_with_comment(path: Path, body: str) -> None:
    d = docx.Document()
    p = d.add_paragraph(body)
    d.add_comment(p.runs, text="コメント", author="架空")
    d.save(str(path))


def test_broken_part_keeps_other_findings(tmp_path):
    p = tmp_path / "a.docx"
    _docx_with_comment(p, "password=Body-Pass-1")
    edit_part(p, "word/comments.xml", lambda x: x[: len(x) // 2])  # 途中で切れた XML
    result = scan(p)
    assert [f.rule_id for f in result.findings] == ["DSS100"]  # 本文の検出は残る
    assert result.errors and "comments.xml" in result.errors[0].message


def test_unreadable_files_exit_3(run, tmp_path):
    (tmp_path / "clean.md").write_text("問題なし\n", encoding="utf-8")
    _docx_with_comment(tmp_path / "broken.docx", "きれいな本文")
    edit_part(tmp_path / "broken.docx", "word/comments.xml", lambda x: x[:20])
    assert run("scan", ".", cwd=tmp_path)[0] == 3
    assert run("scan", "--ignore-errors", ".", cwd=tmp_path)[0] == 0


def test_encrypted_office_file_exit_3(run, tmp_path):
    # パスワード付きの Office 資料は ZIP ではなく OLE 形式になる
    (tmp_path / "locked.xlsx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    code, out, _ = run("scan", ".", cwd=tmp_path)
    assert code == 3
    assert "パスワード付き" in out


def test_files_from_missing_and_leading_space(run, tmp_path):
    (tmp_path / " lead.md").write_text("password=Lead-Space-1\n", encoding="utf-8")
    lst = tmp_path / "list.txt"
    lst.write_text(" lead.md\n", encoding="utf-8")
    code, out, _ = run("scan", "-f", "json", "--files-from", str(lst), cwd=tmp_path)
    assert code == 1
    assert json.loads(out)["findings"][0]["path"] == " lead.md"
    lst.write_text("gone.md\n", encoding="utf-8")
    assert run("scan", "--files-from", str(lst), cwd=tmp_path)[0] == 3


def test_over_limit_exit_3(run, tmp_path):
    (tmp_path / ".doc-secret-scan.toml").write_text("[scan]\nmax_file_mb = 0.0001\n", "utf-8")
    (tmp_path / "a.md").write_text("x" * 1000 + "\n", encoding="utf-8")
    assert run("scan", ".", cwd=tmp_path)[0] == 3


# --- 中 6: 誤検知（JAN コード・受付番号） ----------------------------------------


def _jan(rng: random.Random) -> str:
    body = "49" + "".join(str(rng.randrange(10)) for _ in range(10))
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(body))
    return body + str((10 - total % 10) % 10)


def test_jan_codes_are_not_cards():
    rng = random.Random(0)
    codes = [_jan(rng) for _ in range(1000)]
    assert sum(luhn_valid(c) for c in codes) > 50  # Luhn だけなら 1 割ほど合ってしまう
    assert not any("DSS330" in ids(f"商品 {c}") for c in codes)
    # 16 桁でも、商品コードの見出しがあればカード番号として扱わない
    assert "DSS330" not in ids("4111111111111111", context="商品コード", kind="cell")
    assert "DSS330" in ids("4111111111111111")


def test_receipt_numbers_are_not_my_numbers():
    rng = random.Random(1)
    nums = ["-".join(f"{rng.randrange(10000):04d}" for _ in range(3)) for _ in range(1000)]
    assert not any("DSS320" in ids(f"受付番号 {n}") for n in nums)
    assert "DSS320" in ids(
        f"個人番号 {fakes.MY_NUMBER[:4]}-{fakes.MY_NUMBER[4:8]}-{fakes.MY_NUMBER[8:]}"
    )


# --- 中 7: 仕様書の誤検知 -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "| password | VARCHAR(255) |",
        "| pin | NUMBER(4) |",
        "Password: must be at least 12 characters",
        "Reset password: click the link",
        "PW: same as above",
        "password = getPassword()",
        "password: !vault |",
        "password: varchar",
    ],
)
def test_spec_documents_are_not_passwords(text):
    assert "DSS100" not in ids(text)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("パスワードは「Kakko-Pass-12」です", "Kakko-Pass-12"),
        ("パスワード:「Kakko-Pass-12」", "Kakko-Pass-12"),
        ("パスワード【Kakko-Pass-12】", "Kakko-Pass-12"),
        ("パスワード　Kakko-Pass-12", "Kakko-Pass-12"),  # 全角スペース
        ("password: correcthorsebatterystaple", "correcthorsebatterystaple"),
    ],
)
def test_bracket_and_space_separators(text, value):
    from test_rules import hits

    assert ("DSS100", value) in hits(text)


# --- 中 8: 見逃し ---------------------------------------------------------------


def test_word_table_with_merged_header_and_nested_table(tmp_path):
    d = docx.Document()
    t = d.add_table(rows=2, cols=3)
    t.cell(0, 0).merge(t.cell(0, 1)).text = "アカウント"
    t.cell(0, 2).text = "パスワード"
    t.cell(1, 0).text, t.cell(1, 1).text, t.cell(1, 2).text = "ops", "運用", "Grid-Pass-1"
    outer = d.add_table(rows=1, cols=1)
    inner = outer.cell(0, 0).add_table(rows=1, cols=2)
    inner.cell(0, 0).text, inner.cell(0, 1).text = "パスワード", "Nest-Pass-1"
    p = tmp_path / "t.docx"
    d.save(str(p))
    found = {(f.rule_id, f.location) for f in scan(p).findings}
    assert ("DSS100", "table 1 r2c3") in found
    assert ("DSS100", "table 2 r1c1 / table 1 r1c2") in found


def test_excel_merged_label(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "パスワード"
    ws.merge_cells("A1:B1")
    ws["C1"] = "Merged-Pass-1"
    p = tmp_path / "m.xlsx"
    wb.save(str(p))
    assert [(f.rule_id, f.location) for f in scan(p).findings] == [("DSS100", "sheet1!C1")]


def test_pptx_modern_comment_reply(tmp_path):
    prs = pptx.Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    p = tmp_path / "c.pptx"
    prs.save(str(p))
    xml = (
        '<p188:cmLst xmlns:p188="http://schemas.microsoft.com/office/powerpoint/2018/8/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p188:cm id="{1}"><p188:txBody><a:p><a:r><a:t>見てください</a:t></a:r></a:p>'
        '</p188:txBody><p188:replyLst><p188:reply id="{2}"><p188:txBody><a:p><a:r>'
        f"<a:t>{fakes.GITHUB_TOKEN} を使って</a:t></a:r></a:p></p188:txBody></p188:reply>"
        "</p188:replyLst></p188:cm></p188:cmLst>"
    )
    add_part(p, "ppt/comments/modernComment_100_1.xml", xml)
    assert [f.rule_id for f in scan(p).findings] == ["DSS210"]


def test_excel_cached_formula_value(tmp_path):
    wb = openpyxl.Workbook()
    wb.active["A1"] = '=CONCAT("pass","word=Cached-Pass-1")'
    p = tmp_path / "f.xlsx"
    wb.save(str(p))
    edit_part(
        p,
        "xl/worksheets/sheet1.xml",
        lambda x: x.replace('<c r="A1"', '<c r="A1" t="str"', 1).replace(
            "</f>", "</f><v>password=Cached-Pass-1</v>", 1
        ),
    )
    found = {(f.rule_id, f.location) for f in scan(p).findings}
    assert ("DSS100", "sheet1!A1 (value)") in found


def test_word_field_code_link_and_alt_text(tmp_path):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from PIL import Image

    d = docx.Document()
    para = d.add_paragraph("リンク")
    para._p.append(
        parse_xml(
            f'<w:r {nsdecls("w")}><w:instrText>HYPERLINK "https://ops:Field-Pass-1@db.example/"'
            "</w:instrText></w:r>"
        )
    )
    d.part.relate_to("https://ops:Link-Pass-2@files.example/", RT.HYPERLINK, is_external=True)
    img = io.BytesIO()
    Image.new("RGB", (4, 4)).save(img, format="PNG")
    img.seek(0)
    d.add_picture(img)
    doc_pr = d.inline_shapes[0]._inline.docPr
    doc_pr.set("descr", f"画面: {fakes.AWS_KEY_ID}")
    p = tmp_path / "f.docx"
    d.save(str(p))
    found = {(f.rule_id, f.location) for f in scan(p).findings}
    assert ("DSS102", "paragraph 1 (field)") in found
    assert ("DSS102", "link in document.xml") in found
    assert ("DSS200", "paragraph 2 (alt text)") in found


def test_pptx_chart_text(tmp_path):
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    data = CategoryChartData()
    data.categories = ["A", "B"]
    data.add_series(f"token {fakes.SLACK_TOKEN}", (1, 2))
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(4), Inches(3), data)
    p = tmp_path / "chart.pptx"
    prs.save(str(p))
    assert "DSS220" in {f.rule_id for f in scan(p).findings}


# --- 中 9: 名前を場所に出さない -------------------------------------------------


def test_sheet_and_property_names_are_not_in_locations(tmp_path, run):
    wb = openpyxl.Workbook()
    wb.active.title = "pw=SheetName-Pass1"
    wb.active["A1"] = "password=Cell-Pass-1"
    p = tmp_path / "n.xlsx"
    wb.save(str(p))
    custom = (
        '<?xml version="1.0" encoding="UTF-8"?><Properties xmlns="http://schemas.openxmlformats.org/'
        'officeDocument/2006/custom-properties" xmlns:vt="http://schemas.openxmlformats.org/'
        'officeDocument/2006/docPropsVTypes">'
        '<property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" '
        f'pid="2" name="{fakes.GITHUB_TOKEN}"><vt:lpwstr>memo</vt:lpwstr></property></Properties>'
    )
    add_part(p, "docProps/custom.xml", custom)
    code, out, _ = run("scan", "-f", "json", ".", cwd=tmp_path)
    data = json.loads(out)
    text = json.dumps(data, ensure_ascii=False)
    assert "SheetName-Pass1" not in text and fakes.GITHUB_TOKEN not in text
    locations = {(f["rule_id"], f["location"]) for f in data["findings"]}
    assert ("DSS100", "sheet1 (name)") in locations  # シート名も検査はする
    assert ("DSS210", "custom property 1 (name)") in locations


# --- 低 10〜12 ------------------------------------------------------------------


def test_stderr_errors_are_sanitized(run, tmp_path, capsys):
    from doc_secret_scan.cli import _print_errors

    _print_errors(ScanResult(errors=[ScanError("a\x1b[2J.docx", "broken‮")]))
    err = capsys.readouterr().err
    assert "\x1b" not in err and "‮" not in err


def test_exclude_applies_to_files_from(run, tmp_path):
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "x.md").write_text("password=Vendor-Pass-1\n", encoding="utf-8")
    (tmp_path / ".doc-secret-scan.toml").write_text(
        '[scan]\nextend_exclude = ["vendor/**"]\n', "utf-8"
    )
    (tmp_path / "list.txt").write_text("vendor/x.md\n", encoding="utf-8")
    assert run("scan", "--files-from", "list.txt", cwd=tmp_path)[0] == 0
    assert run("scan", "vendor/x.md", cwd=tmp_path)[0] == 0


def test_textbox_choice_and_fallback_are_read_once(tmp_path):
    d = docx.Document()
    box = "<w:txbxContent><w:p><w:r><w:t>PW: Box-Pass-77</w:t></w:r></w:p></w:txbxContent>"
    d.add_paragraph()._p.append(
        parse_xml(
            f"<w:r {nsdecls('w')} "
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
            'xmlns:v="urn:schemas-microsoft-com:vml"><mc:AlternateContent>'
            f'<mc:Choice Requires="wps"><wps:txbx>{box}</wps:txbx></mc:Choice>'
            f"<mc:Fallback><w:pict><v:shape><v:textbox>{box}</v:textbox></v:shape></w:pict>"
            "</mc:Fallback></mc:AlternateContent></w:r>"
        )
    )
    p = tmp_path / "box.docx"
    d.save(str(p))
    assert [f.location for f in scan(p).findings] == ["paragraph 1 / textbox 1"]


def _finding(path: str, location: str, line: int | None = None) -> Finding:
    return Finding(
        "DSS100", "パスワード", Severity.HIGH, path, location, "v", "********", line=line
    )


def test_table_uses_natural_order():
    result = ScanResult(
        findings=[_finding("a.md", "line 10", 10), _finding("a.md", "line 3", 3)], files_scanned=1
    )
    text = render_table(result)
    assert text.index("line 3") < text.index("line 10")


def test_sarif_uri_is_percent_encoded():
    sarif = json.loads(
        render_sarif(ScanResult(findings=[_finding("資料/a b.docx", "paragraph 1")]))
    )
    uri = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"][
        "uri"
    ]
    assert uri == "%E8%B3%87%E6%96%99/a%20b.docx"


def test_paths_outside_cwd_are_not_absolute(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.md").write_text("password=Out-Pass-1\n", encoding="utf-8")
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    result = scan_paths([outside], parse_config({}), base=elsewhere)
    assert [f.path for f in result.findings] == ["outside/a.md"]
    result = scan_paths([outside / "a.md"], parse_config({}), base=elsewhere)
    assert [f.path for f in result.findings] == ["a.md"]


def test_no_inline_ignore(run, tmp_path):
    (tmp_path / "a.md").write_text("password=Ign-Pass-1 doc-secret-scan:ignore\n", "utf-8")
    assert run("scan", ".", cwd=tmp_path)[0] == 0
    assert run("scan", "--no-inline-ignore", ".", cwd=tmp_path)[0] == 1


def test_utf16_without_bom(tmp_path):
    (tmp_path / "u.txt").write_bytes("password=Utf16-Pass-1\n".encode("utf-16-le"))
    assert [f.rule_id for f in scan(tmp_path / "u.txt").findings] == ["DSS100"]
