"""README のデモ GIF（docs/demo.gif）を作る。

1. examples/demo/ の架空の資料を doc-secret-scan で実際に検査し、色つきの出力を受け取る
   （表は「--color always」と COLUMNS=132 で取る。幅 132 の端末で
   `doc-secret-scan examples/demo/` と打ったときと同じ表になる）
2. SARIF でも書き出し、「見つかりました」を含む行を grep で抜き出す
3. 出力を examples/demo/output.log（表・色なし）と examples/demo/output.sarif に保存する
4. コマンドを打つ様子と出力を端末風の HTML でコマ送りにし、Playwright で 1 コマずつ撮る
5. ffmpeg でコマごとの表示時間つきの GIF にまとめる

GIF に出す文字は、すべて手順 1・2 で実際に動かしたコマンドの出力そのまま（色付けと、伏せ字の
部分の強調だけ足す）。下の帯の説明文だけは、このスクリプトで書いた字幕。

使い方（リポジトリの直下で）:
    pip install -e ".[demo]"
    python -m playwright install chromium   # ブラウザが無いときだけ（CHROME_PATH でも可）
    python scripts/make_demo_docs.py        # 資料を作り直すときだけ
    python scripts/make_demo.py             # ffmpeg が必要（FFMPEG で場所を指定可）
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DEMO_DIR = ROOT / "examples" / "demo"
TARGET = "examples/demo/"
COLUMNS = 132
WIDTH = 900  # GIF の幅（px）
TERM_ROWS = 14  # 端末の行数（いちばん長い場面に合わせる）

SCAN_CMD = ["doc-secret-scan", TARGET]
SARIF_CMD = ["doc-secret-scan", "-f", "sarif", "-o", "result.sarif", TARGET]
GREP_WORD = "見つかりました"
GREP_CMD = ["grep", GREP_WORD, "result.sarif"]


# ---------------------------------------------------------------------------
# 1〜3. 実際に検査する
# ---------------------------------------------------------------------------


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, COLUMNS=str(COLUMNS), PYTHONIOENCODING="utf-8")
    env.pop("NO_COLOR", None)
    proc = subprocess.run(
        [sys.executable, "-m", "doc_secret_scan", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode not in (0, 1):
        raise SystemExit(f"検査に失敗しました（終了コード {proc.returncode}）: {proc.stderr}")
    return proc


def _grep(word: str, path: Path) -> str:
    """grep があれば本物の grep で、無ければ同じ動き（含む行をそのまま出す）で抜き出す。"""
    exe = shutil.which("grep")
    if exe:
        proc = subprocess.run(
            [exe, word, path.name],
            cwd=path.parent,
            capture_output=True,
            env=dict(os.environ, LC_ALL="C.UTF-8", GREP_COLORS="", GREP_COLOR=""),
            check=False,
        )
        return proc.stdout.decode("utf-8")
    lines = path.read_text(encoding="utf-8").splitlines()
    return "".join(line + "\n" for line in lines if word in line)


@dataclass
class Captured:
    table: str  # 色つき
    table_code: int
    sarif: str
    sarif_stderr: str
    grep: str


def capture() -> Captured:
    table = _run(["scan", "--color", "always", TARGET], ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        # 「-o result.sarif」はリポジトリの直下に書くので、終わったら一時フォルダへ移す
        sarif = _run(["scan", *SARIF_CMD[1:]], ROOT)
        out = ROOT / "result.sarif"
        moved = Path(tmp) / out.name
        shutil.move(out, moved)
        grep = _grep(GREP_WORD, moved)
        sarif_text = moved.read_text(encoding="utf-8")
    json.loads(sarif_text)  # 壊れていないこと
    return Captured(table.stdout, table.returncode, sarif_text, sarif.stderr, grep)


def strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def save_outputs(c: Captured) -> None:
    (DEMO_DIR / "output.log").write_text(
        "$ " + " ".join(SCAN_CMD) + "\n" + strip_ansi(c.table) + f"$ echo $?\n{c.table_code}\n",
        encoding="utf-8",
        newline="\n",
    )
    (DEMO_DIR / "output.sarif").write_text(c.sarif, encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# 4. コマ送りの HTML
# ---------------------------------------------------------------------------

_SGR = {"1": "b", "2": "dim", "31": "red", "33": "yellow", "36": "cyan"}
_MASKED = re.compile(r"(?<![\w*])([\w.@\-]*\*{3,}[\w.@\-]*)")


def ansi_to_html(text: str, *, highlight_masked: bool = False) -> str:
    out: list[str] = []
    open_spans = 0
    for part in re.split(r"(\x1b\[[0-9;]*m)", text):
        m = re.fullmatch(r"\x1b\[([0-9;]*)m", part)
        if not m:
            esc = html.escape(part)
            if highlight_masked:
                esc = _MASKED.sub(r'<span class="hl">\1</span>', esc)
            out.append(esc)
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
  * { box-sizing: border-box; }
  html, body { margin: 0; background: #11151c; }
  #shot { width: %(width)dpx; background: #161a22; }
  .bar { background: #232835; height: 34px; padding: 0 14px; display: flex; gap: 8px;
         align-items: center; }
  .dot { width: 12px; height: 12px; border-radius: 50%%; }
  .bar .t { color: #9aa3b5; font: 13px "Noto Sans CJK JP", sans-serif; margin-left: 10px; }
  pre { margin: 0; padding: 14px 16px; height: %(term_h)dpx; overflow: hidden; color: #d7dce6;
        font: 13px/20px "Noto Sans Mono CJK JP", monospace; }
  .b { font-weight: 700; color: #f2f4f8; } .dim { color: #7d869a; }
  .red { color: #ff6b6b; font-weight: 700; }
  .yellow { color: #f5c451; } .cyan { color: #5fd0e0; }
  .prompt { color: #8bd17c; }
  .cur { background: #d7dce6; color: #161a22; }
  .hl { background: #3d3415; color: #ffe08a; border-radius: 2px; }
  .cap { height: 44px; display: flex; align-items: center; justify-content: center;
         background: #1d2330; border-top: 1px solid #2a3142; color: #e6eaf2;
         font: 600 15px "Noto Sans CJK JP", sans-serif; letter-spacing: .02em; }
</style></head>
<body><div id="shot">
<div class="bar"><span class="dot" style="background:#ff5f57"></span>
<span class="dot" style="background:#febc2e"></span>
<span class="dot" style="background:#28c840"></span>
<span class="t">doc-secret-scan — 架空の見積書・議事録・提案書を検査</span></div>
<pre id="term"></pre>
<div class="cap" id="cap"></div>
</div></body></html>
"""

