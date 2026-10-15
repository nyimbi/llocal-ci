"""Proving the guard refuses, not just that the dispatcher reports failure.

`--canary` replaces every command with `false`, and the guard runs *before* that
substitution — so `--canary` proved the subprocess dispatcher reports failure and
proved nothing at all about the guard, while the README claimed it proved the
dispatcher "cannot fail open". A gate whose guard is not applied is a gate
pointed at production, and the flag that was supposed to catch that could not.

`--canary-guard` plants a DSN naming the maintenance database in every gate's
effective environment and requires the refusal. The plant goes in at the gate
level, not the project level, because a gate that overrides `DATABASE_URL` is
exactly the case the guard exists for.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.config import Gate, Project
from llocal_ci.registry import decide
from llocal_ci.runner import CANARY_DSN, canary_guard


def _project(*gates: Gate) -> Project:
    return Project(project="demo", gates=gates)


def test_the_guard_refusal_is_reported_as_a_pass():
    """The canary asks "does the guard refuse". A refusal is the pass."""
    project = _project(Gate(name="g", run="pytest", tier="fast"))
    results = canary_guard(project, decide(project.gates, probe=lambda _: True))
    assert [r.status for r in results] == ["PASS"]


def test_a_gate_that_overrides_the_dsn_is_canaried_too():
    """The override path is precisely the one the guard exists for, and it is
    the path a project-level plant would leave untested."""
    project = _project(
        Gate(
            name="g",
            run="pytest",
            tier="fast",
            env={"DATABASE_URL": "postgresql://u:p@localhost/scratch_test"},
        )
    )
    results = canary_guard(project, decide(project.gates, probe=lambda _: True))
    assert results[0].status == "PASS"


def test_the_planted_dsn_is_the_unconditionally_protected_one():
    """`ALWAYS_PROTECTED` rather than the project's denylist: a project that
    narrows `CI_PROTECTED_DATABASES` must not be able to make the canary pass
    by accident."""
    assert CANARY_DSN.rsplit("/", 1)[-1] == "postgres"


def test_every_gate_is_canaried_not_just_the_first():
    project = _project(
        Gate(name="a", run="pytest", tier="fast"),
        Gate(name="b", run="pytest", tier="fast"),
        Gate(name="c", run="pytest", tier="fast"),
    )
    results = canary_guard(project, decide(project.gates, probe=lambda _: True))
    assert [r.name for r in results] == ["a", "b", "c"]


def test_a_bypassed_guard_is_a_failure(tmp_path, monkeypatch):
    """The canary's own canary: with the guard neutered, it must fail. A canary
    that cannot fail is a green light with no bulb in it.

    Canary: patch `runner.guard_dsn` to return its input unchanged and this
    test's assertion is what the *other* tests would be missing.
    """
    from llocal_ci import runner

    project = _project(Gate(name="g", run="pytest", tier="fast"))
    decisions = decide(project.gates, probe=lambda _: True)

    monkeypatch.setattr(runner, "guard_dsn", lambda var, value, **kw: value)
    results = runner.canary_guard(project, decisions)
    assert results[0].status == "FAIL"
    assert "did NOT refuse" in results[0].detail


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def test_canary_guard_exits_zero_when_the_guard_refuses(tmp_path):
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 5\n[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--canary-guard"]) == 0


def test_canary_guard_reports_the_failure_through_the_exit_code(tmp_path, capsys, monkeypatch):
    from llocal_ci import runner
    from llocal_ci.cli import main

    monkeypatch.setattr(runner, "guard_dsn", lambda var, value, **kw: value)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 5\n[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--canary-guard"]) == 1
    assert "did NOT refuse" in capsys.readouterr().out
