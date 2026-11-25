"""コマンドライン。

終了コード:
  0 = 見つからなかった
  1 = 見つかった
  2 = 使い方の誤り（引数・設定・ベースライン）
  3 = 見つからなかったが、読めなかったファイル・部品がある（--ignore-errors で 0 にできる）

読めなかった資料を「問題なし」と扱わない（fail-closed）ために 3 を分けている。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .baseline import BaselineError, build_baseline, load_baseline
from .config import DEFAULT_BASELINE_NAME, Config, ConfigError, load_config
from .models import ScanResult, Severity
from .reporters import display_width, render_json, render_sarif, render_table, sanitize
from .rules import ALL_RULES, active_rules
from .scanner import scan_paths

EXIT_CLEAN, EXIT_FOUND, EXIT_USAGE, EXIT_UNREADABLE = 0, 1, 2, 3
COMMANDS = {"scan", "baseline", "rules"}


class UsageError(Exception):
    pass


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("paths", nargs="*", type=Path, help="検査するファイルかフォルダ（省略時は .）")
    p.add_argument(
        "-c", "--config", type=Path, help="設定ファイル（既定: ./.doc-secret-scan.toml）"
    )
    p.add_argument(
        "--files-from",
        metavar="FILE",
        help="検査するファイルの一覧（1 行 1 件）を読む。- なら標準入力",
    )
    p.add_argument(
        "--min-severity",
        choices=["low", "medium", "high"],
        help="この重要度より低いものは出さない",
    )
    p.add_argument(
        "--entropy", action="store_true", help="ランダムな文字列の検出（DSS500）を有効にする"
    )
    p.add_argument(
        "--metadata",
        action="store_true",
        help="文書プロパティの作成者・会社名などの検出（DSS410）を有効にする",
    )
    p.add_argument("--enable", action="append", default=[], metavar="ID", help="ルールを有効にする")
    p.add_argument("--disable", action="append", default=[], metavar="ID", help="ルールを止める")
    p.add_argument(
        "--no-inline-ignore",
        action="store_true",
        help="資料の中の doc-secret-scan:ignore を無視する（CI で PR 側から検査を止めさせない）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doc-secret-scan",
        description="資料（Excel・Word・PowerPoint・テキスト）に紛れた秘密情報を見つけます。",
        epilog=(
            "終了コード: 0=見つからなかった 1=見つかった 2=使い方の誤り "
            "3=読めなかったファイルがある"
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="{scan,baseline,rules}")

    scan = sub.add_parser("scan", help="検査する（コマンドを省略したときもこれ）")
    _common(scan)
    scan.add_argument(
        "-f", "--format", choices=["table", "json", "sarif"], default="table", help="出力の形"
    )
    scan.add_argument("-o", "--output", type=Path, help="結果をファイルに書く")
    scan.add_argument(
        "-b",
        "--baseline",
        type=Path,
        help="ベースライン（既知の件）を読み、新しい分だけ出す",
    )
    scan.add_argument(
        "--color", choices=["auto", "always", "never"], default="auto", help="表の色付け"
    )
    scan.add_argument(
        "--exit-zero",
        action="store_true",
        help="見つかっても終了コード 0 で終える（SARIF をアップロードする手順など）",
    )
    scan.add_argument(
        "--ignore-errors",
        action="store_true",
        help="読めなかったファイルがあっても終了コード 3 にしない",
    )

    bl = sub.add_parser("baseline", help="今の検出をベースラインとして記録する")
    _common(bl)
    bl.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path(DEFAULT_BASELINE_NAME),
        help=f"書き出し先（既定: {DEFAULT_BASELINE_NAME}）",
    )

    sub.add_parser("rules", help="ルールの一覧を出す")
    return parser


def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["scan"]
    first = argv[0]
    if first in COMMANDS or first in ("-h", "--help", "--version"):
        return argv
    return ["scan", *argv]


def _load(args: argparse.Namespace) -> Config:
    cfg = load_config(args.config)
    cfg.enable |= set(args.enable)
    cfg.disable |= set(args.disable)
    if args.entropy:
        cfg.enable.add("DSS500")
    if args.metadata:
        cfg.enable.add("DSS410")
    if args.min_severity:
        cfg.min_severity = Severity.parse(args.min_severity)
    if args.no_inline_ignore:
        cfg.inline_ignore = False
    active_rules(cfg)  # 知らないルール ID をここで弾く
    return cfg


def _paths(args: argparse.Namespace) -> list[Path]:
    paths = list(args.paths)
    if args.files_from:
        if args.files_from == "-":
            lines = sys.stdin.read().splitlines()
        else:
            try:
                lines = Path(args.files_from).read_text(encoding="utf-8").splitlines()
            except OSError as e:
                raise UsageError(f"--files-from を読めません: {e}") from None
        # 前後の空白もファイル名の一部としてそのまま使う（strip すると別のファイルを指す）
        paths += [Path(line) for line in lines if line.strip()]
        if not paths:
            return []  # 一覧が空（PR で資料の変更がない）なら何も検査しない
    if not paths:
        paths = [Path(".")]
    missing = [str(p) for p in args.paths if not p.exists()]
    if missing:
        raise UsageError(f"見つかりません: {', '.join(missing)}")
    return paths


def _use_color(mode: str) -> bool:
    if mode == "always":
        return True
    if mode == "never" or os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    return os.name != "nt" or bool(os.environ.get("WT_SESSION") or os.environ.get("TERM"))


def _write(text: str, output: Path | None) -> None:
    if output is None:
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8", newline="\n")


def _cmd_scan(args: argparse.Namespace) -> int:
    cfg = _load(args)
    baseline = load_baseline(args.baseline) if args.baseline else None
    paths = _paths(args)
    result = scan_paths(paths, cfg) if paths else ScanResult()
    if baseline is not None:
        fresh = [f for f in result.findings if not baseline.contains(f)]
        result.suppressed_by_baseline = len(result.findings) - len(fresh)
        result.findings = fresh

    if args.format == "json":
        text = render_json(result)
    elif args.format == "sarif":
        text = render_sarif(result)
    else:
        color = args.output is None and _use_color(args.color)
        width = shutil.get_terminal_size((140, 24)).columns
        text = render_table(result, color=color, width=width)
    _write(text, args.output)
    if args.output is not None:
        n, files = len(result.findings), result.files_scanned
        print(f"{n} 件見つかりました（{files} ファイル）→ {args.output}", file=sys.stderr)
    if args.format != "table" or args.output is not None:
        # 表を端末に出すときは表の下に載せているので、それ以外のときだけ標準エラーに出す
        _print_errors(result)
    if args.exit_zero:
        return EXIT_CLEAN
    if result.findings:
        return EXIT_FOUND
    if result.errors and not args.ignore_errors:
        return EXIT_UNREADABLE
    return EXIT_CLEAN


def _print_errors(result: ScanResult) -> None:
    for e in result.errors:
        print(sanitize(f"読めなかったファイル: {e.path} — {e.message}"), file=sys.stderr)


def _cmd_baseline(args: argparse.Namespace) -> int:
    cfg = _load(args)
    paths = _paths(args)
    result = scan_paths(paths, cfg) if paths else ScanResult()
    bl = build_baseline(result.findings)
    _write(bl.to_json(), args.output)
    how = "鍵方式" if bl.mode == "keyed" else "場所方式（値は記録しない）"
    print(
        f"{len(bl.entries)} 件をベースラインに記録しました（{how}）→ {args.output}",
        file=sys.stderr,
    )
    _print_errors(result)
    return EXIT_UNREADABLE if result.errors else EXIT_CLEAN


def _cmd_rules() -> int:
    rows = [("ID", "重要度", "既定", "名前")] + [
        (r.id, r.severity.label, "on" if r.enabled_by_default else "off", r.name) for r in ALL_RULES
    ]
    widths = [max(display_width(row[i]) for row in rows) for i in range(4)]
    out = []
    for row in rows:
        out.append(
            "  ".join(
                v + " " * (w - display_width(v)) for v, w in zip(row, widths, strict=True)
            ).rstrip()
        )
    out.append("")
    out.append("DSS400 は設定ファイルの [[terms]] に語を書いたときだけ動きます。")
    sys.stdout.write("\n".join(out) + "\n")
    return EXIT_CLEAN


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        if not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        else:
            sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")  # type: ignore[union-attr]

    parser = build_parser()
    args = parser.parse_args(_normalize_argv(list(sys.argv[1:] if argv is None else argv)))
    try:
        if args.command == "rules":
            return _cmd_rules()
        if args.command == "baseline":
            return _cmd_baseline(args)
        return _cmd_scan(args)
    except (ConfigError, BaselineError, UsageError) as e:
        print(sanitize(f"doc-secret-scan: エラー: {e}"), file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
