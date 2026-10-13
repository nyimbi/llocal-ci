"""The runner must fail loudly, skip visibly, and never fail open.

The canary here is the important one: a dispatcher that has never been watched
failing is not evidence it can fail. `--canary` replaces every command with
`false`, and the runner must report FAIL for each and exit non-zero.
"""

from __future__ import annotations

from pathlib import Path

from llocal_ci.config import Gate, Project
from llocal_ci.registry import Decision, decide
from llocal_ci.runner import run_gates


def _project(tmp_path: Path, gates: tuple[Gate, ...]) -> Project:
    (tmp_path / "ci.toml").write_text("")
    return Project(project="demo", gates=gates, source=tmp_path / "ci.toml")


def test_a_failing_gate_fails_the_run(tmp_path):
    gate = Gate(name="boom", run="exit 3", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert [r.name for r in run.failed] == ["boom"]


def test_canary_reports_failure_for_every_gate(tmp_path):
    """Every command is replaced with `false`; the runner must not report a pass."""
    gates = (
        Gate(name="a", run="true", tier="fast"),
        Gate(name="b", run="true", tier="fast"),
    )
    project = _project(tmp_path, gates)
    run = run_gates(
        project,
        decide(gates, probe=lambda _: True),
        run_dir=tmp_path / "runs",
        canary=True,
    )
    assert run.exit_code() == 1
    assert {r.name for r in run.failed} == {"a", "b"}
    assert not run.passed


def test_a_skip_is_not_counted_as_a_pass(tmp_path):
    gate = Gate(name="dockerish", run="true", tier="fast", needs=("docker",))
    project = _project(tmp_path, (gate,))
    run = run_gates(
        project,
        decide((gate,), probe=lambda need: need != "docker"),
        run_dir=tmp_path / "runs",
    )
    assert run.passed == []
    assert [r.reason for r in run.skipped] == ["docker not installed"]


def test_the_guard_fails_the_gate_before_running_it(tmp_path):
    """A protected DSN fails the gate with no command executed."""
    (tmp_path / "ci.toml").write_text("")
    marker = tmp_path / "ran"
    gate = Gate(name="migrate", run=f"touch {marker}", tier="fast")
    project = Project(
        project="demo",
        gates=(gate,),
        env={"DATABASE_URL": "postgresql://localhost:5432/demo"},
        source=tmp_path / "ci.toml",
    )
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert "protected database" in run.failed[0].detail
    assert not marker.exists(), "the command must not run when the guard refuses"


def test_a_gate_with_no_output_still_passes(tmp_path):
    gate = Gate(name="quiet", run="true", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 0
    assert [r.name for r in run.passed] == ["quiet"]