PROMPT = '<span class="prompt">$</span> '
CURSOR = '<span class="cur"> </span>'


@dataclass
class Frame:
    term: str
    caption: str
    ms: int


@dataclass
class Timeline:
    frames: list[Frame] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)  # 確定した行（HTML）
    caption: str = ""

    def show(self, current: str, ms: int, *, cursor: bool = True) -> None:
        body = "\n".join([*self.lines, current + (CURSOR if cursor else "")])
        self.frames.append(Frame(body, self.caption, ms))

    def hold(self, current: str, ms: int) -> None:
        """カーソルを点滅させながら待つ。"""
        on = True
        while ms > 0:
            step = min(500, ms)
            self.show(current, step, cursor=on)
            on = not on
            ms -= step

    def type(self, command: str, per_char: int = 45) -> None:
        typed = ""
        for ch in command:
            typed += ch
            self.show(PROMPT + html.escape(typed), per_char)
        self.show(PROMPT + html.escape(typed), 350)
        self.lines.append(PROMPT + html.escape(typed))

    def output(self, html_lines: list[str], per_line: int = 45) -> None:
        for line in html_lines:
            self.lines.append(line)
            self.show("", per_line, cursor=False)

    def clear(self) -> None:
        self.lines = []


def build_timeline(c: Captured) -> list[Frame]:
    t = Timeline()
    table_lines = c.table.rstrip("\n").split("\n")

    # 場面 1: 表で検査
    t.caption = "Excel・Word・PowerPoint の資料が入ったフォルダを検査"
    t.hold(PROMPT, 700)
    t.type(" ".join(SCAN_CMD), per_char=55)
    t.output([ansi_to_html(line) for line in table_lines])
    t.caption = "隠しシート・セルのコメント・Word のコメント・スライドのノートまで開いて見つける"
    t.hold(PROMPT, 2600)
    # 伏せ字の部分を強調（同じ出力を色付けし直すだけ）
    t.lines = [PROMPT + html.escape(" ".join(SCAN_CMD))] + [
        ansi_to_html(line, highlight_masked=True) for line in table_lines
    ]
    t.caption = "見つけた値は伏せ字で表示。元のパスワードやキーは画面にもログにも出さない"
    t.hold(PROMPT, 3000)

    # 場面 2: SARIF
    t.clear()
    t.caption = "SARIF で書き出せば GitHub の code scanning に載せられる"
    t.hold(PROMPT, 500)
    t.type(" ".join(SARIF_CMD), per_char=40)
    t.output([html.escape(line) for line in c.sarif_stderr.rstrip("\n").split("\n")])
    t.hold(PROMPT, 600)
    t.type(" ".join(GREP_CMD), per_char=55)
    t.output(
        [ansi_to_html(line, highlight_masked=True) for line in c.grep.rstrip("\n").split("\n")],
        per_line=70,
    )
    t.hold(PROMPT, 3500)
    return t.frames


