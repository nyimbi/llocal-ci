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
    reason: str


def _observations(run_dir: Path) -> dict[str, list[tuple[str, str]]]:
    """Per gate, `(run id, input digest)` for every run it actually executed.

    Ordered oldest-first by manifest name, which is the run id and therefore
    sorts chronologically. Cached and skipped results are dropped: a cached
    result is a claim about an earlier tree, and a skip observed nothing, so
    neither is evidence about what this gate looks at *now*.

    The run id travels with the digest because the two gates' series are almost
    never the same length. A gate that was skipped, cached or added later
    observes a subset of the runs the other one did, so index `i` in one list is
    a different run than index `i` in the other — and `_agree` compares the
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


def _agree(left: list[tuple[str, str]], right: list[tuple[str, str]]) -> int:
    """Runs where both gates saw a change, or both saw none.

    Agreement is not "the same digest" — two gates watching different trees will
    nearly never share a digest. It is "moved together": either both inputs
    changed since the previous run, or neither did. That is the property a
    coverage claim needs, because a pair that never changes together cannot be
    exercised by one edit.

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
    """
    left_by_run = dict(left)
    right_by_run = dict(right)
    shared = sorted(set(left_by_run) & set(right_by_run))
    agree = 0
    for previous, current in zip(shared, shared[1:]):
        moved_left = left_by_run[current] != left_by_run[previous]
        moved_right = right_by_run[current] != right_by_run[previous]
        if moved_left == moved_right:
            agree += 1
    return agree


def _comparable(left: list[tuple[str, str]], right: list[tuple[str, str]]) -> int:
    """Transitions available to `_agree`: shared runs, minus the first.

    The denominator, and it must be the same interval `_agree` counts over. The
    first shared run has no predecessor to compare against, so a pair sharing
    `r` runs offers `r - 1` comparisons. Counting anything else would report one
    more piece of evidence than was examined — and under the old index
    alignment it counted runs one gate never observed at all.
    """
    return max(0, len(set(dict(left)) & set(dict(right))) - 1)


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
    — runs after the first, which is where a comparison exists — and agreed on
    **none** of them. One agreement out of five is a coincidence; zero out of
    five is a pattern, and the report says which.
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
                transitions = _comparable(a, b)
                if transitions < min_support:
                    continue
                agree = _agree(a, b)
                if agree:
                    continue
                out.append(
                    Hole(
                        (left, right),
                        claim,
                        transitions,
                        f"both claim {claim!r}, and their declared inputs moved "
                        f"together in {agree} of {transitions} runs — one is "
                        "watching changes the other never sees",
                    )
                )
    return out


def examined_pairs(
    run_dir: Path, claims: dict[str, str], *, min_support: int = MIN_SUPPORT
) -> int:
    """How many same-claim pairs had enough shared history to be compared.

    The denominator for `report`, and the reason a quiet report is readable: a
    run with nothing to compare says so rather than reporting a clean result.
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
                # `_comparable`, the same interval `holes` counts over. This
                # said `min(len(a), len(b)) - 1`, so the denominator and the
                # numerator were computed from different run sets — and a
                # denominator that disagrees with its numerator is how "no hole
                # found in 0 pairs examined" reads as a clean result.
                if a and b and _comparable(a, b) >= min_support:
                    count += 1
    return count


def report(found: list[Hole], *, examined: int = 0) -> str:
    """The finding, or a statement of what was actually looked at.

    `examined` is the number of gate pairs that had enough history to compare.
    Zero and "no hole" are different answers — the first says the question was
    never put, the second says it was answered — and a report that prints
    "every pair has watched a change together" from no history at all is a
    positive claim built on nothing. That is the fail-toward-clean shape this
    whole tool exists to refuse, and it would be embarrassing here of all
    places.
    """
    if not found:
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
        "COVERAGE HOLES — gates claiming the same jurisdiction, never watching "
        "the same change:",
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
