import json
import subprocess
import sys

import pytest

from doc_secret_scan.cli import main

import fakes


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(*args, cwd=None):
        if cwd is not None:
            monkeypatch.chdir(cwd)
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return _run


def test_exit_code_found(run, sample_dir):
    code, out, err = run("scan", ".", cwd=sample_dir)
    assert code == 1
    assert "件見つかりました" in out
    assert "docs/手順書.docx" in out


def test_exit_code_clean(run, clean_dir):
    code, out, _ = run(".", cwd=clean_dir)  # scan は省略できる
    assert code == 0
    assert "見つかりませんでした" in out


def test_exit_code_usage_errors(run, sample_dir, tmp_path):
    assert run("scan", "no-such-dir", cwd=sample_dir)[0] == 2
    assert run("scan", "--disable", "DSS999", ".")[0] == 2
    bad = tmp_path / "bad.toml"
    bad.write_text("[scan]\nunknown_key = 1\n", encoding="utf-8")
    code, _, err = run("scan", "-c", str(bad), ".")
    assert code == 2
    assert "unknown_key" in err
    with pytest.raises(SystemExit) as e:
        main(["scan", "--format", "xml"])
    assert e.value.code == 2


def test_raw_values_never_printed(run, sample_dir):
    for fmt in ("table", "json", "sarif"):
        code, out, _ = run("scan", "-f", fmt, ".", cwd=sample_dir)
        assert code == 1
        for secret in (fakes.AWS_KEY_ID, fakes.GITHUB_TOKEN, fakes.SLACK_TOKEN, "Blue-Sky-77",
                       fakes.MY_NUMBER, fakes.CARD_VISA, "Kumo-Admin-2026"):  # fmt: skip
            assert secret not in out, (fmt, secret)


def test_json_output(run, sample_dir):
    code, out, _ = run("scan", "--format", "json", "docs", cwd=sample_dir)
    data = json.loads(out)
    assert data["summary"]["files_scanned"] == 3  # docx・xlsx・clean.txt
    rules = {f["rule_id"] for f in data["findings"]}
    assert {"DSS100", "DSS200", "DSS210", "DSS320", "DSS330"} <= rules
    assert all("value" not in f for f in data["findings"])


def test_sarif_output(run, sample_dir):
    out_file = sample_dir / "out" / "result.sarif"
    code, _, err = run(
        "scan", "-f", "sarif", "-o", str(out_file), "--exit-zero", ".", cwd=sample_dir
    )
    assert code == 0  # --exit-zero
    assert "result.sarif" in err
    sarif = json.loads(out_file.read_text(encoding="utf-8"))
    assert sarif["version"] == "2.1.0"
    run0 = sarif["runs"][0]
    rule_ids = [r["id"] for r in run0["tool"]["driver"]["rules"]]
    for res in run0["results"]:
        assert rule_ids[res["ruleIndex"]] == res["ruleId"]
        loc = res["locations"][0]["physicalLocation"]
        assert not loc["artifactLocation"]["uri"].startswith("/")
        assert loc["region"]["startLine"] >= 1
        assert res["level"] in ("error", "warning", "note")
        assert res["partialFingerprints"]["docSecretScan/v1"]
    for r in run0["tool"]["driver"]["rules"]:
        assert float(r["properties"]["security-severity"]) > 0


def test_baseline_reports_only_new(run, sample_dir, monkeypatch):
    monkeypatch.delenv("DOC_SECRET_SCAN_BASELINE_KEY", raising=False)
    code, _, err = run("baseline", ".", cwd=sample_dir)
    assert code == 0
    bl_path = sample_dir / ".doc-secret-scan-baseline.json"
    text = bl_path.read_text(encoding="utf-8")
    assert fakes.AWS_KEY_ID not in text and "Blue-Sky-77" not in text  # 値は保存しない
    assert json.loads(text)["mode"] == "location"

    code, out, _ = run("scan", "-b", str(bl_path), ".", cwd=sample_dir)
    assert code == 0
    assert "ベースラインで既知" in out

    (sample_dir / "new.md").write_text(f"新しいキー {fakes.STRIPE_KEY}\n", encoding="utf-8")
    code, out, _ = run("scan", "-f", "json", "-b", str(bl_path), ".", cwd=sample_dir)
    assert code == 1
    data = json.loads(out)
    assert [f["rule_id"] for f in data["findings"]] == ["DSS240"]
    assert data["summary"]["suppressed_by_baseline"] > 0

    # 作り直しても中身は同じ（差分が読みやすい）
    before = json.loads(text)["findings"]
    (sample_dir / "new.md").unlink()
    run("baseline", ".", cwd=sample_dir)
    assert json.loads(bl_path.read_text(encoding="utf-8"))["findings"] == before


