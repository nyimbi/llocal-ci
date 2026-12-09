"""`--doctor`: the preflight validates without executing, and says so.

The pin that matters most is the "executes no gate command" test: doctor must
not run a gate command. Everything else is a finding the plan enumerates,
checked against a fixture that makes exactly one thing wrong.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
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


def _setup(tmp_path: Path, body: str, *, name: str = "a.py") -> None:
    """A tree with one source file, and `body` as its config."""
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / name).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(body, encoding="utf-8")


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--doctor", "--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue()


def test_a_clean_config_exits_zero(tmp_path):
    _setup(tmp_path, GOOD)
    code, text = _run(tmp_path)
    assert code == 0
    assert "nothing to fix" in text


def test_a_missing_falsify_target_is_an_error(tmp_path):
    _setup(
        tmp_path,
        GOOD.replace(
            'touches = ["src/**/*.py"]',
            'touches = ["src/**/*.py"]\nfalsify = { file = "gone.py", find = "x", replace = "y" }',
        ),
    )
    code, text = _run(tmp_path)
    assert code == 2
    assert "falsify.target_missing" in text


def _with_falsify(body: str, table: str) -> str:
    return body.replace('touches = ["src/**/*.py"]', f'touches = ["src/**/*.py"]\n{table}')


def test_a_nonunique_falsify_find_is_an_error(tmp_path):
    _setup(
        tmp_path,
        _with_falsify(GOOD, 'falsify = { file = "src/a.py", find = "x = 1", replace = "x = 2" }'),
    )
    # Make the find-string occur twice.
    (tmp_path / "src" / "a.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
    code, text = _run(tmp_path)
    assert code == 2
    assert "falsify.not_unique" in text


def test_a_noop_mutation_is_an_error(tmp_path):
    _setup(
        tmp_path,
        _with_falsify(GOOD, 'falsify = { file = "src/a.py", find = "x = 1", replace = "x = 1" }'),
    )
    code, text = _run(tmp_path)
    assert code == 2
    assert "falsify.noop_mutation" in text


def test_touches_that_match_nothing_warn(tmp_path):
    _setup(tmp_path, GOOD.replace('touches = ["src/**/*.py"]', 'touches = ["nonexistent/**/*.rs"]'))
    code, text = _run(tmp_path)
    assert code == 0  # warnings do not fail the build
    assert "touches.no_match" in text


def test_a_missing_command_path_warns(tmp_path):
    _setup(tmp_path, GOOD.replace('run = "true"', 'run = "uv run python scripts/nope.py"'))
    code, text = _run(tmp_path)
    assert code == 0
    assert "command.missing_path" in text


def test_an_existing_command_path_is_clean(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ok.py").write_text("print(1)\n", encoding="utf-8")
    _setup(tmp_path, GOOD.replace('run = "true"', 'run = "uv run python scripts/ok.py"'))
    code, text = _run(tmp_path)
    assert code == 0
    assert "command.missing_path" not in text


def test_a_guard_refusal_is_an_error(tmp_path):
    _setup(
        tmp_path,
        GOOD.replace(
            "[[gates]]",
            '[env]\nDATABASE_URL = "postgresql://u:p@localhost:5432/demo"\n\n[[gates]]',
        ),
    )
    code, text = _run(tmp_path)
    assert code == 2
    assert "guard.refused" in text


def test_json_document_has_kind_and_exit_code(tmp_path):
    _setup(tmp_path, GOOD)
    code, text = _run(tmp_path, "--json")
    assert code == 0
    doc = json.loads(text)
    assert doc["kind"] == "doctor"
    assert doc["exit_code"] == 0
    assert doc["project"] == "demo"
    assert doc["counts"]["error"] == 0


def test_json_document_reports_the_exit_code_it_exits_with(tmp_path):
    _setup(tmp_path, GOOD.replace('touches = ["src/**/*.py"]', 'touches = ["gone/**/*.rs"]'))
    code, text = _run(tmp_path, "--json")
    doc = json.loads(text)
    assert doc["exit_code"] == code
    assert doc["counts"]["warning"] >= 1


def test_strict_makes_warnings_exit_two(tmp_path):
    _setup(tmp_path, GOOD.replace('touches = ["src/**/*.py"]', 'touches = ["gone/**/*.rs"]'))
    code, _ = _run(tmp_path, "--json", "--strict")
    assert code == 2
    code, _ = _run(tmp_path)
    assert code == 0


def test_events_are_refused(tmp_path):
    _setup(tmp_path, GOOD)
    err = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.cli",
            "--doctor",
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


def test_doctor_executes_no_gate_command(tmp_path):
    """The contract: doctor reads, it does not run. A gate whose command leaves
    a marker file if executed proves the point — and so does the marker's
    absence."""
    _setup(tmp_path, GOOD.replace('run = "true"', 'run = "touch RAN_DOCTOR"'))
    code, _ = _run(tmp_path)
    assert code == 0
    assert not (tmp_path / "RAN_DOCTOR").exists()


def test_doctor_needs_no_trust_and_touches_no_run_dir(tmp_path):
    """Doctor is dispatched before the trust boundary and adds nothing to the
    run directory: no .ci-runs is created."""
    _setup(tmp_path, GOOD)
    code, _ = _run(tmp_path)
    assert code == 0
    assert not (tmp_path / ".ci-runs").exists()


def test_an_unknown_only_gate_is_an_invocation_error(tmp_path):
    _setup(tmp_path, GOOD)
    code, _ = _run(tmp_path, "--only", "nonexistent")
    # `--only nope` is answered 2 by the selection itself, before doctor.
    assert code == 2


def test_a_gate_that_will_skip_warns_about_its_need(tmp_path, monkeypatch):
    from llocal_ci import registry

    # The probe answers for this machine; the test pins the *finding*, not the
    # machine's service inventory, so the probe is the part that is stubbed.
    monkeypatch.setattr(registry, "default_probe", lambda need, dsn=None: False)
    _setup(
        tmp_path,
        GOOD.replace('proves = "the tree lints"', 'proves = "the tree lints"\nneeds = ["db"]'),
    )
    code, text = _run(tmp_path)
    assert code == 0
    assert "needs.unavailable" in text


def test_the_sandbox_note_names_confinement(tmp_path):
    _setup(
        tmp_path,
        GOOD.replace(
            'proves = "the tree lints"', 'proves = "the tree lints"\ndenies = ["network"]'
        ),
    )
    code, text = _run(tmp_path, "--json")
    doc = json.loads(text)
    codes = [f["code"] for f in doc["findings"]]
    assert any(c.startswith("sandbox.") for c in codes)


def test_gate_plan_is_shared_with_verbose_list(tmp_path):
    """One computation, two readers: the doctor's guard/sandbox rows and the
    verbose list's printout come from the same `gate_plan` call shape."""
    from llocal_ci.config import load
    from llocal_ci.doctor import GatePlan, gate_plan

    _setup(tmp_path, GOOD)
    project = load(tmp_path / "ci.toml")
    plan = gate_plan(project, project.gates[0], tmp_path)
    assert isinstance(plan, GatePlan)
    assert plan.gate.name == "lint"
    assert isinstance(plan.confinement.confined, bool)


