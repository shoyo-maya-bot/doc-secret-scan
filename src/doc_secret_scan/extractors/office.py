"""Office 資料（.docx / .xlsx / .pptx）からテキストを取り出す。

本文だけでなく、人が見落としやすい場所も読む:
表・コメント・ヘッダ/フッタ・脚注・テキストボックス・変更履歴で消した文字・フィールドコード・
画像の代替テキスト・リンク先・グラフ・スライドのノート・図形・スライドマスター・
文書のプロパティ（作成者・会社名など）。

Word と PowerPoint は ZIP の中の XML を直接読む（部品ごとに読み、壊れた部品があっても
ほかの部品は読み続ける）。Excel は openpyxl で読み、読めなければ XML の文字だけを拾う。
どの形式も、開く前に check_archive で大きさ・圧縮率・DOCTYPE を確かめる。
"""

from __future__ import annotations

import posixpath
import re
import warnings
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

from lxml import etree

from ..models import LimitExceeded, Limits, TextChunk

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def _a(tag: str) -> str:
    return f"{{{A_NS}}}{tag}"


def _p(tag: str) -> str:
    return f"{{{P_NS}}}{tag}"


W_P, W_T, W_DEL, W_INSTR = _w("p"), _w("t"), _w("delText"), _w("instrText")
W_TAB, W_BR, W_CR = _w("tab"), _w("br"), _w("cr")
W_TBL, W_TR, W_TC, W_SDT, W_SDTC = _w("tbl"), _w("tr"), _w("tc"), _w("sdt"), _w("sdtContent")
W_TXBX, W_COMMENT, W_TCPR = _w("txbxContent"), _w("comment"), _w("tcPr")
A_P, A_T, A_BR, A_TBL, A_TR, A_TC = _a("p"), _a("t"), _a("br"), _a("tbl"), _a("tr"), _a("tc")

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

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False)


class UnsafeArchiveError(LimitExceeded):
    pass


# ---------------------------------------------------------------------------
# 開く前の検査（ZIP 爆弾・DOCTYPE・Excel のセル数）
# ---------------------------------------------------------------------------

_XML_SUFFIXES = (".xml", ".rels", ".vml")
_DOCTYPE = re.compile(rb"<!DOCTYPE|<!ENTITY")
_CELL = re.compile(rb"<(?:\w+:)?c[\s>/]")
_MERGE = re.compile(
    rb"<(?:\w+:)?mergeCell\s[^>]*?ref=\"([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})\""
)
_SHEET_PART = re.compile(r"^xl/worksheets/[^/]+\.xml$")
_CHUNK = 1024 * 1024
_TAIL = 256


def _col_number(letters: bytes) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ch - 64)
    return n


