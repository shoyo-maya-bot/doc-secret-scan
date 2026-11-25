"""形だけでなく中身でも確かめるための関数（チェックディジット・エントロピー・伏せ字）。"""

from __future__ import annotations

import math
from collections import Counter


def digits_only(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def luhn_valid(number: str) -> bool:
    """クレジットカード番号の Luhn チェック（ISO/IEC 7812-1）。"""
    digits = digits_only(number)
    if not digits:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def card_brand(number: str) -> str | None:
    """番号の頭と桁数から国際ブランドを推定する。合わなければ None。"""
    d = digits_only(number)
    n = len(d)
    # 13 桁の Visa は今は発行されておらず、JAN コード（13 桁）と見分けられないので扱わない
    if d.startswith("4") and n in (16, 19):
        return "Visa"
    if n == 16 and (51 <= int(d[:2]) <= 55 or 2221 <= int(d[:4]) <= 2720):
        return "Mastercard"
    if n == 15 and d[:2] in ("34", "37"):
        return "American Express"
    if 16 <= n <= 19 and 3528 <= int(d[:4]) <= 3589:
        return "JCB"
    if n == 14 and (d[:2] in ("36", "38") or 300 <= int(d[:3]) <= 305):
        return "Diners Club"
    if n in (16, 19) and (d.startswith("6011") or d.startswith("65")):
        return "Discover"
    return None


def my_number_check_digit(first11: str) -> int:
    """個人番号（マイナンバー）の検査用数字（12 桁目）を計算する。

    番号法の関係法令で定められた算式: 上位 11 桁を右から P1..P11 とし、
    Qn = n + 1 (1 <= n <= 6), n - 5 (7 <= n <= 11)、
    余り r = Σ(Pn × Qn) mod 11 のとき、r <= 1 なら 0、そうでなければ 11 - r。
    """
    if len(first11) != 11 or not first11.isdigit():
        raise ValueError("上位 11 桁の数字が必要です")
    total = 0
    for n, ch in enumerate(reversed(first11), start=1):
        q = n + 1 if n <= 6 else n - 5
        total += int(ch) * q
    r = total % 11
    return 0 if r <= 1 else 11 - r


def my_number_valid(value: str) -> bool:
    d = digits_only(value)
    if len(d) != 12:
        return False
    if len(set(d)) == 1:  # 000000000000 のような並びは除く
        return False
    return my_number_check_digit(d[:11]) == int(d[11])


def jp_phone_valid(value: str) -> bool:
    """日本の電話番号として桁数が合うか（国内 10 桁・携帯/IP 11 桁、+81 表記も可）。"""
    d = digits_only(value)
    if value.strip().startswith("+81"):
        d = "0" + d[2:]
    if not d.startswith("0"):
        return False
    if d[:3] in ("070", "080", "090", "050", "020", "060"):
        return len(d) == 11
    if d.startswith("0120") or d.startswith("0800"):
        return len(d) in (10, 11)
    return len(d) == 10


def shannon_entropy(value: str) -> float:
    """1 文字あたりのシャノンエントロピー（ビット）。"""
    if not value:
        return 0.0
    counts = Counter(value)
    n = len(value)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _stars(n: int) -> str:
    return "*" * max(1, min(n, 12))


def mask(value: str, style: str = "auto") -> str:
    """値の一部だけ見せて、残りを * で伏せる。

    style:
      ``auto``  短い値（パスワードなど）は先頭 1 文字だけ、長い値（トークンなど）は
                種類を見分けやすいよう先頭 4 文字と末尾 2 文字を残す
      ``tail4`` 末尾 4 桁だけ残す（カード番号）
      ``tail2`` 末尾 2 桁だけ残す（マイナンバー・電話番号）
      ``email`` ローカル部の先頭 1 文字とドメインを残す
      ``full``  すべて伏せる（長さも出さない）。総当たりで戻せる短い値（暗証番号・電話番号・
                マイナンバー・カード番号）に使う
      ``head1`` 先頭 1 文字だけ残す（パスワード）
      ``none``  伏せない（秘密鍵の見出しなど、値そのものが秘密でないもの）
    伏せる部分の長さは最大 12 文字にまとめ、元の長さを推測しにくくする。
    """
    v = value.strip()
    n = len(v)
    if n == 0:
        return ""
    if style == "none":
        return v
    if style == "full":
        return "*" * 8  # 長さも分からないよう、いつも 8 文字
    if style == "head1":
        return v[0] + _stars(n - 1)
    if style in ("tail4", "tail2"):
        keep = 4 if style == "tail4" else 2
        d = digits_only(v) or v
        return _stars(len(d) - keep) + d[-keep:]
    if style == "email" and "@" in v:
        local, _, domain = v.rpartition("@")
        return (local[:1] + _stars(len(local) - 1)) + "@" + domain
    if n <= 3:
        return "*" * n
    if n <= 8:
        return v[0] + "*" * min(n - 1, 12)
    if n <= 16:
        return v[:2] + "*" * min(n - 4, 12) + v[-2:]
    return v[:4] + "*" * min(n - 6, 12) + v[-2:]