# ── P2-I1: touches/input-truth hardening ────────────────────────────────────


def _with_body(tmp_path: Path, body: str) -> None:
    """A tree as `_setup` builds it, with a caller-chosen config body."""
    _setup(tmp_path, body)


def test_a_referenced_existing_path_outside_touches_warns(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "helper.py").write_text("print(1)\n", encoding="utf-8")
    body = GOOD.replace('run = "true"', 'run = "uv run python scripts/helper.py"')
    _with_body(tmp_path, body)
    code, text = _run(tmp_path)
    assert code == 0  # advisory
    assert "touches.command_ref" in text


def test_an_existing_declared_reference_is_clean(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "helper.py").write_text("print(1)\n", encoding="utf-8")
    body = GOOD.replace('run = "true"', 'run = "uv run python scripts/helper.py"').replace(
        'touches = ["src/**/*.py"]', 'touches = ["src/**/*.py", "scripts/**/*.py"]'
    )
    _with_body(tmp_path, body)
    code, text = _run(tmp_path)
    assert code == 0
    assert "touches.command_ref" not in text


def test_recorded_observe_drift_is_surfaced(tmp_path):
    """P2-I3: undeclared reads from the recorded observe run become warnings."""
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    (run_dir / "observed.json").write_text(
        json.dumps(
            [
                {
                    "gate": "lint",
                    "method": "TRACED",
                    "reads": ["README.md"],
                    "writes": [],
                    "why": "",
                }
            ]
        ),
        encoding="utf-8",
    )
    _setup(tmp_path, GOOD)
    code, text = _run(tmp_path, "--json")
    assert code == 0
    doc = json.loads(text)
    findings = [f for f in doc["findings"] if f["code"] == "observe.undeclared_read"]
    assert findings and findings[0]["gate"] == "lint"
    assert findings[0]["detail"]["path"] == "README.md"


