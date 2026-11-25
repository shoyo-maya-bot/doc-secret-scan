"""設定ファイル（TOML）の読み込みと、許可リスト・除外パスの判定。"""

from __future__ import annotations

import dataclasses
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .models import Limits, Severity

DEFAULT_CONFIG_NAME = ".doc-secret-scan.toml"
DEFAULT_BASELINE_NAME = ".doc-secret-scan-baseline.json"

DEFAULT_EXCLUDES = [
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "~$*",  # Office が開いている間にできるロックファイル
    "package-lock.json",
    "pnpm-lock.yaml",
    DEFAULT_BASELINE_NAME,
]

# 文書の例でよく使われる、実在しないことが決まっているドメイン（RFC 2606）
# と、GitHub のコミット用の匿名アドレス。
DEFAULT_ALLOW_PATTERNS = [
    r"@example\.(?:com|net|org)$",
    r"@users\.noreply\.github\.com$",
]


class ConfigError(ValueError):
    """設定ファイルの誤り。CLI は終了コード 2 で止まる。"""


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """``**`` に対応した簡単な glob → 正規表現。区切りは ``/`` に統一して比べる。"""
    pattern = pattern.replace("\\", "/").strip("/")
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("".join(out) + r"(?:/.*)?$")


@dataclass
class PathMatcher:
    patterns: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._compiled = [(p, glob_to_regex(p)) for p in self.patterns]

    def matches(self, rel_path: str) -> bool:
        path = rel_path.replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        parts = path.split("/")
        for raw, rx in self._compiled:
            if "/" in raw.strip("/"):
                if rx.match(path):
                    return True
            else:
                # 「/」を含まないパターンは、どの階層の名前にも当てる（.gitignore に近い動き）
                if any(rx.match(part) for part in parts):
                    return True
        return False


@dataclass
class Term:
    name: str
    regex: re.Pattern[str]
    severity: Severity


@dataclass
class AllowEntry:
    rules: set[str] = field(default_factory=set)
    paths: PathMatcher = field(default_factory=PathMatcher)
    values: set[str] = field(default_factory=set)
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    reason: str = ""

    def matches(self, rule_id: str, rel_path: str, value: str) -> bool:
        if self.rules and rule_id not in self.rules:
            return False
        if self.paths.patterns and not self.paths.matches(rel_path):
            return False
        if self.values or self.patterns:
            v = value.strip()
            if v in self.values or nfkc(v) in self.values:
                return True
            return any(p.search(v) for p in self.patterns)
        return True


@dataclass
class Config:
    exclude: PathMatcher = field(default_factory=lambda: PathMatcher(list(DEFAULT_EXCLUDES)))
    max_file_mb: float = 50.0
    limits: Limits = field(default_factory=Limits)
    inline_ignore: bool = True
    min_severity: Severity = Severity.LOW
    enable: set[str] = field(default_factory=set)
    disable: set[str] = field(default_factory=set)
    entropy_threshold: float = 4.0
    entropy_min_length: int = 20
    my_number_require_context: bool = True
    terms: list[Term] = field(default_factory=list)
    allowlist: list[AllowEntry] = field(default_factory=list)
    source: Path | None = None

    def is_allowed(self, rule_id: str, rel_path: str, value: str) -> bool:
        return any(e.matches(rule_id, rel_path, value) for e in self.allowlist)


_KNOWN = {
    "scan": {
        "exclude",
        "extend_exclude",
        "max_file_mb",
        "max_uncompressed_mb",
        "max_cells",
        "min_severity",
        "inline_ignore",
    },
    "rules": {"enable", "disable"},
    "entropy": {"threshold", "min_length"},
    "pii": {"my_number_require_context"},
    "terms": None,
    "allowlist": {"use_defaults", "paths", "values", "patterns", "entries"},
}
_TERM_KEYS = {"name", "term", "pattern", "severity", "case_sensitive"}
_ENTRY_KEYS = {"rules", "paths", "values", "patterns", "reason"}


def _str_list(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where} は文字列の配列で書いてください")
    return list(value)


