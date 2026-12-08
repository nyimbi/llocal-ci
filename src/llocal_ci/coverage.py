"""Find the holes two gates both appear to cover.

`proves` is a claim about jurisdiction, and the cheapest way to write one is to
copy a neighbour's. Two gates that claim "frontend types" look like redundancy
and read like coverage; the question neither the config nor the run can answer
is whether they ever look at the same change.

That question is answerable from history, because every result records a digest
of the content of the files its gate declared it `touches` (`cache.fingerprint`).
Two gates whose digests *never move together* across `r` runs are not exercising
the same inputs — one of them is watching something the other has never seen,
and a defect in the intersection is caught by neither. That is a coverage hole
wearing two gates' worth of reassurance.

**This is a diagnostic, not a gate.** Divergent inputs are not a defect: a
frontend and a backend gate legitimately never move together, and a tool that
failed a run for that would be turned off inside a day. It is reported under
`--coverage`, next to the claim it contradicts, for an operator to read.

**Correlation over a handful of runs is not causation**, the same caveat
`--order` carries. Two gates agree on five runs because five runs happened to
touch both trees. `MIN_SUPPORT` is what keeps the report honest: below it, the
module says nothing rather than saying something weak.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .history import EXECUTED, gate_rows

#: Runs a pair must share before divergence means anything. Below this the
#: answer is "not enough evidence", and reporting it anyway is how a diagnostic
#: earns a reputation for noise.
MIN_SUPPORT = 5


@dataclass(frozen=True)
class Hole:
    """Two gates that claim the same thing and never watch the same change."""

    gates: tuple[str, str]
    claim: str
    support: int
    #: Transitions in the shared window where at least one gate's inputs moved.
    #: Carried alongside `support` because the two are different claims: five
    #: transitions of which one was exercised is a much weaker hole than five
    #: of five, and a reason line that names only the window overstates it.
    moved: int
    reason: str


@dataclass(frozen=True)
class Window:
    """What two gates' shared run history offers to compare.

    Three numbers, because two of them were conflated and the conflation is the
    defect this type exists to prevent:

    * `transitions` — shared runs minus the first. The first shared run has no
      predecessor, so it offers no comparison.
    * `moved` — transitions where at least one gate's declared inputs changed.
      The *exercised* transitions. A window with none of these is silent: it
      says nothing about the pair, and reading that silence as agreement is how
      two gates that have never once been asked a question report as a clean
      pair — "have watched at least one change together" printed over a history
      in which nothing watched anything.
    * `together` — transitions where **both** changed. The only evidence of
      shared jurisdiction, and the only thing that makes the clean branch's
      sentence true.

    Counting is one pass over one window so the numerator and the denominator
    cannot drift apart, which is how this module produced "no hole in N pairs
    examined" from two different run sets once already.
    """

    transitions: int
    moved: int
    together: int


def _observations(run_dir: Path) -> dict[str, list[tuple[str, str]]]:
    """Per gate, `(run id, input digest)` for every run it actually executed.

    Ordered oldest-first by manifest name, which is the run id and therefore
    sorts chronologically. Cached and skipped results are dropped: a cached
    result is a claim about an earlier tree, and a skip observed nothing, so
    neither is evidence about what this gate looks at *now*.

    The run id travels with the digest because the two gates' series are almost
    never the same length. A gate that was skipped, cached or added later
    observes a subset of the runs the other one did, so index `i` in one list is
    a different run than index `i` in the other — and `_window` compares the
    *runs*, not the positions. Returning bare digests is what let that happen;
    the caller can no longer drop the run id by accident.
    """
    seen: dict[str, list[tuple[str, str]]] = {}
    for manifest in sorted(run_dir.glob("*/manifest.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue  # a corrupt manifest is no evidence, and must not crash
        # A manifest that parses is not a manifest that is an object; `[1,2,3]`
        # is valid JSON. `gate_rows` assumes a mapping — that is what makes it
        # the one place the `gates` shape is checked — so the top level is
        # checked here, at the read, exactly as `history._manifests` does.
        if not isinstance(data, dict):
            continue
        run_id = manifest.parent.name
        for entry in gate_rows(data):
            # `EXECUTED`, not a fourth spelling of it. This set used to be
            # `("PASS", "FAIL", "FLAKY")` — `EXECUTED` minus `UNSTABLE` — and the
            # omission is the whole defect: an `UNSTABLE` result is a gate that
            # ran and disagreed with itself, so its input digest is exactly as
            # much evidence as a `PASS`'s. Dropping it made a history of eleven
            # unstable runs read as "there are none to ask it of", which is this
            # module's own fail-toward-clean shape, arriving through the one
            # status it did not list. Four spellings of one set is how the fourth
            # drifts; `history.EXECUTED` is the definition and `cost.py` already
            # reads it rather than restating it.
            if entry.get("status") not in EXECUTED:
                continue
            digest = entry.get("inputs")
            if not isinstance(digest, str) or not digest:
                continue
            name = entry.get("name")
            if isinstance(name, str):
                seen.setdefault(name, []).append((run_id, digest))
    return {name: sorted(rows) for name, rows in seen.items()}


def _window(left: list[tuple[str, str]], right: list[tuple[str, str]]) -> Window:
    """What the runs both gates observed offer to compare.

    **Compared by run id, not by list position.** The two series are subsets of
    the run history and are usually different lengths, so position `i` in one is
    a different run than position `i` in the other: a gate skipped on a run the
    other executed shifts every later pair by one. The old body truncated to
    `min(len(left), len(right))` and compared `left[i]` with `right[i]`, which
    is index alignment wearing the docstring's words. It both invented holes —
    comparing digests from different runs, which nearly always disagree — and
    missed them, and every fixture in the suite interleaved both gates into the
    same runs, so no test could see either. The comparison is over the runs
    *both* gates observed, which is the only interval where "changed together"
    has a meaning.

    **Agreement is "both moved", not "the same digest" and not "both sat
    still".** Two gates watching different trees will nearly never share a
    digest, so sameness is the wrong test. But the complement of "moved
    together" is not "neither moved": a transition where *nothing* changed is
    not two gates agreeing, it is a question that was never put, and counting it
    as agreement made a pair whose digests are constant across every run — the
    maximally un-exercised pair — score a perfect record and report as clean.
    "Have watched at least one change together" is a claim about `together`, and
    it must be computed from transitions where both gates actually moved.
    """
    left_by_run = dict(left)
    right_by_run = dict(right)
    shared = sorted(set(left_by_run) & set(right_by_run))
    transitions = moved = together = 0
    for previous, current in zip(shared, shared[1:], strict=False):
        transitions += 1
        moved_left = left_by_run[current] != left_by_run[previous]
        moved_right = right_by_run[current] != right_by_run[previous]
        if moved_left or moved_right:
            moved += 1
        if moved_left and moved_right:
            together += 1
    return Window(transitions, moved, together)


def holes(
    run_dir: Path,
    claims: dict[str, str],
    *,
    min_support: int = MIN_SUPPORT,
) -> list[Hole]:
    """Pairs claiming the same jurisdiction whose inputs never move together.

    `claims` maps a gate name to its `proves` line — passed in rather than read
    from the config, because the claim in force *now* may differ from the one
    the recorded runs were produced under, and the report is about the current
    declaration.

    A pair is reported only when it has shared at least `min_support` *transitions*
    — runs after the first, which is where a comparison exists — and **never
    moved together** in any of them. One move together out of five is a
    coincidence; zero out of five is a pattern, and the report says which.

    **A silent window is a hole, and the reason line says so.** When no
    transition in the window moved either gate, there is nothing to compare:
    the pair is unmeasured, not clean. It is reported, because the alternative
    is what the module did before — print "have watched at least one change
    together" over a history in which neither gate ever watched a change, which
    is a positive claim built on no observation. The line distinguishes the two
    cases, so a pair that moved apart on every exercised transition reads
    differently from a pair that was never exercised at all.
    """
    by_claim: dict[str, list[str]] = {}
    for name, claim in claims.items():
        if claim.strip():
            by_claim.setdefault(claim.strip(), []).append(name)

    observations = _observations(run_dir)
    out: list[Hole] = []
    for claim, names in sorted(by_claim.items()):
        if len(names) < 2:
            continue
        for i, left in enumerate(sorted(names)):
            for right in sorted(names)[i + 1 :]:
                a, b = observations.get(left), observations.get(right)
                if not a or not b:
                    continue
                # Transitions, not runs: the first shared run has no predecessor,
                # so a pair sharing `r` runs offers `r - 1` comparisons. Counting
                # runs would report one more piece of evidence than was examined,
                # and the threshold would fire a run early.
                window = _window(a, b)
                if window.transitions < min_support:
                    continue
                if window.together:
                    continue
                if not window.moved:
                    reason = (
                        f"both claim {claim!r}, and across {window.transitions} "
                        "shared runs neither gate's declared inputs ever changed — "
                        "the pair is unmeasured, not redundant. No edit has ever "
                        "put this claim to the test."
                    )
                else:
                    reason = (
                        f"both claim {claim!r}, and their declared inputs moved "
                        f"together in 0 of {window.transitions} runs ({window.moved} "
                        "of them exercised the pair, in opposite directions) — one is "
                        "watching changes the other never sees"
                    )
                out.append(Hole((left, right), claim, window.transitions, window.moved, reason))
    return out


def examined_pairs(run_dir: Path, claims: dict[str, str], *, min_support: int = MIN_SUPPORT) -> int:
    """How many same-claim pairs had enough shared history to be compared.

    The denominator for `report`, and the reason a quiet report is readable: a
    run with nothing to compare says so rather than reporting a clean result.

    "Enough history" is enough *transitions*, and it is the same interval
    `holes` counts over — one computation, `_window`, so the numerator and the
    denominator cannot describe different questions. Any pair counted here that
    never moved together is a hole, so reaching `report`'s clean branch means
    every counted pair genuinely watched a change together; the sentence is true
    by construction rather than by hope.
    """
    by_claim: dict[str, list[str]] = {}
    for name, claim in claims.items():
        if claim.strip():
            by_claim.setdefault(claim.strip(), []).append(name)
    observations = _observations(run_dir)
    count = 0
    for names in by_claim.values():
        for i, left in enumerate(sorted(names)):
            for right in sorted(names)[i + 1 :]:
                a, b = observations.get(left), observations.get(right)
                # `_window`, the same interval `holes` counts over. This said
                # `min(len(a), len(b)) - 1`, so the denominator and the numerator
                # were computed from different run sets — and a denominator that
                # disagrees with its numerator is how "no hole found in 0 pairs
                # examined" reads as a clean result.
                if a and b and _window(a, b).transitions >= min_support:
                    count += 1
    return count


def claimed_pairs(claims: dict[str, str]) -> int:
    """Gate pairs that make the same `proves` claim — the population this
    module's history check is drawn from.

    Separate from `examined_pairs` because the two zeros mean different things.
    No shared history is a fact about the runs; no shared claim is a fact about
    the config, and a report that prints the first for the second sends the
    operator looking for runs that would never have helped.
    """
    by_claim: dict[str, list[str]] = {}
    for name, claim in claims.items():
        if claim.strip():
            by_claim.setdefault(claim.strip(), []).append(name)
    return sum(len(names) * (len(names) - 1) // 2 for names in by_claim.values())


def report(found: list[Hole], *, examined: int = 0, claimed: int | None = None) -> str:
    """The finding, or a statement of what was actually looked at.

    `examined` is the number of gate pairs that had enough history to compare,
    and `claimed` the number that share a `proves` line at all. Zero and "no
    hole" are different answers — the first says the question was never put,
    the second says it was answered — and a report that prints "every pair has
    watched a change together" from no history at all is a positive claim built
    on nothing. That is the fail-toward-clean shape this whole tool exists to
    refuse, and it would be embarrassing here of all places.

    The two zeros are also different from each other. This repo has 33 runs and
    31 shared transitions between `ruff` and `ruff-format`, and the report still
    said "there are none to ask it of" — because no two gates here claim the
    same thing, so no pair is ever compared. The message named the missing
    history, which is the one resource the operator could not have supplied.
    """
    if not found:
        if claimed == 0:
            return (
                "no two gates claim the same jurisdiction — every `proves` line "
                "is unique, so there is no pair for the history check to compare. "
                "This is a fact about the config, not about the runs."
            )
        if not examined:
            return (
                "no pair of gates has enough shared history to compare — this "
                "asks a question about runs, and there are none to ask it of."
            )
        return (
            f"no coverage hole found: all {examined} pair(s) of gates claiming "
            "the same jurisdiction have watched at least one change together."
        )
    lines = [
        "COVERAGE HOLES — gates claiming the same jurisdiction, never watching the same change:",
        "",
    ]
    for hole in found:
        lines.append(f"  {hole.gates[0]} + {hole.gates[1]}")
        lines.append(f"    {hole.reason}")
    lines.append("")
    lines.append(
        "Divergent inputs are not a defect — two gates may legitimately watch "
        "different trees. Read each pair against what its `proves` line claims, "
        "and fix the claim or the `touches` globs. Correlation over a handful of "
        "runs is not causation."
    )
    return "\n".join(lines)


@dataclass(frozen=True)
class Undeclared:
    """A path a gate demonstrably depends on that its `touches` does not name.

    The single-gate half of the same question `Hole` asks of a pair. A gate's
    `touches` is its declared jurisdiction: the selector uses it to decide which
    gates a diff can affect, the cache uses it to decide when a result is stale,
    and `--observe` reports reads outside it. A path the gate reacts to but does
    not declare is therefore a gate the tool will *skip* when that path changes,
    and a run that skips a gate reads exactly like a run whose gate passed.

    Unlike a `Hole` this is not a judgement call. A hole is two gates that may
    legitimately watch different trees; an undeclared path is a gate that has
    been *watched* depending on something outside the set it claims.
    """

    gate: str
    path: str
    why: str


#: Suffixes that name a script a command can execute. A *set*, because a checker
#: that enumerates one spelling of "runs a file" is the bug wearing the gate's
#: clothes: `.py`-only missed `bash scripts/ci_canary.sh`, which is the same
#: declaration a `python` line makes and the same skip when it changes.
#:
#: Deliberately not "every word with a slash". `uv run ruff check .` and
#: `uv run pytest -q` name no file, and `--only a/b` would be read as one. The
#: suffix is what distinguishes "this word is a path to a file" from "this word
#: is an argument", and it is a reading of the command, not of the disk — the
#: function has no root and must answer for a config whose scripts may not be
#: checked out yet.
_SCRIPT_SUFFIXES = (
    ".py",
    ".sh",
    ".bash",
    ".zsh",
    ".rb",
    ".pl",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".ps1",
)


def _script(word: str) -> str | None:
    """`word` as a repo-relative script path, or `None` if it is not one.

    Two spellings normalised, both of which broke this check once:

    * A leading `./`. `./scripts/ci_canary.py` and `scripts/ci_canary.py` are the
      same file, and `globs.matches` does not read them the same way — so a gate
      that *had* declared `scripts/**/*.py` was reported as undeclared for
      spelling its own command with a dot-slash. A checker that flags correct
      content teaches its operator to ignore it.
    * The absolute form is skipped rather than reported. A script outside the
      repository cannot be covered by `touches` at all, so a finding about it is
      one no edit can clear — a gate that can never pass is indistinguishable
      from no gate.
    * The home-relative form (`~/.claude/scripts/docs_qa.py`) is the same case
      as the absolute one: `~` resolves outside the repository, no `touches`
      glob can name it, and the selector cannot watch it. Skipping it is the
      only finding-free reading.
    """
    if word.startswith("/") or word.startswith("~") or "/" not in word:
        return None
    if not word.endswith(_SCRIPT_SUFFIXES):
        return None
    return word[2:] if word.startswith("./") else word


def undeclared_inputs(gates: object) -> list[Undeclared]:
    """Paths a gate depends on by demonstration, outside its `touches`.

    Two sources, both evidence rather than inference:

    * The gate's own command, when it names a script (`scripts/ci_canary.py`,
      `scripts/ci_canary.sh`). The runner executes that file, so a change to it
      changes the verdict.
    * Its `falsify` mutation's `file`. The gate has been watched failing on a
      change to that path — that is what the proof *is* — so the path is inside
      its jurisdiction by demonstration.

    This closes the direction D24 left open. The spec asked for `proves` to be
    validated against behaviour, and `proves` is a sentence no machine can read.
    What a machine can read is the relation between the claim's two
    machine-checkable halves: `touches` (what I depend on) and the two things
    that demonstrate dependence (what I run, what I have been shown to fail on).
    A gate whose `proves` is false about its own inputs is exactly the gate this
    finds.

    `gates` is a `config.Project`'s tuple; typed loosely to keep this module
    free of a config import, which would be a cycle.
    """
    from .globs import matches

    out: list[Undeclared] = []
    for gate in gates:  # type: ignore[attr-defined]
        touches = tuple(getattr(gate, "touches", ()) or ())
        if not touches:
            # A gate declaring no inputs runs every time by design; there is no
            # jurisdiction for a path to fall outside of.
            continue
        # The script the command runs, when it names one.
        for word in str(getattr(gate, "run", "")).split():
            script = _script(word)
            if script is not None and not matches(script, touches):
                out.append(
                    Undeclared(
                        gate.name,
                        script,
                        "the gate's own command runs this file, so a change to it "
                        "changes the verdict — and `touches` does not name it, so the "
                        "selector skips this gate when it changes and the run reads clean",
                    )
                )
        # The file its falsification mutates.
        falsify = getattr(gate, "falsify", None) or {}
        target = falsify.get("file") if isinstance(falsify, dict) else None
        if isinstance(target, str) and target and not matches(target, touches):
            out.append(
                Undeclared(
                    gate.name,
                    target,
                    "the gate has been watched failing on a mutation to this file — "
                    "that is what its `falsify` proof is — so the path is inside its "
                    "jurisdiction by demonstration, and `touches` does not name it",
                )
            )
    return out


def jurisdiction_report(found: list[Undeclared]) -> str:
    """The undeclared paths, or a statement that every gate declares its inputs."""
    if not found:
        return "every gate declares the paths its command and its proof depend on."
    lines = [
        "UNDECLARED INPUTS — a gate depends on a path its `touches` does not name:",
        "",
    ]
    for item in found:
        lines.append(f"  {item.gate}  <-  {item.path}")
        lines.append(f"    {item.why}")
    lines.append("")
    lines.append(
        "Fix the declaration, not the check: add the path to the gate's `touches` "
        "globs. Until then the selector may skip this gate for a change that "
        "alters what it checks."
    )
    return "\n".join(lines)
