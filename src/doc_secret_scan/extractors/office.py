"""Office 資料（.docx / .xlsx / .pptx）からテキストを取り出す。

本文だけでなく、人が見落としやすい場所も読む:
表・コメント・ヘッダ/フッタ・脚注・テキストボックス・変更履歴で消した文字・
スライドのノート・図形・スライドマスター・文書のプロパティ（作成者・会社名など）。
"""

from __future__ import annotations

import posixpath
import re
import warnings
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

from lxml import etree

from ..models import TextChunk

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


W_P, W_T, W_DEL, W_TAB, W_BR, W_CR = (_w(t) for t in ("p", "t", "delText", "tab", "br", "cr"))
W_TBL, W_TR, W_TC, W_SDT, W_SDTC = (_w(t) for t in ("tbl", "tr", "tc", "sdt", "sdtContent"))
W_TXBX, W_COMMENT = _w("txbxContent"), _w("comment")
A_P, A_T, A_BR = f"{{{A_NS}}}p", f"{{{A_NS}}}t", f"{{{A_NS}}}br"

# docProps/core.xml の要素名 → 表示名
CORE_PROPS = {
    "creator": "author",
    "lastModifiedBy": "last_modified_by",
    "title": "title",
    "subject": "subject",
    "keywords": "keywords",
    "description": "comments",
    "category": "category",
    "contentStatus": "content_status",
    "identifier": "identifier",
    "version": "version",
}

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


class UnsafeArchiveError(ValueError):
    pass


def check_archive(path: Path, max_uncompressed_bytes: int) -> None:
    """展開後の大きさを先に確かめる（ZIP 爆弾で止まらないように）。"""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as e:
        raise UnsafeArchiveError(f"Office 形式（ZIP）として読めません: {e}") from None
    if len(infos) > 20000:
        raise UnsafeArchiveError("中のファイルが多すぎます")
    total = sum(i.file_size for i in infos)
    if total > max_uncompressed_bytes:
        raise UnsafeArchiveError(f"展開後の大きさが上限を超えます（{total // (1024 * 1024)} MB）")


def _parse(data: bytes) -> etree._Element:
    return etree.fromstring(data, parser=_PARSER)


def _zip_parts(path: Path, pattern: str) -> Iterator[tuple[str, etree._Element]]:
    rx = re.compile(pattern)
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            if rx.match(name):
                try:
                    yield name, _parse(zf.read(name))
                except etree.XMLSyntaxError:
                    continue


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# ---------------------------------------------------------------------------
# 文書のプロパティ（3 形式共通）
# ---------------------------------------------------------------------------


def _metadata(path: Path) -> Iterator[TextChunk]:
    for _name, root in _zip_parts(path, r"^docProps/core\.xml$"):
        for el in root:
            label = CORE_PROPS.get(_local(el.tag))
            if label and (el.text or "").strip():
                yield TextChunk(el.text or "", f"properties:{label}", label=label, kind="metadata")
    for _name, root in _zip_parts(path, r"^docProps/app\.xml$"):
        for el in root:
            key = _local(el.tag)
            if key in ("Company", "Manager", "HyperlinkBase") and (el.text or "").strip():
                yield TextChunk(
                    el.text or "", f"properties:{key.lower()}", label=key.lower(), kind="metadata"
                )
    for _name, root in _zip_parts(path, r"^docProps/custom\.xml$"):
        for prop in root:
            pname = prop.get("name", "")
            text = "".join(t for t in prop.itertext()).strip()
            if text:
                # 「Password = ...」のような独自プロパティも、表のセルと同じ考え方で判定する
                yield TextChunk(text, f"custom property:{pname}", label=pname, kind="cell")


def _drawing_paragraphs(root: etree._Element) -> Iterator[str]:
    """DrawingML（図形・グラフ・SmartArt など）の段落ごとの文字。"""
    for p in root.iter(A_P):
        parts = []
        for el in p.iter(A_T, A_BR):
            parts.append("\n" if el.tag == A_BR else (el.text or ""))
        text = "".join(parts)
        if text.strip():
            yield text


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _w_text(el: etree._Element) -> str:
    """段落の文字。入れ子の段落（テキストボックス内など）は別に読むので含めない。"""
    out: list[str] = []

    def walk(e: etree._Element) -> None:
        for c in e:
            tag = c.tag
            if tag in (W_P, W_TXBX, W_TBL):
                continue
            if tag in (W_T, W_DEL):
                out.append(c.text or "")
            elif tag == W_TAB:
                out.append("\t")
            elif tag in (W_BR, W_CR):
                out.append("\n")
            else:
                walk(c)

    walk(el)
    return "".join(out)


