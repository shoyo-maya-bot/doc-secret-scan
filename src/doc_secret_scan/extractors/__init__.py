"""拡張子ごとの読み取り関数の振り分け。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

from ..models import Limits, TextChunk
from .office import extract_docx, extract_pptx, extract_xlsx
from .pdf import extract_pdf
from .text import extract_csv, extract_text

Extractor = Callable[[Path, Limits], Iterator[TextChunk]]

OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}

EXTRACTORS: dict[str, Extractor] = {
    ".docx": extract_docx,
    ".xlsx": extract_xlsx,
    ".pptx": extract_pptx,
    ".csv": extract_csv,
    ".tsv": extract_csv,
    ".md": extract_text,
    ".markdown": extract_text,
    ".txt": extract_text,
    ".json": extract_text,
    ".yaml": extract_text,
    ".yml": extract_text,
    ".pdf": extract_pdf,
}

SUPPORTED_EXTENSIONS = frozenset(EXTRACTORS)


def extractor_for(path: Path) -> Extractor | None:
    return EXTRACTORS.get(path.suffix.lower())