def check_archive(path: Path, limits: Limits) -> None:
    """部品を 1 つずつ実際に展開しながら、上限を超えていないか確かめる。

    ヘッダに書かれた大きさは偽れるので、展開しながら数える（読んだ分はすぐ捨てる）。
    - 展開後の合計・部品 1 つの大きさ・圧縮率
    - XML 部品の DOCTYPE / ENTITY（実体参照で文字を隠す・膨らませる手口を断る）
    - Excel のセル数と結合範囲の広さ（openpyxl は結合範囲のセルを 1 つずつ作るため）
    """
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise UnsafeArchiveError(
            f"Office 形式（ZIP）として読めません（パスワード付きの資料もこうなります）: {e}"
        ) from None
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_entries:
            raise UnsafeArchiveError(f"中の部品が多すぎます（{len(infos)} 個）")
        total = 0
        cells = 0
        for info in infos:
            if info.file_size > limits.max_part_bytes:
                raise UnsafeArchiveError(f"部品が大きすぎます: {info.filename}")
            is_xml = info.filename.lower().endswith(_XML_SUFFIXES)
            is_sheet = bool(_SHEET_PART.match(info.filename))
            size = 0
            tail = b""
            with zf.open(info) as f:
                while True:
                    chunk = f.read(_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    total += len(chunk)
                    if size > limits.max_part_bytes:
                        raise UnsafeArchiveError(f"部品が大きすぎます: {info.filename}")
                    if total > limits.max_uncompressed_bytes:
                        mb = limits.max_uncompressed_bytes // (1024 * 1024)
                        raise UnsafeArchiveError(f"展開後の大きさが上限（{mb} MB）を超えます")
                    if size > _CHUNK and size > limits.max_ratio * max(info.compress_size, 1):
                        raise UnsafeArchiveError(
                            f"圧縮率が高すぎます（ZIP 爆弾の疑い）: {info.filename}"
                        )
                    if is_xml:
                        buf = tail + chunk
                        if _DOCTYPE.search(buf):
                            raise UnsafeArchiveError(
                                f"DOCTYPE / ENTITY を含む部品は読みません: {info.filename}"
                            )
                        if is_sheet:
                            cells += sum(1 for m in _CELL.finditer(buf) if m.end() > len(tail))
                            for m in _MERGE.finditer(buf):
                                if m.end() <= len(tail):
                                    continue
                                c1, r1, c2, r2 = m.groups()
                                width = abs(_col_number(c2) - _col_number(c1)) + 1
                                height = abs(int(r2) - int(r1)) + 1
                                cells += width * height
                            if cells > limits.max_cells:
                                raise UnsafeArchiveError(
                                    f"セルが多すぎます（結合範囲を含めて {limits.max_cells} 個超）"
                                )
                        tail = buf[-_TAIL:]


# ---------------------------------------------------------------------------
# 共通の道具
# ---------------------------------------------------------------------------


def _parse(data: bytes) -> etree._Element:
    if _DOCTYPE.search(data):
        raise UnsafeArchiveError("DOCTYPE / ENTITY を含む部品は読みません")
    return etree.fromstring(data, parser=_PARSER)


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _guard(where: str, make: Callable[[], Iterator[TextChunk]]) -> Iterator[TextChunk]:
    """部品ごとに読み、失敗したらエラーの印を出して次の部品へ進む（それまでの分は残る）。"""
    try:
        yield from make()
    except LimitExceeded:
        raise
    except Exception as e:  # noqa: BLE001 - 壊れた部品は種類の違う例外を出す
        yield TextChunk(f"{type(e).__name__}: {e}", where, kind="error")


def _num_key(name: str) -> tuple[str, int]:
    m = re.search(r"(\d+)\.xml$", name)
    return (re.sub(r"\d+\.xml$", "", name), int(m.group(1)) if m else 0)


def _names(zf: zipfile.ZipFile, pattern: str) -> list[str]:
    rx = re.compile(pattern)
    return sorted((n for n in zf.namelist() if rx.match(n)), key=_num_key)


def _rels(zf: zipfile.ZipFile, part: str) -> list[etree._Element]:
    """部品の関係（_rels/xxx.rels）の一覧。"""
    d, b = posixpath.split(part)
    name = posixpath.join(d, "_rels", b + ".rels")
    if name not in zf.namelist():
        return []
    return [el for el in _parse(zf.read(name)) if _local(el.tag) == "Relationship"]


def _resolve(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_part), target))


def _main_part(zf: zipfile.ZipFile, default: str) -> str:
    for rel in _rels(zf, ""):
        if rel.get("Type", "").endswith("/officeDocument"):
            return rel.get("Target", default).lstrip("/")
    return default


def _metadata(zf: zipfile.ZipFile) -> Iterator[TextChunk]:
    names = set(zf.namelist())
    if "docProps/core.xml" in names:
        for el in _parse(zf.read("docProps/core.xml")):
            label = CORE_PROPS.get(_local(el.tag))
            if label and (el.text or "").strip():
                yield TextChunk(el.text or "", f"properties:{label}", label=label, kind="metadata")
    if "docProps/app.xml" in names:
        for el in _parse(zf.read("docProps/app.xml")):
            key = _local(el.tag)
            if key in ("Company", "Manager", "HyperlinkBase") and (el.text or "").strip():
                yield TextChunk(
                    el.text or "", f"properties:{key.lower()}", label=key.lower(), kind="metadata"
                )
    if "docProps/custom.xml" in names:
        for i, prop in enumerate(_parse(zf.read("docProps/custom.xml")), start=1):
            name = prop.get("name", "")
            text = "".join(prop.itertext()).strip()
            # 名前そのものは場所に出さない（名前に秘密が書かれていることもある）。
            # 名前も値と同じく検査し、値は「Password = ...」のような見出しつきのセルとして判定する
            if name.strip():
                yield TextChunk(name, f"custom property {i} (name)")
            if text:
                yield TextChunk(text, f"custom property {i}", label=name, kind="cell")


