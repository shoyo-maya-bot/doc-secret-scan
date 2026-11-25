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
from .models import Finding, Match, ScanError, ScanResult, TextChunk
from .rules import Rule, active_rules
from .validators import mask

IGNORE_MARKER = re.compile(r"doc-secret-scan:\s*ignore|dss-ignore", re.IGNORECASE)


def relpath(path: Path, base: Path) -> str:
    try:
        rel = path.resolve().relative_to(base.resolve())
    except ValueError:
        return path.as_posix()
    return rel.as_posix()


def iter_files(paths: Iterable[Path], cfg: Config, base: Path) -> Iterator[tuple[Path, bool]]:
    """(ファイル, 利用者が直接指定したか) を返す。フォルダは中を再帰的にたどる。"""
    with_pdf = pdf_available()
    seen: set[Path] = set()
    for p in paths:
        if p.is_file():
            key = p.resolve()
            if key not in seen:
                seen.add(key)
                yield p, True
            continue
        if not p.is_dir():
            yield p, True  # 存在しない → scan_file でエラーとして記録する
            continue
        for root, dirs, files in os.walk(p, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(
                d for d in dirs if not cfg.exclude.matches(relpath(root_path / d, base))
            )
            for name in sorted(files):
                f = root_path / name
                ext = f.suffix.lower()
                if ext not in SUPPORTED_EXTENSIONS or (ext == ".pdf" and not with_pdf):
                    continue
                if f.is_symlink() or cfg.exclude.matches(relpath(f, base)):
                    continue
                key = f.resolve()
                if key not in seen:
                    seen.add(key)
                    yield f, False


def find_in_chunk(chunk: TextChunk, rules: list[Rule], cfg: Config) -> list[tuple[Rule, Match]]:
    text = nfkc(chunk.text)
    if IGNORE_MARKER.search(text):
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
    # 同じ場所を複数のルールが拾ったら、より具体的なルール（priority が小さい）を残す。
    hits.sort(key=lambda h: (h[0].priority, h[1].start))
    kept: list[tuple[Rule, Match]] = []
    for rule, m in hits:
        if not any(k.start <= m.start and m.end <= k.end for _, k in kept):
            kept.append((rule, m))
    kept.sort(key=lambda h: h[1].start)
    return kept


def _fingerprint(rule_id: str, path: str, location: str, index: int) -> str:
    raw = f"{rule_id}\0{path}\0{location}\0{index}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def scan_file(path: Path, rel: str, cfg: Config, rules: list[Rule]) -> list[Finding]:
    """1 ファイルを検査する。読めないときは例外を出す（呼び出し側でエラーとして記録）。"""
    extractor = extractor_for(path)
    if extractor is None:
        raise ValueError(f"対応していない形式です: {path.suffix or '(拡張子なし)'}")
    size = path.stat().st_size
    if size > cfg.max_file_mb * 1024 * 1024:
        raise ValueError(f"大きすぎるので読みませんでした（{size // (1024 * 1024)} MB）")
    if path.suffix.lower() in OFFICE_EXTENSIONS:
        check_archive(path, int(cfg.max_file_mb * 10 * 1024 * 1024))

    findings: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    counts: dict[tuple[str, str], int] = {}
    for chunk in extractor(path):
        unchanged = nfkc(chunk.text) == chunk.text
        for rule, m in find_in_chunk(chunk, rules, cfg):
            key = (rule.id, chunk.location, m.value)
            if key in seen:  # テキストボックスの代替表示などで同じ文字が 2 回出てくる
                continue
            seen.add(key)
            severity = m.severity or rule.severity
            n = counts.get((rule.id, chunk.location), 0)
            counts[(rule.id, chunk.location)] = n + 1
            findings.append(
                Finding(
                    rule_id=rule.id,
                    rule_name=rule.name,
                    severity=severity,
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
    return findings


def scan_paths(paths: Iterable[Path], cfg: Config, base: Path | None = None) -> ScanResult:
    base = base or Path.cwd()
    rules = active_rules(cfg)
    result = ScanResult()
    for path, explicit in iter_files(paths, cfg, base):
        rel = relpath(path, base)
        if not path.exists():
            result.errors.append(ScanError(rel, "ファイルが見つかりません"))
            continue
        if not explicit and cfg.exclude.matches(rel):
            continue
        if explicit and extractor_for(path) is None:
            # pre-commit などから対象外の形式が渡されたときは黙って飛ばす
            continue
        try:
            found = scan_file(path, rel, cfg, rules)
        except Exception as e:  # noqa: BLE001 - 壊れた資料は種類の違う例外を出すので、まとめて記録する
            result.errors.append(ScanError(rel, f"{type(e).__name__}: {e}"))
            continue
        result.files_scanned += 1
        for f in found:
            if f.severity < cfg.min_severity:
                continue
            if cfg.is_allowed(f.rule_id, f.path, f.value):
                result.suppressed_by_allowlist += 1
                continue
            result.findings.append(f)
    return result
