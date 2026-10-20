"""Which changed file makes this gate fail.

A failing gate hands the operator a forty-line tail and a diff. Neither says
which of the changed files the gate is actually reacting to, and the question
"is it my change or is it the environment" is the one that decides whether they
read the tail at all.

The answer here is experimental rather than inferred: apply subsets of the
changed files to a scratch tree checked out at a revision that passes, run the
gate, and narrow the subset. The output is a claim of the form "this gate fails
when only `services/auth.py` carries the change" — and it is a *measurement*,
because every probe is a real run of the gate.

**The endpoints are confirmed, and that is the whole design.** A bisect over an
unverified premise is a search for an answer to a question nobody checked: if
the baseline does not pass, or the full change does not fail, there is nothing
to narrow and the tool refuses with which endpoint broke. This is the same rule
as a canary — a gate you have never watched fail is not evidence — applied to
the search itself. It also makes the scratch tree self-checking: the empty
subset passing proves the tree can run the gate at all, so a missing virtualenv
is reported as a broken mechanism rather than as a cause.

**The monotonicity assumption is named, not hidden.** Bisection assumes the
failure survives every superset of the file set that causes it. That is usually
true and not always: a change split across two files can need both halves, and
then neither half alone reproduces and the search cannot descend. When that
happens the result says so instead of picking a half, because a coin flip
presented as an attribution is worse than "the cause spans both".
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import sandbox
from .config import Gate, Project
from .runner import DEFAULT_TIMEOUT, GuardedRefusal, _kill_group, gate_environment
from .select import changed_files

#: Directories a gate needs but that are not part of the source, linked rather
#: than copied: a `.venv` is hundreds of megabytes and copying it per probe
#: would make the feature cost more than the wall clock it saves. Linked, not
#: ignored — a scratch tree without an interpreter fails every probe for a
#: reason that has nothing to do with the diff, and the empty-subset endpoint
#: would then refuse for the wrong cause.
_LINKED = (".venv", "venv", ".tox", "node_modules")

#: Directories never worth carrying into a probe tree. The shared list from
#: `sandbox`, not a local spelling of it: three copiers each had their own and
#: two of them disagreed, which is how a 29 GB `target/` came to be copied on
#: every falsification run.
_SKIPPED = sandbox.SCRATCH_EXCLUDES

#: Probes allowed by default. Each one is a real gate run, so this is a wall
#: clock budget, and eight halves the space 256-fold — enough for a normal
#: change set. A larger diff is truncated from the front rather than silently
#: searched, and the truncation is reported.
DEFAULT_PROBES = 8


class AttributionError(Exception):
    """The search could not run at all, so no attribution is a clean answer.

    Raised when the guard refuses the gate's datastore. A refusal folded into
    `Probe.failed` would be attributed to whichever files the probe happened to
    apply, which is a finding about the diff invented from a finding about the
    configuration.
    """


@dataclass(frozen=True)
class Probe:
    """One run of the gate against one subset of the changed files."""

    files: tuple[str, ...]
    failed: bool
    seconds: float
    detail: str = ""


@dataclass(frozen=True)
class Attribution:
    """What the search established, and what it could not."""

    gate: str
    base: str
    #: The smallest subset found whose presence reproduces the failure.
    implicated: tuple[str, ...] = ()
    #: Changed files that were not implicated. Empty when the search could not
    #: narrow, which is a different claim from "these are innocent".
    cleared: tuple[str, ...] = ()
    probes: tuple[Probe, ...] = ()
    #: Non-empty when the search refused or could not conclude. Always the
    #: reason, never a bare failure: "the baseline does not pass here" and "no
    #: single half reproduces it" call for different next steps.
    reason: str = ""
    #: True when the gate was shown to fail *at `base` itself*, before any
    #: changed file was applied. The report used to head every result with
    #: "failing since <base>", which asserted exactly this — including for a
    #: search that established the opposite, and for one that never got far
    #: enough to ask. It is a separate fact from `reason`, because the same
    #: "nothing to narrow" conclusion follows from a gate that already failed
    #: and from a diff that cannot be computed, and only the first says the
    #: failure predates the change.
    failed_at_base: bool = False

    @property
    def conclusive(self) -> bool:
        return bool(self.implicated) and not self.reason


def _link_heavy_dirs(source: Path, tree: Path) -> None:
    for name in _LINKED:
        origin = source / name
        if not origin.is_dir():
            continue
        target = tree / name
        if target.exists():
            continue
        try:
            target.symlink_to(origin.resolve(), target_is_directory=True)
        except OSError:
            # A filesystem that refuses the link is not a reason to fail the
            # search: the endpoint probe will say whether the tree can run the
            # gate, which is the fact that matters.
            pass


def _at_revision(root: Path, rev: str, path: str) -> bytes | None:
    """The content of `path` at `rev`, or `None` when it is not there.

    `None` means "this file is new in the change", which is a different thing
    from an empty file and must stay different: a probe that omits a new file
    has to remove it, not write an empty one.
    """
    proc = subprocess.run(
        ["git", "show", f"{rev}:{path}"], cwd=root, capture_output=True, check=False
    )
    return proc.stdout if proc.returncode == 0 else None


def _run_gate(project: Project, gate: Gate, root: Path, log: Path) -> int:
    """Run the gate in `root`, returning its exit code. `-9` is the timeout."""
    env = gate_environment(project, gate)
    plan = sandbox.plan(gate, project.source.parent if project.source else None)
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            plan.command,
            shell=True,
            cwd=root,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        try:
            return proc.wait(timeout=gate.timeout or DEFAULT_TIMEOUT)
        except subprocess.TimeoutExpired:
            # The process *group*, not the process: the shell is the direct
            # child and the real work is its grandchild, and a probe that left
            # `pytest` running against the same database would make the next
            # probe fail with a deadlock in a table it never touches.
            _kill_group(proc)
            proc.wait()
            return -9


def attribute(
    project: Project,
    gate: Gate,
    root: Path,
    run_dir: Path,
    *,
    base: str,
    budget: int = DEFAULT_PROBES,
) -> Attribution:
    """Narrow a gate's failure to the changed files that cause it.

    `base` must be a revision at which this gate passes. It is checked, not
    trusted: the first probe applies nothing and must pass, and the second
    applies everything and must fail.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    changed = changed_files(root, base)
    if changed is None:
        return Attribution(
            gate.name,
            base,
            reason=f"cannot compute a diff against {base!r}: not a repository, "
            "or the revision is unknown",
        )
    # A file deleted by the change cannot be "applied" onto the base tree. Left
    # out of the search and named in the reason, because silently dropping it
    # would make the implicated set look complete when a whole file is missing
    # from the question.
    present = tuple(sorted(f for f in changed if (root / f).is_file()))
    gone = tuple(sorted(f for f in changed if not (root / f).is_file()))
    if not present:
        return Attribution(
            gate.name, base, reason=f"nothing to bisect: no changed file exists at {root}"
        )

    candidates, truncated = present[: 2**budget], present[2**budget :]
    scratch = Path(tempfile.mkdtemp(prefix=f"llocal-ci-attribute-{gate.name}-"))
    probes: list[Probe] = []
    try:
        tree = scratch / "tree"
        shutil.copytree(
            root,
            tree,
            symlinks=True,
            ignore=shutil.ignore_patterns(*_SKIPPED, *_LINKED),
        )
        _link_heavy_dirs(root, tree)
        # The base content of every candidate, read from the *revision* rather
        # than from the working tree. The scratch tree is a copy of the working
        # tree, so reading it back would capture the change itself and every
        # probe would apply the whole diff — a search that narrows nothing and
        # reports the first file it looked at. `git show` is also the safe way
        # to compare against an older revision: the change and the probe patch
        # are both uncommitted in the same file, so a `git checkout --` that
        # reverts one reverts the other.
        base_content: dict[str, bytes | None] = {
            name: _at_revision(root, base, name) for name in candidates
        }

        def apply(files: tuple[str, ...]) -> None:
            for name in candidates:
                target = tree / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if name in files:
                    target.write_bytes((root / name).read_bytes())
                    continue
                original = base_content[name]
                if original is None:
                    # The file is new in the change and not in this subset: it
                    # must be *absent* from the probe tree, not stale from the
                    # previous probe. Leaving it behind makes every later probe
                    # measure the union of everything probed so far.
                    target.unlink(missing_ok=True)
                else:
                    target.write_bytes(original)

        def probe(files: tuple[str, ...]) -> bool:
            apply(files)
            index = len(probes) + 1
            started = time.monotonic()
            try:
                code = _run_gate(project, gate, tree, run_dir / f"probe-{index}.log")
            except GuardedRefusal as exc:
                # A refusal is not a probe result, and folding it into
                # `failed` would attribute the failure to whichever files the
                # probe happened to apply. Raised as an `AttributionError` so
                # the CLI reports the DSN rather than a diff.
                raise AttributionError(
                    f"the guard refused this gate, so no probe was run: {exc}"
                ) from None
            probes.append(
                Probe(
                    files=files,
                    failed=code != 0,
                    seconds=time.monotonic() - started,
                    detail=f"exit {code}" if code >= 0 else "timed out",
                )
            )
            return code != 0

        # Endpoint 1: nothing applied must pass. This is both the premise of the
        # search and the proof that the scratch tree can run the gate at all.
        if probe(()):
            return Attribution(
                gate.name,
                base,
                probes=tuple(probes),
                failed_at_base=True,
                reason=(
                    f"the gate does not pass at {base} with no changed file applied, so "
                    "there is no regression to narrow. Either the baseline is wrong or "
                    "the scratch tree cannot run this gate — read the probe log."
                ),
            )
        # Endpoint 2: everything applied must fail.
        if not probe(candidates):
            return Attribution(
                gate.name,
                base,
                probes=tuple(probes),
                reason=(
                    "the gate passes with every changed file applied, so the failure is "
                    "not in this diff — it is in the environment or the working tree"
                ),
            )

        implicated, reason = _search(probe, candidates)
        # Only files the search actually *varied* can be cleared. A file past
        # the budget was never applied in any probe — `apply` walks `candidates`
        # alone, so it kept its changed content in every tree the gate saw — and
        # naming it here said "made no difference" about a file no probe ever
        # asked a question of. The report contradicted itself: `f3.txt` appeared
        # under "made no difference" and under "outside the probe budget and
        # were not searched" in the same output, which is how a reader learns to
        # distrust the whole block.
        cleared = tuple(f for f in candidates if f not in implicated)
        notes = [reason] if reason else []
        if truncated:
            notes.append(
                f"{len(truncated)} changed file(s) were outside the probe budget and were "
                "not searched"
            )
        if gone:
            notes.append(f"{len(gone)} deleted file(s) cannot be applied: {', '.join(gone[:3])}")
        return Attribution(
            gate.name,
            base,
            implicated=implicated,
            cleared=cleared,
            probes=tuple(probes),
            reason="; ".join(notes),
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _search(
    probe: Callable[[tuple[str, ...]], bool], candidates: tuple[str, ...]
) -> tuple[tuple[str, ...], str]:
    """Halve the candidate set until one file, or until neither half reproduces.

    The recursion's invariant is that `candidates` fails. Each step splits it
    and probes the halves; a half that fails becomes the new candidate set. When
    neither half fails alone the invariant cannot be maintained downward, which
    means the failure needs files from both — and that is reported rather than
    resolved arbitrarily.
    """
    if len(candidates) <= 1:
        return candidates, ""
    mid = len(candidates) // 2
    left, right = candidates[:mid], candidates[mid:]
    if probe(left):
        return _search(probe, left)
    if probe(right):
        return _search(probe, right)
    return candidates, (
        "no single half reproduces the failure on its own: the cause spans files in "
        "both halves, so no one file is implicated"
    )


def report(result: Attribution) -> str:
    """The attribution as an operator reads it.

    The heading states what the search established, not what it was asked. A
    result with no implicated file is headed `not attributed`, because
    "failing since <base>" was asserted over a search whose whole finding was
    that the gate does not fail here — and over one that never ran a probe.
    """
    if not result.implicated:
        # The head says which fact the search established. "failing since
        # <base>" is true only when the gate was *observed* failing there, and
        # it was printed over results whose finding was the opposite — a gate
        # that passes with the whole diff applied, or a diff that could not be
        # computed at all.
        head = (
            f"{result.gate}: already failing at {result.base}"
            if result.failed_at_base
            else f"{result.gate}: no failure to attribute"
        )
        return f"{head}\n  NOT ATTRIBUTED — {result.reason or 'nothing to narrow'}"
    head = f"{result.gate}: failing since {result.base}"
    lines = [head]
    if len(result.implicated) == 1:
        lines.append(f"  fails iff {result.implicated[0]} carries the change")
    else:
        lines.append("  fails iff all of these carry the change:")
        lines.extend(f"    {name}" for name in result.implicated)
    if result.cleared:
        lines.append(f"  {len(result.cleared)} other changed file(s) made no difference:")
        lines.extend(f"    {name}" for name in result.cleared[:5])
        if len(result.cleared) > 5:
            lines.append(f"    … and {len(result.cleared) - 5} more")
    if result.reason:
        lines.append(f"  caveat: {result.reason}")
    lines.append(f"  {len(result.probes)} probe(s), each a real run of the gate")
    return "\n".join(lines)
