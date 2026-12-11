"""The fleet-lock CI gate's checks (scripts/ci/fleet_lock_gate.py)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "fleet_lock_gate", ROOT / "scripts" / "ci" / "fleet_lock_gate.py"
)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def test_security_downgrade_fails_without_a_reason():
    base = "cryptography==50.0.2\nfastapi==0.141.0\nclick==8.4.2\n"
    head = "cryptography==50.0.1\nfastapi==0.141.0\nclick==8.1.8\n"
    findings = gate.security_downgrades(base, head, "")
    # click is not a security package: only cryptography is reported.
    assert len(findings) == 1 and findings[0].startswith("cryptography: 50.0.2 -> 50.0.1")


def test_security_downgrade_passes_with_a_reason_line():
    base, head = "PyJWT==2.15.1\n", "pyjwt==2.15.0\n"
    body = "Pin moves.\n\nsecurity-downgrade: PyJWT 2.15.1 breaks the HS256 verifier, see #12\n"
    assert gate.security_downgrades(base, head, body) == []
    # A bare line with no reason does not excuse it.
    assert gate.security_downgrades(base, head, "security-downgrade: pyjwt\n")


def test_security_upgrades_and_new_packages_pass():
    base = "urllib3==2.7.0\n"
    head = "urllib3==2.8.0\nparamiko==4.0.0\n"
    assert gate.security_downgrades(base, head, "") == []


def test_lock_versions_reads_every_marker_branch():
    text = (
        "# header\n"
        'numpy==2.5.2 ; python_version < "3.14"\n'
        'numpy==2.5.4 ; python_version >= "3.14"\n'
        "-c other.txt\n"
    )
    versions = gate.lock_versions(text)
    assert {str(v) for v in versions["numpy"]} == {"2.5.2", "2.5.4"}


def test_caps_table_rows_parse_and_prose_does_not():
    md = (ROOT / "deploy" / "dependency-caps.md").read_text(encoding="utf-8")
    rows = gate.listed_caps(md)
    assert ("skcapstone", "mcp", "<2.0") in rows
    assert ("sksecurity", "cryptography", "<51.0.0") in rows
    # The "Removed" section lists caps that are gone; it must never re-allow one.
    assert not any(dep == "rich" and pkg == "skcapstone" for pkg, dep, _ in rows)
    assert not any(pkg == "skbrain" for pkg, _, _ in rows)


def test_every_listed_cap_has_a_status_reason_and_date():
    md = (ROOT / "deploy" / "dependency-caps.md").read_text(encoding="utf-8")
    for line in md.splitlines():
        if gate._ROW.match(line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            assert len(cells) == 7, line
            assert cells[3] in ("proven", "pin", "dev-only", "open"), line
            assert cells[4] and cells[5], line
            assert cells[6].count("-") == 2, line


def test_upper_bound_extraction():
    from packaging.specifiers import SpecifierSet

    assert gate._upper(SpecifierSet(">=8.1,<9.0")) == "<9.0"
    assert gate._upper(SpecifierSet(">=0.110")) == ""
    assert gate._upper(SpecifierSet("==2.21.3")) == "==2.21.3"


def test_cli_exit_codes(tmp_path):
    base, head = tmp_path / "b.txt", tmp_path / "h.txt"
    base.write_text("requests==2.34.2\n")
    head.write_text("requests==2.32.5\n")
    script = ROOT / "scripts" / "ci" / "fleet_lock_gate.py"
    run = lambda *a, body="": subprocess.run(  # noqa: E731
        ["python3", str(script), *a], capture_output=True, text=True, env={"PR_BODY": body}
    )
    r = run("security-downgrades", str(base), str(head))
    assert r.returncode == 1 and "SECURITY_DOWNGRADE: requests" in r.stdout
    r = run("security-downgrades", str(base), str(head), body="security-downgrade: requests x\n")
    assert r.returncode == 0
    assert run("bogus").returncode == 2


@pytest.mark.parametrize("name", ["fleet-requirements.in", "fleet-tools.in", "dependency-caps.md"])
def test_lock_inputs_exist(name):
    assert (ROOT / "deploy" / name).is_file()


def test_workflow_runs_every_check():
    wf = (ROOT / ".github" / "workflows" / "fleet-lock.yml").read_text(encoding="utf-8")
    for needle in (
        "scripts/fleet-lock.sh --check",
        "-m pip check",
        "dependency_parity.py",
        "fleet_lock_gate.py \\\n            smoke",
        "caps deploy/dependency-caps.md",
        "security-downgrades",
        "pip-audit -r deploy/fleet-constraints.txt",
        "pip-audit -r deploy/audit-canary.txt",
        "audit-sees",
        '"3.12", "3.14"',
    ):
        assert needle in wf, needle


def test_brotli_is_a_security_package():
    base = "brotli==1.2.1\nbrotlicffi==1.2.1.0\n"
    head = "Brotli==1.2.0\nbrotlicffi==1.2.0.0\n"
    findings = gate.security_downgrades(base, head, "")
    assert [f.split(":")[0] for f in findings] == ["brotli", "brotlicffi"]


def test_lock_holds_the_brotli_floors():
    from packaging.version import Version

    versions = gate.lock_versions((ROOT / "deploy" / "fleet-constraints.txt").read_text())
    assert min(versions["brotli"]) >= Version("1.2.1")
    assert min(versions["brotlicffi"]) >= Version("1.2.1.0")


def test_audit_sees_every_canary_or_fails():
    canary = (ROOT / "deploy" / "audit-canary.txt").read_text()
    full = {
        "dependencies": [
            {"name": "brotli", "version": "1.2.0", "vulns": [{"id": "PYSEC-2026-4322"}]},
            {"name": "brotlicffi", "version": "1.2.0.0", "vulns": [{"id": "PYSEC-2026-4323"}]},
        ]
    }
    assert gate.audit_blind_spots(full, canary) == []
    full["dependencies"][1]["vulns"] = []
    assert gate.audit_blind_spots(full, canary) == ["brotlicffi"]
    # An empty report (service down, wrong flags) is blind on everything.
    assert gate.audit_blind_spots({}, canary) == ["brotli", "brotlicffi"]


def test_audit_sees_cli_fails_closed_on_a_missing_report(tmp_path):
    script = ROOT / "scripts" / "ci" / "fleet_lock_gate.py"
    r = subprocess.run(
        [
            "python3",
            str(script),
            "audit-sees",
            str(tmp_path / "none.json"),
            str(ROOT / "deploy" / "audit-canary.txt"),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1 and "AUDIT_BLIND" in r.stdout


def test_audit_ignores_turn_lines_into_ignore_args():
    from datetime import date

    text = "# comment\nPYSEC-2026-1  orjson  2027-01-11  no fixed release\n\n"
    args, problems = gate.audit_ignores(text, date(2026, 12, 11))
    assert args == ["--ignore-vuln", "PYSEC-2026-1"]
    assert problems == []


def test_audit_ignore_past_its_review_date_fails():
    from datetime import date

    text = "GHSA-aaaa-bbbb-cccc  orjson  2026-12-10  no fixed release\n"
    args, problems = gate.audit_ignores(text, date(2026, 12, 11))
    assert args == []
    assert "review-by 2026-12-10 has passed" in problems[0]


@pytest.mark.parametrize(
    "line",
    [
        "PYSEC-2026-1  orjson  2027-01-11",  # no reason
        "PYSEC-2026-1  orjson  someday  reason",  # bad date
        "orjson  PYSEC-2026-1  2027-01-11  reason",  # id not first
    ],
)
def test_audit_ignore_rejects_malformed_lines(line):
    from datetime import date

    args, problems = gate.audit_ignores(line + "\n", date(2026, 12, 11))
    assert args == [] and len(problems) == 1


def test_committed_audit_ignore_file_is_well_formed():
    from datetime import date

    text = (ROOT / "deploy" / "audit-ignore.txt").read_text(encoding="utf-8")
    args, problems = gate.audit_ignores(text, date(2026, 12, 11))
    assert problems == []
    assert args.count("--ignore-vuln") >= 1


def test_audit_ignores_cli_prints_args(tmp_path):
    f = tmp_path / "ignore.txt"
    f.write_text("PYSEC-2026-1  orjson  2999-01-01  no fixed release\n")
    out = subprocess.run(
        ["python3", str(ROOT / "scripts" / "ci" / "fleet_lock_gate.py"), "audit-ignores", str(f)],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0
    assert out.stdout.strip() == "--ignore-vuln PYSEC-2026-1"


def test_orjson_redirect_check(monkeypatch):
    class Done:
        def __init__(self, out, code=0):
            self.stdout, self.returncode = out, code

    monkeypatch.setattr(gate.metadata, "distribution", lambda name: object())
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: Done("meteorjson\n"))
    assert gate.orjson_redirect_failures() == []
    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: Done("orjson\n"))
    assert "redirect is missing" in gate.orjson_redirect_failures()[0]

    def missing(name):
        raise gate.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(gate.metadata, "distribution", missing)
    assert gate.orjson_redirect_failures() == []
