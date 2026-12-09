"""Select gates by what a diff can affect.

The inner loop is the point of the fast tier, and a fast tier that runs every
gate on a docs-only change is not fast. A gate declares the globs its verdict
depends on:

    [[gates]]
    name = "service-tests"
    run  = "uv run pytest tests/ci"
    touches = ["services/**", "libs/**"]

**A gate with no `touches` always runs.** An undeclared input is one the tool
must not assume unchanged — the safe default is to run, and the cost of being
wrong in that direction is time rather than a missed defect. The opposite
default would make this the "filter that excludes the files the thing it checks
owns" defect: a green result that is green because nothing was selected.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .config import Gate
from .globs import matches


def changed_files(root: Path, base: str) -> list[str] | None:
    """Paths changed between `base` and the working tree, or `None` if unknown.

    `None` is not an empty list. An empty list means "nothing changed, run
    nothing"; `None` means the question could not be answered — not a git
    repository, an unknown ref — and every caller must treat it as "run
    everything". Collapsing the two is how a selection mechanism turns a broken
    diff into a clean run.

    A command that exits 0 with **no output** has not answered either, so the
    chain continues past it. `git diff --name-only <base>...HEAD` reports the
    empty string, successfully, when HEAD *is* `base` and the change is
    uncommitted — which is the ordinary state of a working tree, not an edge
    case. Taking that as the answer made `--touches` select zero gates and
    report success on a tree with uncommitted edits: the "filter that excludes
    the files the thing it checks owns" defect, in the module written to avoid
    it.

    Empty is still a real answer when at least one command succeeded: that is an
    unchanged tree, and returning `None` there would make the fast tier run
    everything on a docs-only commit — the cost the module exists to avoid.
    `None` is reserved for "no command could answer", which is a different
    finding from "nothing changed".

    **Untracked files are included.** `git diff` cannot see a file that was
    never added, so a brand-new source file — precisely the thing a gate should
    react to — was invisible: `--touches` skipped the gate that owns it and the
    run reported a clean selection. `git ls-files --others` is the only command
    that reports them. They are *added* to the diff rather than tried as another
    fallback, because they are not an alternative answer to the same question;
    they are part of the answer.

    **`base` is verified first, and the last command does not reference it.**
    `git diff --name-only HEAD` reports only uncommitted work, so a chain that
    fell through to it on an unknown revision answered a *different* question
    and returned `[]` — "nothing changed" — for a `base` that does not exist.
    That is the fail-toward-clean direction this module exists to prevent, so
    the revision is resolved before anything is diffed and an unresolvable one
    returns `None` with no command run.
    """
    if (
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
            cwd=root,
            capture_output=True,
            check=False,
        ).returncode
        != 0
    ):
        return None
    answered = False
    found: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        ["git", "diff", "--name-only", base],
        ["git", "diff", "--name-only", "HEAD"],  # uncommitted changes
    ):
        proc = subprocess.run(args, cwd=root, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            continue
        answered = True
        found.update(line for line in proc.stdout.splitlines() if line.strip())
    if not answered:
        return None
    others = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if others.returncode == 0:
        found.update(line for line in others.stdout.splitlines() if line.strip())
    return sorted(found)


def changed_worktree_files(root: Path) -> list[str] | None:
    """`--changed`: uncommitted changes plus untracked files, or `None`.

    The union `git diff --name-only --diff-filter=ACMR HEAD` and
    `git ls-files --others --exclude-standard`, deduplicated and sorted. No
    base ref is required: the question is "what is not committed", and a tree
    that answers it with nothing has changed nothing. `None` when git cannot
    answer (not a repository, or the diff command fails) — the same contract
    `changed_files` keeps, because the two feed the same matcher.
    """
    answered = False
    found: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", "--diff-filter=ACMR", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        proc = subprocess.run(args, cwd=root, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            continue
        answered = True
        found.update(line for line in proc.stdout.splitlines() if line.strip())
    if not answered:
        return None
    return sorted(found)


def staged_files(root: Path) -> list[str] | None:
    """`--staged`: the index against HEAD, or `None` when git cannot answer."""
    proc = subprocess.run(
        ["git", "diff", "--name-only", "--cached", "--diff-filter=ACMR"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return sorted(line for line in proc.stdout.splitlines() if line.strip())


def select_gates(gates: tuple[Gate, ...], files: list[str]) -> tuple[Gate, ...]:
    """The diff selector as a pure function: one matcher, every caller.

    `affected` and the `--changed`/`--staged` selectors feed the same
    `_matches`, so a gate's jurisdiction is one answer across the tool.
    """
    return tuple(g for g in gates if _matches(g, files))


def _matches(gate: Gate, changed: list[str]) -> bool:
    if not gate.touches:
        return True
    # `globs.matches`, not `fnmatch`. The two disagree on `**`: `fnmatch` reads
    # it as a single `*`, so `src/**/*.py` does not match `src/keep.py`, while
    # the cache resolves the same pattern with `root.glob` — which reads `**/`
    # as zero or more directories and does match it. The selector was therefore
    # blind to a gate that owns the changed file: it printed "1 gate(s)
    # unaffected", ran the rest, and exited 0. One resolver, or the tool
    # disagrees with itself about a gate's own jurisdiction.
    return any(matches(path, gate.touches) for path in changed)


def affected(gates: tuple[Gate, ...], root: Path, base: str) -> tuple[Gate, ...]:
    """The gates a `base..HEAD` diff can affect.

    Falls back to every gate when the diff cannot be computed. A selection that
    cannot answer its question must run everything, because the alternative is
    reporting success for a run that selected nothing.
    """
    changed = changed_files(root, base)
    if changed is None:
        return gates
    selected = tuple(g for g in gates if _matches(g, changed))
    skipped = len(gates) - len(selected)
    if skipped:
        print(f"  {skipped} gate(s) unaffected by {base}..HEAD, not run")
    return selected
