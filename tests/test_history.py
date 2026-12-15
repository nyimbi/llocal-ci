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
    MIN_PREDICTION_SUPPORT,
    GateHistory,
    _manifests,
    clusters,
    load,
    predict_failures,
    prediction_report,
    propose_dependencies,
    recorded_runs,
    score,
    seen_before,
    signature,
    slow_gates,
)
from llocal_ci.ledger import Proof, declaration_hash, latest, record, unproven


def _manifest(run_dir: Path, run_id: str, gates: list, when: str = "2026-01-01T00:00:00Z"):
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


def _failing(run_dir: Path, run_id: str, gate: str, detail: str, log_text: str) -> None:
    """A run whose gate failed, with a real log file beside its manifest.

    The `log` field is a path, and the signature reads the file — a manifest
    naming text that is not a path signs as the detail alone, which is a
    different thing from what the runner writes.
    """
    d = run_dir / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{gate}.log").write_text(log_text, encoding="utf-8")
    _manifest(
        run_dir,
        run_id,
        [{"name": gate, "status": "FAIL", "detail": detail, "log": str(d / f"{gate}.log")}],
    )


def test_a_first_failure_is_new_and_a_repeat_is_known(tmp_path):
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "g", "exit 3", "boom: the thing broke")
    assert seen_before(run_dir, "g", "exit 3 boom: the thing broke") is True
    assert seen_before(run_dir, "g", "exit 9 different") is False


def test_the_run_being_classified_is_not_its_own_precedent(tmp_path):
    """Otherwise every failure is KNOWN and the classification says nothing."""
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "g", "exit 3", "boom: the thing broke")
    assert seen_before(run_dir, "g", "exit 3 boom: the thing broke", exclude_run="r1") is False


def test_the_log_path_is_not_what_a_failure_is_signed_by(tmp_path):
    """The defect: `log` is a path under a run dir unique by construction.

    Signing the path made every failure unique, so `[KNOWN]` could never print
    and `--clusters` reported one cause per run. Two paths with the same
    content must produce the same signed text.

    Compared through `failure_text`, not through `signature` or `clusters`:
    `_NOISE` normalises anything under `tmp`/`private/var` wholesale, and
    `tmp_path` is under `private/var`, so a path-shaped signature collapses
    to `<n>` in this fixture and the defect hides. The real history is under
    `~/.ci-runs` and does not normalise — that is where it was found.
    """
    from llocal_ci.history import failure_text

    a, b = tmp_path / "a.log", tmp_path / "b.log"
    a.write_text("E501 line too long", encoding="utf-8")
    b.write_text("E501 line too long", encoding="utf-8")
    assert failure_text("exit 1", a) == failure_text("exit 1", b)
    assert str(a) not in failure_text("exit 1", a)

    c = tmp_path / "c.log"
    c.write_text("F401 imported but unused", encoding="utf-8")
    assert failure_text("exit 1", a) != failure_text("exit 1", c)


def test_two_different_logs_in_two_runs_are_two_clusters(tmp_path):
    """The control: dropping the path must not merge different failures.

    `detail` is only `exit 1` for a gate that failed by exiting, so the log
    content is the whole of the signal. If the signature ignored the path and
    read nothing in its place, these would collapse into one cause.
    """
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "lint", "exit 1", "E501 line too long")
    _failing(run_dir, "r2", "lint", "exit 1", "F401 imported but unused")
    found = clusters(run_dir)
    assert len(found) == 2, found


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


def test_history_survives_a_manifest_that_is_not_an_object(tmp_path):
    """A manifest that parses is not a manifest that is an object.

    `test_history_survives_a_corrupt_manifest` above covers the line that does
    not parse. `[1, 2, 3]` and `"a string"` do parse, and `_manifests` called
    `row.setdefault` on them unguarded — an `AttributeError` out of the central
    reader that `load`, `cost`, `metrics`, `blame`, `attest` and `requires` all
    sit on. At the CLI it was a traceback and exit **1**, the tool's own code
    for "a gate failed, the tree is broken", from a stray file in the run
    directory.

    Canary: drop the `isinstance(row, dict)` guard and this raises.
    """
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "good", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    for name, body in (("list", "[1, 2, 3]"), ("string", '"a string"'), ("null", "null")):
        bad = run_dir / name
        bad.mkdir()
        (bad / "manifest.json").write_text(body)
    assert load(run_dir)["g"].runs == 1


def test_a_manifest_whose_stamp_is_not_a_string_does_not_break_the_order(tmp_path):
    """The fifth shape: the manifest is an object, and its own clock is not a string.

    A stamp is read at eight sites and *sorted* at two — `_manifests` orders the
    run history by it, `requires` picks the newest pinned run by it. A manifest
    recording `"started": 20260102` made the sort key `(int, str)` against a
    neighbour's `(str, str)` and raised `TypeError: '<' not supported between
    instances of 'int' and 'str'` out of `_manifests`, the reader behind `load`,
    `cost`, `metrics`, `blame`, `attest` and `requires`. `main` reports an
    escaping exception as exit **1**, the code for a broken tree.

    An unreadable stamp sorts first, which is the rule the caller already states
    — unknown age is not recent. Coercing it with `str()` would place the run by
    a timestamp it does not have.

    Canary: restore the bare `row.get("finished") or row.get("started")` in the
    sort key and this raises `TypeError`.
    """
    from llocal_ci.history import stamp_of

    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    _manifest(run_dir, "r2", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    # A number where the stamp goes, on the newer run, so the two keys differ in
    # type as well as in value — which is what makes the tuple comparison raise
    # rather than merely sort oddly.
    body = json.loads((run_dir / "r2" / "manifest.json").read_text())
    body["started"] = 20260102
    body["finished"] = None
    (run_dir / "r2" / "manifest.json").write_text(json.dumps(body))

    assert load(run_dir)["g"].runs == 2
    assert stamp_of({"started": 20260102}) == ""
    assert stamp_of({"started": "2026-01-01T00:00:00Z"}) == "2026-01-01T00:00:00Z"
    assert stamp_of({"started": "", "finished": "2026-01-02T00:00:00Z"}) == "2026-01-02T00:00:00Z"


def test_a_gate_entry_that_is_not_an_object_is_dropped(tmp_path):
    """The third shape: a `gates` list whose entries are not objects.

    Ten readers walk `manifest["gates"]` and call `.get` on each element, and a
    manifest is a file anything can write. `["a string", 42]` is legal JSON and
    every one of them raised `AttributeError` on it. They now share
    `history.gate_rows`, which keeps the entries that are mappings — a
    malformed entry is evidence that cannot be read, the same reading
    `_manifests` takes for a file it cannot parse.

    Canary: return `entries` unchecked and this raises.
    """
    from llocal_ci.history import gate_rows

    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "r1",
        ["a string", 42, None, {"name": "g", "status": "PASS", "seconds": 2.0}],
    )
    assert load(run_dir)["g"].runs == 1
    assert gate_rows({"gates": ["x", {"name": "g"}]}) == [{"name": "g"}]
    assert gate_rows({}) == []
    assert gate_rows({"gates": "not a list"}) == []


