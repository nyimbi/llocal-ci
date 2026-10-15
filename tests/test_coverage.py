"""Two gates claiming the same jurisdiction that never watch the same change.

A coverage hole is invisible in the config: both gates have a `proves` line, both
have `touches` globs, both pass. The hole is that no single edit has ever
exercised both, so a defect in the intersection is caught by neither — and the
report that says "12 passed" is what makes it invisible.

The evidence is the input digest every result records, which is the same value
the cache is keyed on. A pair that agrees on *some* runs is a pair that shares
jurisdiction; a pair that agrees on none is two gates wearing one claim.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.coverage import MIN_SUPPORT, holes, report


def _manifest(run_dir: Path, run_id: str, gates: list[dict]) -> None:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "manifest.json").write_text(
        json.dumps({"run_id": run_id, "gates": gates}), encoding="utf-8"
    )


def _pair(run_dir: Path, left: list[str], right: list[str]) -> None:
    """Interleave two gates' series into shared manifests, oldest first."""
    for i, (a, b) in enumerate(zip(left, right)):
        _manifest(
            run_dir,
            f"2026010{i + 1}T000000-abc",
            [
                {"name": "a", "status": "PASS", "inputs": a},
                {"name": "b", "status": "PASS", "inputs": b},
            ],
        )


CLAIM = {"a": "frontend types", "b": "frontend types"}


# ── the hole it exists for ──────────────────────────────────────────────────


def test_a_pair_that_never_moves_together_is_reported(tmp_path):
    """`a` changes every run, `b` never does. Both claim frontend types, and no
    edit has ever exercised both."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    found = holes(run_dir, CLAIM)
    assert len(found) == 1
    assert found[0].gates == ("a", "b")
    assert found[0].claim == "frontend types"
    assert "0 of 5" in found[0].reason


def test_a_pair_that_moves_together_is_not_reported(tmp_path):
    """The control. Two gates watching the same tree agree on every transition,
    which is exactly the redundancy their shared claim describes."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "y", "y", "z", "z", "w"])
    assert holes(run_dir, CLAIM) == []


def test_one_agreement_out_of_five_is_not_a_pattern(tmp_path):
    """A single agreement is a coincidence. Reporting it would make the
    diagnostic noise, and a noisy diagnostic gets turned off."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "y"])
    # `a` moves on every transition; `b` moves only on the last one.
    found = holes(run_dir, CLAIM)
    assert found == [], "they agreed once, so they are not disjoint"


# ── the evidence threshold ──────────────────────────────────────────────────


def test_too_few_runs_is_not_enough_evidence(tmp_path):
    """Below the support threshold the answer is "not enough evidence", and
    saying anything weaker is how a diagnostic earns a reputation for noise."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4"], ["x", "x", "x", "x"])
    assert holes(run_dir, CLAIM) == []
    assert MIN_SUPPORT >= 5, "the threshold is the thing this test is about"


def test_exactly_the_threshold_fires(tmp_path):
    """The boundary, checked from the firing side: `min_support` shared runs
    means `min_support - 1` transitions, and all of them disagree."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    assert len(holes(run_dir, CLAIM, min_support=5)) == 1
    assert holes(run_dir, CLAIM, min_support=6) == []


# ── what is not evidence ────────────────────────────────────────────────────


def test_gates_claiming_different_things_are_not_compared(tmp_path):
    """The check is about a *shared* claim. Two gates watching different trees
    with different promises are two gates doing their jobs."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    assert holes(run_dir, {"a": "frontend types", "b": "backend types"}) == []


def test_a_gate_with_no_claim_is_not_compared(tmp_path):
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    assert holes(run_dir, {"a": "frontend types", "b": ""}) == []


