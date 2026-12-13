"""`--explain`: recorded provenance with a deterministic `why`, and an honest
planned fallback.

The recorded rows are the contract: `why` must be derivable from the status
and reason fields alone, so two readers of the same manifest agree, and the
planned mode must compute, not execute.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

from llocal_ci.cli import main

GOOD = """
project = "demo"
schema_version = 13

[[gates]]
name = "lint"
run = "true"
tier = "fast"
proves = "the tree lints"
touches = ["src/**/*.py"]
"""


def _setup(tmp_path: Path, body: str = GOOD) -> Path:
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(body, encoding="utf-8")
    return tmp_path / "ci.toml"


def _run(tmp_path: Path, *flags: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["--explain", "--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue(), err.getvalue()


def _manifest(gates: list[dict]) -> dict:
    return {
        "project": "demo",
        "config": "ci.toml",
        "started": "2026-12-08T00:00:00Z",
        "finished": "2026-12-08T00:01:00Z",
        "exit_code": 0,
        "gates": gates,
    }


def _write_run(tmp_path: Path, run_id: str, manifest: dict) -> None:
    run_dir = tmp_path / ".ci-runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_recorded_row_for_each_status(tmp_path):
    from llocal_ci.explain import recorded_row

    cached = recorded_row({"name": "a", "status": "CACHED", "cached_from": "run-7", "attempts": 1})
    assert cached["why"].startswith("cached: identical declared inputs; original run run-7")

    flaky = recorded_row({"name": "b", "status": "FLAKY", "attempts": 2})
    assert "failed 1 time(s), then passed on retry" in flaky["why"]

    unstable = recorded_row({"name": "c", "status": "UNSTABLE"})
    assert unstable["why"].startswith("unstable:")

    skip = recorded_row({"name": "d", "status": "SKIP", "reason": "no database on x:5432"})
    assert skip["why"] == "skipped, not passed: no database on x:5432"

    fail = recorded_row({"name": "e", "status": "FAIL", "reason": "exit 1"})
    assert fail["why"] == "failed: exit 1"

    passed = recorded_row({"name": "f", "status": "PASS"})
    assert passed["why"] == "passed: the gate ran and exited 0"


def test_recorded_row_appends_the_excuse_notes(tmp_path):
    from llocal_ci.explain import recorded_row

    row = recorded_row(
        {
            "name": "g",
            "status": "FAIL",
            "reason": "exit 1",
            "quarantined_until": "2026-12-31",
            "contract_breach": True,
            "cancelled": True,
        }
    )
    assert "quarantined until 2026-12-31" in row["why"]
    assert "contract breach" in row["why"]
    assert "cancelled mid-run" in row["why"]


def test_explain_reads_a_recorded_run(tmp_path):
    _setup(tmp_path)
    _write_run(
        tmp_path,
        "2026-12-08T00-00-00",
        _manifest(
            [
                {"name": "lint", "status": "CACHED", "cached_from": "run-7", "attempts": 1},
                {"name": "tests", "status": "SKIP", "reason": "no database", "attempts": 1},
            ]
        ),
    )
    code, text, _ = _run(tmp_path)
    assert code == 0
    assert "recorded run" in text
    assert "cached: identical declared inputs" in text
    assert "skipped, not passed: no database" in text


def test_explain_json_document_shape(tmp_path):
    _setup(tmp_path)
    _write_run(
        tmp_path,
        "r1",
        _manifest([{"name": "lint", "status": "PASS", "attempts": 1}]),
    )
    code, text, _ = _run(tmp_path, "--json")
    assert code == 0
    doc = json.loads(text)
    assert doc["kind"] == "explain"
    assert doc["exit_code"] == 0
    assert doc["mode"] == "recorded"
    assert doc["run_id"] == "r1"
    assert doc["gates"][0]["why"] == "passed: the gate ran and exited 0"


def test_a_named_run_id_that_does_not_exist_is_exit_two(tmp_path):
    _setup(tmp_path)
    code, _, err = _run(tmp_path, "--run-id", "nope")
    assert code == 2
    assert "nope" in err


def test_no_recorded_runs_falls_back_to_planned_with_a_note(tmp_path):
    _setup(tmp_path)
    code, text, err = _run(tmp_path)
    assert code == 0
    assert "no recorded runs; showing planned explanation" in err
    assert "planned" in text
    assert "wave" in text


def test_planned_rows_compute_without_executing(tmp_path):
    _setup(tmp_path)
    body = (
        GOOD + '\n[[gates]]\nname = "after"\nrun = "touch RAN_EXPLAIN"\ntier = "fast"\n'
        'proves = "depends"\ndepends_on = ["lint"]\n'
    )
    _setup(tmp_path, body)
    code, text, _ = _run(tmp_path, "--json")
    assert code == 0
    assert not (tmp_path / "RAN_EXPLAIN").exists()
    doc = json.loads(text)
    rows = {r["name"]: r for r in doc["gates"]}
    assert rows["after"]["wave"] == 1
    assert rows["lint"]["wave"] == 0
    assert rows["lint"]["depends_on"] == []
    assert rows["after"]["depends_on"] == ["lint"]


def test_planned_row_reports_guard_and_sandbox(tmp_path):
    _setup(
        tmp_path,
        GOOD.replace(
            'proves = "the tree lints"',
            'proves = "the tree lints"\ndenies = ["network"]',
        ),
    )
    code, text, _ = _run(tmp_path, "--json")
    doc = json.loads(text)
    row = doc["gates"][0]
    assert row["guard"] in ("passes", "REFUSES")
    assert row["sandbox"] in ("confined", "unconfined")


def test_events_are_refused(tmp_path):
    import subprocess
    import sys

    _setup(tmp_path)
    err = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.cli",
            "--explain",
            "--events",
            "--config",
            str(tmp_path / "ci.toml"),
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert err.returncode == 2
    assert "--events" in err.stderr


# ── the edges of the recorded reader and the renderer ─────────────────────


def test_an_unreadable_manifest_is_an_explain_error(tmp_path):
    import pytest

    from llocal_ci.explain import ExplainError, recorded_rows

    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(ExplainError, match="cannot read"):
        recorded_rows(tmp_path / ".ci-runs", "r1")


def test_a_run_with_no_gate_rows_is_an_explain_error(tmp_path):
    import pytest

    from llocal_ci.explain import ExplainError, recorded_rows

    _write_run(tmp_path, "r1", _manifest([]))
    with pytest.raises(ExplainError, match="no gate results"):
        recorded_rows(tmp_path / ".ci-runs", "r1")


def test_an_unknown_status_is_reported_with_its_reason():
    from llocal_ci.explain import recorded_row

    row = recorded_row({"name": "g", "status": "WEIRD", "reason": "something odd"})
    assert "WEIRD" in row["why"]
    assert "something odd" in row["why"]


def test_a_reason_on_a_passing_gate_becomes_a_note():
    from llocal_ci.explain import recorded_row

    row = recorded_row({"name": "g", "status": "PASS", "reason": "retried after a cache miss"})
    assert row["why"].startswith("passed")
    assert "reason: retried after a cache miss" in row["why"]


def test_wave_cuts_a_cycle():
    from llocal_ci.config import Gate
    from llocal_ci.explain import _wave

    a = Gate("a", "true", "fast", depends_on=("b",))
    b = Gate("b", "true", "fast", depends_on=("a",))
    assert _wave(a, {"a": a, "b": b}) >= 1


def test_render_carries_the_note_and_a_planned_skip():
    from llocal_ci.explain import render

    text = render(
        "planned",
        [
            {
                "name": "g",
                "wave": 0,
                "selection": "tier",
                "would_skip": True,
                "would_skip_reason": "no postgres",
                "depends_on": [],
                "resource": "",
                "cacheable": False,
                "guard": "ok",
                "sandbox": "unconfined",
                "trust": "no-record",
            }
        ],
        note="no recorded run",
    )
    assert "note: no recorded run" in text
    assert "would SKIP: no postgres" in text


def test_trust_state_answers_each_of_its_three_ways(tmp_path):
    from llocal_ci import trust
    from llocal_ci.config import load
    from llocal_ci.explain import _trust_state

    config = _setup(tmp_path)
    project = load(config)
    run_dir = tmp_path / ".ci-runs"
    assert _trust_state(project, None) == "no-record"
    assert _trust_state(project, run_dir) == "no-record"  # no dir yet
    run_dir.mkdir()
    assert _trust_state(project, run_dir) == "no-record"  # nothing acknowledged
    trust.acknowledge(run_dir, project)
    assert _trust_state(project, run_dir) == "acknowledged"
    (run_dir / "trust.json").write_text('{"hash": "different"}', encoding="utf-8")
    assert _trust_state(project, run_dir) == "changed"
    (run_dir / "trust.json").write_text("{broken", encoding="utf-8")
    assert _trust_state(project, run_dir) == "no-record"
