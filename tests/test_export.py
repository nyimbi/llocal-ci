"""`--junit` / `--sarif`: exports are projections of the manifest.

The pins: statuses keep their identity (a CACHED pass carries its property, a
QUARANTINED skip carries its dates), the XML parses, the SARIF carries its
required keys, redaction applies, and a missing run is exit 2.
"""

from __future__ import annotations

import contextlib
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.export import load_run, render_junit

CONFIG = """
project = "demo"
schema_version = 13

[[gates]]
name = "lint"
run = "true"
tier = "fast"
proves = "lint"
"""


def _setup(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path / "ci.toml"


def _manifest(gates: list[dict]) -> dict:
    return {
        "project": "demo",
        "config": "ci.toml",
        "commit": "abc123",
        "tree": "tree42",
        "started": "2026-12-08T00:00:00Z",
        "finished": "2026-12-08T00:01:00Z",
        "exit_code": 0,
        "gates": gates,
    }


def _write_run(tmp_path: Path, manifest: dict) -> None:
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue()


def test_junit_parses_and_maps_statuses(tmp_path):
    _setup(tmp_path)
    _write_run(
        tmp_path,
        _manifest(
            [
                {"name": "pass", "status": "PASS", "seconds": 1.0},
                {
                    "name": "cached",
                    "status": "CACHED",
                    "cached_from": "run-7",
                    "seconds": 0.1,
                },
                {"name": "flaky", "status": "FLAKY", "attempts": 2, "seconds": 2.0},
                {"name": "unstable", "status": "UNSTABLE", "seconds": 3.0},
                {"name": "skip", "status": "SKIP", "reason": "no database", "seconds": 0.0},
                {
                    "name": "quarantined",
                    "status": "FAIL",
                    "quarantined_until": "2026-12-31",
                    "seconds": 1.0,
                },
                {"name": "fail", "status": "FAIL", "reason": "exit 1", "seconds": 1.0},
            ]
        ),
    )
    code, text = _run(tmp_path, "--junit")
    assert code == 0
    root = ET.fromstring(text)
    assert root.tag == "testsuites"
    assert root.get("tests") == "7"
    cases = {tc.get("name"): tc for tc in root.iter("testcase")}
    # PASS: bare.
    assert list(cases["pass"]) == []
    # CACHED: pass with its properties.
    props = {p.get("name"): p.get("value") for p in cases["cached"].iter("property")}
    assert props["llocal_ci.status"] == "CACHED"
    assert props["llocal_ci.cached_from"] == "run-7"
    # FLAKY: pass with its properties.
    props = {p.get("name"): p.get("value") for p in cases["flaky"].iter("property")}
    assert props["llocal_ci.status"] == "FLAKY"
    assert props["llocal_ci.attempts"] == "2"
    # UNSTABLE and FAIL: failures.
    unstable_failure = cases["unstable"].find("failure")
    fail_failure = cases["fail"].find("failure")
    assert unstable_failure is not None
    assert fail_failure is not None
    assert fail_failure.get("type") == "fail"
    # SKIP: skipped.
    assert cases["skip"].find("skipped") is not None
    # QUARANTINED: skipped carrying its dates.
    skipped = cases["quarantined"].find("skipped")
    assert skipped is not None
    assert "2026-12-31" in skipped.get("message", "")
    props = {p.get("name"): p.get("value") for p in cases["quarantined"].iter("property")}
    assert props["llocal_ci.status"] == "QUARANTINED"


def test_junit_contract_breach_and_timeout_types(tmp_path):
    from llocal_ci.export import render_junit

    manifest = _manifest(
        [
            {
                "name": "breach",
                "status": "FAIL",
                "contract_breach": True,
                "reason": "exit 3",
                "seconds": 1.0,
            },
            {
                "name": "timeout",
                "status": "FAIL",
                "timed_out": True,
                "reason": "killed",
                "seconds": 5.0,
            },
        ]
    )
    text = render_junit(manifest, tmp_path)
    root = ET.fromstring(text)
    cases = {tc.get("name"): tc for tc in root.iter("testcase")}
    breach = cases["breach"].find("failure")
    timeout = cases["timeout"].find("failure")
    assert breach is not None and timeout is not None
    assert breach.get("type") == "contract_breach"
    assert timeout.get("type") == "timeout"


def test_junit_redacts_log_tails(tmp_path):
    _setup(tmp_path)
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "lint.log").write_text(
        "connecting to postgresql://user:***@prod:5432/live\n", encoding="utf-8"
    )
    manifest = _manifest(
        [
            {
                "name": "lint",
                "status": "FAIL",
                "reason": "exit 1",
                "log": str(run_dir / "lint.log"),
                "seconds": 1.0,
            }
        ]
    )
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    text = render_junit(manifest, run_dir)
    assert "hunter2" not in text
    assert "***" in text or "postgresql" not in text


