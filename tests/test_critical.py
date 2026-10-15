"""Critical-path reporting: which gate determined the duration, and why.

A duration alone cannot answer this. Three gates of 10s are 30s serially and 10s
in parallel with identical per-gate durations, so tuning by "slowest gate"
optimises the wrong thing whenever the answer is the schedule. What separates
them is the interval each gate occupied.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from llocal_ci.critical import analyze, render
from llocal_ci.runner import Result


def _r(name: str, offset: float, seconds: float, status: str = "PASS") -> Result:
    return Result(name, status, seconds, start_offset=offset)


# ── the two numbers that are not the same number ────────────────────────────


def test_serial_is_the_sum_and_busy_is_the_union():
    """Conflating them made the speedup read 1.0x for every run, including a
    three-way parallel one — the union *is* the wall clock when saturated."""
    report = analyze([_r("a", 0.0, 1.0), _r("b", 0.0, 1.0), _r("c", 0.0, 1.0)], wall=1.0)
    assert report.serial == 3.0
    assert report.busy == 1.0
    assert report.speedup == 3.0


def test_a_sequential_run_has_no_speedup():
    report = analyze([_r("a", 0.0, 1.0), _r("b", 1.0, 1.0)], wall=2.0)
    assert report.serial == 2.0
    assert report.speedup == 1.0


def test_partial_overlap_is_measured_not_assumed():
    report = analyze([_r("a", 0.0, 2.0), _r("b", 1.0, 2.0)], wall=3.0)
    assert report.busy == 3.0  # [0,2) and [1,3) cover 3s
    assert report.serial == 4.0
    assert report.unattributed == 0.0


# ── the critical path ───────────────────────────────────────────────────────


def test_the_longest_chain_is_the_path():
    report = analyze([_r("a", 0.0, 3.0), _r("b", 3.0, 1.0), _r("c", 3.0, 0.5)], wall=4.0)
    assert report.path == ("a", "b")
    assert report.path_seconds == 4.0


def test_a_parallel_wave_is_not_a_chain():
    """Three gates at the same offset did not run one after another."""
    report = analyze([_r("a", 0.0, 1.0), _r("b", 0.0, 1.0), _r("c", 0.0, 1.0)], wall=1.0)
    assert len(report.path) == 1


def test_overlap_is_reported_per_gate():
    report = analyze([_r("a", 0.0, 2.0), _r("b", 0.0, 2.0), _r("c", 2.0, 1.0)], wall=3.0)
    assert set(report.overlapped) == {"a", "b"}


# ── the unattributed time ───────────────────────────────────────────────────


def test_time_outside_any_gate_is_reported():
    """It is the runner's own cost, and a report that omits it attributes the
    runner's overhead to the gates."""
    report = analyze([_r("a", 0.0, 1.0)], wall=5.0)
    assert report.unattributed == 4.0


def test_a_sequential_run_does_not_print_a_speedup_line():
    """Its critical path is its sum, which the pass line already implies."""
    assert "x," not in render(analyze([_r("a", 0.0, 1.0), _r("b", 1.0, 1.0)], wall=2.0))


def test_nothing_to_say_when_no_gate_took_time():
    assert render(analyze([], wall=0.0)) == ""


# ── end to end ──────────────────────────────────────────────────────────────


def _manifest(tmp_path: Path, jobs: int) -> dict:
    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "ci.toml").write_text(
        'project = "d"\nschema_version = 4\n'
        + "".join(f'[[gates]]\nname = "{n}"\nrun = "sleep 0.3"\ntier = "fast"\n' for n in "abc"),
        encoding="utf-8",
    )
    run_dir = tmp_path / f"r{jobs}"
    main(
        [
            "--config",
            str(tmp_path / "ci.toml"),
            "--trust",
            "--run-dir",
            str(run_dir),
            "--jobs",
            str(jobs),
        ]
    )
    path = sorted(run_dir.glob("*/manifest.json"))[-1]
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_manifest_records_where_each_gate_started(tmp_path):
    """Without the offset a parallel run and a serial one are indistinguishable
    from their durations alone."""
    manifest = _manifest(tmp_path, jobs=1)
    offsets = [g["start_offset"] for g in manifest["gates"]]
    assert offsets == sorted(offsets)
    # Not `== 0.0`: the offset is measured from the run's own clock, so the
    # first gate lands a fraction of a millisecond in. Asserting exact equality
    # here was a flaky test, not a finding.
    assert offsets[0] < 0.05


