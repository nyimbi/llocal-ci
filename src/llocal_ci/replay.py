"""Re-execute a recorded run and assert the results match.

A manifest says what a run observed. It cannot say whether the observation
repeats — and "it passed when I ran it" is the sentence every flaky gate is
built on. Replay re-runs the same gates against the same tree and compares the
verdicts, which turns a suspicion about non-determinism into a measurement:
a gate that failed in the record and passes on replay differed, by proof rather
than by hunch.

Five verdicts, and the boundaries between them are the whole content of this
module:

* ``SAME`` — the recorded status reproduced.
* ``DIFFERED`` — it did not. This is the finding, and it exits non-zero.
* ``EXCUSED`` — the recorded status was not a claim about the tree, so there is
  nothing to reproduce. Each exclusion carries its own reason and is printed,
  because a gate dropped from a comparison without a line saying why is a gate
  the reader will assume was compared.
* ``GONE`` — the record names a gate the config no longer declares, so the
  evidence of that run cannot be reproduced at all.
* ``ADDED`` — the config declares a gate the record never ran. The comparison is
  partial, and saying so is the difference between a report and a reassurance.

Three rules keep it from lying, and each is a way the naive version does:

**The cache is off.** A replay that served a cache hit would report ``SAME`` for
a gate that never executed — the exact failure this tool exists to catch, one
level up. A cache hit is a claim about a previous run; replay asks about *this*
tree.

**The tree is checked first.** Replaying against a different tree is not a
replay of that run, and reporting "the results differ" there is a finding about
the operator's editing rather than about the gate. It refuses, and ``--force``
is the acknowledgement that you want the comparison anyway.

**Nothing comparable is not success.** A record whose every gate was cached or
skipped compares nothing, and exits ``3`` — the tool's own defect class, and the
one reading that must never be available for "nothing ran" is "clean".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .config import Gate, Project
from .history import seconds_of, stamp_of
from .registry import decide
from .runner import Run, run_gates, tree_hash, write_manifest

#: Statuses that are a claim about *this* tree, and so must reproduce.
#:
#: The rest are excluded, each for its own reason:
#:
#: * `CACHED` is a claim about an earlier run. Replay runs with the cache off,
#:   so a recorded `CACHED` cannot be reproduced even in principle.
#: * `SKIP` is a fact about the machine. A database that was down for the
#:   recorded run and is up now is not a difference in the tree.
#: * `FLAKY` and `UNSTABLE` are the manifest's own admission that the gate does
#:   not agree with itself. Reproducing that is not evidence, and failing to
#:   reproduce it is not a finding.
REPRODUCIBLE = frozenset({"PASS", "FAIL"})

SAME = "SAME"
DIFFERED = "DIFFERED"
EXCUSED = "EXCUSED"
GONE = "GONE"
ADDED = "ADDED"

_EXCLUSIONS = {
    "CACHED": "a claim about an earlier run, and replay runs with the cache off",
    "SKIP": "a fact about the machine, not about the tree",
    "FLAKY": "the record already says this gate disagrees with itself",
    "UNSTABLE": "the record already says this gate disagrees with itself",
}

#: A duration factor worth a line. Below this, a replay's timing difference is
#: noise from whatever else the machine was doing.
_SLOW_FACTOR = 2.0


class ReplayError(Exception):
    """The run to replay cannot be read, or is not a run of this tree."""


@dataclass(frozen=True)
class Recorded:
    run_id: str
    path: Path
    tree: str
    config_sha256: str
    started: str
    #: Gate name to status, in the manifest's own order — which is declaration
    #: order, so a report built from it reads the same as the run it describes.
    statuses: dict[str, str]
    #: Gate name to recorded duration, or `None` when the manifest's value could
    #: not be read as one. Not `0.0`: a gate that exits instantly records a real
    #: zero, so a zero sentinel would make "no duration in the record" and "a
    #: very fast gate" the same value — and `_timing` compares against a
    #: threshold, so a fabricated zero silently reads as "nothing to compare".
    seconds: dict[str, float | None]

    def names(self) -> list[str]:
        return list(self.statuses)


@dataclass(frozen=True)
class Comparison:
    gate: str
    recorded: str
    observed: str
    verdict: str
    why: str = ""

    def line(self) -> str:
        left = f"{self.recorded} -> {self.observed}" if self.observed else self.recorded
        tail = f" — {self.why}" if self.why else ""
        return f"  {self.verdict:8} {self.gate:24} {left}{tail}"


def _manifests(run_dir: Path) -> list[tuple[str, dict]]:
    """Every readable manifest under `run_dir`, oldest first by its own clock."""
    found: list[tuple[str, dict]] = []
    for path in sorted(run_dir.glob("*/manifest.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # an unreadable manifest is no evidence, and must not crash
        if not isinstance(data, dict):
            continue
        found.append((stamp_of(data), {**data, "_path": str(path)}))
    found.sort(key=lambda pair: (pair[0], pair[1]["_path"]))
    return found


def latest(run_dir: Path) -> str:
    """The newest recorded run id, or `ReplayError` when there is none."""
    found = _manifests(run_dir)
    if not found:
        raise ReplayError(f"no recorded run under {run_dir}")
    return Path(found[-1][1]["_path"]).parent.name


def load(run_dir: Path, run_id: str) -> Recorded:
    """Read one run's manifest, or raise `ReplayError` naming what is wrong."""
    if run_id in ("", "latest"):
        run_id = latest(run_dir)
    path = run_dir / run_id / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReplayError(f"no manifest at {path}") from None
    except (OSError, ValueError) as exc:
        raise ReplayError(f"{path} is not readable as a manifest: {exc}") from None
    # A manifest that parses is not a manifest that is an object. The entry
    # check below is already strict — a gate entry with no name is refused — but
    # `data.get` on a top-level list raised `AttributeError` before it was
    # reached, and `main` reports an escaping exception as exit **1**, the code
    # for "a gate failed, the tree is broken". A malformed manifest is a
    # `ReplayError`, like the unreadable case one line up.
    if not isinstance(data, dict):
        raise ReplayError(
            f"{path} is not a manifest: it parses as {type(data).__name__}, not an object."
        )
    gates = data.get("gates")
    if not isinstance(gates, list) or not gates:
        raise ReplayError(f"{path} records no gate, so there is nothing to replay")
    statuses: dict[str, str] = {}
    seconds: dict[str, float | None] = {}
    for entry in gates:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise ReplayError(f"{path} has a gate entry with no name")
        statuses[str(entry["name"])] = str(entry.get("status", ""))
        seconds[str(entry["name"])] = seconds_of(entry)
    return Recorded(
        run_id=run_id,
        path=path,
        tree=str(data.get("tree", "")),
        config_sha256=str(data.get("config_sha256", "")),
        started=str(data.get("started", "")),
        statuses=statuses,
        seconds=seconds,
    )