def _compile(pattern: str, where: str, flags: int = 0) -> re.Pattern[str]:
    try:
        return re.compile(pattern, flags)
    except re.error as e:
        raise ConfigError(f"{where} の正規表現が読めません: {pattern!r} ({e})") from None


def _check_keys(table: dict[str, object], allowed: set[str], where: str) -> None:
    unknown = set(table) - allowed
    if unknown:
        raise ConfigError(f"{where} に知らない項目があります: {', '.join(sorted(unknown))}")


def parse_config(data: dict[str, object], source: Path | None = None) -> Config:
    cfg = Config(source=source)
    _check_keys(data, set(_KNOWN), "設定ファイル")

    scan = data.get("scan", {})
    if not isinstance(scan, dict):
        raise ConfigError("[scan] は表で書いてください")
    _check_keys(scan, _KNOWN["scan"] or set(), "[scan]")
    excludes = list(DEFAULT_EXCLUDES)
    if "exclude" in scan:
        excludes = _str_list(scan["exclude"], "scan.exclude")
    if "extend_exclude" in scan:
        excludes += _str_list(scan["extend_exclude"], "scan.extend_exclude")
    cfg.exclude = PathMatcher(excludes)
    if "max_file_mb" in scan:
        mb = scan["max_file_mb"]
        if not isinstance(mb, int | float) or isinstance(mb, bool) or mb <= 0:
            raise ConfigError("scan.max_file_mb は正の数で書いてください")
        cfg.max_file_mb = float(mb)
    if "max_uncompressed_mb" in scan:
        mb = scan["max_uncompressed_mb"]
        if not isinstance(mb, int | float) or isinstance(mb, bool) or mb <= 0:
            raise ConfigError("scan.max_uncompressed_mb は正の数で書いてください")
        total = int(mb * 1024 * 1024)
        cfg.limits = dataclasses.replace(
            cfg.limits,
            max_uncompressed_bytes=total,
            max_part_bytes=min(cfg.limits.max_part_bytes, total),
        )
    if "max_cells" in scan:
        n = scan["max_cells"]
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            raise ConfigError("scan.max_cells は正の整数で書いてください")
        cfg.limits = dataclasses.replace(cfg.limits, max_cells=n)
    if "inline_ignore" in scan:
        if not isinstance(scan["inline_ignore"], bool):
            raise ConfigError("scan.inline_ignore は true / false で書いてください")
        cfg.inline_ignore = scan["inline_ignore"]
    if "min_severity" in scan:
        try:
            cfg.min_severity = Severity.parse(str(scan["min_severity"]))
        except ValueError as e:
            raise ConfigError(str(e)) from None

    rules = data.get("rules", {})
    if not isinstance(rules, dict):
        raise ConfigError("[rules] は表で書いてください")
    _check_keys(rules, _KNOWN["rules"] or set(), "[rules]")
    cfg.enable = set(_str_list(rules.get("enable", []), "rules.enable"))
    cfg.disable = set(_str_list(rules.get("disable", []), "rules.disable"))

    entropy = data.get("entropy", {})
    if not isinstance(entropy, dict):
        raise ConfigError("[entropy] は表で書いてください")
    _check_keys(entropy, _KNOWN["entropy"] or set(), "[entropy]")
    if "threshold" in entropy:
        t = entropy["threshold"]
        if not isinstance(t, int | float) or isinstance(t, bool) or not 0 < t <= 8:
            raise ConfigError("entropy.threshold は 0 より大きく 8 以下の数で書いてください")
        cfg.entropy_threshold = float(t)
    if "min_length" in entropy:
        m = entropy["min_length"]
        if not isinstance(m, int) or isinstance(m, bool) or m < 8:
            raise ConfigError("entropy.min_length は 8 以上の整数で書いてください")
        cfg.entropy_min_length = m

    pii = data.get("pii", {})
    if not isinstance(pii, dict):
        raise ConfigError("[pii] は表で書いてください")
    _check_keys(pii, _KNOWN["pii"] or set(), "[pii]")
    if "my_number_require_context" in pii:
        v = pii["my_number_require_context"]
        if not isinstance(v, bool):
            raise ConfigError("pii.my_number_require_context は true / false で書いてください")
        cfg.my_number_require_context = v

    terms = data.get("terms", [])
    if not isinstance(terms, list):
        raise ConfigError("[[terms]] は表の配列で書いてください")
    for i, t in enumerate(terms, start=1):
        where = f"terms の {i} 件目"
        if not isinstance(t, dict):
            raise ConfigError(f"{where} は表で書いてください")
        _check_keys(t, _TERM_KEYS, where)
        if ("term" in t) == ("pattern" in t):
            raise ConfigError(f"{where} には term か pattern のどちらか一方を書いてください")
        case_sensitive = bool(t.get("case_sensitive", False))
        flags = 0 if case_sensitive else re.IGNORECASE
        if "term" in t:
            raw = str(t["term"]).strip()
            if not raw:
                raise ConfigError(f"{where} の term が空です")
            rx = re.compile(re.escape(nfkc(raw)), flags)
        else:
            rx = _compile(str(t["pattern"]), where, flags)
            if rx.search(""):
                raise ConfigError(f"{where} の pattern が空文字にも当たります")
        try:
            sev = Severity.parse(str(t.get("severity", "medium")))
        except ValueError as e:
            raise ConfigError(f"{where}: {e}") from None
        cfg.terms.append(Term(name=str(t.get("name", f"term{i}")), regex=rx, severity=sev))

    allow = data.get("allowlist", {})
    if not isinstance(allow, dict):
        raise ConfigError("[allowlist] は表で書いてください")
    _check_keys(allow, _KNOWN["allowlist"] or set(), "[allowlist]")
    use_defaults = allow.get("use_defaults", True)
    if not isinstance(use_defaults, bool):
        raise ConfigError("allowlist.use_defaults は true / false で書いてください")
    if use_defaults:
        cfg.allowlist.append(
            AllowEntry(
                patterns=[re.compile(p, re.IGNORECASE) for p in DEFAULT_ALLOW_PATTERNS],
                reason="既定の許可リスト",
            )
        )
    g_paths = _str_list(allow.get("paths", []), "allowlist.paths")
    g_values = _str_list(allow.get("values", []), "allowlist.values")
    g_patterns = _str_list(allow.get("patterns", []), "allowlist.patterns")
    if g_paths:
        cfg.allowlist.append(AllowEntry(paths=PathMatcher(g_paths)))
    if g_values or g_patterns:
        cfg.allowlist.append(
            AllowEntry(
                values=set(g_values),
                patterns=[_compile(p, "allowlist.patterns") for p in g_patterns],
            )
        )
    entries = allow.get("entries", [])
    if not isinstance(entries, list):
        raise ConfigError("[[allowlist.entries]] は表の配列で書いてください")
    for i, e in enumerate(entries, start=1):
        where = f"allowlist.entries の {i} 件目"
        if not isinstance(e, dict):
            raise ConfigError(f"{where} は表で書いてください")
        _check_keys(e, _ENTRY_KEYS, where)
        paths = _str_list(e.get("paths", []), f"{where} の paths")
        values = _str_list(e.get("values", []), f"{where} の values")
        patterns = _str_list(e.get("patterns", []), f"{where} の patterns")
        if not (paths or values or patterns):
            raise ConfigError(
                f"{where} には paths / values / patterns のどれかが必要です"
                "（ルールごと止めるときは [rules] disable を使います）"
            )
        cfg.allowlist.append(
            AllowEntry(
                rules=set(_str_list(e.get("rules", []), f"{where} の rules")),
                paths=PathMatcher(paths),
                values=set(values),
                patterns=[_compile(p, f"{where} の patterns") for p in patterns],
                reason=str(e.get("reason", "")),
            )
        )
    return cfg


def load_config(path: Path | None) -> Config:
    """path が None なら、今いるフォルダの .doc-secret-scan.toml を探す（なければ既定値）。"""
    if path is None:
        candidate = Path.cwd() / DEFAULT_CONFIG_NAME
        if not candidate.is_file():
            return parse_config({})
        path = candidate
    if not path.is_file():
        raise ConfigError(f"設定ファイルが見つかりません: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"設定ファイルを読めません: {path} ({e})") from None
    return parse_config(data, source=path)
