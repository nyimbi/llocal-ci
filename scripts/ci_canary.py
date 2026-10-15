#!/usr/bin/env python3
"""Prove the two things the tool claims about failure, by watching them happen.

`tests/test_canary.py` proves `canary_guard` in-process. This proves the same
claim through the CLI, which is the surface a user actually has, and it proves
the *other* half — that `--canary` makes the dispatcher report failure. A gate
that has never been watched fail is not a gate, and the flags that are supposed
to make failure observable are exactly the ones nobody re-checks.

Three probes, each against a throwaway project so the repo's own `.ci-runs/` is
untouched:

1. `--canary` must exit 1. It replaces every command with `false`, so a run
   that exits 0 here has a dispatcher that cannot report failure.
2. `--canary-guard` must exit 0 and report the refusals as passes. The canary
   asks "does the guard refuse", so a refusal *is* the pass — and exit 0 with
   zero refusals is the failure this probe exists to catch.
3. `--canary-guard` over an empty selection must exit 3, not 0. This is the
   canary's own fail-toward-clean check: a guard canary that selected nothing
   has verified nothing and must say so rather than report a clean pass.

Usage: ``uv run python scripts/ci_canary.py``
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

#: The console script, from the interpreter this is running under. Not
#: `python -m llocal_ci`: there is no `__main__.py`, and the failure it produces
#: ("No module named llocal_ci.__main__") reads like a broken install rather
#: than a wrong invocation.
CLI = pathlib.Path(sys.executable).parent / "llocal-ci"

#: Two gates, both `true`. Two rather than one because a canary that only
#: canaries the first gate is the bug `test_every_gate_is_canaried_not_just_the_first`
#: already names in-process; the CLI probe should not reintroduce it.
PROBE_CONFIG = """\
project = "canary-probe"
schema_version = 13

[[gates]]
name = "a"
run = "true"
tier = "fast"

[[gates]]
name = "b"
run = "true"
tier = "fast"
"""


def _run(root: pathlib.Path, *argv: str) -> tuple[int, str]:
    if not CLI.is_file():
        print(f"no `llocal-ci` beside {sys.executable} — run this under `uv run`", file=sys.stderr)
        sys.exit(1)
    proc = subprocess.run([str(CLI), *argv], cwd=root, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    # Every probe runs against a throwaway project, so there is no root
    # argument: `--project-root` would name a directory this script never reads.
    work = pathlib.Path(tempfile.mkdtemp(prefix="llocal-ci-canary-"))
    try:
        (work / "ci.toml").write_text(PROBE_CONFIG)
        failures: list[str] = []

        # 1. The dispatcher reports failure.
        code, out = _run(work, "--canary")
        if code != 1:
            failures.append(
                f"`--canary` exited {code}, expected 1 — the dispatcher did not report failure"
            )
        elif "2 failed" not in out:
            failures.append("`--canary` exited 1 but did not report 2 failed gates")

        # 2. The guard refuses, and the refusals are the passes.
        code, out = _run(work, "--canary-guard")
        if code != 0:
            failures.append(
                f"`--canary-guard` exited {code}, expected 0 — the guard canary did not pass"
            )
        elif "2 passed" not in out:
            failures.append(
                "`--canary-guard` exited 0 without 2 refusals — a clean pass over a "
                "guard that was never asked to refuse is the failure this probe is for"
            )

        # 3. The canary itself must not fail toward clean.
        code, _ = _run(work, "--canary-guard", "--tier", "e2e")
        if code != 3:
            failures.append(
                f"`--canary-guard` over an empty selection exited {code}, expected 3 — "
                "a canary that selected nothing verified nothing"
            )

        for f in failures:
            print(f)
        print(f"canary: {3 - len(failures)}/3 probes behaved as claimed")
        return 1 if failures else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
