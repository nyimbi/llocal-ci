"""The scheduler must be faster without changing what it reports.

The load-bearing test is `test_sequential_and_parallel_agree`: parallel
execution turns a deterministic tool into a concurrent one, and the only
evidence that the concurrency is correct is that a parallel run and a
sequential run of the same registry produce byte-identical per-gate results.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, Project, load
from llocal_ci.registry import decide
from llocal_ci.runner import run_gates
from llocal_ci.schedule import schedule


def _project(tmp_path: Path, gates: tuple[Gate, ...]) -> Project:
    (tmp_path / "ci.toml").write_text("")
    return Project(project="demo", gates=gates, source=tmp_path / "ci.toml")


def _decisions(gates: tuple[Gate, ...]):
    return decide(gates, probe=lambda _: True)


# ── ordering ────────────────────────────────────────────────────────────────


def test_a_dependency_runs_before_its_dependent(tmp_path):
    """The dependent reads a file the dependency writes; the order is the test."""
    dep = Gate(name="prepare", run="echo ready > prepared.txt", tier="fast")
    use = Gate(
        name="consume",
        run="test -f prepared.txt",
        tier="fast",
        depends_on=("prepare",),
    )
    project = _project(tmp_path, (use, dep))  # declared out of order on purpose
    run = run_gates(
        project,
        _decisions((use, dep)),
        run_dir=tmp_path / "runs",
        jobs=4,
    )
    assert run.exit_code() == 0, [r.detail for r in run.failed]


def test_results_keep_declaration_order_however_they_execute(tmp_path):
    """A parallel run's report must not reorder itself.

    Canary: sort `outcome.results` by completion instead of appending in wave
    order and this fails.
    """
    gates = tuple(Gate(name=f"g{i}", run=f"sleep 0.{9 - i}", tier="fast") for i in range(5))
    project = _project(tmp_path, gates)
    sequential = run_gates(project, _decisions(gates), run_dir=tmp_path / "seq")
    parallel = run_gates(project, _decisions(gates), run_dir=tmp_path / "par", jobs=5)
    assert [r.name for r in sequential.results] == [f"g{i}" for i in range(5)]
    assert [r.name for r in parallel.results] == [f"g{i}" for i in range(5)]


def test_sequential_and_parallel_agree(tmp_path):
    """The equivalence is the safety argument for the whole phase.

    Same registry, same tree, one run at `--jobs 1` and one at `--jobs 4`; the
    per-gate verdicts must be identical. A difference here is a real
    concurrency bug, not a flaky test.
    """
    gates = (
        Gate(name="a", run="true", tier="fast"),
        Gate(name="b", run="exit 3", tier="fast"),
        Gate(name="c", run="true", tier="fast", depends_on=("a",)),
        Gate(name="d", run="true", tier="fast"),
    )
    project = _project(tmp_path, gates)
    seq = run_gates(project, _decisions(gates), run_dir=tmp_path / "seq")
    par = run_gates(project, _decisions(gates), run_dir=tmp_path / "par", jobs=4)
    assert [(r.name, r.status) for r in seq.results] == [(r.name, r.status) for r in par.results]
    assert seq.exit_code() == par.exit_code() == 1


# ── resource leases ─────────────────────────────────────────────────────────


def test_two_gates_sharing_a_lease_never_overlap(tmp_path):
    """The condition under which parallelism is correct rather than lucky.

    Each gate writes a lock file, sleeps, then asserts the other's lock is
    absent. Without the lease they overlap and at least one fails.
    Canary: make `_split_by_resource` ignore `resource` and this fails.
    """
    body = (
        "if [ -f {other} ]; then echo overlap; exit 1; fi; "
        "touch {mine}; sleep 0.6; "
        "if [ -f {other} ]; then echo overlap; exit 1; fi; rm -f {mine}"
    )
    one = Gate(
        name="one",
        run=body.format(mine="one.lock", other="two.lock"),
        tier="fast",
        resource="db:scratch",
    )
    two = Gate(
        name="two",
        run=body.format(mine="two.lock", other="one.lock"),
        tier="fast",
        resource="db:scratch",
    )
    project = _project(tmp_path, (one, two))
    run = run_gates(project, _decisions((one, two)), run_dir=tmp_path / "runs", jobs=8)
    assert run.exit_code() == 0, [r.detail for r in run.failed]


def test_gates_with_distinct_leases_run_together(tmp_path):
    """Distinct resources must still parallelise, or the leases cost the speed
    they exist to make safe.

    Measured as a ratio against the same gates run one at a time, not against a
    fixed number of seconds. An absolute bound is a claim about the machine and
    its load as much as about the scheduler: this test asserted `< 1.1` for
    three 0.4 s sleeps and failed at 1.69 s on a loaded box while the log showed
    all three gates printing `RUN` before any `PASS` — they *had* run together,
    and the assertion was reading the machine's contention as the scheduler's
    behaviour. A gate that fails for reasons its operator cannot act on is a
    gate people learn to ignore. The sequential pass is the control: same tree,
    same gates, same load, one worker.
    """
    gates = tuple(
        Gate(name=f"g{i}", run="sleep 0.4", tier="fast", resource=f"db:r{i}") for i in range(3)
    )
    project = _project(tmp_path, gates)

    started = time.monotonic()
    run_gates(project, _decisions(gates), run_dir=tmp_path / "seq", jobs=1)
    sequential = time.monotonic() - started

    started = time.monotonic()
    run_gates(project, _decisions(gates), run_dir=tmp_path / "par", jobs=3)
    parallel = time.monotonic() - started

    assert parallel < sequential * 0.75, (
        f"distinct leases did not run concurrently: seq {sequential:.2f}s vs par {parallel:.2f}s"
    )


# ── the speed claim ─────────────────────────────────────────────────────────


def test_parallel_is_faster_than_sequential(tmp_path):
    """The claim the phase exists for, measured rather than asserted."""
    gates = tuple(Gate(name=f"g{i}", run="sleep 0.5", tier="fast") for i in range(4))
    project = _project(tmp_path, gates)

    started = time.monotonic()
    run_gates(project, _decisions(gates), run_dir=tmp_path / "seq")
    sequential = time.monotonic() - started

    started = time.monotonic()
    run_gates(project, _decisions(gates), run_dir=tmp_path / "par", jobs=4)
    parallel = time.monotonic() - started

    assert parallel < sequential * 0.6, f"seq {sequential:.2f}s vs par {parallel:.2f}s"


def test_jobs_one_stays_sequential(tmp_path):
    gates = tuple(Gate(name=f"g{i}", run="sleep 0.3", tier="fast") for i in range(3))
    project = _project(tmp_path, gates)
    started = time.monotonic()
    run_gates(project, _decisions(gates), run_dir=tmp_path / "runs", jobs=1)
    assert time.monotonic() - started > 0.85


# ── config refusals ─────────────────────────────────────────────────────────


def test_refuses_a_cycle_before_the_scheduler_sees_it(tmp_path):
    (tmp_path / "ci.toml").write_text(
        'project = "x"\n[[gates]]\nname = "a"\nrun = "true"\ndepends_on = ["b"]\n'
        '[[gates]]\nname = "b"\nrun = "true"\ndepends_on = ["a"]\n'
    )
    with pytest.raises(ConfigError):
        load(tmp_path / "ci.toml")


def test_schedule_groups_independent_gates_into_one_wave():
    a = Gate(name="a", run="true", tier="fast")
    b = Gate(name="b", run="true", tier="fast")
    c = Gate(name="c", run="true", tier="fast", depends_on=("a",))
    waves = schedule(_decisions((a, b, c)), jobs=4)
    names = [[d.gate.name for d in wave] for wave in waves]
    assert names[0] == ["a", "b"]
    assert names[1] == ["c"]


# ── P2-G1: affected propagation ─────────────────────────────────────────────


def test_with_dependents_adds_the_transitive_closure():
    from llocal_ci.schedule import with_dependents

    a = Gate(name="a", run="true", tier="fast")
    b = Gate(name="b", run="true", tier="fast", depends_on=("a",))
    c = Gate(name="c", run="true", tier="fast", depends_on=("b",))
    d = Gate(name="d", run="true", tier="fast")  # independent
    result = with_dependents((a, b, c, d), (a,))
    assert {g.name for g in result} == {"a", "b", "c"}
    # Declaration order preserved.
    assert [g.name for g in result] == ["a", "b", "c"]


def test_with_dependents_is_idempotent_and_cycle_safe():
    from llocal_ci.schedule import with_dependents

    a = Gate(name="a", run="true", tier="fast", depends_on=("b",))
    b = Gate(name="b", run="true", tier="fast", depends_on=("a",))
    first = with_dependents((a, b), (a,))
    assert {g.name for g in first} == {"a", "b"}
    assert with_dependents((a, b), first) == first