def compare(recorded: Recorded, run: Run, *, gates: tuple[Gate, ...]) -> list[Comparison]:
    """Recorded status against observed status, one row per gate.

    Iterates the *record* rather than the run, so a gate the config has since
    dropped appears as `GONE` instead of vanishing — the row that is missing
    from a comparison is the one the reader never learns was missing.
    """
    observed = {r.name: r for r in run.results}
    declared = {g.name for g in gates}
    rows: list[Comparison] = []
    for name, was in recorded.statuses.items():
        if name not in declared:
            rows.append(Comparison(name, was, "", GONE, "the config no longer declares this gate"))
            continue
        if was not in REPRODUCIBLE:
            # `observed` is left empty, as it is for GONE and ADDED. It used to
            # carry the replay's own result, and `line()` renders `recorded ->
            # observed` whenever it is non-empty — so a cached record printed
            # `EXCUSED  a  CACHED -> PASS`, a green status the record never
            # asserted, on the one row whose whole meaning is that nothing was
            # compared. The status column is where the eye goes.
            rows.append(
                Comparison(
                    name,
                    was,
                    "",
                    EXCUSED,
                    _EXCLUSIONS.get(was, "not a claim about the tree"),
                )
            )
            continue
        now = observed.get(name)
        if now is None:
            rows.append(Comparison(name, was, "", GONE, "the replay produced no result"))
            continue
        if now.status == was:
            rows.append(Comparison(name, was, now.status, SAME, _timing(recorded, name, now)))
            continue
        rows.append(
            Comparison(
                name,
                was,
                now.status,
                DIFFERED,
                f"same tree, different verdict — {name} is not deterministic",
            )
        )
    for name in sorted(declared - set(recorded.statuses)):
        rows.append(Comparison(name, "", "", ADDED, "not in the record, so not compared"))
    return rows