def test_a_gate_entry_whose_name_is_not_a_string_is_dropped(tmp_path):
    """The fourth shape, one layer in: the entry is an object and its `name` is not.

    `{"name": [1, 2]}` and `{"name": 42}` are objects, so `gate_rows` kept them,
    and the name is the entry's identity to every reader. `[1, 2]` raised
    `TypeError: unhashable type: 'list'` out of `load`'s `setdefault`; `42` is
    hashable, so it went in as a key and came back out as `sorted()`'s
    `'<' not supported between instances of 'str' and 'int'` in
    `propose_dependencies` and `clusters`. Both escape `main` as exit **1**, the
    code for a broken tree, for a stray field.

    Dropped, not stringified: `str(42)` would invent a gate named `"42"` and
    report history for a gate that was never declared, which is a worse answer
    than saying this entry could not be read.

    Canary: drop the name check in `gate_rows` and this raises `TypeError`.
    """
    from llocal_ci.history import gate_rows

    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "r1",
        [
            {"name": [1, 2], "status": "FAIL"},
            {"name": 42, "status": "FAIL"},
            {"name": None, "status": "FAIL"},
            {"name": "g", "status": "PASS", "seconds": 2.0},
        ],
    )
    assert list(load(run_dir)) == ["g"]
    assert propose_dependencies(run_dir) == []
    assert clusters(run_dir) == []
    assert gate_rows({"gates": [{"name": 1}]}) == []
    assert gate_rows({"gates": [{"name": ""}]}) == []
    assert gate_rows({"gates": [{"name": "g"}]}) == [{"name": "g"}]


def test_a_duration_that_cannot_be_read_is_an_absent_one(tmp_path):
    """A duration recorded as a string raised `ValueError` out of `load`.

    `load` is the reader behind `--history`, `--cost`, `--metrics` and
    `--timeouts`, and `main` reports an escaping exception as exit **1** — "a
    gate failed, the tree is broken" — for a stray field in a manifest. An
    unreadable duration is an absent one: a gate with no recorded time
    contributes nothing to a total, and is not reported as slow. Reading it as
    a real `0.0` would be the other answer, and it is wrong — `0.0` is a
    measurement and this is the absence of one.

    Canary: restore `float(entry["seconds"])` in `load` and this raises.
    """
    from llocal_ci.history import seconds_of

    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "r1",
        [
            {"name": "bad", "status": "PASS", "seconds": "not a number"},
            {"name": "also", "status": "PASS", "seconds": True},
            {"name": "good", "status": "PASS", "seconds": 2.5},
            {"name": "strnum", "status": "PASS", "seconds": "3.5"},
        ],
    )
    loaded = load(run_dir)
    assert loaded["bad"].durations == []
    assert loaded["also"].durations == []
    assert loaded["good"].durations == [2.5]
    assert loaded["strnum"].durations == [3.5], "a numeric string is readable"
    assert seconds_of({"seconds": "oops"}) is None
    assert seconds_of({}) is None
    assert seconds_of({"seconds": True}) is None, "a bool is not a duration"
    assert seconds_of({"seconds": 0.0}) == 0.0, "a real zero is a measurement"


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


def test_a_ledger_line_of_the_wrong_shape_does_not_break_the_reader(tmp_path):
    """A line that parses is not a line that is a proof.

    `latest` guarded `json.JSONDecodeError` and then subscripted `row["gate"]`
    unguarded, so a well-formed JSON object with no `gate` key raised
    `KeyError` — and `unproven` calls `latest` on the ordinary run path, from
    `runner._report_unproven`, with nothing catching it. The truncated line
    above is one of the two ways a row can be bad; this is the other, and it
    was the one left open.

    Canary: restore `out[row["gate"]]` and this raises.
    """
    run_dir = tmp_path / "runs"
    gate = Gate(name="g", run="true", tier="fast", falsify={"file": "f.py"})
    record(run_dir, [Proof("g", declaration_hash(gate), True, "now", "ok")])
    with (run_dir / "falsify.jsonl").open("a") as handle:
        handle.write("[1, 2, 3]\n")  # parses; is not a proof
        handle.write("{}\n")  # parses; names no gate
        handle.write('"a bare string"\n')
    assert "g" in latest(run_dir)
    assert unproven((gate,), run_dir) == []


def test_a_proof_written_as_a_string_is_not_a_proof(tmp_path):
    """`bool("false")` is `True`, so `"proven": "false"` read as a proof.

    The ledger's whole job is to say whether a gate was shown to fail, and this
    answered "yes" to the spelling that means "no" — a gate nobody ever watched
    fail, reported PROVEN. `record` always writes a real boolean, so this is a
    hand-edit or a foreign producer; either way the reader must not manufacture
    a proof out of a string it does not understand. An unreadable proof is an
    absent one, which is the reading the gate's own `unproven` already takes for
    a missing row.

    Canary: restore `bool(row.get("proven"))` and this fails.
    """
    run_dir = tmp_path / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    gate = Gate(name="g", run="true", tier="fast", falsify={"file": "f.py"})
    (run_dir / "falsify.jsonl").write_text(
        json.dumps(
            {
                "gate": "g",
                "declaration": declaration_hash(gate),
                "proven": "false",
                "when": "now",
                "detail": "hand-edited",
            }
        )
        + "\n"
    )
    assert latest(run_dir) == {}, "a string is not a proof"
    assert unproven((gate,), run_dir) == ["g"], "so the gate is unproven"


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
            run_dir,
            f"aaa{i}",
            [{"name": "g", "status": "PASS", "seconds": 0.05}],
            when=f"2026-01-0{i + 1}T00:00:00Z",
        )
    # Named to sort *before* the seeds, but stamped after them.
    _manifest(
        run_dir,
        "zzz",
        [{"name": "g", "status": "PASS", "seconds": 0.5}],
        when="2026-02-01T00:00:00Z",
    )
    assert load(run_dir)["g"].durations[-1] == 0.5
    assert "g" in slow_gates(run_dir)


