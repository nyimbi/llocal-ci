"""History, classification, and the falsification ledger.

The two rules under test are the tool's own philosophy applied to failures: a
failure is NEW unless its signature was seen before, and a gate with no proof is
UNPROVEN rather than assumed fine.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.config import Gate
from llocal_ci.history import load, seen_before, signature, slow_gates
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