def _timing(recorded: Recorded, name: str, now) -> str:
    """A line only when the duration moved by a factor worth noticing.

    A record whose duration could not be read says so instead of saying nothing.
    `recorded.seconds` used to be built with `seconds_of(entry) or 0.0`, so a
    manifest that recorded `"12s"` loaded as `0.0`; `before < 0.5` then returned
    `""` and a real ten-fold slowdown was reported as *no timing change at all*.
    A fabricated zero does not merely omit a finding, it manufactures the
    silence that hides one — and the whole point of a replay is to notice that
    the same verdict now costs more. The unreadable case is named, because the
    alternative to naming it is a clean row over a comparison never made.
    """
    before = recorded.seconds.get(name, None)
    if before is None:
        return "the record has no readable duration for this gate, so the timing was not compared"
    after = now.seconds
    if before < 0.5 or after <= 0.0:
        return ""
    factor = after / before
    if factor >= _SLOW_FACTOR:
        return f"same verdict, {factor:.1f}x slower ({before:.1f}s -> {after:.1f}s)"
    if factor <= 1 / _SLOW_FACTOR:
        return f"same verdict, {1 / factor:.1f}x faster ({before:.1f}s -> {after:.1f}s)"
    return ""


def exit_code(rows: list[Comparison]) -> int:
    """`1` for a difference, `3` when nothing was comparable, else `0`.

    `3` is not a shade of `1`: a record of cached and skipped gates compared
    nothing, and the operator's next move is to run the gates rather than to
    look for a flaky one.
    """
    if any(row.verdict == DIFFERED for row in rows):
        return 1
    if not any(row.verdict == SAME for row in rows):
        return 3
    return 0


def report(rows: list[Comparison], recorded: Recorded) -> str:
    lines = [f"replay of {recorded.run_id} (recorded {recorded.started or 'unknown'}):"]
    lines.extend(row.line() for row in rows)
    same = sum(1 for r in rows if r.verdict == SAME)
    differed = [r for r in rows if r.verdict == DIFFERED]
    lines.append("")
    if not same and not differed:
        lines.append("Nothing was comparable — which is not the same as everything reproducing.")
    elif differed:
        lines.append(
            f"{len(differed)} gate(s) differed on an identical tree: "
            + ", ".join(r.gate for r in differed)
        )
    else:
        lines.append(f"All {same} comparable gate(s) reproduced.")
    return "\n".join(lines)


def replay(
    project: Project,
    gates: tuple[Gate, ...],
    run_dir: Path,
    run_id: str,
    config: Path,
    *,
    force: bool = False,
) -> int:
    """Re-run a recorded run's gates and report what did not reproduce."""
    root = project.source.parent if project.source else None
    try:
        recorded = load(run_dir, run_id)
    except ReplayError as exc:
        print(f"cannot replay: {exc}")
        return 2

    observed_tree = tree_hash(root)
    if not recorded.tree:
        # An older manifest, predating the tree field. Refusing would make the
        # mode unusable on any history but today's, so the comparison goes ahead
        # — but it is not a replay of a known tree, and the reader is told which
        # claim they are holding. The tree check below is a refusal to compare
        # *two* trees; this is the case where there is only one, and silently
        # treating an absent digest as "matches" is the absent-input-reads-as-
        # agreement shape. `attest` refuses the same manifest outright, because
        # an attestation names an artifact and this does not.
        print(
            f"note: {recorded.run_id} records no tree digest, so the tree cannot "
            "be checked. The verdicts below are a comparison against whatever "
            "tree is checked out now, not a replay of a known one."
        )
        print()
    if recorded.tree and recorded.tree != observed_tree and not force:
        # A replay of a different tree is a comparison of two things, not a
        # replay. Refused by name rather than reported as a difference, because
        # "your gate is flaky" and "you have edited the file since" are
        # different findings and the second is not a defect in the gate.
        print(
            f"cannot replay {recorded.run_id}: it recorded tree {recorded.tree}, "
            f"and the tree is now {observed_tree}.\n"
            "Replaying a different tree is a comparison of two runs, not a replay "
            "of one. Commit or discard the change, or pass --replay-force to "
            "compare anyway."
        )
        return 2

    wanted = tuple(g for g in gates if g.name in recorded.statuses)
    if not wanted:
        print(
            f"cannot replay {recorded.run_id}: none of its {len(recorded.statuses)} "
            "gate(s) are declared in this config."
        )
        return 2

    print(f"replaying {recorded.run_id} — {len(wanted)} gate(s), cache off")
    print()
    # `use_cache=False` is load-bearing. A cache hit is a claim about a previous
    # run, so a replay that served one would report SAME for a gate that never
    # executed — this tool's own defect class, in the mode written to detect it.
    run = run_gates(project, decide(wanted, env=project.env), run_dir=run_dir, use_cache=False)
    write_manifest(run, project, config)

    rows = compare(recorded, run, gates=gates)
    print()
    print(report(rows, recorded))
    return exit_code(rows)