def test_a_manifest_with_no_clock_sorts_as_oldest(tmp_path):
    """Unknown age is not recent, so it must not become the baseline."""
    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "stamped",
        [{"name": "g", "status": "PASS", "seconds": 1.0}],
        when="2026-05-01T00:00:00Z",
    )
    d = run_dir / "undated"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(
        json.dumps(
            {"run_id": "undated", "gates": [{"name": "g", "status": "PASS", "seconds": 9.0}]}
        )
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
    """The reason must not describe results that do not exist.

    `history is None` means no manifest records this gate; `not observed` means
    it has results and none of them executed. Both scored 45 and both said
    "every result was cached or skipped", so `--health` on a fresh run directory
    told every gate to look for cached results in an empty directory. The
    assertion here used to be `"never observed" in r`, which is true of both
    branches — a predicate that cannot distinguish the two cases is why the
    false half survived.
    """
    a = score(_gate(), None, proven=False)
    reason = " ".join(a.reasons)
    assert "never observed" in reason
    assert "no manifest" in reason
    assert "cached or skipped" not in reason


def test_a_gate_whose_results_all_skipped_says_so_instead():
    """The other branch, asserted positively so the two cannot converge again."""
    a = score(_gate(), _hist(runs=30, cached=30), proven=False)
    reason = " ".join(a.reasons)
    assert "cached or skipped" in reason
    assert "no manifest" not in reason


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
        run_dir,
        "r1",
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
        _manifest(
            run_dir,
            f"r{i}",
            [
                {"name": "a", "status": "FAIL" if i < 7 else "PASS"},
                {"name": "b", "status": "FAIL" if i < 6 else "PASS"},
                {"name": "c", "status": "FAIL" if i < 5 else "PASS"},
            ],
        )
    edges = {(e.gate, e.depends_on) for e in propose_dependencies(run_dir)}
    assert edges == {("c", "a"), ("c", "b"), ("b", "a")}


def test_a_gate_that_fails_alone_is_not_given_an_edge(tmp_path):
    """`depends_on` means "do not run me unless it passed". A gate that fails on
    its own has no such dependency, and proposing one would serialise the suite
    behind a gate that has nothing to do with it."""
    run_dir = tmp_path / "runs"
    for i in range(10):
        _manifest(
            run_dir,
            f"r{i}",
            [
                {"name": "a", "status": "FAIL" if i < 5 else "PASS"},
                {"name": "b", "status": "FAIL" if i >= 5 else "PASS"},
            ],
        )
    assert propose_dependencies(run_dir) == []


def test_the_direction_is_decided_by_the_asymmetry(tmp_path):
    """Both failed in exactly the same runs: the data cannot say which way the
    edge goes, and an edge chosen arbitrarily is a coin flip presented as an
    inference."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        status = "FAIL" if i < 5 else "PASS"
        _manifest(
            run_dir, f"r{i}", [{"name": "a", "status": status}, {"name": "b", "status": status}]
        )
    assert propose_dependencies(run_dir) == []


def test_four_coincidental_failures_are_not_enough(tmp_path):
    """A suggestion made on four runs is one the operator learns to ignore,
    which costs the true ones too."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _manifest(
            run_dir,
            f"r{i}",
            [
                {"name": "a", "status": "FAIL" if i < 6 else "PASS"},
                {"name": "b", "status": "FAIL" if i < 4 else "PASS"},
            ],
        )
    assert propose_dependencies(run_dir) == []


def test_the_evidence_is_stated_with_the_edge(tmp_path):
    """Correlation over a handful of runs is not causation, and the count is
    what lets the operator judge the claim rather than accept it."""
    run_dir = tmp_path / "runs"
    for i in range(8):
        _manifest(
            run_dir,
            f"r{i}",
            [
                {"name": "a", "status": "FAIL" if i < 7 else "PASS"},
                {"name": "b", "status": "FAIL" if i < 5 else "PASS"},
            ],
        )
    edge = propose_dependencies(run_dir)[0]
    assert edge.gate == "b" and edge.depends_on == "a"
    assert edge.support == 5 and edge.total == 7
    assert "5 runs" in edge.reason and "7 runs" in edge.reason


def test_no_history_proposes_nothing(tmp_path):
    assert propose_dependencies(tmp_path / "absent") == []


# ── D23: failure clustering ─────────────────────────────────────────────────


def _fail(run_dir: Path, run_id: str, gate: str, detail: str, when: str):
    _manifest(
        run_dir, run_id, [{"name": gate, "status": "FAIL", "detail": detail, "log": ""}], when
    )


