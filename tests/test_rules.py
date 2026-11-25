import pytest

from doc_secret_scan.config import parse_config
from doc_secret_scan.models import TextChunk
from doc_secret_scan.rules import active_rules
from doc_secret_scan.scanner import find_in_chunk

import fakes


def hits(text, cfg=None, **chunk_kwargs):
    cfg = cfg or parse_config({})
    chunk = TextChunk(text=text, location="t", **chunk_kwargs)
    return [(r.id, m.value) for r, m in find_in_chunk(chunk, active_rules(cfg), cfg)]


def ids(text, **kw):
    return [rid for rid, _ in hits(text, **kw)]


# --- パスワード ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("パスワード: Sakura2026!", "Sakura2026!"),
        ("初期パスワード：Ｈｏｓｈｉ９９", "Hoshi99"),  # 全角も NFKC で半角にして拾う
        ("管理者パスワードは kumo#Pass です", "kumo#Pass"),
        ("password=hunter22", "hunter22"),
        ('"db_password": "s3cr3t-value"', "s3cr3t-value"),
        ("PW:abcd1234", "abcd1234"),
        ("| パスワード | Ex4mple-pw |", "Ex4mple-pw"),
        ("暗証番号：4321", "4321"),
        ("初期パスワードは Sakura2026 です", "Sakura2026"),
        ("Password (prod): Tr0ub4dor", "Tr0ub4dor"),
    ],
)
def test_password_found(text, value):
    assert ("DSS100", value) in hits(text)


@pytest.mark.parametrize(
    "text",
    [
        "パスワードは別途メールでお送りします。",
        "パスワード: ********",
        "パスワードを変更してください",
        "password: ${DB_PASSWORD}",
        "password = os.environ['DB_PASSWORD']",
        "password: <your-password>",
        "pass: true",
        "passport: TK1234567",
        "compass: north-north-east",
        "パスワード: (別途連絡)",
        "password reset link: https://example.com/reset",
        "パスワードは ASCII 文字だけのものを対象にしています。",
        "| DSS100 | パスワード（書き方） | high | on |",
    ],
)
def test_password_not_found(text):
    assert "DSS100" not in ids(text)


def test_password_from_table_label():
    assert ("DSS100", "Blue-Sky-77") in hits("Blue-Sky-77", label="パスワード", kind="cell")
    assert ("DSS100", "Blue-Sky-77") in hits("Blue-Sky-77", context="初期PW", kind="cell")
    # ラベルが無関係なら拾わない
    assert "DSS100" not in ids("Blue-Sky-77", label="備考", kind="cell")
    # セル以外（本文）ではラベルを使わない
    assert "DSS100" not in ids("Blue-Sky-77", label="パスワード")


def test_ignore_marker():
    assert ids("password=hunter22  # doc-secret-scan:ignore") == []


# --- 既知の形のキー --------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        (f"key id {fakes.AWS_KEY_ID}", "DSS200"),
        (f"aws_secret_access_key = {fakes.AWS_SECRET}", "DSS201"),
        (f"token: {fakes.GITHUB_TOKEN}", "DSS210"),
        (fakes.SLACK_TOKEN, "DSS220"),
        (f"通知先 {fakes.SLACK_WEBHOOK}", "DSS221"),
        (fakes.GOOGLE_KEY, "DSS230"),
        (fakes.PRIVATE_KEY_HEADER, "DSS260"),
        (fakes.STRIPE_KEY, "DSS240"),
        (f"Authorization: Bearer {fakes.JWT}", "DSS270"),
        (fakes.ANTHROPIC_KEY, "DSS251"),
        ("DB: postgres://app:Kumo-2026@db.internal:5432/app", "DSS102"),
    ],
)
def test_known_tokens(text, rule):
    assert rule in ids(text)


def test_specific_rule_wins_over_generic():
    found = ids(f"API キー: {fakes.GITHUB_TOKEN}".replace(" キー", "キー"))
    assert found == ["DSS210"]


def test_generic_secret_assignment():
    assert ("DSS110", "q8Zr2LmN0vXa7Tb") in hits("APIキー = q8Zr2LmN0vXa7Tb")
    assert ("DSS110", "q8Zr2LmN0vXa7Tb") in hits('"client_secret": "q8Zr2LmN0vXa7Tb"')
    # 英字だけ・短い値は拾わない
    assert "DSS110" not in ids("token: abcdefghijklmnop")
    assert "DSS110" not in ids("token: a1b2")