# ---------------------------------------------------------------------------
# 5. 撮影と GIF
# ---------------------------------------------------------------------------


def render_frames(frames: list[Frame], folder: Path) -> list[Path]:
    from playwright.sync_api import sync_playwright

    page_html = PAGE % {"width": WIDTH, "term_h": TERM_ROWS * 20 + 28}
    paths: list[Path] = []
    with sync_playwright() as p:
        exe = os.environ.get("CHROME_PATH")
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": 600}, device_scale_factor=1)
        page.set_content(page_html)
        page.evaluate("document.fonts.ready")
        shot = page.locator("#shot")
        last: tuple[str, str] | None = None
        for i, f in enumerate(frames):
            if (f.term, f.caption) != last:
                page.evaluate(
                    "([t, c]) => { document.getElementById('term').innerHTML = t;"
                    " document.getElementById('cap').textContent = c; }",
                    [f.term, f.caption],
                )
                last = (f.term, f.caption)
            out = folder / f"f{i:04d}.png"
            shot.screenshot(path=str(out))
            paths.append(out)
        browser.close()
    return paths


def make_gif(frames: list[Frame], pngs: list[Path], out: Path) -> None:
    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg が見つかりません（FFMPEG で場所を指定できます）")
    folder = pngs[0].parent
    # 続けて同じ絵のコマは 1 コマにまとめる
    merged: list[tuple[Path, int]] = []
    prev = b""
    for f, png in zip(frames, pngs, strict=True):
        data = png.read_bytes()
        if merged and data == prev:
            merged[-1] = (merged[-1][0], merged[-1][1] + f.ms)
        else:
            merged.append((png, f.ms))
            prev = data
    lines = ["ffconcat version 1.0"]
    for png, ms in merged:
        lines += [f"file '{png.name}'", f"duration {ms / 1000:.3f}"]
    lines.append(f"file '{merged[-1][0].name}'")  # 最後のコマの時間を効かせるため
    listing = folder / "frames.txt"
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    graph = (
        "[0:v]split[a][b];[a]palettegen=max_colors=128:stats_mode=full[p];"
        "[b][p]paletteuse=dither=none:diff_mode=rectangle"
    )
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-filter_complex", graph, "-fps_mode", "vfr", "-loop", "0", str(out)],
        check=True,
    )  # fmt: skip


def main() -> None:
    c = capture()
    save_outputs(c)
    frames = build_timeline(c)
    DOCS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pngs = render_frames(frames, Path(tmp))
        make_gif(frames, pngs, DOCS / "demo.gif")
    total = sum(f.ms for f in frames) / 1000
    size = (DOCS / "demo.gif").stat().st_size / 1024
    print(
        f"docs/demo.gif（{total:.1f} 秒・{size:.0f} KB）と examples/demo/output.log・"
        f"output.sarif を書き出しました（表の終了コード {c.table_code}）"
    )


if __name__ == "__main__":
    main()