def test_sarif_structure_and_levels(tmp_path):
    _setup(tmp_path)
    _write_run(
        tmp_path,
        _manifest(
            [
                {"name": "pass", "status": "PASS", "seconds": 1.0},
                {"name": "fail", "status": "FAIL", "reason": "exit 1", "seconds": 1.0},
                {"name": "skip", "status": "SKIP", "reason": "no db", "seconds": 0.0},
                {
                    "name": "quarantined",
                    "status": "FAIL",
                    "quarantined_until": "2026-12-31",
                    "seconds": 1.0,
                },
            ]
        ),
    )
    code, text = _run(tmp_path, "--sarif")
    assert code == 0
    doc = json.loads(text)
    assert doc["version"] == "2.1.0"
    assert "$schema" in doc
    run = doc["runs"][0]
    assert run["tool"]["driver"]["name"] == "llocal-ci"
    rule_ids = {r["id"] for r in run["tool"]["driver"]["rules"]}
    assert "llocal-ci/gate/fail" in rule_ids
    results = {r["ruleId"]: r for r in run["results"]}
    assert "llocal-ci/gate/fail" in results
    assert results["llocal-ci/gate/fail"]["level"] == "error"
    assert results["llocal-ci/gate/skip"]["level"] == "warning"
    assert results["llocal-ci/gate/quarantined"]["level"] == "warning"
    # No result for a plain pass, and no fabricated locations.
    assert all("pass" not in r["message"]["text"] for r in run["results"])
    assert all("locations" not in r for r in run["results"])


def test_exports_to_a_file(tmp_path):
    _setup(tmp_path)
    _write_run(tmp_path, _manifest([{"name": "lint", "status": "PASS", "seconds": 1.0}]))
    code, _ = _run(tmp_path, "--junit", str(tmp_path / "out.xml"))
    assert code == 0
    text = (tmp_path / "out.xml").read_text()
    ET.fromstring(text)  # parses


def test_a_missing_run_is_exit_two(tmp_path):
    _setup(tmp_path)
    code, _ = _run(tmp_path, "--junit")
    assert code == 2
    code, _ = _run(tmp_path, "--sarif")
    assert code == 2


def test_json_and_events_are_refused(tmp_path):
    import subprocess
    import sys

    _setup(tmp_path)
    for flag in ("--json", "--events"):
        err = subprocess.run(
            [
                sys.executable,
                "-m",
                "llocal_ci.cli",
                "--junit",
                flag,
                "--config",
                str(tmp_path / "ci.toml"),
            ],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert err.returncode == 2, flag
        assert flag in err.stderr


def test_load_run_resolves_latest(tmp_path):
    _setup(tmp_path)
    _write_run(tmp_path, _manifest([{"name": "lint", "status": "PASS", "seconds": 1.0}]))
    manifest, rid = load_run(tmp_path / ".ci-runs", "latest")
    assert rid == "r1"
    assert manifest["project"] == "demo"
