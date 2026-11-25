"""検出ルール。

どのルールも、NFKC で正規化した 1 かたまりのテキスト（1 行・1 段落・1 セル）を受け取り、
見つけた値の位置を返す。全角の「：」「＝」や全角英数字は NFKC で半角になるので、
日本語の資料でも同じ正規表現で拾える。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .config import Config
from .models import Match, Severity, TextChunk
from .validators import (
    card_brand,
    jp_phone_valid,
    luhn_valid,
    my_number_valid,
    shannon_entropy,
)

Finder = Callable[[TextChunk, str, Config], Iterator[Match]]


@dataclass(frozen=True)
class Rule:
    id: str
    slug: str
    name: str
    category: str
    severity: Severity
    description: str
    finder: Finder
    enabled_by_default: bool = True
    priority: int = 50  # 同じ場所で重なったとき、小さい数のルールを残す
    mask_style: str = "auto"


# ---------------------------------------------------------------------------
# 値の見た目の判定
# ---------------------------------------------------------------------------

_PLACEHOLDER_WORDS = {
    "true",
    "false",
    "yes",
    "no",
    "on",
    "off",
    "null",
    "none",
    "nil",
    "undefined",
    "n/a",
    "na",
    "tbd",
    "todo",
    "required",
    "optional",
    "string",
    "str",
    "text",
    "value",
    "password",
    "passwd",
    "secret",
    "token",
    "hidden",
    "masked",
    "redacted",
    "your_password",
    "your-password",
    "yourpassword",
}
_PLACEHOLDER_RE = re.compile(r"^[*xX#._\-•●?…]+$")
_TEMPLATE_RE = re.compile(
    r"^(?:\$|%|\{\{|<|\[|#\{|@\{)|\$\{|\$\(|getenv|process\.env|os\.environ|secrets\.|env\(",
    re.IGNORECASE,
)


def looks_like_placeholder(value: str) -> bool:
    v = value.strip()
    if not v:
        return True
    low = v.lower()
    if low in _PLACEHOLDER_WORDS or _PLACEHOLDER_RE.match(v):
        return True
    if _TEMPLATE_RE.search(v):
        return True
    return low.startswith(("http://", "https://"))


def is_printable_ascii(value: str) -> bool:
    return bool(value) and all(0x21 <= ord(c) <= 0x7E for c in value)


def _has_letter_and_digit(value: str) -> bool:
    return any(c.isalpha() for c in value) and any(c.isdigit() for c in value)


def _strip_trailing_punct(value: str) -> str:
    return value.rstrip(".:;,)]}>")


# ---------------------------------------------------------------------------
# パスワード・秘密の値の「見出し: 値」型
# ---------------------------------------------------------------------------

_SEP = r"""["'`]?\s*(?P<sep>[:=|\t]|は|->|→|=>)\s*["'`]?[「『【]?"""
# 日本語の見出しのあとは、全角スペース（NFKC で半角になる）や括弧だけで値が続くこともある
_SEP_JA = r"""(?:["'`]?\s*(?P<sep2>[:=|\t]|は|->|→|=>)\s*["'`]?[「『【]?|\s*(?P<br>[「『【])|(?P<sp>\s+))"""
# 「:」「=」以外の区切り（「パスワードは ASCII 文字…」や Markdown の表の「| high |」）は
# 文章や表の見出しのこともあるので、値の文字の種類が 2 つ以上あるときだけ拾う
_LOOSE_SEPS = {"は", "|", "\t", "->", "→", "=>", " "}
_PAREN = r"(?:\s*\([^)]{0,20}\))?"

# 前の文字に「_」「-」も含めるのは、a_a_a_... のような長い文字列で
# 途中の位置から何度も照合をやり直して遅くならないようにするため（ReDoS 対策）
_PW_KEY_EN = r"(?<![A-Za-z0-9_\-])(?:[A-Za-z0-9]+[_-])*(?:password|passwd|passphrase|pass|pwd|pw|pin)(?![A-Za-z])"
_PW_KEY_JA = r"(?:初期|仮|管理者|ログイン|共有|接続|ルート)?(?:パスワード|パスワ-ド|暗証番号|パスコード|パスフレーズ)"
_PW_KEY = rf"(?:(?i:{_PW_KEY_EN})|{_PW_KEY_JA})"
_PW_VALUE = r"(?P<v>[^\s\"'`,;|、。「」『』【】]{1,128})"
_PW_RE = re.compile(rf"(?i:{_PW_KEY_EN}){_PAREN}{_SEP}{_PW_VALUE}")
_PW_JA_RE = re.compile(rf"{_PW_KEY_JA}{_PAREN}{_SEP_JA}{_PW_VALUE}")
_LABEL_PREFIX = r"^\s*[#*\-]*\s*(?:初期|仮|管理者|ログイン|共有|接続|ルート)?\s*"
_PW_LABEL_RE = re.compile(rf"{_LABEL_PREFIX}{_PW_KEY}{_PAREN}\s*[:]?\s*$")

_SECRET_KEY_EN = (
    r"(?<![A-Za-z0-9_\-])(?:[A-Za-z0-9]+[_-])*"
    r"(?:api[_-]?key|apikey|secret(?:[_-]?key)?|client[_-]?secret|access[_-]?token|auth[_-]?token"
    r"|refresh[_-]?token|bearer|token|private[_-]?key|access[_-]?key|secret[_-]?access[_-]?key)"
    r"(?![A-Za-z])"
)
_SECRET_KEY_JA = r"(?:APIキー|API鍵|アクセスキー|シークレット(?:キー)?|アクセストークン|トークン|認証キー|秘密鍵)"
_SECRET_KEY = rf"(?:(?i:{_SECRET_KEY_EN})|{_SECRET_KEY_JA})"
_SECRET_RE = re.compile(
    rf"{_SECRET_KEY}{_PAREN}{_SEP}(?i:bearer\s+)?(?P<v>[A-Za-z0-9_\-+/=.~]{{12,256}})"
)
_SECRET_LABEL_RE = re.compile(rf"{_LABEL_PREFIX}{_SECRET_KEY}{_PAREN}\s*[:]?\s*$")


def char_classes(value: str) -> int:
    """英小文字・英大文字・数字・記号のうち、何種類を含むか。"""
    return sum(
        (
            any(c.islower() for c in value),
            any(c.isupper() for c in value),
            any(c.isdigit() for c in value),
            any(not c.isalnum() for c in value),
        )
    )


# 仕様書・設計書でよく出る「見出し: 値」でない書き方（列の型・説明文・コード）
_SQL_TYPE_RE = re.compile(
    r"^(?:(?:n?var)?char2?|n?text|(?:tiny|small|medium|big)?int(?:eger)?|number|numeric"
    r"|decimal|bool(?:ean)?|date(?:time)?|timestamp|time|blob|clob|string|uuid|(?:var)?binary"
    r"|bytea|float|double|real|serial|bit|json|xml)(?:\(\d+(?:,\s*\d+)?\))?$",
    re.IGNORECASE,
)
_CODE_RE = re.compile(r"^[A-Za-z_][\w.]*\(|^!")  # 関数呼び出し・YAML のタグ（!vault など）


def _password_ok(value: str) -> bool:
    return (
        len(value) >= 4
        and is_printable_ascii(value)
        and not looks_like_placeholder(value)
        and not _SQL_TYPE_RE.match(value)
        and not _CODE_RE.match(value)
    )


def _sentence_word(value: str, after: str) -> bool:
    """英小文字だけの値で、短いか後ろに英単語が続く（「must be ...」「click ...」）なら文章。"""
    if not (value.isalpha() and value.islower()):
        return False
    return len(value) <= 6 or bool(re.match(r"\s+[A-Za-z]", after))


def _secret_ok(value: str) -> bool:
    return (
        is_printable_ascii(value)
        and not looks_like_placeholder(value)
        and _has_letter_and_digit(value)
        and shannon_entropy(value) >= 3.0
    )


def _labelled_cell(chunk: TextChunk, text: str, label_re: re.Pattern[str]) -> bool:
    """表のセルで、左隣か列見出しが「パスワード」などになっているか。"""
    if chunk.kind != "cell":
        return False
    return bool(
        (chunk.label and label_re.match(chunk.label))
        or (chunk.context and label_re.match(chunk.context))
    )


def _find_passwords(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for rx in (_PW_RE, _PW_JA_RE):
        for m in rx.finditer(text):
            v = _strip_trailing_punct(m.group("v"))
            groups = m.groupdict()
            sep = (
                groups.get("sep")
                or groups.get("sep2")
                or groups.get("br")
                or (" " if groups.get("sp") else "")
            )
            if sep in _LOOSE_SEPS and char_classes(v) < 2:
                continue
            if _password_ok(v) and not _sentence_word(v, text[m.end("v") :]):
                yield Match("DSS100", v, m.start("v"), m.start("v") + len(v))
    value = text.strip()
    if _labelled_cell(chunk, text, _PW_LABEL_RE) and " " not in value and _password_ok(value):
        start = text.find(value)
        yield Match("DSS100", value, start, start + len(value), note="表の見出しから判定")


def _find_secrets(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _SECRET_RE.finditer(text):
        v = _strip_trailing_punct(m.group("v"))
        if _secret_ok(v):
            yield Match("DSS110", v, m.start("v"), m.start("v") + len(v))
    value = text.strip()
    if (
        _labelled_cell(chunk, text, _SECRET_LABEL_RE)
        and " " not in value
        and len(value) >= 12
        and _secret_ok(value)
    ):
        start = text.find(value)
        yield Match("DSS110", value, start, start + len(value), note="表の見出しから判定")


_URL_CRED_RE = re.compile(
    r"(?i)\b[a-z][a-z0-9+.\-]{1,20}://(?P<u>[^\s/:@'\"]{1,64}):(?P<v>[^\s/@'\"]{1,128})@[^\s/'\"]+"
)


def _find_url_credentials(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _URL_CRED_RE.finditer(text):
        v = m.group("v")
        if not looks_like_placeholder(v):
            yield Match("DSS102", v, m.start("v"), m.end("v"))


# ---------------------------------------------------------------------------
# 既知の形のキー・トークン
# ---------------------------------------------------------------------------


def _regex_finder(rule_id: str, pattern: str, flags: int = 0, group: str | None = None) -> Finder:
    rx = re.compile(pattern, flags)

    def finder(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
        for m in rx.finditer(text):
            g = group if group and m.group(group) is not None else 0
            yield Match(rule_id, m.group(g), m.start(g), m.end(g))

    return finder


_TOKEN_PATTERNS: list[tuple[str, str, str, str, int]] = [
    # (id, slug, 名前, 正規表現, priority)
    (
        "DSS200",
        "aws-access-key-id",
        "AWS アクセスキー ID",
        r"(?<![A-Z0-9])(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Z0-9])",
        10,
    ),
    (
        "DSS201",
        "aws-secret-access-key",
        "AWS シークレットアクセスキー",
        r"(?i:aws).{0,20}?(?i:secret|sk)[A-Za-z_ \-]{0,20}[\"']?\s*[:=|\t]\s*[\"']?"
        r"(?P<v>[A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])",
        10,
    ),
    (
        "DSS210",
        "github-token",
        "GitHub トークン",
        r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9_]{80,255})"
        r"(?![A-Za-z0-9_])",
        10,
    ),
    (
        "DSS211",
        "gitlab-token",
        "GitLab トークン",
        r"(?<![A-Za-z0-9_-])glpat-[A-Za-z0-9_\-]{20,}",
        10,
    ),
    (
        "DSS220",
        "slack-token",
        "Slack トークン",
        r"(?<![A-Za-z0-9-])(?:xox[abposr]-[0-9A-Za-z-]{10,250}|xapp-\d-[A-Z0-9]+-\d+-[a-z0-9]+)",
        10,
    ),
    (
        "DSS221",
        "slack-webhook-url",
        "Slack Webhook URL",
        r"https://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9_/+\-]{20,}",
        5,
    ),
    (
        "DSS230",
        "google-api-key",
        "Google API キー",
        r"(?<![0-9A-Za-z_-])AIza[0-9A-Za-z_\-]{35}(?![0-9A-Za-z_-])",
        10,
    ),
    (
        "DSS240",
        "stripe-secret-key",
        "Stripe シークレットキー",
        r"(?<![0-9A-Za-z_])(?:sk|rk)_live_[0-9A-Za-z]{20,247}",
        10,
    ),
    (
        "DSS250",
        "openai-api-key",
        "OpenAI API キー",
        r"(?<![0-9A-Za-z_-])(?:sk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{20,}"
        r"|sk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20})",
        10,
    ),
    (
        "DSS251",
        "anthropic-api-key",
        "Anthropic API キー",
        r"(?<![0-9A-Za-z_-])sk-ant-(?:api|admin)\d{2}-[A-Za-z0-9_\-]{20,}",
        5,
    ),
    (
        "DSS270",
        "jwt",
        "JWT（トークン）",
        r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",
        20,
    ),
    (
        "DSS280",
        "azure-storage-key",
        "Azure ストレージのアカウントキー",
        r"AccountKey=(?P<v>[A-Za-z0-9+/]{86}==)",
        10,
    ),
]

_PRIVATE_KEY_RE = r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"


# ---------------------------------------------------------------------------
# 個人情報
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@(?:[A-Za-z0-9\-]{1,63}\.)+[A-Za-z]{2,24}"
    r"(?![A-Za-z0-9\-])"
)


def _find_emails(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _EMAIL_RE.finditer(text):
        v = m.group(0)
        if ".." in v or v.startswith("."):
            continue
        yield Match("DSS300", v, m.start(), m.end())


_PHONE_RE = re.compile(
    r"(?<![\d+\-])(?:"
    r"\+81[\- ]?\(?0?\d{1,4}\)?[\- ]?\d{1,4}[\- ]?\d{4}"
    r"|\(0\d{1,4}\)\s?\d{1,4}-\d{4}"
    r"|0\d{1,4}-\d{1,4}-\d{4}"
    r"|0[5789]0\d{8}"
    r")(?![\d\-])"
)


def _find_phones(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _PHONE_RE.finditer(text):
        if jp_phone_valid(m.group(0)):
            yield Match("DSS310", m.group(0), m.start(), m.end())


# 前後に「区切り + 数字」が続くもの（カード番号の一部など）は除く
_NUM_BEFORE = r"(?<![\d\-])(?<!\d[ \-])"
_NUM_AFTER = r"(?![\d\-]|[ \-]\d)"
_MY_NUMBER_RE = re.compile(rf"{_NUM_BEFORE}\d{{4}}([\- ]?)\d{{4}}\1\d{{4}}{_NUM_AFTER}")
_MY_NUMBER_CONTEXT = re.compile(r"マイナンバー|個人番号|(?i:my\s?number)")


def _find_my_numbers(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _MY_NUMBER_RE.finditer(text):
        v = m.group(0)
        if not my_number_valid(v):
            continue
        has_context = bool(
            _MY_NUMBER_CONTEXT.search(text)
            or _MY_NUMBER_CONTEXT.search(chunk.label)
            or _MY_NUMBER_CONTEXT.search(chunk.context)
        )
        # 検査用数字は 10 個に 1 個くらい偶然合う（4-4-4 区切りの受付番号なども）ので、
        # 既定では区切りの有無にかかわらず、近くに「マイナンバー」「個人番号」があるときだけ出す
        if cfg.my_number_require_context and not has_context:
            continue
        note = "検査用数字が一致" + ("・近くに「個人番号」など" if has_context else "")
        yield Match("DSS320", v, m.start(), m.end(), note=note)


_CARD_RE = re.compile(rf"{_NUM_BEFORE}\d(?:[ \-]?\d){{12,18}}{_NUM_AFTER}")


# 商品コード（JAN/EAN）などの見出しがあるときは、カード番号として扱わない
_PRODUCT_CONTEXT = re.compile(
    r"JAN|EAN|GTIN|ISBN|UPC|バーコード|商品コード|商品番号|品番|型番|製品番号|(?i:item\s?code|sku)"
)


def _find_cards(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    if any(_PRODUCT_CONTEXT.search(t) for t in (text, chunk.label, chunk.context)):
        return
    for m in _CARD_RE.finditer(text):
        v = m.group(0)
        brand = card_brand(v)
        if brand and luhn_valid(v):
            yield Match("DSS330", v, m.start(), m.end(), note=f"{brand}・Luhn 一致")


# ---------------------------------------------------------------------------
# 利用者の語・エントロピー・メタデータ
# ---------------------------------------------------------------------------


def _find_terms(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for term in cfg.terms:
        for m in term.regex.finditer(text):
            if m.end() > m.start():
                yield Match(
                    "DSS400", m.group(0), m.start(), m.end(), note=term.name, severity=term.severity
                )


_ENTROPY_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_\-]{20,}")


def _find_high_entropy(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    for m in _ENTROPY_TOKEN_RE.finditer(text):
        v = m.group(0).rstrip("=")
        if len(v) < cfg.entropy_min_length or v.count("/") > 2:
            continue
        if not (
            any(c.isupper() for c in v)
            and any(c.islower() for c in v)
            and any(c.isdigit() for c in v)
        ):
            continue
        e = shannon_entropy(v)
        if e >= cfg.entropy_threshold:
            yield Match("DSS500", m.group(0), m.start(), m.end(), note=f"エントロピー {e:.2f}")


_PERSON_META = {"author", "last_modified_by", "company", "manager", "comment author"}


def _find_metadata(chunk: TextChunk, text: str, cfg: Config) -> Iterator[Match]:
    if chunk.kind != "metadata":
        return
    prop = chunk.label
    if prop in _PERSON_META and text.strip():
        v = text.strip()
        start = text.find(v)
        yield Match("DSS410", v, start, start + len(v), note=f"プロパティ {prop}")


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------

_DESCRIPTIONS = {
    "DSS100": "「パスワード: …」「password=…」「パスワードは「…」」などの書き方や、表の「パスワード」列の値。"
    "伏せ字（****）・テンプレート（${...}）・日本語の説明文・列の型（VARCHAR(255) など）・"
    "関数呼び出し・英語の説明文は除きます。",
    "DSS102": "postgres://user:pass@host のように URL に埋め込まれたパスワード。",
    "DSS110": "「APIキー: …」「client_secret=…」などの書き方で、英数字が混ざった 12 文字以上の値。",
    "DSS200": "AWS のアクセスキー ID（AKIA などで始まる 20 文字）。",
    "DSS201": "aws_secret_access_key などの見出しに続く 40 文字のキー。",
    "DSS210": "GitHub の個人用・OAuth・アプリのトークン（ghp_ など、github_pat_）。",
    "DSS211": "GitLab の個人用アクセストークン（glpat-）。",
    "DSS220": "Slack のボット・ユーザー・アプリのトークン（xoxb- など）。",
    "DSS221": "Slack の Incoming Webhook URL。知っていれば誰でも投稿できます。",
    "DSS230": "Google の API キー（AIza で始まる 39 文字）。",
    "DSS240": "Stripe の本番用シークレットキー（sk_live_ / rk_live_）。",
    "DSS250": "OpenAI の API キー（sk-proj- など）。",
    "DSS251": "Anthropic の API キー（sk-ant-）。",
    "DSS260": "PEM 形式の秘密鍵の見出し（-----BEGIN ... PRIVATE KEY-----）。",
    "DSS270": "JWT（eyJ... が 3 つ「.」でつながった形）。中身に利用者情報が入っていることがあります。",
    "DSS280": "Azure ストレージの接続文字列の AccountKey。",
    "DSS300": "メールアドレス。example.com など文書用のドメインは既定で除きます。",
    "DSS310": "日本の電話番号（固定 10 桁・携帯/IP 11 桁・+81 表記）。区切りのない 10 桁は拾いません。",
    "DSS320": "マイナンバーらしき 12 桁。検査用数字が合い、近く（同じ行・表の左隣や列の見出し）に"
    "「マイナンバー」「個人番号」があるものだけ出します（区切りの有無は問いません）。",
    "DSS330": "クレジットカード番号。国際ブランドの番号の頭・桁数と Luhn チェックが合うものだけ。"
    "13 桁（JAN コードと見分けられない）と、商品コード・品番などの見出しがあるものは除きます。",
    "DSS400": "設定ファイルの [[terms]] に書いた「社外に出してはいけない語」（社名・案件名など）。",
    "DSS410": "文書のプロパティ（作成者・最終更新者・会社名・管理者・コメントの作成者）に値が残っている。"
    "既定ではオフ（--metadata か rules.enable で有効化）。",
    "DSS500": "エントロピーが高い 20 文字以上の英数字（ランダムなキーらしいもの）。"
    "既定ではオフ（--entropy か rules.enable で有効化）。",
}


def _build_rules() -> list[Rule]:
    rules = [
        Rule("DSS100", "password-assignment", "パスワード", "credential", Severity.HIGH,
             _DESCRIPTIONS["DSS100"], _find_passwords, priority=30, mask_style="full"),
        Rule("DSS102", "credential-in-url", "URL 内のパスワード", "credential", Severity.HIGH,
             _DESCRIPTIONS["DSS102"], _find_url_credentials, priority=25, mask_style="full"),
        Rule("DSS110", "secret-assignment", "秘密の値（API キーなど）", "credential", Severity.MEDIUM,
             _DESCRIPTIONS["DSS110"], _find_secrets, priority=40),
    ]  # fmt: skip
    for rid, slug, name, pattern, prio in _TOKEN_PATTERNS:
        group = "v" if "(?P<v>" in pattern else None
        rules.append(
            Rule(rid, slug, name, "token", Severity.HIGH if rid != "DSS270" else Severity.MEDIUM,
                 _DESCRIPTIONS[rid], _regex_finder(rid, pattern, group=group), priority=prio)
        )  # fmt: skip
    rules += [
        Rule("DSS260", "private-key", "秘密鍵", "token", Severity.HIGH, _DESCRIPTIONS["DSS260"],
             _regex_finder("DSS260", _PRIVATE_KEY_RE), priority=5, mask_style="none"),
        Rule("DSS300", "email-address", "メールアドレス", "pii", Severity.LOW,
             _DESCRIPTIONS["DSS300"], _find_emails, priority=60, mask_style="email"),
        Rule("DSS310", "jp-phone-number", "電話番号", "pii", Severity.LOW,
             _DESCRIPTIONS["DSS310"], _find_phones, priority=60, mask_style="full"),
        Rule("DSS320", "my-number", "マイナンバー", "pii", Severity.HIGH,
             _DESCRIPTIONS["DSS320"], _find_my_numbers, priority=55, mask_style="full"),
        Rule("DSS330", "credit-card-number", "カード番号", "pii", Severity.HIGH,
             _DESCRIPTIONS["DSS330"], _find_cards, priority=55, mask_style="full"),
        Rule("DSS400", "custom-term", "社外秘の語", "term", Severity.MEDIUM,
             _DESCRIPTIONS["DSS400"], _find_terms, priority=70),
        Rule("DSS410", "document-metadata", "文書プロパティの個人名など", "metadata", Severity.LOW,
             _DESCRIPTIONS["DSS410"], _find_metadata, enabled_by_default=False, priority=80),
        Rule("DSS500", "high-entropy-string", "ランダムな文字列", "entropy", Severity.LOW,
             _DESCRIPTIONS["DSS500"], _find_high_entropy, enabled_by_default=False, priority=90),
    ]  # fmt: skip
    return sorted(rules, key=lambda r: r.id)


ALL_RULES: list[Rule] = _build_rules()
RULES_BY_ID: dict[str, Rule] = {r.id: r for r in ALL_RULES}


def active_rules(cfg: Config) -> list[Rule]:
    unknown = (cfg.enable | cfg.disable) - set(RULES_BY_ID)
    if unknown:
        from .config import ConfigError

        raise ConfigError(f"知らないルール ID です: {', '.join(sorted(unknown))}")
    out = []
    for r in ALL_RULES:
        on = (r.enabled_by_default or r.id in cfg.enable) and r.id not in cfg.disable
        if r.id == "DSS400" and not cfg.terms:
            on = False
        if on:
            out.append(r)
    return out