def test_the_same_defect_in_five_runs_is_one_cluster_not_five(tmp_path):
    """The distinction the per-run view cannot express: this is one chronic
    problem, not five. Reporting five is what trains an operator to stop
    reading the list."""
    run_dir = tmp_path / "runs"
    for i in range(5):
        _fail(
            run_dir,
            f"r{i}",
            "lint",
            f"FAILED t.py:{i} at 2026-01-0{i + 1}T00:00:00Z (0.{i}2s)",
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    found = clusters(run_dir)
    assert len(found) == 1, [c.causes for c in found]
    assert found[0].count == 5
    assert len(found[0].runs) == 5
    assert found[0].chronic


def test_two_different_defects_are_two_clusters(tmp_path):
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r1", "lint", "AssertionError: 3 != 4", "2026-01-01T00:00:00Z")
    _fail(run_dir, "r2", "lint", "KeyError: 'collapses'", "2026-01-02T00:00:00Z")
    found = clusters(run_dir)
    assert len(found) == 2
    assert {c.causes[0] for c in found} == {"AssertionError: 3 != 4", "KeyError: 'collapses'"}


def test_the_same_text_in_two_gates_is_two_clusters(tmp_path):
    """Grouped by `(gate, signature)`, not by signature alone. The same
    assertion text in two suites is two problems, and merging them reports one
    cause where there are two."""
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r1", "unit", "AssertionError: 3 != 4", "2026-01-01T00:00:00Z")
    _fail(run_dir, "r2", "e2e", "AssertionError: 3 != 4", "2026-01-02T00:00:00Z")
    found = clusters(run_dir)
    assert {c.gate for c in found} == {"unit", "e2e"}


def test_a_passing_gate_contributes_no_cluster(tmp_path):
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    assert clusters(run_dir) == []


def test_clusters_are_ordered_by_how_much_they_cost(tmp_path):
    """Most failures first: the cause that costs the most attention is the one
    to read first, and the order must not depend on dict insertion."""
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r0", "rare", "one-off", "2026-01-01T00:00:00Z")
    for i in range(1, 4):
        _fail(run_dir, f"r{i}", "often", "recurring", f"2026-01-0{i + 1}T00:00:00Z")
    found = clusters(run_dir)
    assert [c.gate for c in found] == ["often", "rare"]
    assert found[0].count == 3


def test_a_cause_is_recurring_not_chronic_when_some_runs_were_clean(tmp_path):
    """3 failures across 5 runs is a defect that comes and goes; 3 across 3 is
    one no re-run clears. The counts are equal and the finding is not, which is
    why `runs` is carried beside `count`."""
    run_dir = tmp_path / "runs"
    for i in range(3):
        _fail(run_dir, f"r{i}", "g", "same", f"2026-01-0{i + 1}T00:00:00Z")
    for i in range(3, 5):
        _manifest(
            run_dir,
            f"r{i}",
            [{"name": "g", "status": "PASS", "seconds": 1.0}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    cluster = clusters(run_dir)[0]
    assert cluster.count == 3 and len(cluster.runs) == 3
    assert cluster.observed == 5, "the two clean runs are the denominator"
    assert not cluster.chronic, "it came and went; a re-run can clear it"


def test_the_first_and_last_seen_come_from_the_manifests_clock(tmp_path):
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r2", "g", "same", "2026-03-01T00:00:00Z")
    _fail(run_dir, "r1", "g", "same", "2026-01-01T00:00:00Z")
    _fail(run_dir, "r3", "g", "same", "2026-05-01T00:00:00Z")
    cluster = clusters(run_dir)[0]
    assert cluster.first_seen == "2026-01-01T00:00:00Z"
    assert cluster.last_seen == "2026-05-01T00:00:00Z"


def test_one_run_failing_the_same_way_twice_counts_once_in_runs(tmp_path):
    """A retried gate writes two entries; `runs` is the number of runs the
    cause appeared in, and inflating it would make a chronic cause look
    intermittent — the wrong way round, and the direction that loses the
    finding."""
    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "r1",
        [
            {"name": "g", "status": "FAIL", "detail": "same", "log": ""},
            {"name": "g", "status": "FAIL", "detail": "same", "log": ""},
        ],
    )
    cluster = clusters(run_dir)[0]
    assert cluster.count == 2 and len(cluster.runs) == 1
    assert cluster.observed == 1
    assert cluster.chronic, "2 failures in the only run is chronic, however it is counted"


def test_the_gate_filter_scopes_the_walk(tmp_path):
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r1", "unit", "boom", "2026-01-01T00:00:00Z")
    _fail(run_dir, "r2", "e2e", "boom", "2026-01-02T00:00:00Z")
    assert [c.gate for c in clusters(run_dir, gate="e2e")] == ["e2e"]
    assert clusters(run_dir, gate="absent") == []


def test_a_first_occurrence_is_not_called_chronic(tmp_path):
    """One failure in one run satisfies "failed in every run it appeared in"
    vacuously — 1 of 1. Reporting that as chronic says re-running is pointless
    about a gate that is simply failing right now, and a word that covers every
    first failure means nothing when it appears beside a real one."""
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r1", "g", "brand new", "2026-01-01T00:00:00Z")
    cluster = clusters(run_dir)[0]
    assert cluster.count == 1 and cluster.observed == 1
    assert not cluster.chronic


def test_a_corrupt_manifest_does_not_take_the_clustering_down(tmp_path):
    run_dir = tmp_path / "runs"
    _fail(run_dir, "r1", "g", "same", "2026-01-01T00:00:00Z")
    (run_dir / "r2").mkdir()
    (run_dir / "r2" / "manifest.json").write_text("{not json")
    assert len(clusters(run_dir)) == 1


def test_no_history_clusters_nothing(tmp_path):
    assert clusters(tmp_path / "absent") == []


def test_a_two_decimal_duration_does_not_split_a_defect_in_two():
    """The pattern written to normalise durations required three decimals, and
    pytest prints two. One defect then hashed two ways, `--clusters` reported
    two chronic causes, and the normaliser was the defect."""
    a = signature("FAILED t.py:1 at 2026-01-01T10:00:00Z (0.12s)")
    b = signature("FAILED t.py:9 at 2026-03-02T11:00:00Z (4.50s)")
    assert a == b


def test_a_value_under_test_is_not_normalised_away():
    """The duration pattern is anchored on a unit for this reason: `3.14` in an
    assertion is the thing being tested, and normalising it merges two different
    failures into one cluster."""
    assert signature("AssertionError: 3.14 != 2.71") != signature("AssertionError: 1.41 != 2.71")


# ── D23 at the CLI boundary ─────────────────────────────────────────────────


def test_clusters_are_reported_with_their_count_and_cause(tmp_path, capsys):
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    for i in range(3):
        _fail(run_dir, f"r{i}", "lint", "AssertionError: 3 != 4", f"2026-01-0{i + 1}T00:00:00Z")
    assert (
        main(["--config", str(tmp_path / "ci.toml"), "--clusters", "--run-dir", str(run_dir)]) == 0
    )
    out = capsys.readouterr().out
    assert "lint" in out
    assert "3" in out
    assert "AssertionError: 3 != 4" in out


def test_clusters_are_answered_before_the_config_is_read(tmp_path, capsys):
    """The question is about the run directory, not the gate set. A tree whose
    config this build refuses still has a chronic failure worth reading, and one
    finding must not hide the other."""
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    _fail(run_dir, "r1", "lint", "boom", "2026-01-01T00:00:00Z")
    # A config this build cannot parse: an unknown key with a schema version
    # that does not declare it.
    (tmp_path / "ci.toml").write_text(
        'project = "d"\nschema_version = 11\nnotakey = 1\n', encoding="utf-8"
    )
    assert (
        main(["--config", str(tmp_path / "ci.toml"), "--clusters", "--run-dir", str(run_dir)]) == 0
    )
    assert "boom" in capsys.readouterr().out


def test_a_chronic_cause_is_called_out_as_one(tmp_path, capsys):
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    for i in range(3):
        _fail(run_dir, f"r{i}", "lint", "same", f"2026-01-0{i + 1}T00:00:00Z")
    assert (
        main(["--config", str(tmp_path / "ci.toml"), "--clusters", "--run-dir", str(run_dir)]) == 0
    )
    assert "chronic" in capsys.readouterr().out


def test_no_failures_says_so_rather_than_printing_an_empty_table(tmp_path, capsys):
    """A header with no rows reads as "everything is fine". It is not: there is
    no history to be fine about, and those are different claims."""
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    _manifest(run_dir, "r1", [{"name": "a", "status": "PASS"}])
    assert (
        main(["--config", str(tmp_path / "ci.toml"), "--clusters", "--run-dir", str(run_dir)]) == 0
    )
    out = capsys.readouterr().out
    assert "no failures" in out
    assert "gate" not in out, "an empty table was printed"


def test_no_history_to_cluster_exits_3_rather_than_calling_it_clean(tmp_path, capsys):
    """The other side of the bound above, and the one that was wrong.

    The test before this one asserted the distinction in its docstring and then
    pinned the conflation in its exit code: a run directory holding nothing
    printed "no failures in the history" — a fact about the *tree* — and exited
    `0`. An operator reading that stops looking. The fact was about the absence
    of data, so the sentence was false and the exit code agreed with it.

    Canary: drop the `recorded_runs` branch and this fails on both counts.
    """
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    assert (
        main(["--config", str(tmp_path / "ci.toml"), "--clusters", "--run-dir", str(run_dir)]) == 3
    )
    out = capsys.readouterr().out
    assert "no history" in out
    assert "no failures" not in out, "an absent history was reported as a clean one"


def test_no_history_to_propose_from_exits_3(tmp_path, capsys):
    """`--order`'s sentence named a stable project — "no gate has failed in
    enough runs" — from a directory with no runs in it at all."""
    from llocal_ci.cli import main

    # Unlike `--clusters`, `--order` reads the config: it compares the proposed
    # edges against the declared `depends_on`, so it needs the gate set.
    (tmp_path / "ci.toml").write_text(
        'project = "d"\nschema_version = 2\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(tmp_path / "ci.toml"), "--order", "--run-dir", str(run_dir)]) == 3
    out = capsys.readouterr().out
    assert "no history" in out
    assert "enough runs" not in out, "an absent history was read as a stable project"


def test_the_gate_filter_reaches_the_cli(tmp_path, capsys):
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    _fail(run_dir, "r1", "unit", "boom", "2026-01-01T00:00:00Z")
    _fail(run_dir, "r2", "e2e", "bang", "2026-01-02T00:00:00Z")
    assert (
        main(
            [
                "--config",
                str(tmp_path / "ci.toml"),
                "--clusters",
                "--only",
                "e2e",
                "--run-dir",
                str(run_dir),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "bang" in out and "boom" not in out


# ── F45: adaptive timeouts ──────────────────────────────────────────────────


def _passing(run_dir: Path, seconds: float, run_id: str, gate: str = "g"):
    _manifest(run_dir, run_id, [{"name": gate, "status": "PASS", "seconds": seconds}])


def test_a_bound_is_derived_from_the_p99_with_headroom(tmp_path):
    """Not the mean: a timeout exists for the tail, and a bound set on the
    average fires on ordinary variance the first time the machine is busy."""
    from llocal_ci.history import TIMEOUT_HEADROOM, suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 1.0, f"r{i}")
    _passing(run_dir, 40.0, "slow")
    stats = suggested_timeouts(run_dir)["g"]
    assert stats["p99"] == 40.0, "the tail sets the bound, not the median"
    # Above the floor, so the headroom is what is being measured here; the
    # floor is its own test below.
    assert stats["suggested"] == round(40.0 * TIMEOUT_HEADROOM, 1)


def test_a_p95_derived_bound_would_trip_where_a_p99_one_does_not(tmp_path):
    """The reason the input is p99. A gate that exceeds its own p95 one run in
    twenty would trip a p95-derived bound one run in twenty, and a timeout that
    fires wrongly is one that gets disabled."""
    from llocal_ci.history import suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(19):
        _passing(run_dir, 1.0, f"r{i}")
    _passing(run_dir, 20.0, "the-outlier")
    stats = suggested_timeouts(run_dir)["g"]
    assert stats["p99"] == 20.0
    assert stats["p99"] > 1.0 * 1.5, "a p95-derived bound would sit below the outlier"


def test_too_little_history_offers_nothing(tmp_path):
    """Below ten samples the p99 *is* the max, so the bound would be set by
    whichever run happened to be slowest and would fire on the next one."""
    from llocal_ci.history import MIN_TIMEOUT_SAMPLES, suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(MIN_TIMEOUT_SAMPLES - 1):
        _passing(run_dir, 1.0, f"r{i}")
    assert suggested_timeouts(run_dir) == {}


def test_a_derived_bound_never_goes_below_the_floor(tmp_path):
    """A gate that takes 0.2s does not want a 0.3s timeout: process startup on
    a loaded machine varies by more than that."""
    from llocal_ci.history import MIN_DERIVED_TIMEOUT, suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(12):
        _passing(run_dir, 0.2, f"r{i}")
    assert suggested_timeouts(run_dir)["g"]["suggested"] == MIN_DERIVED_TIMEOUT


def test_a_declared_timeout_is_never_second_guessed(tmp_path):
    """The operator's number is a statement about the gate. A bound derived
    from a history they may have reason to distrust does not override it."""
    from llocal_ci.history import timeout_for

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 1.0, f"r{i}")
    gate = Gate(name="g", run="true", tier="fast", timeout=999.0)
    bound, origin = timeout_for(run_dir, gate, 1800.0)
    assert bound == 999.0 and origin == "declared"


def test_a_derived_bound_larger_than_the_default_is_not_used(tmp_path):
    """Deriving a bound *above* the default would loosen the bound the tool
    already applies, from a history that may simply be a record of past hangs."""
    from llocal_ci.history import timeout_for

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 100.0, f"r{i}")
    gate = Gate(name="g", run="true", tier="fast")
    bound, origin = timeout_for(run_dir, gate, 60.0)
    assert bound == 60.0 and origin == "default"


def test_the_reason_names_the_number_it_came_from(tmp_path):
    """A bound whose origin is unknown is one nobody can argue with."""
    from llocal_ci.history import timeout_for

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 2.0, f"r{i}")
    gate = Gate(name="g", run="true", tier="fast")
    bound, origin = timeout_for(run_dir, gate, 1800.0)
    assert bound < 1800.0
    assert "p99 2.0s" in origin and "20 runs" in origin


def test_adaptive_off_uses_the_default(tmp_path):
    from llocal_ci.history import timeout_for

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 2.0, f"r{i}")
    gate = Gate(name="g", run="true", tier="fast")
    assert timeout_for(run_dir, gate, 1800.0, enabled=False) == (1800.0, "default")


def test_no_history_uses_the_default(tmp_path):
    from llocal_ci.history import timeout_for

    gate = Gate(name="g", run="true", tier="fast")
    assert timeout_for(tmp_path / "absent", gate, 1800.0) == (1800.0, "default")


def test_a_cached_run_does_not_contribute_a_duration(tmp_path):
    """`load` only appends a duration on PASS, and a cached entry's `seconds` is
    a claim about an earlier tree. Feeding it into a p99 would set a timeout
    from how long a *different* run took."""
    from llocal_ci.history import suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(11):
        _manifest(run_dir, f"r{i}", [{"name": "g", "status": "CACHED", "seconds": 900.0}])
    assert suggested_timeouts(run_dir) == {}


def test_the_runner_uses_the_derived_bound(tmp_path):
    """End to end: a gate with a history and no declared timeout runs under the
    derived bound rather than the 30-minute default, and says where the number
    came from."""
    from llocal_ci.history import timeout_for
    from llocal_ci.runner import DEFAULT_TIMEOUT

    run_dir = tmp_path / "runs"
    for i in range(20):
        _passing(run_dir, 2.0, f"r{i}")
    gate = Gate(name="g", run="true", tier="fast")
    bound, _ = timeout_for(run_dir, gate, DEFAULT_TIMEOUT)
    assert bound < DEFAULT_TIMEOUT, "the default is not what a derived bound is for"


# ── F46: predicting a failure from the diff ─────────────────────────────────


def _run_with(run_dir: Path, run_id: str, changed: list[str], gates: list[dict], when: str):
    d = run_dir / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "started": when,
                "finished": when,
                "changed": changed,
                "gates": gates,
            }
        )
    )


