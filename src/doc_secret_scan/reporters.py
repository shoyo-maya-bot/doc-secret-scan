"""結果の書き出し: 端末向けの表・JSON・SARIF 2.1.0。"""

from __future__ import annotations

import json
import re
import unicodedata
from urllib.parse import quote

from . import __version__
from .models import Finding, ScanResult, Severity
from .rules import ALL_RULES, RULES_BY_ID

INFORMATION_URI = "https://github.com/shoyo-maya-bot/doc-secret-scan"

# ---------------------------------------------------------------------------
# 端末向けの表
# ---------------------------------------------------------------------------

_COLORS = {
    Severity.HIGH: "\x1b[1;31m",
    Severity.MEDIUM: "\x1b[33m",
    Severity.LOW: "\x1b[36m",
}
_DIM, _BOLD, _RESET = "\x1b[2m", "\x1b[1m", "\x1b[0m"
_SEV_JA = {Severity.HIGH: "高", Severity.MEDIUM: "中", Severity.LOW: "低"}


def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def sanitize(text: str) -> str:
    """資料から来た文字列の制御文字（ANSI エスケープ・双方向制御など）を ? に置き換える。

    シート名や図形名に端末を操作する文字を仕込まれても、表示が乗っ取られないようにする。
    """
    return "".join(
        " " if c in "\n\t" else ("?" if unicodedata.category(c) in ("Cc", "Cf") else c)
        for c in text
    )


def _fit(text: str, width: int) -> str:
    """表示幅 width に収める（はみ出す分は ... にする）。

    罫線や「…」は端末によって 1 文字幅にも 2 文字幅にもなる（East Asian Ambiguous）ので、
    表は ASCII の記号だけで組む。
    """
    text = sanitize(text)
    if display_width(text) <= width:
        return text + " " * (width - display_width(text))
    out, w = [], 0
    for c in text:
        cw = 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if w + cw > width - 3:
            break
        out.append(c)
        w += cw
    s = "".join(out) + "..."
    return s + " " * (width - display_width(s))


def natural_key(text: str) -> list[tuple[int, int | str]]:
    """「line 3」が「line 10」より前に来る並べ方。"""
    return [(0, int(t)) if t.isdigit() else (1, t) for t in re.split(r"(\d+)", text) if t]


def _location(f: Finding) -> str:
    if f.line is not None and f.column is not None:
        return f"{f.location}:{f.column}"
    return f.location