def test_a_gate_with_no_declared_inputs_is_not_evidence(tmp_path):
    """A gate declaring no `touches` records an empty digest. It is not "no
    change" — it is "inputs unknown", and treating the two as equal would let a
    gate that declared nothing satisfy a coverage claim."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["", "", "", "", "", ""])
    assert holes(run_dir, CLAIM) == []


def test_a_skipped_gate_is_not_evidence(tmp_path):
    """A skip observed nothing, so it has no input digest to contribute."""
    run_dir = tmp_path / "r"
    for i in range(6):
        _manifest(
            run_dir,
            f"2026010{i + 1}T000000-abc",
            [
                {"name": "a", "status": "PASS", "inputs": str(i)},
                {"name": "b", "status": "SKIP", "inputs": ""},
            ],
        )
    assert holes(run_dir, CLAIM) == []


def test_a_skip_carrying_a_digest_is_still_not_evidence(tmp_path):
    """The status filter, tested against the manifest shape it exists for.

    The runner writes an empty digest on a skip, so the emptiness check alone
    silences this case and the status filter would be untested — a canary
    proves it: removing the filter leaves every other test green. The manifest
    is a file on disk, though, written by whichever build ran, and a skip that
    carries a digest is exactly what an older or newer writer produces. A
    skipped gate did not look, so its digest is not evidence about what it
    looks at, whatever the field says.
    """
    run_dir = tmp_path / "r"
    for i in range(6):
        _manifest(
            run_dir,
            f"2026010{i + 1}T000000-abc",
            [
                {"name": "a", "status": "PASS", "inputs": str(i)},
                {"name": "b", "status": "SKIP", "inputs": "x"},
            ],
        )
    assert holes(run_dir, CLAIM) == []


def test_gates_are_compared_over_the_runs_they_both_observed(tmp_path):
    """Not by list position.

    The two gates' series are subsets of the run history and are almost never
    the same length: a gate skipped on one run, cached on another, or added to
    the config later observes fewer runs than its partner. Comparing `left[i]`
    with `right[i]` then compares digests from *different runs*, which nearly
    always differ — so the pair looks like it never moved together and a hole is
    invented. Here `a` was skipped on runs 2 and 4 and never changed on the runs
    it did execute; `b` never changed either. Over the runs both observed, they
    moved together every time, so there is no hole.

    Canary: truncate to `min(len(a), len(b))` and index both lists, and this
    reports a hole that does not exist.
    """
    run_dir = tmp_path / "r"
    for i in range(1, 7):
        a_row = (
            {"name": "a", "status": "PASS", "inputs": "A1"}
            if i not in (2, 4)
            else {"name": "a", "status": "SKIP", "inputs": ""}
        )
        _manifest(
            run_dir,
            f"2026010{i}T000000-abc",
            [a_row, {"name": "b", "status": "PASS", "inputs": "B1"}],
        )
    assert holes(run_dir, CLAIM) == [], "a was skipped, not observing something else"


def test_a_shifted_pair_is_not_hidden_by_index_alignment(tmp_path):
    """The other direction: a real hole that index alignment reports as clean.

    `a` starts one run earlier than `b`, so every index-aligned comparison is
    shifted by one run. `a` changes on every run it executes and `b` is constant
    across the six runs they share — a hole, and one the shift hides: the
    comparison `b[i]` vs `b[i-1]` reaches `b`'s run 7 against its run 6, where
    `b` *does* change, so the index-aligned count finds an agreement that never
    happened inside the shared window.

    Canary: index both lists and this reports no hole.
    """
    run_dir = tmp_path / "r"
    # `a` observes runs 0-6 and changes every run.
    for i in range(7):
        _manifest(
            run_dir, f"2026010{i + 1}T000000-abc",
            [{"name": "a", "status": "PASS", "inputs": f"A{i}"}]
            + ([{"name": "b", "status": "PASS", "inputs": "B1"}] if i >= 1 else []),
        )
    # `b` observes runs 1-7: constant across 1-6, changed at 7.
    _manifest(
        run_dir, "20260108T000000-abc",
        [{"name": "b", "status": "PASS", "inputs": "B2"}],
    )
    found = holes(run_dir, CLAIM)
    assert len(found) == 1, "a moved on every shared run and b moved on none"
    assert "0 of 5" in found[0].reason, "the shared window is the six runs they both ran"


def test_the_examined_count_uses_the_same_interval_as_the_hole_check(tmp_path):
    """The denominator and the numerator must describe one question.

    `examined_pairs` counted `min(len(a), len(b)) - 1` while `holes` compared
    whatever `_agree` compared, so a pair could be counted as examined over runs
    one gate never observed. A denominator that disagrees with its numerator is
    how "no hole in N pairs examined" reads as a clean result.
    """
    from llocal_ci.coverage import examined_pairs, report

    run_dir = tmp_path / "r"
    # Each gate observes eleven runs; they share three. That is the shape the
    # old denominator got wrong: `min(11, 11) - 1` is 10, comfortably over
    # `MIN_SUPPORT`, so the pair was counted as examined — while the two runs it
    # could actually compare (shared runs 2 and 3) are two transitions short of
    # the threshold. The denominators must straddle the bound or the fixture
    # proves nothing: below it, both spellings agree and the canary misses.
    for i in range(1, 9):
        _manifest(
            run_dir, f"2026010{i}T000000-abc",
            [{"name": "a", "status": "PASS", "inputs": f"A{i}"}],
        )
        _manifest(
            run_dir, f"2026020{i}T000000-abc",
            [{"name": "b", "status": "PASS", "inputs": f"B{i}"}],
        )
    for i in range(1, 4):
        _manifest(
            run_dir, f"2026030{i}T000000-abc",
            [{"name": "a", "status": "PASS", "inputs": f"S{i}"},
             {"name": "b", "status": "PASS", "inputs": f"S{i}"}],
        )
    # Three shared runs, so 2 transitions — below MIN_SUPPORT (5). The old
    # denominator said 10 and counted the pair.
    assert examined_pairs(run_dir, CLAIM) == 0
    assert holes(run_dir, CLAIM) == []
    # And the report says the question was never put, rather than answering it
    # from runs the pair never shared.
    assert "enough shared history" in report([], examined=examined_pairs(run_dir, CLAIM))


def test_an_unstable_gate_is_evidence(tmp_path):
    """A gate that ran and disagreed with itself still looked at its inputs.

    `UNSTABLE` is `--repeat` reporting that a gate passed some of its
    repetitions. It ran, so its input digest is evidence about what it watches —
    and this module's status filter listed `("PASS", "FAIL", "FLAKY")`, a strict
    subset of `history.EXECUTED` with `UNSTABLE` left out. A project whose gates
    are flaky is exactly the project whose coverage holes matter most, and its
    history read as "there are none to ask it of": eleven unstable runs became
    an empty denominator and the hole vanished, which is this module's own
    fail-toward-clean shape arriving through the one status it did not list.

    Canary: restore the three-name tuple and this reports no hole.
    """
    run_dir = tmp_path / "r"
    for i in range(6):
        _manifest(
            run_dir,
            f"2026010{i + 1}T000000-abc",
            [
                {"name": "a", "status": "UNSTABLE", "inputs": str(i)},
                {"name": "b", "status": "PASS", "inputs": "x"},
            ],
        )
    found = holes(run_dir, CLAIM)
    assert len(found) == 1, "an unstable result is a run that happened"
    assert found[0].gates == ("a", "b")


def test_a_corrupt_manifest_does_not_crash_the_reader(tmp_path):
    run_dir = tmp_path / "r"
    _pair(run_dir, list("1234567"), ["x"] * 7)
    (run_dir / "20260101T000000-abc" / "manifest.json").write_text("{", encoding="utf-8")
    assert len(holes(run_dir, CLAIM)) == 1, "the rest of the history still counts"


def test_no_history_reports_nothing(tmp_path):
    assert holes(tmp_path / "empty", CLAIM) == []


# ── the report ──────────────────────────────────────────────────────────────


def test_the_report_names_both_gates_and_the_claim(tmp_path):
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    text = report(holes(run_dir, CLAIM))
    assert "a + b" in text and "frontend types" in text


def test_the_report_says_divergence_is_not_a_defect(tmp_path):
    """Two gates may legitimately watch different trees. A diagnostic that
    reads as a verdict gets acted on as one."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "x", "x"])
    text = report(holes(run_dir, CLAIM))
    assert "not a defect" in text
    assert "not causation" in text


