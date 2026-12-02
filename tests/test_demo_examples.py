"""README のデモに使う examples/demo/ の資料が、期待どおりに検出されるか。

examples/demo/ は scripts/make_demo_docs.py で作った架空の資料（リポジトリに置いている）。
CI の「このリポジトリ自身の検査」からは .github/self-scan.toml で外している。
"""

from __future__ import annotations

import importlib.util
import json
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from doc_secret_scan.config import parse_config
from doc_secret_scan.reporters import render_json, render_sarif, render_table
from doc_secret_scan.scanner import scan_paths

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo"

EXPECTED = Counter(
    {
        ("DSS100", "提案書.pptx", "slide 2 / notes"): 1,
        ("DSS100", "見積書.xlsx", "sheet2 (hidden)!C2"): 1,
        ("DSS100", "議事録.docx", "comment 1"): 1,
        ("DSS110", "見積書.xlsx", "sheet1!E8 (comment)"): 1,
        ("DSS300", "議事録.docx", "paragraph 5"): 1,
        ("DSS310", "議事録.docx", "paragraph 5"): 1,
    }
)


def _load_generator():
    spec = importlib.util.spec_from_file_location(
        "make_demo_docs", ROOT / "scripts" / "make_demo_docs.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _summary(folder: Path) -> tuple[Counter, int, int, list]:
    result = scan_paths([folder], parse_config({}), base=folder)  # CLI の既定と同じ
    got = Counter((f.rule_id, Path(f.path).name, f.location) for f in result.findings)
    return got, result.files_scanned, result.suppressed_by_allowlist, result


def test_committed_demo_documents_give_expected_findings() -> None:
    got, files, allowed, result = _summary(DEMO)
    assert got == EXPECTED
    assert files == 3  # output.log・output.sarif は検査の対象外の形式
    assert allowed == 1  # info@example.com は文書用ドメインなので既定で除く
    assert not result.errors


def test_demo_output_never_contains_raw_values() -> None:
    gen = _load_generator()
    _, _, _, result = _summary(DEMO)
    outputs = [
        render_table(result),
        render_json(result),
        render_sarif(result),
        (DEMO / "output.log").read_text(encoding="utf-8"),
        (DEMO / "output.sarif").read_text(encoding="utf-8"),
    ]
    for value in gen.SECRET_VALUES:
        for text in outputs:
            assert value not in text


def test_committed_outputs_match_current_scan() -> None:
    """examples/demo/output.* が今の検査結果と食い違っていない（作り直し忘れの検出）。"""
    _, _, _, result = _summary(DEMO)
    sarif = json.loads((DEMO / "output.sarif").read_text(encoding="utf-8"))
    committed = sorted(r["message"]["text"] for r in sarif["runs"][0]["results"])
    fresh = json.loads(render_sarif(result))
    current = sorted(r["message"]["text"] for r in fresh["runs"][0]["results"])
    assert committed == current
    log = (DEMO / "output.log").read_text(encoding="utf-8")
    assert "6 件見つかりました（高 3 / 中 1 / 低 2）・3 ファイルを検査" in log


def test_generator_reproduces_committed_documents(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    pytest.importorskip("pptx")
    gen = _load_generator()
    gen.make_documents(tmp_path)
    got, files, allowed, _ = _summary(tmp_path)
    assert got == EXPECTED
    assert (files, allowed) == (3, 1)
    # 日時を固定しているので、作り直しても ZIP の中身は同じになる
    # （圧縮後のバイト列は zlib の版で変わりうるので、展開した部品どうしを比べる）
    for name in gen.FILES:
        assert _parts(tmp_path / name) == _parts(DEMO / name), name


def _parts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {i.filename: zf.read(i) for i in zf.infolist()}