def test_parallel_gates_share_a_start_offset(tmp_path):
    manifest = _manifest(tmp_path, jobs=3)
    offsets = [g["start_offset"] for g in manifest["gates"]]
    assert max(offsets) < 0.2, f"gates did not overlap: {offsets}"


# ── the slow-gate warning and the timeout projection ────────────────────────


def test_a_gate_near_its_timeout_is_flagged(tmp_path, capsys):
    """F46: a gate already at 90% of its bound is one about to start failing
    for a reason unrelated to the change under test."""
    from llocal_ci.config import Gate
    from llocal_ci.runner import Result, Run, _warn_slow

    gates = (Gate(name="g", run="true", tier="fast", timeout=1.0),)
    run = Run(results=[Result("g", "PASS", 0.9)], elapsed=0.9)
    _warn_slow(tmp_path, run, gates)
    assert "90% of its 1s timeout" in capsys.readouterr().out


def test_a_gate_far_from_its_timeout_is_not_flagged(tmp_path, capsys):
    from llocal_ci.config import Gate
    from llocal_ci.runner import Result, Run, _warn_slow

    gates = (Gate(name="g", run="true", tier="fast", timeout=100.0),)
    run = Run(results=[Result("g", "PASS", 1.0)], elapsed=1.0)
    _warn_slow(tmp_path, run, gates)
    assert "timeout" not in capsys.readouterr().out


def test_a_fractional_timeout_is_not_rounded_into_a_lie(tmp_path, capsys):
    """`:.0f` renders a 0.6s timeout as "1s", misstating the very number the
    operator is being asked to change."""
    from llocal_ci.config import Gate
    from llocal_ci.runner import Result, Run, _warn_slow

    gates = (Gate(name="g", run="true", tier="fast", timeout=0.6),)
    run = Run(results=[Result("g", "PASS", 0.5)], elapsed=0.5)
    _warn_slow(tmp_path, run, gates)
    out = capsys.readouterr().out
    assert "0.6s timeout" in out
    assert "1s timeout" not in out


# ── a cached result is not an interval this run observed ────────────────────


def test_cached_results_are_not_reported_as_overlapping():
    """A CACHED result carries the *earlier* run's duration with a
    `start_offset` of 0.0. Admitting it made every cached gate trivially
    overlap every other, so a run that verified nothing printed "N gates
    overlapped" and a critical path — a report of work that did not happen."""
    from llocal_ci.critical import analyze, render
    from llocal_ci.runner import Result

    cached = [
        Result("a", "CACHED", 0.6, start_offset=0.0),
        Result("b", "CACHED", 0.6, start_offset=0.0),
    ]
    report = analyze(cached, wall=0.0)
    assert report.serial == 0.0
    assert report.overlapped == ()
    assert report.path == ()
    assert render(report) == "", "a run that did nothing has nothing to report"


def test_a_cached_gate_is_not_on_the_critical_path_of_a_real_one():
    from llocal_ci.critical import analyze, render
    from llocal_ci.runner import Result

    results = [
        Result("real", "PASS", 2.0, start_offset=0.1),
        Result("cached", "CACHED", 5.0, start_offset=0.0),
    ]
    report = analyze(results, wall=2.1)
    assert report.serial == 2.0, "the cached gate's 5.0s was a previous run"
    assert report.path == ("real",)
    assert "cached" not in render(report)