def _touching(name: str, *touches: str) -> Gate:
    return Gate(name=name, run="true", tier="fast", touches=touches)


def test_a_gate_that_fails_whenever_its_inputs_move_is_predicted(tmp_path):
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    found = predict_failures(
        run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
    )
    assert [p.gate for p in found] == ["auth"]
    assert found[0].failed == 6 and found[0].moved == 6
    assert found[0].rate == 1.0


def test_a_gate_whose_inputs_never_moved_is_not_predicted(tmp_path):
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["docs/readme.md"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    assert (
        predict_failures(run_dir, (_touching("auth", "services/auth/**"),), ["docs/readme.md"])
        == []
    )


def test_the_current_diff_is_what_selects_the_candidates(tmp_path):
    """The rule is about *these* files. A gate whose inputs moved a hundred
    times in the history is not a candidate when the diff does not touch them."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    assert predict_failures(run_dir, (_touching("auth", "services/auth/**"),), []) == []
    assert (
        predict_failures(run_dir, (_touching("auth", "services/auth/**"),), ["unrelated.py"]) == []
    )


def test_too_little_evidence_is_not_a_prediction(tmp_path):
    """Below MIN_PREDICTION_SUPPORT failed runs the rule is one bad afternoon."""
    run_dir = tmp_path / "runs"
    for i in range(MIN_PREDICTION_SUPPORT - 1):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    assert (
        predict_failures(
            run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
        )
        == []
    )


def test_a_gate_that_usually_passes_when_its_inputs_move_is_not_predicted(tmp_path):
    """A warning that fires every time the file is touched is a warning nobody
    reads. The rate floor is what makes it worth printing.

    6 failures in 20 moving runs: the support floor is cleared, so this isolates
    the rate floor. A test that failed on support alone would pass with the rate
    check deleted — which is how a gate ends up with no gate.
    """
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"f{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-{i + 1:02d}T00:00:00Z",
        )
    for i in range(14):
        _run_with(
            run_dir,
            f"p{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "PASS", "seconds": 1.0}],
            f"2026-02-{i + 1:02d}T00:00:00Z",
        )
    assert (
        predict_failures(
            run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
        )
        == []
    )


def test_a_gate_declaring_no_touches_has_no_rule(tmp_path):
    """`touches` absent is "inputs unknown", not "inputs empty". Treating the
    two alike would let every undeclared gate match every diff."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["anything.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    assert predict_failures(run_dir, (_touching("auth"),), ["anything.py"]) == []


def test_a_cached_run_is_not_evidence_that_the_inputs_were_safe(tmp_path):
    """A gate that did not run cannot testify. CACHED is not a pass, and
    counting it as one would dilute the rate until no rule survives."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    for i in range(20):
        _run_with(
            run_dir,
            f"c{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "CACHED", "detail": "unchanged"}],
            f"2026-03-0{i % 9 + 1}T00:00:00Z",
        )
    found = predict_failures(
        run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
    )
    assert found and found[0].rate == 1.0, "20 cached runs must not dilute the rate"


def test_a_manifest_with_no_recorded_diff_is_skipped(tmp_path):
    """Every manifest written before F46 lacks `changed`. Read as an empty
    list it would make every older run a run where nothing moved — which is a
    claim about the past that the record does not support."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _manifest(
            run_dir,
            f"old{i}",
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    assert (
        predict_failures(
            run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
        )
        == []
    )


def test_a_deleted_file_still_matches_its_glob(tmp_path):
    """Matching against the tree rather than against the diff would miss a file
    the change removed, and a deletion is exactly the change that breaks things."""
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/gone.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    found = predict_failures(
        run_dir, (_touching("auth", "services/auth/*.py"),), ["services/auth/gone.py"]
    )
    assert found and found[0].gate == "auth"


def test_the_report_names_the_globs_and_the_sample(tmp_path):
    run_dir = tmp_path / "runs"
    for i in range(6):
        _run_with(
            run_dir,
            f"r{i}",
            ["services/auth/login.py"],
            [{"name": "auth", "status": "FAIL", "detail": "x"}],
            f"2026-01-0{i + 1}T00:00:00Z",
        )
    found = predict_failures(
        run_dir, (_touching("auth", "services/auth/**"),), ["services/auth/login.py"]
    )
    rendered = prediction_report(found, recorded=recorded_runs(run_dir))
    assert "services/auth/**" in rendered
    assert "6" in rendered
    assert "not causation" in rendered


def test_the_report_is_empty_when_there_is_nothing_to_say():
    assert prediction_report([], recorded=0) == ""


def test_the_strongest_rate_sorts_first(tmp_path):
    """Two gates clear both floors — support and rate — and the one that fails
    on *every* moving run is the one to read first. 8 of 10 against 10 of 10:
    both are predictions, and only one of them is a certainty."""
    run_dir = tmp_path / "runs"
    for i in range(10):
        _run_with(
            run_dir,
            f"r{i}",
            ["a/x.py", "b/y.py"],
            [
                {"name": "always", "status": "FAIL", "detail": "x"},
                {"name": "often", "status": "FAIL" if i < 8 else "PASS"},
            ],
            f"2026-01-{i + 1:02d}T00:00:00Z",
        )
    found = predict_failures(
        run_dir,
        (_touching("often", "b/**"), _touching("always", "a/**")),
        ["a/x.py", "b/y.py"],
    )
    assert [p.gate for p in found] == ["always", "often"]
    assert found[0].rate == 1.0 and found[1].rate == 0.8


# ── an unstable run is a run the gate executed ──────────────────────────────


def test_an_unstable_run_is_in_the_pass_rate_denominator(tmp_path):
    """`observed` counts unstable runs; `pass_rate` did not.

    Ten passes and ten unstable runs is a gate that agreed with itself half the
    time. The rate read 100% and `health()` called it healthy, because the
    denominator was `passes + failures` while `observed` — "the denominator for
    every rate below", by its own docstring — also counted `unstable`.
    """
    run_dir = tmp_path / "runs"
    for i in range(20):
        status = "UNSTABLE" if i >= 10 else "PASS"
        _manifest(run_dir, f"r{i:02d}", [{"name": "g", "status": status, "seconds": 1.0}])
    gate = load(run_dir)["g"]
    assert gate.observed == 20
    assert gate.pass_rate == 0.5, "half the runs did not agree with themselves"
    assert gate.health() != "healthy"


def test_an_unstable_gate_is_not_reported_as_passing_every_run(tmp_path):
    """The sentence `--health` printed was false: "passed all 20 runs it
    executed" for a gate that passed 10 and disagreed with itself on 10."""
    from llocal_ci.config import Gate
    from llocal_ci.history import score

    run_dir = tmp_path / "runs"
    for i in range(20):
        status = "UNSTABLE" if i >= 10 else "PASS"
        _manifest(run_dir, f"r{i:02d}", [{"name": "g", "status": status, "seconds": 1.0}])
    history = load(run_dir)["g"]
    reasons = score(Gate(name="g", run="pytest", tier="fast"), history, proven=False).reasons
    joined = " ".join(reasons)
    assert "passed all 20" not in joined, joined
    assert "unstable" in joined


def test_a_gate_that_really_did_pass_every_run_still_says_so(tmp_path):
    """The guard must not swallow the finding it was written for."""
    from llocal_ci.config import Gate
    from llocal_ci.history import score

    run_dir = tmp_path / "runs"
    for i in range(20):
        _manifest(run_dir, f"r{i:02d}", [{"name": "g", "status": "PASS", "seconds": 1.0}])
    history = load(run_dir)["g"]
    assert history.pass_rate == 1.0
    reasons = score(Gate(name="g", run="pytest", tier="fast"), history, proven=False).reasons
    assert any("passed all 20 runs" in r for r in reasons), reasons


# ── a gate that fails every run still has a runtime ─────────────────────────


def test_a_failing_gate_still_records_its_durations(tmp_path):
    """Durations were appended only on PASS, so a gate that failed every run
    reported a fabricated `0.00s` median — and `--timeouts` said it had "fewer
    than 10 observed runs" when it had fifty. A gate that fails is exactly the
    gate whose runtime needs a bound."""
    run_dir = tmp_path / "runs"
    for i in range(50):
        _manifest(
            run_dir,
            f"r{i:02d}",
            [{"name": "g", "status": "FAIL", "seconds": 42.0, "detail": "x"}],
        )
    gate = load(run_dir)["g"]
    assert gate.observed == 50
    assert len(gate.durations) == 50, "a failure took time too"
    assert gate.median_seconds == 42.0
    assert gate.p95_seconds == 42.0


def test_a_cached_or_skipped_run_contributes_no_duration(tmp_path):
    """The fix must not fold non-runs into the sample: a cached result is a
    claim about an earlier tree, and its `seconds` is not this gate's runtime."""
    run_dir = tmp_path / "runs"
    _manifest(run_dir, "r1", [{"name": "g", "status": "CACHED", "seconds": 99.0}])
    _manifest(run_dir, "r2", [{"name": "g", "status": "SKIP", "seconds": 99.0}])
    _manifest(run_dir, "r3", [{"name": "g", "status": "FAIL", "seconds": 3.0}])
    gate = load(run_dir)["g"]
    assert gate.durations == [3.0], gate.durations
    assert gate.observed == 1


def test_a_failing_gate_gets_a_suggested_timeout(tmp_path):
    """The end-to-end consequence: `--timeouts` derives a bound for a gate that
    has only ever failed."""
    from llocal_ci.history import suggested_timeouts

    run_dir = tmp_path / "runs"
    for i in range(50):
        _manifest(
            run_dir,
            f"r{i:02d}",
            [{"name": "g", "status": "FAIL", "seconds": 42.0, "detail": "x"}],
        )
    stats = suggested_timeouts(run_dir)
    assert "g" in stats, "a gate with 50 observed runs must have a p99"
    assert stats["g"]["p99"] == 42.0


# ── a manifest that is there but cannot be read ──────────────────────────────


def test_a_damaged_manifest_is_named_not_silently_dropped(tmp_path):
    """Every count derived from `_manifests` is a count of the *readable* runs.

    Dropping a damaged manifest is right — one bad file must not take down
    `--health`, `--cost` and `--metrics` at once — but dropping it silently made
    the count of readable runs read as the count of runs. Reproduced:
    `llocal_ci_run_runs_total 3` over a directory holding five runs, two of them
    corrupt.
    """
    from llocal_ci.history import unreadable_manifests

    run_dir = tmp_path / ".ci-runs"
    for i in range(3):
        good = run_dir / f"r{i}"
        good.mkdir(parents=True)
        (good / "manifest.json").write_text(
            json.dumps({"run_id": f"r{i}", "gates": []}), encoding="utf-8"
        )
    for i in (3, 4):
        bad = run_dir / f"r{i}"
        bad.mkdir(parents=True)
        (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")

    assert unreadable_manifests(run_dir) == ["r3", "r4"]
    # The control: the reader still returns the three it *can* read, so the
    # count stays a real number rather than being abandoned.
    assert len(_manifests(run_dir)) == 3


def test_a_non_object_manifest_is_also_unreadable(tmp_path):
    """`[1,2,3]` parses and records nothing. The reader drops it, so the
    reporting has to name it too or the two disagree."""
    from llocal_ci.history import unreadable_manifests

    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("[1,2,3]", encoding="utf-8")
    assert unreadable_manifests(run_dir.parent) == ["r1"]


def test_an_empty_run_dir_has_nothing_unreadable(tmp_path):
    """The control that keeps the two absences apart: no runs at all is not the
    same as runs that could not be read, and only one of them is a warning."""
    from llocal_ci.history import unreadable_manifests

    assert unreadable_manifests(tmp_path / "nothing") == []
    (tmp_path / ".ci-runs").mkdir()
    assert unreadable_manifests(tmp_path / ".ci-runs") == []


def test_clusters_says_unreadable_not_absent(tmp_path, capsys):
    """ "There are none to make it from" was false over a directory holding
    five damaged manifests. The exit code was already right — nothing could be
    put to the question — but the sentence claimed the runs did not exist."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{ truncated", encoding="utf-8")

    code = main(["--config", str(config), "--clusters", "--run-dir", str(run_dir.parent)])
    out = capsys.readouterr().out
    assert code == 3
    assert "no readable history" in out and "r1" in out
    assert "there are none" not in out


def test_order_says_unreadable_not_absent(tmp_path, capsys):
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{ truncated", encoding="utf-8")

    code = main(["--config", str(config), "--order", "--run-dir", str(run_dir.parent)])
    out = capsys.readouterr().out
    assert code == 3
    assert "no readable history" in out and "r1" in out
    assert "there are none" not in out


def test_an_empty_run_dir_still_says_no_history(tmp_path, capsys):
    """The control: the two absences must stay distinct."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    assert main(["--config", str(config), "--clusters", "--run-dir", str(run_dir)]) == 3
    out = capsys.readouterr().out
    assert "no history under" in out
    assert "no readable history" not in out


def test_a_prediction_names_the_holes_in_its_own_denominator():
    """The report prints "from the diff and N run(s) of history", and a
    conditional frequency is only as good as the sample behind it. A damaged
    manifest makes N smaller than the history, and the reader has no other place
    to learn that."""
    from llocal_ci.history import Prediction, prediction_report

    prediction = Prediction(gate="a", failed=4, moved=4, reason="its inputs moved")
    clean = prediction_report([prediction], recorded=4)
    assert "4 run(s) of history" in clean
    assert "could not be read" not in clean

    holed = prediction_report([prediction], recorded=4, unreadable=2)
    assert "2 manifest(s)" in holed and "could not be read" in holed


# ── what a signature reads, and what a cluster shows ────────────────────────


def test_the_tail_of_a_log_is_what_is_signed_not_its_head(tmp_path):
    """A pytest log opens with one dot per passing test.

    Reading the head of a 1000-test run gives 4 KB of `..........`, which signs
    every failure in that suite identically — the defect is in the summary at
    the end. The tail is where the named test is.
    """
    from llocal_ci.history import _log_text

    log = tmp_path / "tests.log"
    log.write_text("." * 20_000 + "\nFAILED tests/x.py::test_y\n1 failed, 999 passed\n")
    text = _log_text(log)
    assert "FAILED tests/x.py::test_y" in text
    assert text.count(".") < 20_000


def test_a_cluster_cause_is_the_line_that_names_the_defect(tmp_path):
    """Not the first line of the tail window, which is mid-dot-run."""
    run_dir = tmp_path / "runs"
    _failing(
        run_dir,
        "r1",
        "tests",
        "exit 1",
        "." * 5000 + "\nFAILED tests/x.py::test_y\n1 failed, 999 passed\n",
    )
    found = clusters(run_dir)
    assert len(found) == 1
    assert found[0].causes[0] == "FAILED tests/x.py::test_y"


def test_a_cluster_cause_falls_back_to_the_last_line(tmp_path):
    """A log with no recognisable failure line still gets a readable cause."""
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "lint", "exit 1", "Found 4 errors.\n")
    found = clusters(run_dir)
    assert found[0].causes[0] == "Found 4 errors."


def test_the_same_failure_in_two_runs_is_known_not_new(tmp_path):
    """The defect end to end: `[KNOWN]` could never print.

    Both runs' manifests point at their own run dir, and the run dir is unique
    by construction. With the path in the signature, `seen_before` was always
    false and every failure was reported `[NEW — not seen in this history]`.
    """
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "lint", "exit 1", "E501 line too long")
    _failing(run_dir, "r2", "lint", "exit 1", "E501 line too long")
    assert seen_before(run_dir, "lint", "exit 1 E501 line too long", exclude_run="r2") is True


