"""README のデモ画像を作る。

1. 架空の社内資料（Word・Excel）と設定ファイルを一時フォルダに作る
2. doc-secret-scan で検査し、色付きの端末出力をそのまま受け取る
3. 端末風の HTML に整形し、Playwright で docs/demo.png に撮る

使い方（リポジトリの直下で）:
    pip install -e ".[demo]"
    python -m playwright install chromium   # ブラウザが無いときだけ
    python scripts/make_demo.py

資料の中身はすべて架空。キーやトークンらしき値は実行時に組み立てる（本物ではない）。
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

AWS_KEY_ID = "AK" + "IA" + "Z7QF3EXAMPLE2K9D"
GITHUB_TOKEN = "gh" + "p_" + "A1b2C3d4" * 4 + "E5f6"
SLACK_TOKEN = "xo" + "xb-" + "1234567890-0987654321-" + "AbCdEfGhIjKlMnOpQrStUvWx"
SLACK_WEBHOOK = "https://hooks.slack" + ".com/services/" + "T0000DEMO/B0000DEMO/" + "x" * 24
MY_NUMBER = "1234" + "5678" + "9018"  # 検査用数字が合う架空の 12 桁

DEMO_CONFIG = """\
# 社外に出してはいけない語（例はすべて架空）
[[terms]]
name = "取引先名"
term = "くもまど商会"
severity = "high"

[[terms]]
name = "案件コード"
pattern = 'ASAGI-\\d{4}'
"""


def _set_company(path: Path, company: str) -> None:
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/app.xml":
                text = re.sub(r"<Company>.*?</Company>", "", data.decode("utf-8"))
                data = text.replace("</Properties>", f"<Company>{company}</Company></Properties>")
                data = data.encode("utf-8")
            dst.writestr(item, data)
    tmp.replace(path)


def make_documents(folder: Path) -> None:
    import docx
    import openpyxl

    folder.mkdir(parents=True, exist_ok=True)

    d = docx.Document()
    d.core_properties.author = "山田 太郎"
    d.add_heading("サーバー移行手順書（くもまど商会 様 / ASAGI-2026）", level=1)
    d.add_paragraph("1. 事前準備")
    p = d.add_paragraph("踏み台サーバーの初期パスワード：Kumo#Migrate26")
    d.add_paragraph("パスワードは当日、口頭でお伝えします。")  # これは拾わない
    d.add_paragraph(f"バックアップ用の鍵 {AWS_KEY_ID} を使う")
    t = d.add_table(rows=3, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "項目", "値"
    t.cell(1, 0).text, t.cell(1, 1).text = "DB ユーザー", "app"
    t.cell(2, 0).text, t.cell(2, 1).text = "パスワード", "Tsuki-Usagi-88"
    d.add_paragraph(f"完了したら {SLACK_WEBHOOK} に通知する")
    d.add_comment(p.runs, text=f"前任者のトークン {GITHUB_TOKEN} がまだ有効", author="山田 太郎")
    d.sections[0].header.paragraphs[0].text = "社外秘"
    d.sections[0].footer.paragraphs[0].text = "作成: 移行チーム hanako@kumomado.example"
    path = folder / "サーバー移行手順書.docx"
    d.save(str(path))
    _set_company(path, "株式会社くもまど商会")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "顧客一覧"
    ws.append(["氏名", "メール", "電話", "個人番号", "カード番号", "備考"])
    ws.append(["架空 一郎", "ichiro@kumomado.example", "090-0000-5678", MY_NUMBER,
               "4111 1111 1111 1111", ""])  # fmt: skip
    ws.append(["架空 二郎", "jiro@example.com", "03-0000-1234", "123456789012", "", "番号は誤り"])
    hidden = wb.create_sheet("連携設定")
    hidden.sheet_state = "hidden"
    hidden.append(["Slack Bot", SLACK_TOKEN])
    wb.properties.creator = "山田 太郎"
    wb.save(str(folder / "顧客管理台帳.xlsx"))


_SGR = {"1": "b", "2": "dim", "31": "red", "33": "yellow", "36": "cyan"}


def ansi_to_html(text: str) -> str:
    out: list[str] = []
    open_spans = 0
    for part in re.split(r"(\x1b\[[0-9;]*m)", text):
        m = re.fullmatch(r"\x1b\[([0-9;]*)m", part)
        if not m:
            out.append(html.escape(part))
            continue
        codes = [c for c in m.group(1).split(";") if c]
        if not codes or codes == ["0"]:
            out.append("</span>" * open_spans)
            open_spans = 0
            continue
        classes = " ".join(_SGR[c] for c in codes if c in _SGR)
        out.append(f'<span class="{classes}">')
        open_spans += 1
    out.append("</span>" * open_spans)
    return "".join(out)


PAGE = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<style>
  body {{ margin: 0; background: #e8eaef; padding: 28px; }}
  .win {{ display: inline-block; background: #161a22; border-radius: 10px;
         box-shadow: 0 12px 32px rgba(0,0,0,.28); overflow: hidden; }}
  .bar {{ background: #232835; padding: 10px 14px; display: flex; gap: 8px; align-items: center; }}
  .dot {{ width: 12px; height: 12px; border-radius: 50%; }}
  .bar .t {{ color: #9aa3b5; font: 13px "Noto Sans CJK JP", sans-serif; margin-left: 10px; }}
  pre {{ margin: 0; padding: 18px 22px 20px; color: #d7dce6;
        font: 14px/1.55 "Noto Sans Mono CJK JP", "Noto Sans Mono CJK SC", monospace; }}
  .b {{ font-weight: 700; color: #f2f4f8; }} .dim {{ color: #7d869a; }}
  .red {{ color: #ff6b6b; font-weight: 700; }}
  .yellow {{ color: #f5c451; }} .cyan {{ color: #5fd0e0; }}
  .prompt {{ color: #8bd17c; }}
</style></head>
<body><div class="win" id="shot">
<div class="bar"><span class="dot" style="background:#ff5f57"></span>
<span class="dot" style="background:#febc2e"></span>
<span class="dot" style="background:#28c840"></span>
<span class="t">{title}</span></div>
<pre><span class="prompt">$</span> {command}

{body}
<span class="prompt">$</span> echo $?
<span class="b">{code}</span></pre>
</div></body></html>
"""


