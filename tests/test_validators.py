import pytest

from doc_secret_scan.validators import (
    card_brand,
    jp_phone_valid,
    luhn_valid,
    mask,
    my_number_check_digit,
    my_number_valid,
    shannon_entropy,
)

from fakes import AWS_KEY_ID, CARD_BAD, CARD_JCB, CARD_VISA, MY_NUMBER, MY_NUMBER_BAD


def test_luhn():
    assert luhn_valid(CARD_VISA)
    assert luhn_valid(CARD_JCB)
    assert luhn_valid("5555555555554444")
    assert not luhn_valid(CARD_BAD)
    assert not luhn_valid("")


@pytest.mark.parametrize(
    ("number", "brand"),
    [
        (CARD_VISA, "Visa"),
        ("5555555555554444", "Mastercard"),
        ("378282246310005", "American Express"),
        (CARD_JCB, "JCB"),
        ("30569309025904", "Diners Club"),
        ("1234567812345670", None),
    ],
)
def test_card_brand(number, brand):
    assert card_brand(number) == brand


def test_my_number_check_digit_by_hand():
    # 右から P1..P11 = 1,0,9,8,7,6,5,4,3,2,1 / Q = 2..7, 2..6
    # 合計 212、212 mod 11 = 3 → 11 - 3 = 8
    assert my_number_check_digit("12345678901") == 8
    assert my_number_valid(MY_NUMBER)
    assert my_number_valid("1234-5678-9018")
    assert not my_number_valid(MY_NUMBER_BAD)
    assert not my_number_valid("000000000000")
    assert not my_number_valid("12345678901")


def test_my_number_remainder_zero_or_one_gives_zero():
    # 余りが 0 か 1 のときは検査用数字 0
    # 00000000031: 1×2 + 3×3 = 11 → 余り 0 / 00000000040: 0×2 + 4×3 = 12 → 余り 1
    assert my_number_check_digit("00000000031") == 0
    assert my_number_check_digit("00000000040") == 0


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("03-0000-1234", True),
        ("090-0000-5678", True),
        ("0120-000-111", True),
        ("+81-90-0000-5678", True),
        ("+81 3 0000 1234", True),
        ("03-0000-12345", False),
        ("090-000-5678", False),
        ("123-4567-8901", False),
    ],
)
def test_jp_phone(value, ok):
    assert jp_phone_valid(value) is ok


def test_entropy():
    assert shannon_entropy("aaaaaaaa") == 0
    assert shannon_entropy("abcd") == 2
    assert shannon_entropy("") == 0


def test_mask_never_returns_original():
    for v in ["abcd", "hunter22", AWS_KEY_ID, "x" * 100]:
        m = mask(v)
        assert m != v
        assert "*" in m
    assert mask(AWS_KEY_ID).startswith("AKIA")
    assert len(mask("x" * 100)) <= 4 + 12 + 2


def test_mask_styles():
    assert mask(CARD_VISA, "tail4") == "************1111"
    assert mask(MY_NUMBER, "full") == "*" * 8  # 長さも出さない
    assert mask("12", "full") == mask("1" * 40, "full")
    assert mask("090-0000-5678", "tail2").endswith("78")
    assert mask("taro@kumomado.example", "email") == "t***@kumomado.example"
    assert mask("-----BEGIN KEY-----", "none") == "-----BEGIN KEY-----"