def test_a_one_line_log_still_names_its_file_as_the_cause(tmp_path):
    """The detail shares a line with the log's first line.

    `failure_text` joins them, so `exit 1 Would reformat: tests/x.py` does not
    start with `Would reformat:` — the row fell back to the summary
    (`1 file would be reformatted`), which names no file. The detail has to be
    stripped before the prefix test, not after it.
    """
    run_dir = tmp_path / "runs"
    _failing(run_dir, "r1", "ruff-format", "exit 1", "Would reformat: tests/x.py\n")
    found = clusters(run_dir)
    assert found[0].causes[0] == "Would reformat: tests/x.py"


def test_a_manifest_from_an_old_build_stays_readable(tmp_path):
    """New fields are additive and defaulted: a manifest written before them
    must read exactly as it did, and the reader must not require them."""
    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "20260101T000000-abc",
        [{"name": "unit", "status": "PASS", "seconds": 1.0, "detail": ""}],
    )
    path = run_dir / "20260101T000000-abc" / "manifest.json"
    document = json.loads(path.read_text())
    for field in (
        "cache_source",
        "timeout_source",
        "timeout_seconds",
        "observed_reads_count",
        "observed_reads_digest",
        "expires",
        "commit",
    ):
        document.pop(field, None)
    for gate in document["gates"]:
        for field in ("cache_source", "timeout_source", "timeout_seconds", "observed_reads_count"):
            gate.pop(field, None)
    path.write_text(json.dumps(document), encoding="utf-8")

    loaded = load(run_dir)
    assert "unit" in loaded
    assert loaded["unit"].runs == 1
