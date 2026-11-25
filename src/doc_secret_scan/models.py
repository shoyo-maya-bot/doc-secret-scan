"""検査で使うデータの形。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class Severity(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @classmethod
    def parse(cls, value: str) -> Severity:
        try:
            return cls[value.strip().upper()]
        except KeyError:
            raise ValueError(f"重要度は low / medium / high のどれかです: {value!r}") from None

    @property
    def label(self) -> str:
        return self.name.lower()


@dataclass(frozen=True, slots=True)
class TextChunk:
    """資料から取り出したテキストのひとかたまり（1 行・1 段落・1 セルなど）。

    location: 資料の中の場所（例: ``顧客一覧!C5``、``slide 3 / notes``）
    line: テキストファイルの行番号（Office 資料では None）
    label: 表の左隣のセルなど、その値の「見出し」になりそうな文字
    context: 列の見出しなど、近くにある参考の文字（キーワード判定に使う）
    kind: ``body`` / ``metadata`` など。メタデータ専用のルールが使う
    """

    text: str
    location: str
    line: int | None = None
    label: str = ""
    context: str = ""
    kind: str = "body"


@dataclass(slots=True)
class Match:
    rule_id: str
    value: str
    start: int
    end: int
    note: str = ""
    severity: Severity | None = None  # ルールの既定値を上書きするとき（利用者の語など）


@dataclass(slots=True)
class Finding:
    rule_id: str
    rule_name: str
    severity: Severity
    path: str
    location: str
    value: str = field(repr=False)
    masked: str = ""
    line: int | None = None
    column: int | None = None
    note: str = ""
    fingerprint: str = ""

    def to_dict(self) -> dict[str, object]:
        """値そのものは含めない（伏せ字だけ）。"""
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "severity": self.severity.label,
            "path": self.path,
            "location": self.location,
            "line": self.line,
            "column": self.column,
            "masked_value": self.masked,
            "note": self.note,
            "fingerprint": self.fingerprint,
        }


@dataclass(slots=True)
class ScanError:
    path: str
    message: str


@dataclass(slots=True)
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    errors: list[ScanError] = field(default_factory=list)
    files_scanned: int = 0
    suppressed_by_baseline: int = 0
    suppressed_by_allowlist: int = 0