def _external_links(zf: zipfile.ZipFile, prefix: str) -> Iterator[TextChunk]:
    """関係ファイルに書かれた外部リンク（ハイパーリンク先など）。"""
    for name in _names(zf, rf"^{re.escape(prefix)}.*_rels/[^/]+\.rels$"):
        part = name.replace("_rels/", "").removesuffix(".rels")
        for rel in [el for el in _parse(zf.read(name)) if _local(el.tag) == "Relationship"]:
            if rel.get("TargetMode") == "External" and rel.get("Target"):
                yield TextChunk(rel.get("Target", ""), f"link in {posixpath.basename(part)}")


def _charts(zf: zipfile.ZipFile, prefix: str) -> Iterator[TextChunk]:
    """グラフのタイトル・系列名・軸の文字（a:t と、文字のキャッシュ c:v）。"""
    for name in _names(zf, rf"^{re.escape(prefix)}charts/chart\d+\.xml$"):
        root = _parse(zf.read(name))
        stem = posixpath.splitext(posixpath.basename(name))[0]
        for el in root.iter():
            if _local(el.tag) in ("t", "v") and (el.text or "").strip():
                yield TextChunk(el.text or "", stem)


def _alt_texts(el: etree._Element, where: str) -> Iterator[TextChunk]:
    """画像・図形の代替テキスト（descr / title 属性）。"""
    seen: set[str] = set()
    for e in el.iter():
        if _local(e.tag) in ("docPr", "cNvPr"):
            for attr in ("descr", "title"):
                v = (e.get(attr) or "").strip()
                if v and v not in seen:
                    seen.add(v)
                    yield TextChunk(v, f"{where} (alt text)")


def _a_paragraphs(el: etree._Element) -> list[str]:
    """DrawingML の段落ごとの文字。"""
    out = []
    for p in el.iter(A_P):
        text = "".join("\n" if e.tag == A_BR else (e.text or "") for e in p.iter(A_T, A_BR))
        if text.strip():
            out.append(text)
    return out


def _in_fallback(el: etree._Element) -> bool:
    """mc:AlternateContent の代替表示（Fallback）の中か。Choice と同じ文字が入っている。"""
    return any(_local(a.tag) == "Fallback" for a in el.iterancestors())


def _grid_span(tc: etree._Element, pr_tag: str | None) -> int:
    if pr_tag is None:  # DrawingML の表: a:tc に gridSpan 属性
        try:
            return max(1, int(tc.get("gridSpan", "1")))
        except ValueError:
            return 1
    pr = tc.find(pr_tag)
    if pr is not None:
        span = pr.find(_w("gridSpan"))
        if span is not None:
            try:
                return max(1, int(span.get(_w("val"), "1")))
            except ValueError:
                return 1
    return 1


