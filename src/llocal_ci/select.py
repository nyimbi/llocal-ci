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
from fnmatch import fnmatch
from pathlib import Path

from .config import Gate


def changed_files(root: Path, base: str) -> list[str] | None:
    """Paths changed between `base` and the working tree, or `None` if unknown.

    `None` is not an empty list. An empty list means "nothing changed, run
    nothing"; `None` means the question could not be answered — not a git
    repository, an unknown ref — and every caller must treat it as "run
    everything". Collapsing the two is how a selection mechanism turns a broken
    diff into a clean run.
    """
    for args in (
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        ["git", "diff", "--name-only", base],
        ["git", "diff", "--name-only", "HEAD"],  # uncommitted changes
    ):
        proc = subprocess.run(args, cwd=root, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return [line for line in proc.stdout.splitlines() if line.strip()]
    return None


def _matches(gate: Gate, changed: list[str]) -> bool:
    if not gate.touches:
        return True
    return any(
        fnmatch(path, pattern) or path.startswith(pattern.rstrip("*").rstrip("/") + "/")
        for path in changed
        for pattern in gate.touches
    )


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