def test_an_empty_report_says_the_question_was_never_put():
    """`no hole` and `nothing to compare` are different answers. Printing the
    first from no history is a positive claim built on nothing — the
    fail-toward-clean shape the whole tool refuses."""
    text = report([])
    assert "no pair of gates has enough shared history" in text
    assert "no coverage hole" not in text


def test_a_clean_report_names_how_many_pairs_were_compared(tmp_path):
    """The other direction: with history and no finding, the report says what
    it looked at, so a quiet result is readable rather than blank."""
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "y", "y", "z", "z", "w"])
    from llocal_ci.coverage import examined_pairs

    text = report(holes(run_dir, CLAIM), examined=examined_pairs(run_dir, CLAIM))
    assert "all 1 pair(s)" in text


def test_examined_pairs_counts_only_comparable_pairs(tmp_path):
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3"], ["x", "x", "x"])  # 2 transitions: too few
    from llocal_ci.coverage import examined_pairs

    assert examined_pairs(run_dir, CLAIM) == 0
    _pair(run_dir, list("456789"), ["y"] * 6)  # now 7 transitions
    assert examined_pairs(run_dir, CLAIM) == 1


# ── the exit code ───────────────────────────────────────────────────────────


def _config(tmp_path: Path, *, touches: bool = False) -> Path:
    glob = 'touches = ["src/**"]\n' if touches else ""
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 2\n'
        f'[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\nproves = "the schema holds"\n{glob}'
        f'[[gates]]\nname = "b"\nrun = "true"\ntier = "fast"\nproves = "the schema holds"\n{glob}',
        encoding="utf-8",
    )
    return path


def test_coverage_with_nothing_to_compare_exits_3(tmp_path, capsys):
    """The report already says the question was never put; the exit code must
    agree with it.

    It returned 0, so a wrapper could not tell "no hole found" from "no history
    to look in" — and a fresh clone reported a clean coverage result. The tool
    had the answer in hand as `examined == 0` and printed the prose for it.

    Canary: restore the bare `return 0` and this fails.
    """
    from llocal_ci.cli import main

    assert main(["--config", str(_config(tmp_path)), "--coverage"]) == 3
    # The prose and the exit code say the same thing, which is the point.
    assert "there are none to ask it of" in capsys.readouterr().out


def test_coverage_with_a_comparison_and_no_hole_exits_0(tmp_path, capsys):
    """The other side of the same bound: a real comparison that found nothing is
    success, and must not be swept into the 3 above."""
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    _pair(run_dir, list("123456"), ["x", "y", "y", "z", "z", "w"])
    assert main(["--config", str(_config(tmp_path)), "--coverage"]) == 0
    assert "all 1 pair(s)" in capsys.readouterr().out


def test_a_hole_still_exits_0(tmp_path):
    """A hole is a finding for a human, like a surviving mutant — not a failure
    of the tree. Only "nothing was compared" escalates."""
    from llocal_ci.cli import main

    run_dir = tmp_path / ".ci-runs"
    _pair(run_dir, ["x", "x", "x", "x", "x", "x"], ["y", "y", "y", "y", "y", "y"])
    assert main(["--config", str(_config(tmp_path)), "--coverage"]) == 0
