"""テスト用の「それらしい」値。

本物のキーと間違われないよう（GitHub の push protection などにも引っかからないよう）、
ソースには完全な形で書かず、実行時に組み立てる。どれも架空の値。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

AWS_KEY_ID = "AK" + "IA" + "Z7QF3EXAMPLE2K9D"
AWS_SECRET = "wJalr" + "XUtnFEMI/K7MDENG/bPxRfiCY" + "TESTONLYKE"
GITHUB_TOKEN = "gh" + "p_" + "A1b2C3d4" * 4 + "E5f6"
SLACK_TOKEN = "xo" + "xb-" + "1234567890-0987654321-" + "AbCdEfGhIjKlMnOpQrStUvWx"
SLACK_WEBHOOK = "https://hooks.slack" + ".com/services/" + "T0000TEST/B0000TEST/" + "x" * 24
GOOGLE_KEY = "AI" + "za" + "SyD-TESTONLY_0123456789abcdefghijkl"
PRIVATE_KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"
STRIPE_KEY = "sk" + "_live_" + "TESTONLY0123456789abcdef"
JWT = "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "JzdWIiOiJ0ZXN0In0." + "c2lnbmF0dXJlX3Rlc3Q"
ANTHROPIC_KEY = "sk" + "-ant-api03-" + "TESTONLY_0123456789abcdefghij"

# マイナンバーの検査用数字が合う 12 桁（架空）: 上位 11 桁 12345678901 → 検査用数字 8
MY_NUMBER = "1234" + "5678" + "9018"
MY_NUMBER_BAD = "1234" + "5678" + "9012"
# カード会社がテスト用に公開している番号（Luhn が合う）
CARD_VISA = "4111 1111 1111 1111"
CARD_JCB = "3530-1113-3330-0000"
CARD_BAD = "4111 1111 1111 1112"


def set_company(path: Path, company: str) -> None:
    """docProps/app.xml に会社名を入れる。

    python-docx などは会社名を書き込めないため、ZIP の中を直接書き換える。
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        names = src.namelist()
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/app.xml":
                text = data.decode("utf-8")
                if "<Company>" in text:
                    import re

                    text = re.sub(r"<Company>.*?</Company>", f"<Company>{company}</Company>", text)
                else:
                    text = text.replace(
                        "</Properties>", f"<Company>{company}</Company></Properties>"
                    )
                data = text.encode("utf-8")
            dst.writestr(item, data)
        if "docProps/app.xml" not in names:
            raise AssertionError("app.xml がありません")
    tmp.replace(path)


def minimal_pdf(lines: list[str]) -> bytes:
    """文字だけの小さな PDF（ASCII のみ）を組み立てる。"""
    ops = ["BT", "/F1 12 Tf", "14 TL", "72 720 Td"]
    for line in lines:
        esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({esc}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
