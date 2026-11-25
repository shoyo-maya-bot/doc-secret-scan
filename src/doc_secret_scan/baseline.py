"""ベースライン: すでに分かっている検出を記録し、次からは新しい分だけを出す。

ベースラインはリポジトリにコミットされる前提なので、値を総当たりで戻せる情報を入れない。
暗証番号 4 桁や電話番号は候補が少なく、salt を同じファイルに置いたハッシュでは一瞬で戻せる。
そこで 2 つの方式を用意する。

- 場所方式（既定）: 値からは何も計算せず「ルール・ファイル・場所」だけで照合する。
  同じ場所で値だけ変わった場合は、新しい検出として扱われない（限界）。
- 鍵方式: 環境変数 DOC_SECRET_SCAN_BASELINE_KEY に鍵がある場合だけ使う。
  HMAC-SHA256(鍵, ルール・ファイル・値) で照合する。
  鍵はファイルに書かない（CI の Secret などに置く）。
  場所が動いても同じ値なら既知と見なし、同じ場所で値が変われば新しい検出になる。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .models import Finding

FORMAT_VERSION = 2
KEY_ENV = "DOC_SECRET_SCAN_BASELINE_KEY"


class BaselineError(ValueError):
    pass


def _key_from_env() -> bytes | None:
    key = os.environ.get(KEY_ENV, "")
    return key.encode("utf-8") if key else None


def _key_id(key: bytes) -> str:
    return hmac.new(key, b"doc-secret-scan baseline key id", hashlib.sha256).hexdigest()[:16]


@dataclass
class Baseline:
    key: bytes | None = None
    digests: set[str] = field(default_factory=set)
    entries: list[dict[str, object]] = field(default_factory=list)

    @property
    def mode(self) -> str:
        return "keyed" if self.key else "location"

    def digest(self, f: Finding) -> str:
        if self.key:
            msg = f"{f.rule_id}\0{f.path}\0{f.value.strip()}".encode()
            return hmac.new(self.key, msg, hashlib.sha256).hexdigest()
        # 値を使わない（場所だけ）
        return hashlib.sha256(f"{f.rule_id}\0{f.path}\0{f.location}".encode()).hexdigest()

    def contains(self, f: Finding) -> bool:
        return self.digest(f) in self.digests

    def add(self, f: Finding) -> None:
        d = self.digest(f)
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
        data: dict[str, object] = {
            "version": FORMAT_VERSION,
            "tool": "doc-secret-scan",
            "tool_version": __version__,
            "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "mode": self.mode,
        }
        if self.key:
            data["key_id"] = _key_id(self.key)
        data["findings"] = sorted(
            self.entries, key=lambda e: (str(e["path"]), str(e["rule_id"]), str(e["location"]))
        )
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load_baseline(path: Path) -> Baseline:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BaselineError(f"ベースラインが見つかりません: {path}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise BaselineError(f"ベースラインを読めません: {path} ({e})") from None
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
        raise BaselineError(
            f"ベースラインの形式が違います（作り直してください: doc-secret-scan baseline）: {path}"
        )
    mode = data.get("mode")
    key = _key_from_env()
    if mode == "keyed":
        if key is None:
            raise BaselineError(f"このベースラインは鍵方式です。環境変数 {KEY_ENV} に鍵が必要です")
        if data.get("key_id") != _key_id(key):
            raise BaselineError(f"{KEY_ENV} の鍵が、ベースラインを作ったときの鍵と違います")
    elif mode == "location":
        key = None
    else:
        raise BaselineError(f"ベースラインの mode が読めません: {path}")
    try:
        entries = list(data.get("findings", []))
        digests = {str(e["hash"]) for e in entries}
    except (KeyError, TypeError) as e:
        raise BaselineError(f"ベースラインの中身が壊れています: {path} ({e})") from None
    return Baseline(key=key, digests=digests, entries=entries)


def build_baseline(findings: list[Finding]) -> Baseline:
    """今回の検出からベースラインを作る（鍵があれば鍵方式、なければ場所方式）。

    もう資料から消えた件は残さない（作り直すたびに今の状態に合わせる）。
    """
    bl = Baseline(key=_key_from_env())
    for f in findings:
        bl.add(f)
    return bl
