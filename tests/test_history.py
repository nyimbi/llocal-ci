"""History, classification, and the falsification ledger.

The two rules under test are the tool's own philosophy applied to failures: a
failure is NEW unless its signature was seen before, and a gate with no proof is
UNPROVEN rather than assumed fine.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.config import Gate
from llocal_ci.history import (
    GateHistory,
    load,
    propose_dependencies,
    score,
    seen_before,
    signature,
    slow_gates,
)
from llocal_ci.ledger import Proof, declaration_hash, latest, record, unproven


def _manifest(run_dir: Path, run_id: str, gates: list[dict], when: str = "2026-01-01T00:00:00Z"):
    d = run_dir / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(
        json.dumps({"run_id": run_id, "started": when, "finished": when, "gates": gates})
    )


# ── signatures ──────────────────────────────────────────────────────────────


def test_a_timestamp_does_not_make_a_failure_new():
    """The same defect must hash the same across runs.

    Canary: remove the `_NOISE` substitutions and these two differ.
    """
    a = signature("FAILED test_x at 2026-01-01T10:00:00Z in /tmp/abc123/test_x.py:42 (0.123s)")
    b = signature("FAILED test_x at 2026-02-02T11:30:00Z in /tmp/def456/test_x.py:99 (4.567s)")
    assert a == b


def test_a_different_failure_hashes_differently():
    assert signature("KeyError: 'collapses'") != signature("AssertionError: 3 != 4")


# ── classification ──────────────────────────────────────────────────────────


def test_a_first_failure_is_new_and_a_repeat_is_known(tmp_path):
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "FAIL", "detail": "exit 3", "log": "x"}])
    assert seen_before(run_dir, "g", "exit 3 x") is True
    assert seen_before(run_dir, "g", "exit 9 different") is False


def test_the_run_being_classified_is_not_its_own_precedent(tmp_path):
    """Otherwise every failure is KNOWN and the classification says nothing."""
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "FAIL", "detail": "exit 3", "log": "x"}])
    assert seen_before(run_dir, "g", "exit 3 x", exclude_run="r1") is False


# ── health ──────────────────────────────────────────────────────────────────


def test_health_separates_flaky_from_healthy(tmp_path):
    run_dir = tmp_path / "runs"
    for i in range(10):
        status = "FAIL" if i in (0, 1) else "PASS"
        _manifest(run_dir, f"r{i}", [{"name": "g", "status": status, "seconds": 1.0}])
    gate = load(run_dir)["g"]
    assert gate.pass_rate == 0.8
    assert gate.health() == "flaky"


def test_a_gate_that_never_passed_is_not_called_healthy(tmp_path):
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "FAIL", "detail": "x"}])
    assert load(run_dir)["g"].health() == "always-fails"


def test_a_percentile_needs_samples_to_mean_anything(tmp_path):
    """A p95 from three runs is not a percentile.

    Using it to set a timeout would make the timeout fire on ordinary variance,
    which is how a timeout gets disabled rather than tuned.
    """
    run_dir = tmp_path / "runs"
    for i in range(3):
        _manifest(run_dir, f"r{i}", [{"name": "g", "status": "PASS", "seconds": 1.0 + i}])
    assert load(run_dir)["g"].p95_seconds == 0.0


def test_a_duration_regression_is_detected(tmp_path):
    run_dir = tmp_path / "runs"
    for i in range(9):
        _manifest(run_dir, f"r{i}", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    _manifest(run_dir, "r9", [{"name": "g", "status": "PASS", "seconds": 6.0}])
    slow = slow_gates(run_dir)
    assert "g" in slow and slow["g"]["factor"] > 2


def test_history_survives_a_corrupt_manifest(tmp_path):
    """A truncated write must not take the reader down."""
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "good", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    bad = run_dir / "bad"
    bad.mkdir()
    (bad / "manifest.json").write_text("{not json")
    assert load(run_dir)["g"].runs == 1


# ── the ledger ──────────────────────────────────────────────────────────────


def test_a_proof_is_invalidated_when_the_declaration_changes(tmp_path):
    """A gate proven in March and rewritten in June is unproven again.

    Canary: compare nothing but the gate name in `unproven` and this fails.
    """
    run_dir = tmp_path / "runs"
    gate = Gate(name="g", run="ruff check .", tier="fast", falsify={"file": "f.py"})
    record(
        run_dir,
        [Proof("g", declaration_hash(gate), True, "2026-03-01T00:00:00Z", "ok")],
    )
    assert unproven((gate,), run_dir) == []

    changed = Gate(name="g", run="ruff check libs/", tier="fast", falsify={"file": "f.py"})
    assert unproven((changed,), run_dir) == ["g"]


def test_a_gate_with_no_falsify_is_unproven(tmp_path):
    gate = Gate(name="g", run="true", tier="fast")
    assert unproven((gate,), tmp_path) == ["g"]


def test_a_failed_proof_does_not_count(tmp_path):
    run_dir = tmp_path / "runs"
    gate = Gate(name="g", run="true", tier="fast", falsify={"file": "f.py"})
    record(run_dir, [Proof("g", declaration_hash(gate), False, "now", "stayed green")])
    assert unproven((gate,), run_dir) == ["g"]


def test_a_truncated_ledger_line_does_not_break_the_reader(tmp_path):
    run_dir = tmp_path / "runs"
    gate = Gate(name="g", run="true", tier="fast", falsify={"file": "f.py"})
    record(run_dir, [Proof("g", declaration_hash(gate), True, "now", "ok")])
    with (run_dir / "falsify.jsonl").open("a") as handle:
        handle.write('{"gate": "h", "prove')  # a killed write
    assert "g" in latest(run_dir)
    assert unproven((gate,), run_dir) == []


def test_the_ledger_is_append_only(tmp_path):
    """It only ever grows, so a later run cannot erase an earlier proof."""
    run_dir = tmp_path / "runs"
    gate = Gate(name="g", run="true", tier="fast", falsify={"file": "f.py"})
    record(run_dir, [Proof("g", declaration_hash(gate), True, "t1", "ok")])
    record(run_dir, [Proof("g", declaration_hash(gate), False, "t2", "regressed")])
    lines = (run_dir / "falsify.jsonl").read_text().strip().splitlines()
    assert len(lines) == 2
    assert latest(run_dir)["g"].proven is False


def test_the_latest_sample_is_the_latest_by_time_not_by_name(tmp_path):
    """A reader that depends on an unstated coincidence between a directory
    name and a time is one refactor from being silently wrong.

    `slow_gates` reads `durations[-1]` as "the latest", so the manifest order
    has to come from the manifest's own clock. Sorted by path, a run directory
    named anything but a timestamp makes the regression check read the wrong
    sample — measurably, for a seeded history.
    """
    run_dir = tmp_path / "runs"
    for i in range(9):
        _manifest(
            run_dir, f"aaa{i}", [{"name": "g", "status": "PASS", "seconds": 0.05}],
            when=f"2026-01-0{i + 1}T00:00:00Z",
        )
    # Named to sort *before* the seeds, but stamped after them.
    _manifest(
        run_dir, "zzz", [{"name": "g", "status": "PASS", "seconds": 0.5}],
        when="2026-02-01T00:00:00Z",
    )
    assert load(run_dir)["g"].durations[-1] == 0.5
    assert "g" in slow_gates(run_dir)


def test_a_manifest_with_no_clock_sorts_as_oldest(tmp_path):
    """Unknown age is not recent, so it must not become the baseline."""
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "stamped", [{"name": "g", "status": "PASS", "seconds": 1.0}],
              when="2026-05-01T00:00:00Z")
    d = run_dir / "undated"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(
        json.dumps({"run_id": "undated", "gates": [{"name": "g", "status": "PASS", "seconds": 9.0}]})
    )
    assert load(run_dir)["g"].durations == [9.0, 1.0]


# ── D26: the score ──────────────────────────────────────────────────────────


def _gate(run: str = "uv run pytest -q", **kw) -> Gate:
    return Gate(name="g", run=run, tier="fast", **kw)


def _hist(**kw) -> GateHistory:
    return GateHistory(name="g", **kw)


def test_a_gate_that_passed_every_time_with_no_proof_is_suspect():
    """The finding D26 exists for. Passing 40 times is equally consistent with a
    gate that checks nothing, and only a watched failure separates them."""
    a = score(_gate(), _hist(passes=40, runs=40), proven=False)
    assert a.score < 70
    assert any("no falsification proof" in r for r in a.reasons)
    assert len(a.reasons) == 1, "one finding, listed once"


def test_a_proof_clears_the_never_failed_finding():
    a = score(_gate(), _hist(passes=40, runs=40), proven=True)
    assert a.score == 100 and a.verdict == "trusted"


def test_a_failing_gate_is_not_penalised_for_failing():
    """A gate that fails is a working gate with a broken tree. Ranking it below
    a gate that checks nothing inverts the whole point of the score."""
    broken = score(_gate(), _hist(passes=1, failures=19, runs=20), proven=True)
    hollow = score(_gate(run="true"), _hist(passes=20, runs=20), proven=True)
    assert broken.score > hollow.score
    assert hollow.verdict == "hollow"


def test_a_placeholder_command_scores_low():
    a = score(_gate(run="true"), _hist(passes=5, runs=5), proven=True)
    assert a.verdict == "hollow"
    assert any("placeholder" in r for r in a.reasons)


def test_a_flaky_gate_is_flagged_as_noise():
    a = score(_gate(), _hist(passes=8, flakes=2, runs=10), proven=True)
    assert any("flake" in r for r in a.reasons)


def test_a_single_flake_in_three_runs_is_not_a_finding():
    """One flake out of three is a small sample, and a score that fires on it
    teaches the operator to ignore the score."""
    a = score(_gate(), _hist(passes=2, flakes=1, runs=3), proven=True)
    assert not any("flake" in r for r in a.reasons)


def test_a_gate_never_observed_has_no_evidence_either_way():
    a = score(_gate(), _hist(runs=30, cached=30), proven=False)
    assert a.score <= 60
    assert any("never observed" in r for r in a.reasons)


def test_a_gate_with_no_history_at_all_is_never_observed():
    a = score(_gate(), None, proven=False)
    assert any("never observed" in r for r in a.reasons)


def test_cached_results_do_not_enter_the_denominator(tmp_path):
    """A gate cached 400 times and run twice has two samples. A "has not failed
    in 402 runs" suspicion built on cached results is built on nothing — and the
    converse, treating cache hits as exercise, is how a gate looks healthy in
    proportion to how little it ran."""
    run_dir = tmp_path / "runs"
    for i in range(10):
        _manifest(run_dir, f"c{i}", [{"name": "g", "status": "CACHED", "seconds": 1.0}])
    _manifest(run_dir, "p1", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    gate = load(run_dir)["g"]
    assert gate.cached == 10 and gate.observed == 1 and gate.runs == 11
    assert "no falsification proof" not in " ".join(
        r for r in score(_gate(), gate, proven=False).reasons
    ), "the never-failed finding must not fire on a single observation"


def test_a_flaky_manifest_counts_as_a_flake_not_a_skip(tmp_path):
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "FLAKY", "seconds": 1.0}])
    gate = load(run_dir)["g"]
    assert gate.flakes == 1 and gate.skips == 0 and gate.observed == 1


def test_a_quarantined_failure_counts_as_both(tmp_path):
    """`did it fail` and `was it excused` are different questions, and the
    manifest entry answers both. Collapsing them loses whichever the reader
    needed."""
    run_dir = tmp_path / "runs"
    _manifest(
        run_dir, "r1",
        [{"name": "g", "status": "FAIL", "detail": "exit 1", "quarantined_until": "2026-12-01"}],
    )
    gate = load(run_dir)["g"]
    assert gate.failures == 1 and gate.quarantined == 1


# ── D28: dependency proposals ───────────────────────────────────────────────


def test_an_edge_is_proposed_when_one_failure_implies_the_other(tmp_path):
    """8 runs: `a` fails in 7, `b` in 6, `c` in 5, each set a subset of the last.
    Every subset relation with a strictly larger superset is an edge."""
    run_dir = tmp_path / "runs"
    for i in range(8):
        _manifest(run_dir, f"r{i}", [
            {"name": "a", "status": "FAIL" if i < 7 else "PASS"},
            {"name": "b", "status": "FAIL" if i < 6 else "PASS"},
            {"name": "c", "status": "FAIL" if i < 5 else "PASS"},
        ])
    edges = {(e.gate, e.depends_on) for e in propose_dependencies(run_dir)}
    assert edges == {("c", "a"), ("c", "b"), ("b", "a")}


def test_a_gate_that_fails_alone_is_not_given_an_edge(tmp_path):
    """`depends_on` means "do not run me unless it passed". A gate that fails on
    its own has no such dependency, and proposing one would serialise the suite
    behind a gate that has nothing to do with it."""
    run_dir = tmp_path / "runs"
    for i in range(10):
        _manifest(run_dir, f"r{i}", [
            {"name": "a", "status": "FAIL" if i < 5 else "PASS"},
            {"name": "b", "status": "FAIL" if i >= 5 else "PASS"},
        ])
    assert propose_dependencies(run_dir) == []


def test_the_direction_is_decided_by_the_asymmetry(tmp_path):
    """Both failed in exactly the same runs: the data cannot say which way the
    edge goes, and an edge chosen arbitrarily is a coin flip presented as an
    inference."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        status = "FAIL" if i < 5 else "PASS"
        _manifest(run_dir, f"r{i}", [{"name": "a", "status": status}, {"name": "b", "status": status}])
    assert propose_dependencies(run_dir) == []


def test_four_coincidental_failures_are_not_enough(tmp_path):
    """A suggestion made on four runs is one the operator learns to ignore,
    which costs the true ones too."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _manifest(run_dir, f"r{i}", [
            {"name": "a", "status": "FAIL" if i < 6 else "PASS"},
            {"name": "b", "status": "FAIL" if i < 4 else "PASS"},
        ])
    assert propose_dependencies(run_dir) == []


def test_the_evidence_is_stated_with_the_edge(tmp_path):
    """Correlation over a handful of runs is not causation, and the count is
    what lets the operator judge the claim rather than accept it."""
    run_dir = tmp_path / "runs"
    for i in range(8):
        _manifest(run_dir, f"r{i}", [
            {"name": "a", "status": "FAIL" if i < 7 else "PASS"},
            {"name": "b", "status": "FAIL" if i < 5 else "PASS"},
        ])
    edge = propose_dependencies(run_dir)[0]
    assert edge.gate == "b" and edge.depends_on == "a"
    assert edge.support == 5 and edge.total == 7
    assert "5 runs" in edge.reason and "7 runs" in edge.reason


def test_no_history_proposes_nothing(tmp_path):
    assert propose_dependencies(tmp_path / "absent") == []