def test_broken_baseline_is_usage_error(run, sample_dir):
    (sample_dir / "bl.json").write_text("{}", encoding="utf-8")
    assert run("scan", "-b", "bl.json", ".", cwd=sample_dir)[0] == 2


def test_allowlist_config(run, sample_dir):
    (sample_dir / ".doc-secret-scan.toml").write_text(
        """
[rules]
disable = ["DSS310"]

[allowlist]
paths = ["docs/顧客一覧.xlsx"]
values = ["Blue-Sky-77"]

[[allowlist.entries]]
rules = ["DSS300"]
patterns = ['@kumomado\\.example$']
reason = "架空の取引先の代表アドレス"
""",
        encoding="utf-8",
    )
    code, out, _ = run("scan", "-f", "json", ".", cwd=sample_dir)
    data = json.loads(out)
    paths = {f["path"] for f in data["findings"]}
    assert "docs/顧客一覧.xlsx" not in paths
    rules = [f["rule_id"] for f in data["findings"]]
    assert "DSS300" not in rules and "DSS310" not in rules
    masked = [f["masked_value"] for f in data["findings"] if f["rule_id"] == "DSS100"]
    assert len(masked) == 1  # 表の「Blue-Sky-77」は values で許可、本文の 1 件だけ残る


def test_terms_and_min_severity(run, sample_dir):
    (sample_dir / "cfg.toml").write_text(
        '[[terms]]\nname = "取引先"\nterm = "くもまど商会"\nseverity = "high"\n', encoding="utf-8"
    )
    code, out, _ = run("scan", "-c", "cfg.toml", "-f", "json", "--min-severity", "high", ".",
                       cwd=sample_dir)  # fmt: skip
    data = json.loads(out)
    assert {f["severity"] for f in data["findings"]} == {"high"}
    assert any(f["rule_id"] == "DSS400" and f["note"] == "取引先" for f in data["findings"])


def test_files_from(run, sample_dir, monkeypatch):
    lst = sample_dir / "changed.txt"
    lst.write_text("README.md\ndocs/clean.txt\n", encoding="utf-8")
    code, out, _ = run("scan", "--files-from", str(lst), cwd=sample_dir)
    assert code == 0
    # 一覧が空なら何も検査せず 0
    lst.write_text("", encoding="utf-8")
    assert run("scan", "--files-from", str(lst))[0] == 0
    # 対象外の拡張子が渡されても黙って飛ばす（pre-commit から呼ばれるとき）
    (sample_dir / "x.py").write_text("password = 'abcd1234'\n", encoding="utf-8")
    assert run("scan", "x.py", "README.md")[0] == 0


def test_rules_command(run):
    code, out, _ = run("rules")
    assert code == 0
    assert "DSS320" in out and "マイナンバー" in out


def test_module_entry_point(sample_dir):
    proc = subprocess.run(
        [sys.executable, "-m", "doc_secret_scan", "scan", "-f", "json", "--color", "never", "."],
        cwd=sample_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["summary"]["findings"] > 0


def test_table_strips_control_characters():
    from doc_secret_scan.models import Finding, ScanResult, Severity
    from doc_secret_scan.reporters import render_table

    # 資料から来たシート名などに端末の制御文字・右から左への上書きが入っていても表示に出さない
    f = Finding(
        rule_id="DSS100",
        rule_name="パスワード",
        severity=Severity.HIGH,
        path="a\x1b[2J.xlsx",
        location="sheet\u202e!A1",
        value="Ctrl-Char-1",
        masked="C*****",
    )
    text = render_table(ScanResult(findings=[f], files_scanned=1))
    assert "\x1b" not in text and "\u202e" not in text
    assert "a?[2J.xlsx" in text


def test_example_config_is_valid():
    from pathlib import Path

    from doc_secret_scan.config import load_config
    from doc_secret_scan.rules import active_rules

    root = Path(__file__).resolve().parents[1]
    cfg = load_config(root / "examples" / "doc-secret-scan.toml")
    assert {t.name for t in cfg.terms} == {"取引先名", "案件コード", "社内システム名"}
    assert "DSS410" in {r.id for r in active_rules(cfg)}
    assert cfg.is_allowed("DSS310", "会社案内/概要.pptx", "03-0000-1234")
    assert not cfg.is_allowed("DSS310", "資料/概要.pptx", "03-0000-1234")
