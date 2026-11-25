"""PDF の読み取り（任意。pypdf が入っているときだけ動く）。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from ..models import Limits, TextChunk


class PdfSupportMissing(RuntimeError):
    pass


def pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


def extract_pdf(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    try:
        import pypdf
    except ImportError:
        raise PdfSupportMissing(
            "PDF を読むには pypdf が必要です（pip install pypdf==7.1.1）"
        ) from None
    reader = pypdf.PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001 - pypdf は暗号の種類でいろいろな例外を出す
            raise ValueError("パスワード付きの PDF は読めません") from None
    for n, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        for i, line in enumerate(text.splitlines(), start=1):
            if line.strip():
                yield TextChunk(line, f"page {n}, line {i}")
    meta = reader.metadata or {}
    for key, label in (("/Author", "author"), ("/Title", "title"), ("/Subject", "subject"),
                       ("/Keywords", "keywords"), ("/Creator", "creator")):  # fmt: skip
        value = meta.get(key)
        if value:
            yield TextChunk(str(value), f"properties:{label}", label=label, kind="metadata")