def _cell_text(tc: etree._Element) -> str:
    return "\n".join(t for p in tc.iter(W_P) if (t := _w_text(p)).strip())


def _w_textboxes(p: etree._Element, where: str) -> Iterator[TextChunk]:
    for i, box in enumerate(p.iter(W_TXBX), start=1):
        for q in box.iter(W_P):
            t = _w_text(q)
            if t.strip():
                yield TextChunk(t, f"{where} / textbox {i}")


def _w_table(tbl: etree._Element, where: str) -> Iterator[TextChunk]:
    rows = tbl.findall(W_TR)
    header = [_cell_text(tc) for tc in rows[0].findall(W_TC)] if rows else []
    for r, tr in enumerate(rows, start=1):
        prev = ""
        for c, tc in enumerate(tr.findall(W_TC), start=1):
            text = _cell_text(tc)
            if text.strip():
                yield TextChunk(
                    text,
                    f"{where} r{r}c{c}",
                    label=prev,
                    context=header[c - 1] if r > 1 and c <= len(header) else "",
                    kind="cell",
                )
            prev = text


def _w_blocks(
    container: etree._Element, counters: dict[str, int], prefix: str = ""
) -> Iterator[TextChunk]:
    """段落と表を文書の順に読む。prefix はヘッダなど本文以外の場所の名前。"""
    for child in container:
        if child.tag == W_P:
            counters["p"] += 1
            where = f"{prefix}paragraph {counters['p']}"
            t = _w_text(child)
            if t.strip():
                yield TextChunk(t, where)
            yield from _w_textboxes(child, where)
        elif child.tag == W_TBL:
            counters["t"] += 1
            yield from _w_table(child, f"{prefix}table {counters['t']}")
        elif child.tag == W_SDT:
            content = child.find(W_SDTC)
            if content is not None:
                yield from _w_blocks(content, counters, prefix)


_DOCX_HEADER_FOOTER = re.compile(r"^/word/(?:header|footer)\d*\.xml$")
_DOCX_NOTES = {"/word/footnotes.xml": "footnote", "/word/endnotes.xml": "endnote"}


def extract_docx(path: Path) -> Iterator[TextChunk]:
    import docx

    document = docx.Document(str(path))
    yield from _w_blocks(document.element.body, {"p": 0, "t": 0})

    for part in document.part.package.iter_parts():
        partname = str(part.partname)
        stem = posixpath.splitext(posixpath.basename(partname))[0]  # header1 / footnotes など
        if partname == "/word/comments.xml":
            root = _parse(part.blob)
            for i, cm in enumerate(root.iter(W_COMMENT), start=1):
                author = cm.get(_w("author"), "")
                if author:
                    yield TextChunk(
                        author, f"comment {i}:author", label="comment author", kind="metadata"
                    )
                text = "\n".join(t for p in cm.iter(W_P) if (t := _w_text(p)).strip())
                if text:
                    yield TextChunk(text, f"comment {i}")
            continue
        if _DOCX_HEADER_FOOTER.match(partname):
            yield from _w_blocks(_parse(part.blob), {"p": 0, "t": 0}, f"{stem} ")
        elif partname in _DOCX_NOTES:
            kind = _DOCX_NOTES[partname]
            for note in _parse(part.blob):
                note_id = note.get(_w("id"), "?")
                yield from _w_blocks(note, {"p": 0, "t": 0}, f"{kind} {note_id} ")

    yield from _metadata(path)


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

_HF_ATTRS = ("oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter")


def _str(value: object) -> str:
    return "" if value is None else str(value)


