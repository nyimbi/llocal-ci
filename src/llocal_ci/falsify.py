"""Prove each gate can fail, by making it fail on purpose.

A gate you have never watched fail is not evidence it can fail. The recorded
failures of this kind are not hypothetical: a `make ci` target that was a no-op
because `ci/` was a directory, a workflow file in a directory the host does not
read, a shell variable collision that ran zero of four groups and exited 0, a
`grep -v` filter that excluded the files the check owned. Each was green for
months and verified nothing.

`--canary` proves the *dispatcher* reports failure — every command becomes
`false`. That is a weaker claim than it reads as: it says the runner can report
a failure, not that any particular gate can produce one. This module closes the
gap. A gate declares a mutation:

    [[gates]]
    name = "types"
    run  = "uv run pyright libs/"
    falsify = { file = "libs/x/y.py", find = "def f() -> int:", replace = "def f() -> str:" }

The harness copies the tree to a scratch worktree, applies the mutation, runs
the gate, and asserts a non-zero exit. A gate whose mutation leaves it green is
reported `UNFALSIFIED`, which is a finding about the gate, not about the
mutation — the gate is not detecting the thing its declaration says it detects.

**The mutation must be disjoint from what the gate asserts**, not merely
different from it. A canary that renames `## Debt` to `## Debt spend` still
contains `## Debt`, so the assertion is satisfied and the canary proves
nothing. The `find` string is asserted present before the edit is attempted for
the same reason: a patch that does not apply is a canary that did not run, and
it looks exactly like a pass.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

from . import sandbox
from .config import Gate, Project
from .ledger import Proof, declaration_hash, record
from .runner import DEFAULT_TIMEOUT, GuardedRefusal, _kill_group, gate_environment, prepare_run_dir


@dataclass(frozen=True)
class Verdict:
    gate: str
    falsified: bool
    detail: str


def _apply(root: Path, mutation: dict[str, str]) -> str | None:
    """Apply the mutation in place; return an error string, or None on success."""
    target = mutation.get("file")
    if not target:
        return "`falsify` needs a `file`"
    path = root / target
    if not path.is_file():
        return f"falsify target {target} does not exist"
    before = path.read_text(encoding="utf-8")

    find = mutation.get("find")
    if find is not None:
        if find not in before:
            # A canary whose patch does not apply is a canary that did not run.
            # Asserting presence here is what stops "the gate is blind" from
            # being a false alarm about a gate that was never pointed anywhere.
            return f"falsify `find` string is not present in {target}; the patch would be a no-op"
        after = before.replace(find, mutation.get("replace", ""), 1)
    else:
        # No `find`: append. Used for gates that fail on any extra content —
        # a secrets scanner, a formatting check.
        after = before + mutation.get("append", "\n# falsify\n")

    if after == before:
        return "the mutation left the file unchanged"
    path.write_text(after, encoding="utf-8")
    return None


def _run_once(project: Project, gate: Gate, root: Path, run_dir: Path, log_name: str) -> int:
    # The same environment an ordinary run builds, guard included. Building it
    # here with `build_env` alone is how this mode executed a gate the ordinary
    # run refuses outright: a `DATABASE_URL` naming no database made `--falsify`
    # write the un-redacted DSN to disk and report `PROVEN` for the gate the
    # runner had just declined to run.
    env = gate_environment(project, gate)
    # The sandbox plan, as an ordinary run applies it. `denies` is a claim the
    # gate makes about itself, and a mode that runs the gate unconfined while
    # reporting on it is measuring a different command than the one the runner
    # runs — the same gap as the guard, in the other control.
    plan = sandbox.plan(gate, project.source.parent if project.source else None)
    # Named per call rather than fixed at `falsify.log`: the control run and the
    # mutated run would otherwise overwrite each other, and the log the operator
    # reads would be whichever finished last rather than the one that decided.
    log = run_dir / log_name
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
            _kill_group(proc)
            proc.wait()
            return -9


def falsify_gate(project: Project, gate: Gate, source_root: Path, run_dir: Path) -> Verdict:
    """Copy the tree, mutate it, run the gate, and assert it fails."""
    if not gate.falsify:
        return Verdict(gate.name, False, "no `falsify` declared — the gate is unproven")

    worktree = Path(tempfile.mkdtemp(prefix=f"llocal-ci-falsify-{gate.name}-"))
    try:
        shutil.copytree(
            source_root,
            worktree / "tree",
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", "node_modules", ".ci-runs", "__pycache__"
            ),
        )
        tree = worktree / "tree"

        # A gate may legitimately need a git repository: the shipped `secrets`
        # gate reads the *tracked* files, so without one it exits 2 on every
        # falsification attempt and can never be proven. Giving the copy the
        # repository it would have in a real checkout is what makes the run
        # representative — and the control below is what catches it when it is
        # not.
        if (source_root / ".git").exists():
            subprocess.run(["git", "init", "-q"], cwd=tree, check=False)
            subprocess.run(["git", "add", "-A"], cwd=tree, check=False)

        # The control: the gate must PASS on the unmutated copy first. Without
        # this, *any* non-zero exit reads as "the mutation was detected", and a
        # gate that failed for an unrelated reason is recorded PROVEN. It is not
        # hypothetical: the tree is copied without `.git`, so the shipped
        # `secrets` gate exited 2 — its own config-error code, "not a git
        # repository" — and `--falsify` reported PROVEN for a gate that had
        # detected nothing. A false proof is worse than no proof: it is what the
        # ledger then vouches for.
        try:
            control = _run_once(project, gate, tree, run_dir, f"falsify-control-{gate.name}.log")
        except GuardedRefusal as exc:
            # Not "unproven" in the sense the gate's own declaration is wrong:
            # the run refused the command, so nothing was proved either way.
            # Reported as a refusal so the operator fixes the DSN rather than
            # the mutation.
            return Verdict(gate.name, False, f"the guard refused this gate: {exc}")
        if control != 0:
            return Verdict(
                gate.name,
                False,
                f"the gate exits {control} on an *unmutated* copy of the tree, so a "
                "failure after the mutation would prove nothing about the mutation. "
                "The scratch worktree has no `.git`, no virtualenv and no build "
                "output, and this gate needs one of them.",
            )

        error = _apply(tree, gate.falsify)
        if error:
            return Verdict(gate.name, False, error)
        try:
            code = _run_once(project, gate, tree, run_dir, f"falsify-{gate.name}.log")
        except GuardedRefusal as exc:
            return Verdict(gate.name, False, f"the guard refused this gate: {exc}")
        if code == 0:
            return Verdict(
                gate.name,
                False,
                "the gate PASSED on a mutated tree — it does not detect the thing "
                "its `falsify` mutation breaks. A gate that cannot fail verifies nothing.",
            )
        return Verdict(gate.name, True, f"fails on the mutation (exit {code})")
    finally:
        shutil.rmtree(worktree, ignore_errors=True)


def falsify_all(
    project: Project, gates: tuple[Gate, ...], source_root: Path, run_dir: Path | None = None
) -> int:
    """Falsify every gate. Non-zero when any gate is unproven.

    Expensive by nature — one tree copy and one gate run per gate — so it is a
    deliberate invocation, never part of an ordinary run. The per-run cost of
    the same idea is O(1): compare the gate's mtime against a recorded ledger.

    `run_dir` defaults to the *project's* run directory, because that is where
    every reader looks for the ledger. It used to default to
    `.ci-runs/falsify/`, a subdirectory nothing reads: `--falsify` would report
    `PROVEN`, record a proof, and the very next run would still print
    `UNPROVEN` and — with `require_falsification` set — exit 2. The remedy for
    an unsatisfiable condition was itself unable to satisfy it, and the two
    halves each looked correct on their own.
    """
    run_dir = run_dir or source_root / ".ci-runs"
    prepare_run_dir(run_dir)
    print(f"falsifying {len(gates)} gate(s)")
    verdicts = [falsify_gate(project, gate, source_root, run_dir) for gate in gates]
    from datetime import datetime

    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    record(
        run_dir,
        [
            Proof(
                gate=v.gate,
                declaration=declaration_hash(next(g for g in gates if g.name == v.gate)),
                proven=v.falsified,
                when=when,
                detail=v.detail,
            )
            for v in verdicts
        ],
    )
    unproven = [v for v in verdicts if not v.falsified]
    for verdict in verdicts:
        mark = "PROVEN " if verdict.falsified else "UNPROVEN"
        print(f"  {mark} {verdict.gate}: {verdict.detail}")
    print()
    if unproven:
        print(
            f"{len(unproven)} of {len(verdicts)} gate(s) were not shown to fail. "
            "Each is either mis-declared or detecting nothing.",
        )
        return 1
    if not verdicts:
        # "all 0 gate(s) shown to fail" is a universal claim from an empty set,
        # and it is vacuously true — so it printed a success line and exited 0
        # for a run that falsified nothing. `--tier e2e` on a project with no
        # e2e gates is how an operator reaches this, and the sentence reads as
        # "every gate is proven", which is what `require_falsification` was
        # added to refuse. `3`, not `1`: nothing failed here.
        print(
            "no gate was selected, so nothing was falsified. A proof is a claim "
            "about gates, and there are none to make it from."
        )
        return 3
    print(f"all {len(verdicts)} gate(s) shown to fail on their declared mutation")
    return 0
