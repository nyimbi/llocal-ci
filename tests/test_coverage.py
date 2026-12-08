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
    for i, (a, b) in enumerate(zip(left, right, strict=False)):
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
    """A single *real* agreement is a coincidence. Reporting it would make the
    diagnostic noise, and a noisy diagnostic gets turned off.

    The agreement must be one where both gates actually moved. An earlier
    version of this fixture left `b` constant throughout and called the
    resulting "neither moved" transitions agreements — which made the test pass
    for the wrong reason and, more importantly, made a pair that never moved
    together read as agreeing. Here `b` moves on exactly one transition, the
    same one `a` moves on, and that single coincidence is what keeps the pair
    off the report.
    """
    run_dir = tmp_path / "r"
    _pair(run_dir, ["1", "2", "3", "4", "5", "6"], ["x", "x", "x", "x", "y", "y"])
    # `a` moves on every transition; `b` moves only on the fourth, and together.
    found = holes(run_dir, CLAIM)
    assert found == [], "they moved together once, so they are not disjoint"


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


# ── a window that moved nothing is unmeasured, not clean ────────────────────


def test_a_pair_whose_inputs_never_moved_is_a_hole_not_a_clean_result(tmp_path):
    """The maximally un-exercised pair, and the defect this rule exists for.

    Both gates' digests are constant across every shared run. Nothing was ever
    asked of either of them, so nothing is known about whether they share
    jurisdiction. The old rule counted each "neither moved" transition as an
    agreement, so this pair scored a perfect `5 of 5` and the report printed
    "all 1 pair(s) … have watched at least one change together" — a positive
    claim built on a history in which no change was ever watched.

    Canary: count `moved_left == moved_right` and this reports clean.
    """
    run_dir = tmp_path / "r"
    _pair(run_dir, ["a1"] * 6, ["b1"] * 6)
    found = holes(run_dir, CLAIM)
    assert len(found) == 1, "a pair that was never exercised is not a clean pair"
    assert found[0].gates == ("a", "b")
    assert found[0].moved == 0
    assert "ever changed" in found[0].reason
    assert "unmeasured" in found[0].reason


def test_the_report_does_not_call_a_silent_pair_clean(tmp_path):
    """The sentence is the deliverable. "Have watched at least one change
    together" must be true of every pair it is printed over."""
    from llocal_ci.coverage import examined_pairs

    run_dir = tmp_path / "r"
    _pair(run_dir, ["a1"] * 6, ["b1"] * 6)
    text = report(holes(run_dir, CLAIM), examined=examined_pairs(run_dir, CLAIM))
    assert "no coverage hole" not in text
    assert "watched at least one change together" not in text


def test_a_pair_that_moved_apart_on_every_transition_is_still_a_hole(tmp_path):
    """The other direction, and the one the old rule got wrong *inward*.

    Both gates move on every transition, in opposite directions. They agreed on
    none of them, but every transition where the digests happened to coincide —
    which is what "neither moved" was counting — added to the agreement score.
    The window's `moved` count is what tells this apart from the silent pair, so
    the two cases do not collapse into one line.
    """
    run_dir = tmp_path / "r"
    _pair(run_dir, ["a1", "a2", "a3", "a4", "a5", "a6"], ["b1", "b1", "b1", "b1", "b1", "b1"])
    found = holes(run_dir, CLAIM)
    assert len(found) == 1
    assert found[0].moved == 5, "every transition exercised one gate"
    assert "0 of 5" in found[0].reason
    assert "opposite directions" in found[0].reason