def test_aws_example_key_shapes_only():
    # 小文字が混じる・桁が違うものは AWS キーとしない
    assert "DSS200" not in ids("AKIAshort123")
    assert "DSS200" not in ids("X" + fakes.AWS_KEY_ID)


# --- 個人情報 --------------------------------------------------------------


def test_email_and_default_allowlist():
    assert ("DSS300", "hanako@kumomado.example") in hits("連絡先 hanako@kumomado.example まで")
    # example.com などは find_in_chunk では拾うが、既定の許可リストで消える
    cfg = parse_config({})
    assert cfg.is_allowed("DSS300", "a.md", "someone@example.com")
    assert not cfg.is_allowed("DSS300", "a.md", "hanako@kumomado.example")


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("TEL 03-0000-1234", True),
        ("携帯 090-0000-5678", True),
        ("09000005678", True),
        ("+81-90-0000-5678", True),
        ("(03) 0000-1234", True),
        ("(03)0000-1234", True),
        ("2026-11-25", False),
        ("v1.2.3-4567", False),
        ("0312345678", False),  # 区切りのない 10 桁は拾わない（ID と見分けにくい）
    ],
)
def test_phone(text, found):
    assert ("DSS310" in ids(text)) is found


def test_my_number_needs_check_digit_and_context():
    assert "DSS320" in ids(f"マイナンバー {fakes.MY_NUMBER}")
    assert "DSS320" in ids(fakes.MY_NUMBER, context="個人番号", kind="cell")
    assert "DSS320" not in ids("1234-5678-9018")  # 4-4-4 の区切りでも文脈は必要（受付番号など）
    assert "DSS320" not in ids(fakes.MY_NUMBER)  # 文脈なしの 12 桁は既定では出さない
    assert "DSS320" not in ids(f"個人番号 {fakes.MY_NUMBER_BAD}")
    cfg = parse_config({"pii": {"my_number_require_context": False}})
    assert "DSS320" in [r for r, _ in hits(fakes.MY_NUMBER, cfg=cfg)]


def test_cards():
    assert "DSS330" in ids(f"カード {fakes.CARD_VISA}")
    assert "DSS330" in ids(fakes.CARD_JCB)
    assert "DSS330" not in ids(fakes.CARD_BAD)
    assert "DSS330" not in ids("注文番号 1234567812345670")  # Luhn は合うがブランドの頭でない


# --- 利用者の語・エントロピー ----------------------------------------------


def test_custom_terms_are_width_and_case_insensitive():
    cfg = parse_config(
        {
            "terms": [
                {"name": "取引先", "term": "くもまど商会", "severity": "high"},
                {"name": "案件コード", "pattern": r"ASAGI-\d{4}"},
                {"name": "英字", "term": "Project Lapis"},
            ]
        }
    )
    assert ("DSS400", "くもまど商会") in hits("株式会社くもまど商会 御中", cfg=cfg)
    assert ("DSS400", "ASAGI-2026") in hits("案件 ＡＳＡＧＩ－２０２６ の件", cfg=cfg)
    assert ("DSS400", "project lapis") in hits("re: project lapis", cfg=cfg)


def test_entropy_rule_is_opt_in():
    token = "Zq8vR2mN7xLp4TbK9wYc3HdF"
    assert "DSS500" not in ids(f"value {token}")
    cfg = parse_config({"rules": {"enable": ["DSS500"]}})
    assert "DSS500" in [r for r, _ in hits(f"value {token}", cfg=cfg)]
    # 16 進（git のコミット ID など）はしきい値を超えない
    assert "DSS500" not in [
        r for r, _ in hits("commit 3d3c42e5aac5ba805825da76410c181273ba90b1", cfg=cfg)
    ]


def test_metadata_rule():
    cfg = parse_config({"rules": {"enable": ["DSS410"]}})
    chunk_hits = hits("山田 太郎", cfg=cfg, label="author", kind="metadata")
    assert ("DSS410", "山田 太郎") in chunk_hits
    assert hits("山田 太郎", cfg=cfg, label="title", kind="metadata") == []


@pytest.mark.parametrize(
    "unit", ["a_", "a-", "1 ", "1-", "a@", "pass_", "http://a:", "password:", "Ab3+"]
)
def test_no_catastrophic_backtracking(unit):
    # 細工した長い 1 行で正規表現が極端に遅くならない（ReDoS 対策の回帰テスト）
    import time

    cfg = parse_config({"rules": {"enable": ["DSS500", "DSS410"]}})
    text = unit * (60000 // len(unit))
    start = time.perf_counter()
    hits(text, cfg=cfg, label="パスワード", context="個人番号", kind="cell")
    assert time.perf_counter() - start < 5