def _table_chunks(
    rows: list[list[tuple[str, int]]], where: str, header_row: list[tuple[str, int]] | None
) -> Iterator[TextChunk]:
    """表のセルを、左隣のセル（label）と同じ列の見出し（context）つきで出す。

    rows は行ごとの (文字, 横の結合数) の並び。結合したセルは、またがる列すべての見出しになる。
    """
    header: dict[int, str] = {}
    if header_row is not None:
        col = 0
        for text, span in header_row:
            for k in range(span):
                header[col + k] = text
            col += span
    for r, row in enumerate(rows, start=1):
        prev = ""
        col = 0
        for c, (text, span) in enumerate(row, start=1):
            if text.strip():
                yield TextChunk(
                    text,
                    f"{where} r{r}c{c}",
                    label=prev,
                    context=header.get(col, "") if r > 1 else "",
                    kind="cell",
                )
            if text.strip():
                prev = text
            col += span


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _w_text(el: etree._Element, tags: tuple[str, ...] = (W_T, W_DEL)) -> str:
    """段落の文字。入れ子の段落（テキストボックス内など）は別に読むので含めない。"""
    out: list[str] = []

    def walk(e: etree._Element) -> None:
        for c in e:
            tag = c.tag
            if tag in (W_P, W_TXBX, W_TBL):
                continue
            if tag in tags:
                out.append(c.text or "")
            elif tag == W_TAB:
                out.append("\t")
            elif tag in (W_BR, W_CR):
                out.append("\n")
            else:
                walk(c)

    walk(el)
    return "".join(out)


def _w_paragraph(p: etree._Element, where: str) -> Iterator[TextChunk]:
    t = _w_text(p)
    if t.strip():
        yield TextChunk(t, where)
    field = _w_text(p, (W_INSTR,)).strip()
    if field:  # フィールドコード（HYPERLINK "..." など）
        yield TextChunk(field, f"{where} (field)")
    boxes = [b for b in p.iter(W_TXBX) if not _in_fallback(b)]
    for i, box in enumerate(boxes, start=1):
        for q in box.iter(W_P):
            qt = _w_text(q)
            if qt.strip():
                yield TextChunk(qt, f"{where} / textbox {i}")
    yield from _alt_texts(p, where)


def _w_cell(tc: etree._Element) -> tuple[str, list[etree._Element], list[etree._Element]]:
    """セルの文字（直下の段落だけ）と、セルの中の段落・入れ子の表。"""
    paras: list[etree._Element] = []
    tables: list[etree._Element] = []

    def walk(e: etree._Element) -> None:
        for c in e:
            if c.tag == W_P:
                paras.append(c)
            elif c.tag == W_TBL:
                tables.append(c)
            elif c.tag in (W_SDT, W_SDTC):
                walk(c)

    walk(tc)
    text = "\n".join(t for p in paras if (t := _w_text(p)).strip())
    return text, paras, tables


def _w_table(tbl: etree._Element, where: str) -> Iterator[TextChunk]:
    rows: list[list[tuple[str, int]]] = []
    extra: list[tuple[str, etree._Element]] = []
    for r, tr in enumerate(tbl.findall(W_TR), start=1):
        row = []
        for c, tc in enumerate(tr.findall(W_TC), start=1):
            text, paras, tables = _w_cell(tc)
            row.append((text, _grid_span(tc, W_TCPR)))
            cell_where = f"{where} r{r}c{c}"
            for p in paras:
                for chunk in _w_paragraph(p, cell_where):
                    if chunk.location != cell_where:  # 本文はセルとして出すので、それ以外だけ
                        yield chunk
            for k, t in enumerate(tables, start=1):
                extra.append((f"{cell_where} / table {k}", t))
        rows.append(row)
    yield from _table_chunks(rows, where, rows[0] if rows else None)
    for w, t in extra:
        yield from _w_table(t, w)


def _w_blocks(container: etree._Element, prefix: str = "") -> Iterator[TextChunk]:
    """段落と表を文書の順に読む。prefix はヘッダなど本文以外の場所の名前。"""
    counters = {"p": 0, "t": 0}

    def walk(e: etree._Element) -> Iterator[TextChunk]:
        for child in e:
            if child.tag == W_P:
                counters["p"] += 1
                yield from _w_paragraph(child, f"{prefix}paragraph {counters['p']}")
            elif child.tag == W_TBL:
                counters["t"] += 1
                yield from _w_table(child, f"{prefix}table {counters['t']}")
            elif child.tag in (W_SDT, W_SDTC):
                yield from walk(child)

    yield from walk(container)


