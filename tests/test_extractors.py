import zipfile
from pathlib import Path

import pytest

from doc_secret_scan.config import parse_config
from doc_secret_scan.extractors.office import (
    UnsafeArchiveError,
    check_archive,
    extract_docx,
    extract_pptx,
    extract_xlsx,
)
from doc_secret_scan.extractors.text import decode_bytes, extract_csv
from doc_secret_scan.models import Limits
from doc_secret_scan.rules import active_rules
from doc_secret_scan.scanner import scan_file, scan_paths

import fakes

TERMS = {
    "terms": [{"name": "取引先", "term": "くもまど商会"}, {"name": "案件", "pattern": r"ASAGI-\d+"}]
}


def found(path: Path, data: dict | None = None):
    """許可リストまで通した結果（scan_paths と同じ道筋）。"""
    result = scan_paths([path], parse_config(data or {}), base=path.parent)
    assert result.errors == []
    return result.findings


def by_rule(findings):
    out: dict[str, list] = {}
    for f in findings:
        out.setdefault(f.rule_id, []).append(f)
    return out


def test_docx_reads_body_table_header_footer_comment_properties(docx_file):
    chunks = list(extract_docx(docx_file))
    locations = {c.location for c in chunks}
    assert any(loc.startswith("header1 paragraph") for loc in locations)
    assert any(loc.startswith("footer1 paragraph") for loc in locations)
    assert "comment 1" in locations
    meta = {c.label: c.text for c in chunks if c.kind == "metadata"}
    assert meta["author"] == "山田 太郎"
    assert meta["last_modified_by"] == "架空 花子"
    assert meta["company"] == "株式会社くもまど商会"
    assert meta["comment author"] == "架空 次郎"

    r = by_rule(found(docx_file, {**TERMS, "rules": {"enable": ["DSS410"]}}))
    pw = {f.location: f for f in r["DSS100"]}
    assert "paragraph 2" in pw  # 本文の「パスワード：…」
    assert pw["table 1 r3c2"].note == "表の見出しから判定"  # 表の左隣のセル
    assert len(pw) == 2  # 「別途メールで」の行は拾わない
    assert r["DSS200"][0].location == "paragraph 4"
    assert r["DSS210"][0].location == "comment 1"
    assert r["DSS300"][0].location.startswith("footer")
    term_locations = {f.location for f in r["DSS400"]}
    assert any(loc.startswith("header") for loc in term_locations)
    assert "properties:company" in term_locations
    assert {f.location for f in r["DSS410"]} >= {"properties:author", "properties:company"}


def test_docx_values_are_masked(docx_file):
    cfg = parse_config({})
    for f in scan_file(docx_file, docx_file.name, cfg, active_rules(cfg)):
        assert f.masked != f.value
        assert f.value not in f.to_dict().values()


def test_xlsx_reads_cells_comments_hidden_sheet_header(xlsx_file):
    chunks = list(extract_xlsx(xlsx_file))
    assert any(c.location == "sheet1!A2 (comment)" for c in chunks)
    assert any(c.location == "sheet1 (oddHeader center)" for c in chunks)
    assert any(c.location == "sheet2 (hidden)!B1" for c in chunks)

    r = by_rule(found(xlsx_file, TERMS))
    assert [f.location for f in r["DSS100"]] == ["sheet1!F2"]  # 列見出し「パスワード」から判定
    assert [f.location for f in r["DSS320"]] == ["sheet1!D2"]  # 検査用数字が合う方だけ
    assert [f.location for f in r["DSS330"]] == ["sheet1!E2"]
    assert {f.location for f in r["DSS310"]} == {"sheet1!C2", "sheet1!C3"}
    # example.com は既定の許可リストで消える。コメントの中のアドレスは拾う
    assert {f.location for f in r["DSS300"]} == {"sheet1!B2", "sheet1!A2 (comment)"}
    assert r["DSS220"][0].location == "sheet2 (hidden)!B1"  # 隠しシート
    assert r["DSS400"][0].location == "sheet1 (oddHeader center)"


def test_pptx_reads_shapes_groups_tables_notes(pptx_file):
    r = by_rule(found(pptx_file, TERMS))
    assert r["DSS100"][0].location == "slide 1 / notes"
    assert r["DSS221"][0].location == "slide 2 / shape 1"
    assert r["DSS300"][0].location == "slide 2 / shape 2 / shape 1"  # グループの中
    assert r["DSS230"][0].location.endswith("r2c1")
    assert any(f.location.startswith("slide 1 /") for f in r["DSS400"])
    meta = {c.label: c.text for c in extract_pptx(pptx_file) if c.kind == "metadata"}
    assert meta["author"] == "山田 太郎"