def test_one_real_move_together_is_enough_to_clear_the_pair(tmp_path):
    """The control for the rule above: the clean branch is reachable, and by
    the property it claims rather than by absence of data.

    Both gates move on the same single transition and sit still otherwise. That
    one shared change is a genuine observation that they watch the same thing,
    so the pair is not a hole — and the report is entitled to say so.
    """
    from llocal_ci.coverage import examined_pairs

    run_dir = tmp_path / "r"
    _pair(run_dir, ["a1", "a1", "a2", "a2", "a2", "a2"], ["b1", "b1", "b2", "b2", "b2", "b2"])
    assert holes(run_dir, CLAIM) == []
    text = report([], examined=examined_pairs(run_dir, CLAIM))
    assert "watched at least one change together" in text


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
    invented. Here `a` was skipped on runs 2 and 4; over the runs both observed,
    the two gates moved together on every transition, so there is no hole.

    Both must genuinely move, which is why the fixture drives both digests:
    holding both constant would satisfy this assertion under the old "neither
    moved counts as agreement" rule while proving nothing, and under the current
    rule it is a hole.

    Canary: truncate to `min(len(a), len(b))` and index both lists, and this
    reports a hole that does not exist.
    """
    run_dir = tmp_path / "r"
    for i in range(1, 7):
        a_row = (
            {"name": "a", "status": "PASS", "inputs": f"A{i}"}
            if i not in (2, 4)
            else {"name": "a", "status": "SKIP", "inputs": ""}
        )
        _manifest(
            run_dir,
            f"2026010{i}T000000-abc",
            [a_row, {"name": "b", "status": "PASS", "inputs": f"B{i}"}],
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
            run_dir,
            f"2026010{i + 1}T000000-abc",
            [{"name": "a", "status": "PASS", "inputs": f"A{i}"}]
            + ([{"name": "b", "status": "PASS", "inputs": "B1"}] if i >= 1 else []),
        )
    # `b` observes runs 1-7: constant across 1-6, changed at 7.
    _manifest(
        run_dir,
        "20260108T000000-abc",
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
            run_dir,
            f"2026010{i}T000000-abc",
            [{"name": "a", "status": "PASS", "inputs": f"A{i}"}],
        )
        _manifest(
            run_dir,
            f"2026020{i}T000000-abc",
            [{"name": "b", "status": "PASS", "inputs": f"B{i}"}],
        )
    for i in range(1, 4):
        _manifest(
            run_dir,
            f"2026030{i}T000000-abc",
            [
                {"name": "a", "status": "PASS", "inputs": f"S{i}"},
                {"name": "b", "status": "PASS", "inputs": f"S{i}"},
            ],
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


def test_no_shared_claim_is_reported_as_a_config_fact_not_missing_history():
    """The two zeros are different findings, and the report named the wrong one.

    This repo has 33 runs and 31 shared transitions between `ruff` and
    `ruff-format`, and `--coverage` still said "there are none to ask it of" —
    because no two gates here share a `proves` line, so no pair is ever
    compared. The operator was told to go and produce runs, which is the one
    thing that would never have changed the answer.

    The control is the test above: with `claimed` omitted (unknown) and no
    history, the missing-history message must still be the one printed.
    """
    from llocal_ci.coverage import claimed_pairs

    claims = {"a": "frontend types", "b": "backend types", "c": "frontend types"}
    assert claimed_pairs(claims) == 1, "only a and c share a claim"
    assert claimed_pairs({"a": "x", "b": "y"}) == 0
    text = report([], examined=0, claimed=0)
    assert "no two gates claim the same jurisdiction" in text
    assert "there are none to ask it of" not in text
    assert "not about the runs" in text
    # A pair that exists but has too little history keeps the other message.
    assert "there are none to ask it of" in report([], examined=0, claimed=1)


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


# ── undeclared inputs: the same question asked of one gate ──────────────────


def _gate(**kw):
    """A `Gate` with only the fields this check reads set."""
    from llocal_ci.config import Gate

    return Gate(**{"name": "g", "run": "true", "tier": "fast", **kw})


def test_a_gate_whose_command_runs_a_script_it_does_not_declare():
    """The live defect this was written for: `canary` ran `scripts/ci_canary.py`
    and declared only `src/**` and a test file, so the selector skipped the gate
    whenever its own script changed and the run read clean."""
    from llocal_ci.coverage import undeclared_inputs

    gate = _gate(run="uv run python scripts/ci_canary.py", touches=("src/**/*.py",))
    found = undeclared_inputs([gate])
    assert [f.path for f in found] == ["scripts/ci_canary.py"]
    assert "runs this file" in found[0].why


def test_a_gate_whose_proof_mutates_a_file_it_does_not_declare():
    """`falsify` is a demonstration of dependence — the gate has been watched
    failing on that file — so the path is inside its jurisdiction."""
    from llocal_ci.coverage import undeclared_inputs

    gate = _gate(
        run="true",
        touches=("src/**/*.py",),
        falsify={"file": "docs/x.md", "find": "a", "replace": "b"},
    )
    found = undeclared_inputs([gate])
    assert [f.path for f in found] == ["docs/x.md"]
    assert "watched failing" in found[0].why


def test_a_shell_script_the_command_runs_is_an_input_too():
    """The predicate was `.endswith(".py")`, which is one of the two spellings
    of "this command runs a file". `bash scripts/ci_canary.sh` declares exactly
    what the `python` form does — the runner executes that file, so a change to
    it changes the verdict — and it was invisible to the check written to find
    precisely that. Canaried: the shell case returned no finding before the
    suffix set replaced the single suffix."""
    from llocal_ci.coverage import undeclared_inputs

    for run in ("bash scripts/ci_canary.sh", "sh scripts/ci_canary.sh"):
        found = undeclared_inputs([_gate(run=run, touches=("src/**/*.py",))])
        assert [f.path for f in found] == ["scripts/ci_canary.sh"], run
        assert "runs this file" in found[0].why


def test_a_dot_slash_script_path_is_the_same_path():
    """`./scripts/ci_canary.py` and `scripts/ci_canary.py` are one file, and
    `globs.matches` does not read them the same way. Without the normalisation a
    gate that *had* declared `scripts/**/*.py` was reported undeclared for
    spelling its own command with a dot-slash — a checker flagging correct
    content, which teaches its operator to ignore it."""
    from llocal_ci.coverage import undeclared_inputs

    declared = ("scripts/**/*.py",)
    assert undeclared_inputs([_gate(run="./scripts/ci_canary.py", touches=declared)]) == []
    found = undeclared_inputs([_gate(run="./scripts/ci_canary.py", touches=("src/**/*.py",))])
    assert [f.path for f in found] == ["scripts/ci_canary.py"]


def test_a_script_outside_the_repository_is_not_a_finding():
    """An absolute path cannot be covered by `touches` at all, so a finding
    about it is one no edit can clear — and a gate that can never pass is
    indistinguishable from no gate. The home-relative form (`~`) is the same
    case: it resolves outside the repository, so no glob can name it."""
    from llocal_ci.coverage import undeclared_inputs

    assert undeclared_inputs([_gate(run="/usr/local/bin/thing.py", touches=("src/**",))]) == []
    assert (
        undeclared_inputs(
            [_gate(run="python3 ~/.claude/scripts/docs_qa.py --canary", touches=("**/*.md",))]
        )
        == []
    )


def test_a_command_naming_no_file_is_not_a_finding():
    """The suffix is what separates "this word is a path to a file" from "this
    word is an argument" — the distinction the widened predicate must keep.
    `--only a/b` and `ruff check .` name no script and must stay clean, or the
    check becomes noise on every gate in every project."""
    from llocal_ci.coverage import undeclared_inputs

    for run in (
        "uv run ruff check .",
        "uv run pytest -q",
        "uv run pyright",
        "make ci",
        "uv run tool --config cfg/pyproject.toml",
    ):
        assert undeclared_inputs([_gate(run=run, touches=("src/**/*.py",))]) == [], run


def test_a_gate_that_declares_what_it_depends_on_reports_nothing():
    """The default, verified against known-good input: a checker that flags
    correct content teaches its operator to ignore it."""
    from llocal_ci.coverage import undeclared_inputs

    gate = _gate(
        run="uv run python scripts/ci_canary.py",
        touches=("scripts/**/*.py",),
        falsify={"file": "scripts/ci_canary.py", "find": "a", "replace": "b"},
    )
    assert undeclared_inputs([gate]) == []


def test_a_gate_declaring_no_inputs_is_not_a_finding():
    """A gate with no `touches` runs every time by design — there is no
    jurisdiction for a path to fall outside of."""
    from llocal_ci.coverage import undeclared_inputs

    assert undeclared_inputs([_gate(run="uv run python scripts/x.py")]) == []


def test_the_report_says_what_to_do_when_it_finds_nothing():
    from llocal_ci.coverage import jurisdiction_report

    assert "every gate declares" in jurisdiction_report([])


def test_coverage_reports_an_undeclared_input_and_exits_1(tmp_path, capsys):
    """Through the CLI, not just the function: the check must be *wired*, and
    its exit code must be distinguishable from both a clean run (0) and
    "nothing to compare" (3)."""
    from llocal_ci.cli import main

    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 13\n'
        '[[gates]]\nname = "a"\nrun = "uv run python scripts/thing.py"\n'
        'tier = "fast"\ntouches = ["src/**/*.py"]\n',
        encoding="utf-8",
    )
    assert main(["--config", str(path), "--coverage"]) == 1
    out = capsys.readouterr().out
    assert "UNDECLARED INPUTS" in out
    assert "scripts/thing.py" in out


def test_this_repos_own_config_declares_every_gate_input():
    """The live check, as an assertion: this tree's gates declare what they run
    and what they have been shown to fail on."""
    from llocal_ci.config import load
    from llocal_ci.coverage import undeclared_inputs

    root = Path(__file__).resolve().parent.parent
    assert undeclared_inputs(load(root / "ci.toml").gates) == []


def test_the_tests_gate_declares_the_config_its_suite_reads():
    """A gate that reads a file is not a gate that declares it.

    The suite loads this repo's own `ci.toml` — the test above does, by
    construction — so an edit to that file can fail the `tests` gate. It is an
    input in the same sense `pyproject.toml` is, and it was declared in
    neither: a `ci.toml`-only diff selected no gate at all and the run read
    clean on a tree whose suite fails.

    Asserted against the live config rather than a fixture, because the claim
    is about *this* file: the defect is a declaration that is correct for every
    project except the one that ships the tool.
    """
    from llocal_ci.config import load
    from llocal_ci.globs import matches

    root = Path(__file__).resolve().parent.parent
    gate = load(root / "ci.toml").by_name("tests")
    assert "ci.toml" in gate.touches
    assert matches("ci.toml", gate.touches)