def test_no_observation_record_means_no_drift_finding(tmp_path):
    _setup(tmp_path, GOOD)
    code, text = _run(tmp_path, "--json")
    doc = json.loads(text)
    assert not any(f["code"].startswith("observe.") for f in doc["findings"])


def test_each_dead_glob_is_named(tmp_path):
    body = GOOD.replace(
        'touches = ["src/**/*.py"]',
        'touches = ["src/**/*.py", "gone/**/*.rs", "also-gone/*.md"]',
    )
    _with_body(tmp_path, body)
    code, text = _run(tmp_path, "--json")
    doc = json.loads(text)
    empty = {f["detail"]["pattern"] for f in doc["findings"] if f["code"] == "touches.glob_empty"}
    assert empty == {"gone/**/*.rs", "also-gone/*.md"}


def test_an_observed_cache_gate_carries_the_hazard_warning(tmp_path):
    body = GOOD.replace(
        'touches = ["src/**/*.py"]',
        'touches = ["src/**/*.py"]\ncache_on_observed = true',
    )
    _with_body(tmp_path, body)
    code, text = _run(tmp_path)
    assert code == 0
    assert "cache.observed_hazard" in text


# ── P2-I2: the observed record is explicit ──────────────────────────────────


def test_an_observed_gate_without_a_trace_says_why(tmp_path):
    """The over-invalidation baseline, with its reason on the result: no
    traced read record means no observed-cache hit, and the detail says so."""
    from llocal_ci.config import load
    from llocal_ci.registry import Decision
    from llocal_ci.runner import run_gates

    body = GOOD.replace(
        'touches = ["src/**/*.py"]',
        'touches = ["src/**/*.py"]\ncache_on_observed = true',
    )
    _with_body(tmp_path, body)
    project = load(tmp_path / "ci.toml")
    run = run_gates(project, [Decision(project.gates[0], run=True)], run_dir=tmp_path / "runs")
    result = run.results[0]
    assert "observed cache unavailable" in result.detail
    assert result.observed_reads_count == 0
    assert result.observed_reads_digest == ""


def test_a_traced_gate_records_what_keyed_it(tmp_path):
    from llocal_ci.config import load
    from llocal_ci.registry import Decision
    from llocal_ci.runner import run_gates

    _with_body(tmp_path, GOOD)
    project = load(tmp_path / "ci.toml")
    gate = project.gates[0]
    reads = ("src/a.py",)
    run = run_gates(
        project,
        [Decision(gate, run=True)],
        run_dir=tmp_path / "runs",
        observed={gate.name: reads},
    )
    result = run.results[0]
    assert result.observed_reads_count == 1
    assert len(result.observed_reads_digest) == 64
    assert "observed cache unavailable" not in result.detail


def test_doctor_warns_when_history_implies_adaptive_timeout(tmp_path):
    # >=10 samples where p99*1.5 > default and no declared timeout => advisory.
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    for i in range(12):
        path = run_dir / f"r{i}" / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "run_id": f"r{i}",
                    "started": f"2026-01-01T00:00:{i:02d}Z",
                    "finished": f"2026-01-01T00:33:{i:02d}Z",
                    "exit_code": 0,
                    "gates": [
                        {"name": "slow", "status": "PASS", "seconds": 2000.0 + i},
                    ],
                }
            ),
            encoding="utf-8",
        )

    _setup(
        tmp_path,
        """
project = "demo"
schema_version = 16

[[gates]]
name = "slow"
run = "echo hi"
tier = "fast"
""",
    )
    code, text = _run(tmp_path, "--json", "--run-dir", str(run_dir))
    # doctor reports warnings (exit 0 unless strict); check finding in JSON
    doc = json.loads(text)
    codes = [f["code"] for f in doc["findings"]]
    assert "timeout.adaptive_advisory" in codes
    assert code == 0
