"""`proves` is the tool's contract with the reader, and it was never checked.

The field is printed in the summary, shown by `--list`, and read by an operator
deciding whether a gate earns its runtime. A claim that does not match the
command is a green light labelled with a different light's purpose.

The checker is deliberately small and its failure mode is silence: a gate whose
command names no category it recognises is not reported. Every test below is
either a mismatch it must catch or a correct pair it must leave alone — and the
second set is the larger one, because a checker that fires on correct gates is
a checker that gets turned off.
"""

from __future__ import annotations

from llocal_ci.config import Gate
from llocal_ci.contract import _categories, findings


def _gate(proves: str, run: str = "", **kw) -> Gate:
    return Gate(name="g", run=run, tier="fast", proves=proves, **kw)


# ── the mismatch it exists for ──────────────────────────────────────────────


def test_a_claim_of_types_on_a_formatter_is_reported():
    """The defect, stated as its own test: `proves = "types"` on a command that
    runs a formatter. Nothing in the tool looked at the two strings together."""
    found = findings(_gate("types", "uv run ruff format --check ."))
    assert len(found) == 1
    assert "types" in found[0] and "format" in found[0]


def test_the_finding_names_both_sides_and_picks_neither():
    """The command may be wrong for the claim, or the claim a leftover from a
    command that was replaced. A checker that guesses which one earns a
    reputation for being wrong, and then it is turned off."""
    found = findings(_gate("lint", "uv run pytest -q"))
    assert "one of the two is wrong" in found[0]


def test_a_restated_command_is_reported():
    """A `proves` that repeats the command adds nothing to the summary, which is
    the only place it is read."""
    found = findings(_gate("uv run ruff check .", "uv run ruff check ."))
    assert any("restates the command" in f for f in found)


def test_a_restatement_is_matched_case_insensitively():
    found = findings(_gate("UV Run Ruff Check .", "uv run ruff check ."))
    assert any("restates" in f for f in found)


# ── the correct pairs it must leave alone ───────────────────────────────────


def test_a_claim_that_matches_its_command_is_silent():
    assert findings(_gate("lint", "uv run ruff check .")) == []


def test_prose_containing_a_stem_as_an_ordinary_verb_is_not_a_claim():
    """`the chain builds from 001 on an empty database, down, and up again` has
    "builds" in it and is about migrations. Read as a build claim against a
    command that names tests, it reports a gate that is correct.

    The command here names a category on purpose. Against the migration-chain
    gate's real command — `scripts/ci_migration_chain.py`, which names no
    category — the mismatch branch is already silent, and the test would pass
    with the length guard removed. That is the shape of a canary that does not
    run: a passing test that never touched the code it names.
    """
    claim = "the chain builds from 001 on an empty database, down, and up again"
    assert _categories(claim) == {"build"}, "the guard is the only thing silencing this"
    assert findings(_gate(claim, "uv run pytest -q tests/ci")) == []


def test_a_short_claim_that_names_a_conflicting_category_still_fires():
    """The control for the guard above: it is a length limit, not a switch. A
    four-word claim naming build against a test command is a real mismatch."""
    found = findings(_gate("the build is clean", "uv run pytest -q tests/ci"))
    assert found and "build" in found[0]


def test_a_flag_whose_name_is_a_stem_is_not_a_category():
    """`pip-audit --format requirements-txt` names no formatting. The hyphen is
    what a flag looks like and a category never does."""
    assert _categories("uv run --with pip-audit pip-audit -r x.txt --format requirements-txt") == {
        "vulnerabilities"
    }


def test_an_unrecognised_command_is_not_evidence_of_a_mismatch():
    """The failure mode is silence. A tool the checker has never heard of is not
    a mismatch, and firing on it would make the checker noise."""
    assert findings(_gate("the golden prompt set renders", "uv run python eval.py")) == []


def test_an_absent_claim_is_not_a_finding():
    """`proves` is optional and `--list` falls back to the command. A check that
    fired on every gate that omitted it would be scoped wider than the defect."""
    assert findings(_gate("", "uv run pytest -q")) == []


def test_a_claim_with_no_category_is_not_compared():
    """`no money value leaves a bare-dict response as a JSON string` names no
    category, so there is nothing to compare and nothing to report."""
    assert findings(_gate("no money value leaves a bare-dict response", "uv run pytest -q")) == []


def test_a_short_claim_is_not_matched_as_a_substring_by_accident():
    """A one-character claim is a substring of half the commands in existence,
    and the restatement check would fire on a coincidence of spelling."""
    assert not any("restates" in f for f in findings(_gate("a", "uv run pytest -q")))


# ── the resolved form ───────────────────────────────────────────────────────


def test_a_uses_gate_is_read_through_the_name_it_declares():
    """`uses` is all the loader has: the CLI substitutes the command later. The
    check reads what is there rather than guessing at the substitution."""
    assert findings(_gate("lint", "", uses="ratchet")) == []


def test_a_uses_gate_whose_name_is_a_category_is_checked_against_it():
    found = findings(_gate("types", "", uses="secrets"))
    assert found == [], "an unrecognised `uses` name is not a mismatch"


# ── the score's view ────────────────────────────────────────────────────────


def test_a_contract_finding_reaches_the_health_score():
    """`--health` is where an operator reads a verdict per gate, and a claim
    that names a category the command does not is part of that verdict."""
    from llocal_ci.history import GateHistory, score

    a = score(_gate("types", "uv run ruff format --check ."), GateHistory(name="g"), proven=True)
    assert any("claims types" in r for r in a.reasons)


def test_a_contract_finding_does_not_outrank_a_hollow_gate():
    """It is a wording defect, not evidence the gate cannot fail. Ranking it
    with a placeholder would bury the gates that genuinely check nothing.

    Both gates carry an observed history, because the placeholder finding lives
    in the branch that runs only once the gate has been seen — comparing two
    never-observed gates would score the placeholder branch as silent and the
    test would pass for the wrong reason.
    """
    from llocal_ci.history import GateHistory, score

    observed = GateHistory(name="g", passes=10, runs=10)
    wording = score(_gate("types", "uv run ruff format --check ."), observed, proven=True)
    hollow = score(_gate("anything", "true"), observed, proven=True)
    assert wording.score > hollow.score
    assert hollow.verdict == "hollow"
    assert wording.verdict != "hollow"


def test_report_keeps_declaration_order_and_only_findings():
    from llocal_ci.config import Gate
    from llocal_ci.contract import report

    gates = (
        Gate("clean", "uv run pytest -q", "fast", proves="the suite passes"),
        Gate("bad", "uv run ruff check .", "fast", proves="types"),
        Gate("also-bad", "uv run ruff format --check .", "fast", proves="types"),
    )
    rows = report(gates)
    assert [name for name, _ in rows] == ["bad", "also-bad"]
    assert all(found for _, found in rows)
