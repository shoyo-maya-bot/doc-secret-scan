"""ベースライン: すでに分かっている検出を記録し、次からは新しい分だけを出す。

値そのものは保存しない。ファイルごとのランダムな salt をかぎにした HMAC-SHA256 だけを残す。
資料の中で場所が動いても（行が増えた・段落が増えた）同じ値なら「既知」と見なすため、
比べるのは「ルール・ファイル・値」で、場所は人が読むための参考として残す。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .models import Finding

FORMAT_VERSION = 1


class BaselineError(ValueError):
    pass


def _digest(salt: bytes, rule_id: str, path: str, value: str) -> str:
    msg = f"{rule_id}\0{path}\0{value.strip()}".encode()
    return hmac.new(salt, msg, hashlib.sha256).hexdigest()


@dataclass
class Baseline:
    salt: bytes = field(default_factory=lambda: secrets.token_bytes(16))
    digests: set[str] = field(default_factory=set)
    entries: list[dict[str, object]] = field(default_factory=list)

    def key(self, f: Finding) -> str:
        return _digest(self.salt, f.rule_id, f.path, f.value)

    def contains(self, f: Finding) -> bool:
        return self.key(f) in self.digests

    def add(self, f: Finding) -> None:
        d = self.key(f)
        if d in self.digests:
            return
        self.digests.add(d)
        self.entries.append(
            {
                "rule_id": f.rule_id,
                "path": f.path,
                "location": f.location,
                "masked_value": f.masked,
                "hash": d,
            }
        )

    def to_json(self) -> str:
        data = {
            "version": FORMAT_VERSION,
            "tool": "doc-secret-scan",
            "tool_version": __version__,
            "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "salt": self.salt.hex(),
            "findings": sorted(
                self.entries, key=lambda e: (str(e["path"]), str(e["rule_id"]), str(e["location"]))
            ),
        }
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load_baseline(path: Path) -> Baseline:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BaselineError(f"ベースラインが見つかりません: {path}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise BaselineError(f"ベースラインを読めません: {path} ({e})") from None
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
        raise BaselineError(f"ベースラインの形式が違います: {path}")
    try:
        salt = bytes.fromhex(str(data["salt"]))
        entries = list(data.get("findings", []))
        digests = {str(e["hash"]) for e in entries}
    except (KeyError, ValueError, TypeError) as e:
        raise BaselineError(f"ベースラインの中身が壊れています: {path} ({e})") from None
    return Baseline(salt=salt, digests=digests, entries=entries)


def build_baseline(findings: list[Finding], previous: Baseline | None = None) -> Baseline:
    """今回の検出からベースラインを作る。previous があれば salt を引き継ぐ。

    もう資料から消えた件は残さない（作り直すたびに今の状態に合わせる）。
    """
    bl = Baseline(salt=previous.salt) if previous else Baseline()
    for f in findings:
        bl.add(f)
    return bl