def run_scan(work: Path, args: list[str]) -> tuple[int, str]:
    env = dict(os.environ, COLUMNS="150", PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "doc_secret_scan", *args],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode not in (0, 1):
        raise SystemExit(f"検査に失敗しました: {proc.stderr}")
    return proc.returncode, proc.stdout


def screenshot(page_html: str, out: Path) -> None:
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as tmp:
        page_file = Path(tmp) / "demo.html"
        page_file.write_text(page_html, encoding="utf-8")
        with sync_playwright() as p:
            exe = os.environ.get("CHROME_PATH")
            browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
            page.goto(page_file.as_uri())
            page.locator("#shot").screenshot(path=str(out))
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        make_documents(work / "資料")
        (work / "demo.toml").write_text(DEMO_CONFIG, encoding="utf-8")
        args = ["scan", "-c", "demo.toml", "--color", "always", "資料"]
        code, out = run_scan(work, args)
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    DOCS.mkdir(exist_ok=True)
    (DOCS / "demo-output.txt").write_text(
        "$ doc-secret-scan " + " ".join(a for a in args if a not in ("--color", "always")) + "\n\n"
        + plain, encoding="utf-8", newline="\n",
    )  # fmt: skip
    page = PAGE.format(
        title="doc-secret-scan — 架空の社内資料を検査",
        command="doc-secret-scan scan -c demo.toml 資料",
        body=ansi_to_html(out),
        code=code,
    )
    screenshot(page, DOCS / "demo.png")
    print(f"docs/demo.png と docs/demo-output.txt を書き出しました（終了コード {code}）")


if __name__ == "__main__":
    main()
