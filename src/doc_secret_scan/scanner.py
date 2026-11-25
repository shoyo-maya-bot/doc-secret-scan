"""ファイルを探して、テキストを取り出し、ルールに当てる。"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from .config import Config, nfkc
from .extractors import OFFICE_EXTENSIONS, SUPPORTED_EXTENSIONS, extractor_for
from .extractors.office import check_archive
from .extractors.pdf import pdf_available
from .models import Finding, LimitExceeded, Match, ScanError, ScanResult, TextChunk
from .rules import Rule, active_rules
from .validators import mask

IGNORE_MARKER = re.compile(r"doc-secret-scan:\s*ignore|dss-ignore", re.IGNORECASE)


def relpath(path: Path, base: Path, root: Path | None = None) -> str:
    """表示用の相対パス。base（今いるフォルダ）の外なら、検査したフォルダの名前から書く。

    手元の絶対パス（ユーザー名など）を結果に出さないため。
    """
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        pass
    if root is not None:
        try:
            r = root.resolve()
            return (Path(r.name) / path.resolve().relative_to(r)).as_posix()
        except ValueError:
            pass
    return path.name


def iter_files(
    paths: Iterable[Path], cfg: Config, base: Path
) -> Iterator[tuple[Path, Path | None]]:
    """(ファイル, たどったフォルダ) を返す。直接指定したファイルは (ファイル, None)。"""
    with_pdf = pdf_available()
    seen: set[Path] = set()
    for p in paths:
        if p.is_file() or not p.exists():
            key = p.resolve()
            if key not in seen:
                seen.add(key)
                yield p, None  # 存在しないものは scan_paths でエラーとして記録する
            continue
        for root, dirs, files in os.walk(p, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(
                d for d in dirs if not cfg.exclude.matches(relpath(root_path / d, base, p))
            )
            for name in sorted(files):
                f = root_path / name
                ext = f.suffix.lower()
                if ext not in SUPPORTED_EXTENSIONS or (ext == ".pdf" and not with_pdf):
                    continue
                if f.is_symlink():
                    continue
                key = f.resolve()
                if key not in seen:
                    seen.add(key)
                    yield f, p


def _drop_contained(hits: list[tuple[Rule, Match]]) -> list[tuple[Rule, Match]]:
    """同じ場所を複数のルールが拾ったら、より具体的なルール（priority が小さい）を残す。

    開始位置の順に一度だけなめる。priority ごとに「それまでに残した一致の終わりの最大値」を
    持っておけば、ある一致を包む、より優先のルールの一致があるかを priority の数だけで判定できる。
    """
    hits.sort(key=lambda h: (h[1].start, -h[1].end, h[0].priority))
    max_end: dict[int, int] = {}
    kept: list[tuple[Rule, Match]] = []
    for rule, m in hits:
        if any(end >= m.end for prio, end in max_end.items() if prio <= rule.priority):
            continue
        kept.append((rule, m))
        if max_end.get(rule.priority, -1) < m.end:
            max_end[rule.priority] = m.end
    return kept


def find_in_chunk(chunk: TextChunk, rules: list[Rule], cfg: Config) -> list[tuple[Rule, Match]]:
    text = nfkc(chunk.text)
    if cfg.inline_ignore and IGNORE_MARKER.search(text):
        return []
    if chunk.label or chunk.context:
        chunk = TextChunk(
            text=chunk.text,
            location=chunk.location,
            line=chunk.line,
            label=nfkc(chunk.label),
            context=nfkc(chunk.context),
            kind=chunk.kind,
        )
    hits: list[tuple[Rule, Match]] = []
    for rule in rules:
        for m in rule.finder(chunk, text, cfg):
            if m.value.strip():
                hits.append((rule, m))
    return _drop_contained(hits)


def _fingerprint(rule_id: str, path: str, location: str, index: int) -> str:
    raw = f"{rule_id}\0{path}\0{location}\0{index}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


class TooManyFindings(LimitExceeded):
    pass


def scan_file(
    path: Path, rel: str, cfg: Config, rules: list[Rule], errors: list[ScanError] | None = None
) -> list[Finding]:
    """1 ファイルを検査する。

    ファイル全体を読めないときは例外を出す（呼び出し側でエラーとして記録）。
    一部の部品だけ読めないときは errors に足し、読めた分の検出は返す。
    """
    errors = errors if errors is not None else []
    extractor = extractor_for(path)
    if extractor is None:
        raise ValueError(f"対応していない形式です: {path.suffix or '(拡張子なし)'}")
    size = path.stat().st_size
    if size > cfg.max_file_mb * 1024 * 1024:
        raise LimitExceeded(f"大きすぎるので読みませんでした（{size // (1024 * 1024)} MB）")
    if path.suffix.lower() in OFFICE_EXTENSIONS:
        check_archive(path, cfg.limits)

    findings: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    counts: dict[tuple[str, str], int] = {}
    try:
        for chunk in extractor(path, cfg.limits):
            if chunk.kind == "error":
                errors.append(ScanError(rel, f"{chunk.location}: {chunk.text}"))
                continue
            unchanged = nfkc(chunk.text) == chunk.text
            for rule, m in find_in_chunk(chunk, rules, cfg):
                key = (rule.id, chunk.location, m.value)
                if key in seen:
                    continue
                seen.add(key)
                n = counts.get((rule.id, chunk.location), 0)
                counts[(rule.id, chunk.location)] = n + 1
                findings.append(
                    Finding(
                        rule_id=rule.id,
                        rule_name=rule.name,
                        severity=m.severity or rule.severity,
                        path=rel,
                        location=chunk.location,
                        value=m.value,
                        masked=mask(m.value, rule.mask_style),
                        line=chunk.line,
                        column=(m.start + 1) if (chunk.line is not None and unchanged) else None,
                        note=m.note,
                        fingerprint=_fingerprint(rule.id, rel, chunk.location, n),
                    )
                )
                if len(findings) >= cfg.limits.max_findings_per_file:
                    raise TooManyFindings(
                        f"検出が多すぎるため {len(findings)} 件で打ち切りました（残りは未検査）"
                    )
    except TooManyFindings as e:
        errors.append(ScanError(rel, str(e)))
    return findings


def scan_paths(paths: Iterable[Path], cfg: Config, base: Path | None = None) -> ScanResult:
    base = base or Path.cwd()
    rules = active_rules(cfg)
    result = ScanResult()
    for path, root in iter_files(paths, cfg, base):
        rel = relpath(path, base, root)
        if not path.exists():
            result.errors.append(ScanError(rel, "ファイルが見つかりません"))
            continue
        if cfg.exclude.matches(rel):  # 直接指定したファイル（pre-commit・--files-from）にも当てる
            continue
        if root is None and extractor_for(path) is None:
            # pre-commit などから対象外の形式が渡されたときは黙って飛ばす
            continue
        file_errors: list[ScanError] = []
        try:
            found = scan_file(path, rel, cfg, rules, file_errors)
        except Exception as e:  # noqa: BLE001 - 壊れた資料は種類の違う例外を出すので、まとめて記録する
            result.errors.append(ScanError(rel, f"{type(e).__name__}: {e}"))
            continue
        result.errors.extend(file_errors)
        result.files_scanned += 1
        for f in found:
            if f.severity < cfg.min_severity:
                continue
            if cfg.is_allowed(f.rule_id, f.path, f.value):
                result.suppressed_by_allowlist += 1
                continue
            result.findings.append(f)
    return result