def extract_docx(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    with zipfile.ZipFile(path) as zf:
        main = _main_part(zf, "word/document.xml")
        d = posixpath.dirname(main)

        def body() -> Iterator[TextChunk]:
            root = _parse(zf.read(main))
            b = root.find(_w("body"))
            if b is not None:
                yield from _w_blocks(b)

        yield from _guard(main, body)

        for name in _names(zf, rf"^{re.escape(d)}/(?:header|footer)\d*\.xml$"):
            stem = posixpath.splitext(posixpath.basename(name))[0]
            yield from _guard(name, lambda n=name, s=stem: _w_blocks(_parse(zf.read(n)), f"{s} "))

        for fname, kind in (("footnotes.xml", "footnote"), ("endnotes.xml", "endnote")):
            name = f"{d}/{fname}"
            if name in zf.namelist():

                def notes(n: str = name, k: str = kind) -> Iterator[TextChunk]:
                    for note in _parse(zf.read(n)):
                        yield from _w_blocks(note, f"{k} {note.get(_w('id'), '?')} ")

                yield from _guard(name, notes)

        comments = f"{d}/comments.xml"
        if comments in zf.namelist():

            def read_comments() -> Iterator[TextChunk]:
                for i, cm in enumerate(_parse(zf.read(comments)).iter(W_COMMENT), start=1):
                    author = cm.get(_w("author"), "")
                    if author:
                        yield TextChunk(
                            author, f"comment {i}:author", label="comment author", kind="metadata"
                        )
                    text = "\n".join(t for p in cm.iter(W_P) if (t := _w_text(p)).strip())
                    if text:
                        yield TextChunk(text, f"comment {i}")

            yield from _guard(comments, read_comments)

        yield from _guard("links", lambda: _external_links(zf, f"{d}/"))
        yield from _guard("charts", lambda: _charts(zf, f"{d}/"))
        yield from _guard("docProps", lambda: _metadata(zf))


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

_HF_ATTRS = ("oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter")


def _str(value: object) -> str:
    return "" if value is None else str(value)


def _merged_lookup(ws: object) -> Callable[[int, int], str]:
    """結合セルの中の位置 → 結合範囲の左上の値。"""
    ranges = list(getattr(ws, "merged_cells", None).ranges)  # type: ignore[union-attr]
    cells = ws._cells  # type: ignore[attr-defined]

    def lookup(row: int, col: int) -> str:
        cell = cells.get((row, col))
        value = _str(getattr(cell, "value", None)) if cell is not None else ""
        if value.strip():
            return value
        for rng in ranges:
            if rng.min_row <= row <= rng.max_row and rng.min_col <= col <= rng.max_col:
                top = cells.get((rng.min_row, rng.min_col))
                return _str(getattr(top, "value", None))
        return value

    return lookup


def _xlsx_raw(path: Path) -> Iterator[TextChunk]:
    """openpyxl で読めないときの予備。

    XML の文字（共有文字列・インライン文字列・コメント・図形）だけを拾う。
    """
    with zipfile.ZipFile(path) as zf:
        for name in _names(zf, r"^xl/.+\.xml$"):
            yield from _guard(name, lambda n=name: _raw_texts(zf, n))


def _raw_texts(zf: zipfile.ZipFile, name: str) -> Iterator[TextChunk]:
    for el in _parse(zf.read(name)).iter():
        if _local(el.tag) == "t" and (el.text or "").strip():
            yield TextChunk(el.text or "", f"{posixpath.basename(name)} (raw)")


def extract_xlsx(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    import openpyxl

    limits = limits or Limits()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(str(path), data_only=False, read_only=False)
    except LimitExceeded:
        raise
    except Exception as e:  # noqa: BLE001
        yield TextChunk(f"openpyxl で読めません: {type(e).__name__}: {e}", "workbook", kind="error")
        yield from _xlsx_raw(path)
        return

    formulas: list[tuple[int, str, str]] = []
    try:
        total = sum(len(ws._cells) for ws in wb.worksheets)  # type: ignore[attr-defined]
        if total > limits.max_cells:
            raise LimitExceeded(f"セルが多すぎます（{total} 個）")
        for n, ws in enumerate(wb.worksheets, start=1):
            # シート名は場所に出さない（名前に秘密が書かれていることもある）。名前も検査はする
            sheet = f"sheet{n}" + (" (hidden)" if ws.sheet_state != "visible" else "")
            yield TextChunk(ws.title, f"{sheet} (name)")
            lookup = _merged_lookup(ws)
            for (row, col), cell in sorted(ws._cells.items()):  # type: ignore[attr-defined]
                text = _str(cell.value)
                where = f"{sheet}!{cell.coordinate}"
                if text.strip():
                    if text.startswith("="):
                        formulas.append((n, cell.coordinate, where))
                    yield TextChunk(
                        text,
                        where,
                        label=lookup(row, col - 1) if col > 1 else "",
                        context=lookup(1, col) if row > 1 else "",
                        kind="cell",
                    )
                if cell.comment is not None:
                    if cell.comment.author:
                        yield TextChunk(
                            cell.comment.author,
                            f"{where} (comment):author",
                            label="comment author",
                            kind="metadata",
                        )
                    if cell.comment.text:
                        yield TextChunk(cell.comment.text, f"{where} (comment)")
                if cell.hyperlink is not None and cell.hyperlink.target:
                    yield TextChunk(cell.hyperlink.target, f"{where} (link)")
            for attr in _HF_ATTRS:
                hf = getattr(ws, attr, None)
                for side in ("left", "center", "right"):
                    text = getattr(getattr(hf, side, None), "text", None)
                    if text:
                        yield TextChunk(text, f"{sheet} ({attr} {side})")
    finally:
        wb.close()

    if formulas:
        # 数式が最後に計算した値（キャッシュ）も読む。数式で組み立てたパスワードなど
        def cached() -> Iterator[TextChunk]:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                wbv = openpyxl.load_workbook(str(path), data_only=True, read_only=False)
            try:
                sheets = wbv.worksheets
                for n, coord, where in formulas:
                    value = _str(sheets[n - 1][coord].value)
                    if value.strip():
                        yield TextChunk(value, f"{where} (value)", kind="cell")
            finally:
                wbv.close()

        yield from _guard("cached values", cached)

    with zipfile.ZipFile(path) as zf:
        for name in _names(zf, r"^xl/drawings/drawing\d+\.xml$"):

            def shapes(n: str = name) -> Iterator[TextChunk]:
                root = _parse(zf.read(n))
                where = f"{posixpath.splitext(posixpath.basename(n))[0]} (shape)"
                for text in _a_paragraphs(root):
                    yield TextChunk(text, where)
                yield from _alt_texts(root, where)

            yield from _guard(name, shapes)
        yield from _guard("charts", lambda: _charts(zf, "xl/"))
        yield from _guard("docProps", lambda: _metadata(zf))


# ---------------------------------------------------------------------------
# PowerPoint
# ---------------------------------------------------------------------------

_SHAPE_TAGS = {"sp", "grpSp", "graphicFrame", "pic", "cxnSp"}


def _p_shapes(container: etree._Element, where: str) -> Iterator[TextChunk]:
    """図形を順に読む。場所は図形の名前ではなく番号（名前に秘密が書かれていることもある）。"""
    i = 0
    for sh in container:
        kind = _local(sh.tag)
        if kind not in _SHAPE_TAGS:
            continue
        i += 1
        here = f"{where} / shape {i}"
        if kind == "grpSp":
            yield from _p_shapes(sh, here)
            continue
        tx = sh.find(_p("txBody"))
        if tx is not None:
            for text in _a_paragraphs(tx):
                yield TextChunk(text, here)
        for tbl in sh.iter(A_TBL):
            rows = []
            for tr in tbl.findall(A_TR):
                row = []
                for tc in tr.findall(A_TC):
                    if tc.get("hMerge") == "1" or tc.get("vMerge") == "1":
                        row.append(("", 1))
                        continue
                    row.append(("\n".join(_a_paragraphs(tc)), _grid_span(tc, None)))
                rows.append(row)
            yield from _table_chunks(rows, here, rows[0] if rows else None)
        for nv in sh:
            if _local(nv.tag).startswith("nv"):
                yield from _alt_texts(nv, here)


def _slide_order(zf: zipfile.ZipFile) -> list[tuple[str, bool]]:
    """(スライドの部品名, 非表示か) をスライドの並び順で。"""
    names = set(zf.namelist())
    main = _main_part(zf, "ppt/presentation.xml")
    order: list[str] = []
    if main in names:
        rid_to_target = {
            rel.get("Id"): _resolve(main, rel.get("Target", ""))
            for rel in _rels(zf, main)
            if rel.get("Type", "").endswith("/slide")
        }
        lst = _parse(zf.read(main)).find(_p("sldIdLst"))
        for sld in lst if lst is not None else []:
            target = rid_to_target.get(sld.get(f"{{{R_NS}}}id"))
            if target in names:
                order.append(target)
    if not order:
        order = _names(zf, r"^ppt/slides/slide\d+\.xml$")
    out = []
    for name in order:
        try:
            hidden = _parse(zf.read(name)).get("show") == "0"
        except Exception:  # noqa: BLE001
            hidden = False
        out.append((name, hidden))
    return out


def extract_pptx(path: Path, limits: Limits | None = None) -> Iterator[TextChunk]:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        for n, (name, hidden) in enumerate(_slide_order(zf), start=1):
            label = f"slide {n}" + (" (hidden)" if hidden else "")

            def slide(nm: str = name, lb: str = label) -> Iterator[TextChunk]:
                root = _parse(zf.read(nm))
                tree = root.find(f"{_p('cSld')}/{_p('spTree')}")
                if tree is not None:
                    yield from _p_shapes(tree, lb)
                for rel in _rels(zf, nm):
                    if rel.get("Type", "").endswith("/notesSlide"):
                        notes = _resolve(nm, rel.get("Target", ""))
                        if notes in names:
                            for text in _a_paragraphs(_parse(zf.read(notes))):
                                yield TextChunk(text, f"{lb} / notes")

            yield from _guard(name, slide)

        for pattern, word in (
            (r"^ppt/slideMasters/slideMaster\d+\.xml$", "master"),
            (r"^ppt/slideLayouts/slideLayout\d+\.xml$", "layout"),
        ):
            for k, name in enumerate(_names(zf, pattern), start=1):

                def master(nm: str = name, lb: str = f"{word} {k}") -> Iterator[TextChunk]:
                    tree = _parse(zf.read(nm)).find(f"{_p('cSld')}/{_p('spTree')}")
                    if tree is not None:
                        yield from _p_shapes(tree, lb)

                yield from _guard(name, master)

        # コメント（従来形式 p:cm/p:text と新形式 modernComment の a:p、返信も）
        for name in _names(zf, r"^ppt/comments/[^/]+\.xml$"):

            def comments(nm: str = name) -> Iterator[TextChunk]:
                root = _parse(zf.read(nm))
                stem = posixpath.splitext(posixpath.basename(nm))[0]
                cms = [e for e in root.iter() if _local(e.tag) in ("cm", "reply")]
                for i, cm in enumerate(cms, start=1):
                    pieces = [e.text or "" for e in cm if _local(e.tag) == "text"]
                    for body in cm:
                        if _local(body.tag) == "txBody":
                            pieces += _a_paragraphs(body)
                    text = "\n".join(x for x in pieces if x.strip())
                    if text.strip():
                        yield TextChunk(text, f"{stem} comment {i}")

            yield from _guard(name, comments)

        def authors() -> Iterator[TextChunk]:
            for name in _names(zf, r"^ppt/(?:commentAuthors|authors)\.xml$"):
                for el in _parse(zf.read(name)).iter():
                    if _local(el.tag) in ("cmAuthor", "author") and el.get("name"):
                        yield TextChunk(
                            el.get("name", ""),
                            "comment author",
                            label="comment author",
                            kind="metadata",
                        )

        yield from _guard("comment authors", authors)
        yield from _guard("links", lambda: _external_links(zf, "ppt/"))
        yield from _guard("charts", lambda: _charts(zf, "ppt/"))
        yield from _guard("docProps", lambda: _metadata(zf))
