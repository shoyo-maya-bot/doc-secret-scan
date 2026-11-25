"""テキスト系（.md / .txt / .json / .yaml）と .csv の読み取り。"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from pathlib import Path

from ..models import Limits, TextChunk

_BOMS = [
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
]


class BinaryFileError(ValueError):
    pass


def decode_bytes(data: bytes) -> str:
    """UTF-8（BOM あり/なし）→ UTF-16（BOM あり）→ Shift_JIS（cp932）の順に試す。"""
    for bom, enc in _BOMS:
        if data.startswith(bom):
            return data.decode(enc, errors="replace")
    head = data[:8192]
    if b"\x00" in head:
        # BOM のない UTF-16: ASCII の多い文章なら、偶数か奇数の位置がほとんど NUL になる
        even, odd = head[0::2], head[1::2]
        for zeros, enc in ((odd, "utf-16-le"), (even, "utf-16-be")):
            if zeros and zeros.count(0) / len(zeros) > 0.6:
                try:
                    return data.decode(enc)
                except UnicodeDecodeError:
                    continue
        raise BinaryFileError("テキストではないようです（NUL 文字を含む）")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp932")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def extract_text_from_string(text: str) -> Iterator[TextChunk]:
    for i, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            yield TextChunk(text=line, location=f"line {i}", line=i)


def extract_text(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    yield from extract_text_from_string(decode_bytes(path.read_bytes()))


def extract_csv(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    """セルごとに取り出し、1 行目を列見出し・左隣のセルをラベルとして添える。

    CSV として読めないときは、行ごとのテキストとして検査する。
    """
    text = decode_bytes(path.read_bytes())
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(
            text[:4096], delimiters=",\t;"
        )
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows: list[tuple[int, list[str]]] = []
    try:
        for row in reader:
            rows.append((reader.line_num, row))
    except csv.Error:
        yield from extract_text_from_string(text)
        return
    header = rows[0][1] if rows else []
    for row_no, (line, row) in enumerate(rows, start=1):
        prev = ""
        for col_no, cell in enumerate(row, start=1):
            if cell.strip():
                yield TextChunk(
                    text=cell,
                    location=f"row {row_no}, col {col_no}",
                    line=line,
                    label=prev,
                    context=header[col_no - 1] if row_no > 1 and col_no <= len(header) else "",
                    kind="cell",
                )
            prev = cell