def test_text_formats(tmp_path):
    (tmp_path / "a.md").write_text(
        f"# メモ\n- PW: Hoshi-2026\n- {fakes.PRIVATE_KEY_HEADER}\n", "utf-8"
    )
    (tmp_path / "b.json").write_text('{"user": "app", "password": "S3cret-Value"}\n', "utf-8")
    (tmp_path / "c.yaml").write_text(f"slack:\n  token: {fakes.SLACK_TOKEN}\n", "utf-8")
    (tmp_path / "d.txt").write_bytes("パスワード：Sjis-Pass1\n".encode("cp932"))
    (tmp_path / "e.csv").write_text(
        "name,email,password\n架空 一郎,ichiro@kumomado.example,Csv-Pass-1\n", "utf-8"
    )
    (tmp_path / "ignored.bin").write_bytes(b"\x00password=abcd1234")
    result = scan_paths([tmp_path], parse_config({}), base=tmp_path)
    got = {(f.path, f.rule_id, f.location) for f in result.findings}
    assert ("a.md", "DSS100", "line 2") in got
    assert ("a.md", "DSS260", "line 3") in got
    assert ("b.json", "DSS100", "line 1") in got
    assert ("c.yaml", "DSS220", "line 2") in got
    assert ("d.txt", "DSS100", "line 1") in got  # Shift_JIS も読める
    assert ("e.csv", "DSS100", "row 2, col 3") in got
    assert ("e.csv", "DSS300", "row 2, col 2") in got
    assert result.files_scanned == 5
    md = next(f for f in result.findings if f.path == "a.md" and f.rule_id == "DSS100")
    assert (md.line, md.column) == (2, 7)


def test_decode_bytes():
    assert decode_bytes("あ".encode("utf-8-sig")) == "あ"
    assert decode_bytes("あ".encode("utf-16")) == "あ"
    assert decode_bytes("あ".encode("cp932")) == "あ"


def test_csv_header_context(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("id,個人番号\n1," + fakes.MY_NUMBER + "\n", "utf-8")
    cells = [c for c in extract_csv(p) if c.text == fakes.MY_NUMBER]
    assert cells[0].context == "個人番号"
    assert [f.rule_id for f in found(p)] == ["DSS320"]


def test_pdf(tmp_path):
    pytest.importorskip("pypdf")
    p = tmp_path / "memo.pdf"
    p.write_bytes(
        fakes.minimal_pdf(["Server memo", f"key {fakes.AWS_KEY_ID}", "password: Pdf-Pass-01"])
    )
    rules = {f.rule_id for f in found(p)}
    assert {"DSS200", "DSS100"} <= rules


def test_broken_office_file_is_reported_not_crashed(tmp_path):
    (tmp_path / "broken.docx").write_bytes(b"not a zip")
    (tmp_path / "ok.md").write_text("password=abcd1234\n", "utf-8")
    result = scan_paths([tmp_path], parse_config({}), base=tmp_path)
    assert [e.path for e in result.errors] == ["broken.docx"]
    assert result.files_scanned == 1
    assert len(result.findings) == 1


def test_zip_bomb_guard(tmp_path):
    p = tmp_path / "big.xlsx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/huge.xml", b"0" * (3 * 1024 * 1024))
    with pytest.raises(UnsafeArchiveError):
        check_archive(p, Limits(max_uncompressed_bytes=1024 * 1024))


def test_excludes_and_lock_files(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.md").write_text("password=abcd1234\n", "utf-8")
    (tmp_path / "~$手順書.docx").write_bytes(b"lock")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "y.md").write_text("password=abcd1234\n", "utf-8")
    cfg = parse_config({"scan": {"extend_exclude": ["vendor/**"]}})
    result = scan_paths([tmp_path], cfg, base=tmp_path)
    assert result.files_scanned == 0
    assert result.errors == []


def test_docx_deleted_text_and_textbox(tmp_path):
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    d = docx.Document()
    p = d.add_paragraph("変更履歴つきの段落")
    # 変更履歴で「削除」した文字（画面では消えて見えるがファイルには残る）
    p._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="1" w:author="x" w:date="2026-01-01T00:00:00Z">'
            "<w:r><w:delText>password=Deleted-Pass-1</w:delText></w:r></w:del>"
        )
    )
    # テキストボックス（VML の簡単な形）
    q = d.add_paragraph()
    q._p.append(
        parse_xml(
            f'<w:r {nsdecls("w")} xmlns:v="urn:schemas-microsoft-com:vml">'
            "<w:pict><v:shape><v:textbox><w:txbxContent>"
            "<w:p><w:r><w:t>PW: Textbox-Pass-2</w:t></w:r></w:p>"
            "</w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
        )
    )
    path = tmp_path / "rev.docx"
    d.save(str(path))
    r = by_rule(found(path))
    assert {f.location for f in r["DSS100"]} == {"paragraph 1", "paragraph 2 / textbox 1"}
