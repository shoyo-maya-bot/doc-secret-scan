"""細工した資料でメモリ・時間を使い切らないこと、ベースラインから値を戻せないことの確認。

独立レビューの指摘（高 1〜4）の再現テスト。
"""

from __future__ import annotations

import json
import re
import time
import tracemalloc
import zipfile
from pathlib import Path

import openpyxl
import pytest

from doc_secret_scan.cli import main
from doc_secret_scan.config import parse_config
from doc_secret_scan.scanner import scan_paths

MB = 1024 * 1024


def measured_scan(path: Path, data: dict | None = None):
    """scan_paths を、かかった時間と Python のメモリの最大値つきで動かす。"""
    tracemalloc.start()
    start = time.perf_counter()
    try:
        result = scan_paths([path], parse_config(data or {}), base=path.parent)
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, elapsed, peak


def rewrite_part(path: Path, name: str, fn) -> None:
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == name:
                data = fn(data.decode("utf-8")).encode("utf-8")
            dst.writestr(item, data)
    tmp.replace(path)


# --- 高 1: 端と端にだけ値がある Excel ------------------------------------------


def test_xlsx_far_apart_cells_do_not_blow_up(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "password: Far-Cell-1"
    ws["XFD1048576"] = "end"
    p = tmp_path / "sparse.xlsx"
    wb.save(str(p))
    assert p.stat().st_size < 10_000

    result, elapsed, peak = measured_scan(p)
    assert result.errors == []
    assert [f.rule_id for f in result.findings] == ["DSS100"]
    assert elapsed < 10
    assert peak < 64 * MB


def test_xlsx_huge_merged_range_is_refused(tmp_path):
    # openpyxl は結合範囲のセルを 1 つずつ作るので、巨大な結合は読む前に断る
    wb = openpyxl.Workbook()
    wb.active["A1"] = "x"
    p = tmp_path / "merge.xlsx"
    wb.save(str(p))
    rewrite_part(
        p,
        "xl/worksheets/sheet1.xml",
        lambda x: x.replace(
            "</sheetData>",
            '</sheetData><mergeCells count="1"><mergeCell ref="B2:XFD1048576"/></mergeCells>',
        ),
    )
    result, elapsed, peak = measured_scan(p)
    assert result.errors and "セル" in result.errors[0].message
    assert elapsed < 10
    assert peak < 64 * MB


def test_xlsx_cell_count_limit(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in range(1, 201):
        ws.cell(row=r, column=1, value=r)
    p = tmp_path / "many.xlsx"
    wb.save(str(p))
    result, _, _ = measured_scan(p, {"scan": {"max_cells": 100}})
    assert result.errors and "セル" in result.errors[0].message


# --- 高 2: 一致がとても多い 1 行 ------------------------------------------------


def test_many_matches_in_one_line_is_linear(tmp_path):
    p = tmp_path / "many.txt"
    p.write_text(" ".join(f"u{i}@kumo.example" for i in range(20000)) + "\n", encoding="utf-8")
    result, elapsed, _ = measured_scan(p)
    assert elapsed < 10
    # 1 ファイルあたりの上限で打ち切り、そのことをエラーとして残す
    assert result.errors and "多すぎる" in result.errors[0].message
    assert len(result.findings) > 0


def test_large_minified_json(tmp_path):
    item = '{"id":%d,"mail":"u%d@kumo.example","tel":"090-0000-%04d","note":"abc def"}'
    body = "[" + ",".join(item % (i, i, i % 10000) for i in range(30000)) + "]"
    p = tmp_path / "big.json"
    p.write_text(body, encoding="utf-8")
    assert p.stat().st_size > 2 * MB
    _, elapsed, _ = measured_scan(p)
    assert elapsed < 30


# --- 高 3: ZIP 爆弾 ----------------------------------------------------------------


def _bomb_docx(path: Path, size: int) -> None:
    head = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>"
    )
    tail = "</w:t></w:r></w:p></w:body></w:document>"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"/>',
        )
        with zf.open("word/document.xml", "w", force_zip64=True) as f:
            f.write(head.encode())
            block = b"a" * MB
            for _ in range(size // MB):
                f.write(block)
            f.write(tail.encode())


def test_zip_bomb_docx_is_refused_quickly(tmp_path):
    p = tmp_path / "bomb.docx"
    _bomb_docx(p, 150 * MB)
    assert p.stat().st_size < 1 * MB
    result, elapsed, peak = measured_scan(p)
    assert result.errors
    assert elapsed < 10
    assert peak < 64 * MB


def test_doctype_in_office_part_is_refused(tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("PLACEHOLDER")
    p = tmp_path / "dtd.docx"
    d.save(str(p))
    rewrite_part(
        p,
        "word/document.xml",
        lambda x: x.replace(
            "<w:document", '<!DOCTYPE w:document [<!ENTITY e "x">]><w:document', 1
        ).replace("PLACEHOLDER", "&e;password=Hidden-After-1"),
    )
    result, _, _ = measured_scan(p)
    assert result.errors and "DOCTYPE" in result.errors[0].message


# --- 高 4: ベースラインから値を総当たりで戻せない ------------------------------------


def _baseline(tmp_path: Path, value: str, monkeypatch, key: str | None) -> dict:
    work = tmp_path / value
    work.mkdir()
    (work / "memo.md").write_text(f"暗証番号: {value}\n", encoding="utf-8")
    monkeypatch.chdir(work)
    if key is None:
        monkeypatch.delenv("DOC_SECRET_SCAN_BASELINE_KEY", raising=False)
    else:
        monkeypatch.setenv("DOC_SECRET_SCAN_BASELINE_KEY", key)
    assert main(["baseline", "."]) == 0
    return json.loads((work / ".doc-secret-scan-baseline.json").read_text(encoding="utf-8"))


def _entries(data: dict) -> list[dict]:
    return [{k: v for k, v in e.items()} for e in data["findings"]]


def test_baseline_without_key_holds_nothing_about_the_value(tmp_path, monkeypatch, capsys):
    a = _baseline(tmp_path, "4321", monkeypatch, None)
    b = _baseline(tmp_path, "9876", monkeypatch, None)
    # 値が違っても、記録される中身は同じ（値から計算したものが入っていない）
    assert _entries(a) == _entries(b)
    text = json.dumps(a, ensure_ascii=False)
    assert "4321" not in text and "salt" not in text
    assert a["findings"][0]["masked_value"] == "********"


def test_baseline_with_key_does_not_store_the_key(tmp_path, monkeypatch, capsys):
    key = "test-only-key-0123456789abcdef"
    a = _baseline(tmp_path, "4321", monkeypatch, key)
    b = _baseline(tmp_path, "9876", monkeypatch, key)
    assert a["mode"] == "keyed"
    assert _entries(a) != _entries(b)  # 鍵があれば、同じ場所で値が変わったことも分かる
    assert key not in json.dumps(a)

    # 鍵なしで鍵つきのベースラインを使おうとしたら、使い方の誤り
    monkeypatch.delenv("DOC_SECRET_SCAN_BASELINE_KEY")
    assert main(["scan", "-b", ".doc-secret-scan-baseline.json", "."]) == 2
    # 鍵が違っても誤り
    monkeypatch.setenv("DOC_SECRET_SCAN_BASELINE_KEY", "other-key")
    assert main(["scan", "-b", ".doc-secret-scan-baseline.json", "."]) == 2


@pytest.mark.parametrize(
    "rule_text", ["暗証番号: 4321", "TEL 090-0000-5678", "カード 4111 1111 1111 1111"]
)
def test_low_entropy_values_are_fully_masked(tmp_path, rule_text):
    p = tmp_path / "a.md"
    p.write_text(rule_text + "\n", encoding="utf-8")
    result = scan_paths([p], parse_config({}), base=tmp_path)
    assert result.findings
    for f in result.findings:
        assert f.masked == "********"
        assert not re.search(r"\d", f.masked)