def render_table(result: ScanResult, *, color: bool = False, width: int = 120) -> str:
    def c(code: str, text: str) -> str:
        return f"{code}{text}{_RESET}" if color else text

    lines: list[str] = []
    findings = sorted(
        result.findings, key=lambda f: (-f.severity, natural_key(f.path), natural_key(f.location))
    )
    if findings:
        headers = ["重要度", "ルール", "ファイル", "場所", "値（伏せ字）"]
        rows = [
            [
                f"{_SEV_JA[f.severity]} {f.severity.label}",
                f"{f.rule_id} {f.rule_name}",
                f.path,
                _location(f),
                f.masked + (f"  ({f.note})" if f.note else ""),
            ]
            for f in findings
        ]
        widths = [max(display_width(r[i]) for r in [headers, *rows]) for i in range(5)]
        caps = [9, 30, 34, 30, 40]
        widths = [min(w, cap) for w, cap in zip(widths, caps, strict=True)]
        # 端末が狭いときは、ファイル・場所・値の列から削る
        total = sum(widths) + 3 * 4
        for i in (2, 3, 4, 1):
            over = total - width
            if over <= 0:
                break
            cut = min(over, max(0, widths[i] - 12))
            widths[i] -= cut
            total -= cut
        header = " | ".join(_fit(h, w) for h, w in zip(headers, widths, strict=True))
        lines.append(c(_BOLD, header.rstrip()))
        lines.append(c(_DIM, "-+-".join("-" * w for w in widths)))
        for f, r in zip(findings, rows, strict=True):
            cells = [_fit(v, w) for v, w in zip(r, widths, strict=True)]
            cells[0] = c(_COLORS[f.severity], cells[0])
            cells[3] = c(_DIM, cells[3])
            lines.append(" | ".join(cells).rstrip())
        lines.append("")

    for e in result.errors:
        lines.append(c(_DIM, sanitize(f"読めなかったファイル: {e.path} — {e.message}")))
    if result.errors:
        lines.append("")

    counts = {s: sum(1 for f in result.findings if f.severity == s) for s in Severity}
    if findings:
        detail = " / ".join(f"{_SEV_JA[s]} {counts[s]}" for s in sorted(Severity, reverse=True))
        lines.append(
            c(_BOLD, f"{len(findings)} 件見つかりました")
            + f"（{detail}）・{result.files_scanned} ファイルを検査"
        )
    else:
        lines.append(c(_BOLD, "見つかりませんでした") + f"・{result.files_scanned} ファイルを検査")
    extras = []
    if result.suppressed_by_baseline:
        extras.append(f"ベースラインで既知 {result.suppressed_by_baseline} 件")
    if result.suppressed_by_allowlist:
        extras.append(f"許可リストで除外 {result.suppressed_by_allowlist} 件")
    if extras:
        lines.append(c(_DIM, "（" + "・".join(extras) + "）"))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def render_json(result: ScanResult) -> str:
    data = {
        "tool": "doc-secret-scan",
        "version": __version__,
        "summary": {
            "files_scanned": result.files_scanned,
            "findings": len(result.findings),
            "by_severity": {
                s.label: sum(1 for f in result.findings if f.severity == s)
                for s in sorted(Severity, reverse=True)
            },
            "suppressed_by_baseline": result.suppressed_by_baseline,
            "suppressed_by_allowlist": result.suppressed_by_allowlist,
            "errors": len(result.errors),
        },
        "findings": [f.to_dict() for f in result.findings],
        "errors": [{"path": e.path, "message": e.message} for e in result.errors],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# SARIF 2.1.0（GitHub code scanning 向け）
# ---------------------------------------------------------------------------

_SARIF_LEVEL = {Severity.HIGH: "error", Severity.MEDIUM: "warning", Severity.LOW: "note"}
# GitHub はこの値で Critical / High / Medium / Low を決める
_SECURITY_SEVERITY = {Severity.HIGH: "8.0", Severity.MEDIUM: "5.0", Severity.LOW: "2.0"}


_HELP_ACTION = "値を資料から消し、漏れた可能性があるキーやパスワードは無効化・変更してください。"


def _sarif_rule(rule_id: str) -> dict[str, object]:
    r = RULES_BY_ID[rule_id]
    return {
        "id": r.id,
        "name": r.slug,
        "shortDescription": {"text": r.name},
        "fullDescription": {"text": r.description},
        "help": {
            "text": f"{r.description}\n\n{_HELP_ACTION}",
        },
        "defaultConfiguration": {"level": _SARIF_LEVEL[r.severity]},
        "properties": {
            "tags": ["security", r.category],
            "security-severity": _SECURITY_SEVERITY[r.severity],
            "precision": "high" if r.category in ("token", "pii") else "medium",
        },
    }


def render_sarif(result: ScanResult) -> str:
    rule_ids = [r.id for r in ALL_RULES]
    index = {rid: i for i, rid in enumerate(rule_ids)}
    results = []
    for f in result.findings:
        region: dict[str, int] = {"startLine": f.line or 1}
        if f.column is not None:
            region["startColumn"] = f.column
        message = f"{f.rule_name}が見つかりました（{f.location}、値: {f.masked}）"
        if f.note:
            message += f" — {f.note}"
        results.append(
            {
                "ruleId": f.rule_id,
                "ruleIndex": index[f.rule_id],
                "level": _SARIF_LEVEL[f.severity],
                "message": {"text": message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {
                                "uri": quote(f.path, safe="/"),
                                "uriBaseId": "%SRCROOT%",
                            },
                            "region": region,
                        },
                        "logicalLocations": [{"name": f.location, "kind": "member"}],
                    }
                ],
                "partialFingerprints": {"docSecretScan/v1": f.fingerprint},
                "properties": {"security-severity": _SECURITY_SEVERITY[f.severity]},
            }
        )
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "doc-secret-scan",
                        "version": __version__,
                        "semanticVersion": __version__,
                        "informationUri": INFORMATION_URI,
                        "rules": [_sarif_rule(rid) for rid in rule_ids],
                    }
                },
                "results": results,
                "invocations": [
                    {
                        "executionSuccessful": True,
                        "toolExecutionNotifications": [
                            {"level": "warning", "message": {"text": f"{e.path}: {e.message}"}}
                            for e in result.errors
                        ],
                    }
                ],
            }
        ],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"