def extract_xlsx(path: Path) -> Iterator[TextChunk]:
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(str(path), data_only=False, read_only=False)
    try:
        for ws in wb.worksheets:
            title = ws.title
            yield TextChunk(title, f"{title} (sheet name)")
            header: dict[int, str] = {}
            for row in ws.iter_rows():
                prev = ""
                for cell in row:
                    text = _str(cell.value)
                    if cell.row == 1:
                        header[cell.column] = text
                    if text.strip():
                        yield TextChunk(
                            text,
                            f"{title}!{cell.coordinate}",
                            label=prev,
                            context=header.get(cell.column, "") if cell.row > 1 else "",
                            kind="cell",
                        )
                    if cell.comment is not None:
                        if cell.comment.author:
                            yield TextChunk(
                                cell.comment.author,
                                f"{title}!{cell.coordinate} (comment):author",
                                label="comment author",
                                kind="metadata",
                            )
                        if cell.comment.text:
                            yield TextChunk(
                                cell.comment.text, f"{title}!{cell.coordinate} (comment)"
                            )
                    if cell.hyperlink is not None and cell.hyperlink.target:
                        yield TextChunk(cell.hyperlink.target, f"{title}!{cell.coordinate} (link)")
                    prev = text
            for attr in _HF_ATTRS:
                hf = getattr(ws, attr, None)
                if hf is None:
                    continue
                for side in ("left", "center", "right"):
                    part = getattr(hf, side, None)
                    text = getattr(part, "text", None)
                    if text:
                        yield TextChunk(text, f"{title} ({attr} {side})")
        for name, root in _zip_parts(path, r"^xl/drawings/drawing\d+\.xml$"):
            for text in _drawing_paragraphs(root):
                yield TextChunk(text, f"{posixpath.basename(name)} (shape)")
        yield from _metadata(path)
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# PowerPoint
# ---------------------------------------------------------------------------


def _pptx_shapes(shapes: Iterable[object], where: str) -> Iterator[TextChunk]:
    for sh in shapes:
        name = getattr(sh, "name", "shape")
        sub = getattr(sh, "shapes", None)
        if sub is not None:  # グループ図形
            yield from _pptx_shapes(sub, f"{where} / {name}")
            continue
        if getattr(sh, "has_text_frame", False) and sh.has_text_frame:  # type: ignore[attr-defined]
            for para in sh.text_frame.paragraphs:  # type: ignore[attr-defined]
                if para.text.strip():
                    yield TextChunk(para.text, f"{where} / {name}")
        if getattr(sh, "has_table", False) and sh.has_table:  # type: ignore[attr-defined]
            rows = list(sh.table.rows)  # type: ignore[attr-defined]
            header = [c.text for c in rows[0].cells] if rows else []
            for r, row in enumerate(rows, start=1):
                prev = ""
                for c, cell in enumerate(row.cells, start=1):
                    if cell.text.strip():
                        yield TextChunk(
                            cell.text,
                            f"{where} / {name} r{r}c{c}",
                            label=prev,
                            context=header[c - 1] if r > 1 and c <= len(header) else "",
                            kind="cell",
                        )
                    prev = cell.text


def extract_pptx(path: Path) -> Iterator[TextChunk]:
    import pptx

    prs = pptx.Presentation(str(path))
    for n, slide in enumerate(prs.slides, start=1):
        yield from _pptx_shapes(slide.shapes, f"slide {n}")
        if slide.has_notes_slide:
            frame = slide.notes_slide.notes_text_frame
            if frame is not None:
                for para in frame.paragraphs:
                    if para.text.strip():
                        yield TextChunk(para.text, f"slide {n} / notes")
    for m, master in enumerate(prs.slide_masters, start=1):
        yield from _pptx_shapes(master.shapes, f"master {m}")
        for k, layout in enumerate(master.slide_layouts, start=1):
            yield from _pptx_shapes(layout.shapes, f"master {m} / layout {k}")

    # コメント（従来形式 p:cm と新形式 modernComment の両方）
    for name, root in _zip_parts(path, r"^ppt/comments/[^/]+\.xml$"):
        for i, cm in enumerate((e for e in root.iter() if _local(e.tag) == "cm"), start=1):
            text = "".join(
                e.text or "" for e in cm.iter() if _local(e.tag) in ("text", "t") and e.text
            )
            if text.strip():
                yield TextChunk(text, f"{posixpath.basename(name)} comment {i}")
    for _name, root in _zip_parts(path, r"^ppt/(?:commentAuthors|authors)\.xml$"):
        for el in root.iter():
            if _local(el.tag) in ("cmAuthor", "author") and el.get("name"):
                yield TextChunk(
                    el.get("name", ""), "comment author", label="comment author", kind="metadata"
                )

    yield from _metadata(path)
