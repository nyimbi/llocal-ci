"""`uses = "test-select"`: run only the tests a change can affect.

The evidence for test selection is the strongest performance lever this tool
has (see docs/research/run-time-100x/SYNTHESIS.md): dependency-map selection
runs only the tests that touch changed files, and Meta's predictive version cut
testing cost 2x while still reporting over 95% of failures. This gate implements
the conservative, explainable end of that spectrum:

1. Read a coverage database with per-test contexts (what `coverage run
   --context=test` writes, e.g. from `pytest --cov --cov-context=test`).
2. Map each test context to the files it actually executed.
3. Intersect with the files changed since `base`.
4. Run the configured test command with the selected test ids.

**It is conservative on purpose.** It runs everything when it cannot reason:
no changed files, a changed test file, a changed file no test executed, or a
new test that the database predates. And a selection that runs no test is a
FAILURE, never a pass: a gate that ran nothing verified nothing.

Config:

    [tests_select]
    test_command = "uv run pytest -q"   # required
    coverage_db  = ".coverage"          # default
    base         = "HEAD"               # default
    always       = ["tests/test_cli.py"]  # optional ids that always run
"""

from __future__ import annotations

import shlex
import sqlite3
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


def _test_of(context: str) -> str:
    """A context is a test id, sometimes with a phase suffix (`|run`, `|setup`);
    the id is everything before the first `|`."""
    return context.split("|", 1)[0]


@dataclass(frozen=True)
class Settings:
    test_command: str
    coverage_db: str = ".coverage"
    base: str = "HEAD"
    always: tuple[str, ...] = ()


def _settings(root: Path, config_path: Path | None) -> Settings:
    path = config_path or (root / "ci.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    table = raw.get("tests_select")
    if not isinstance(table, dict):
        raise ValueError(f"{path} has no [tests_select] table")
    command = table.get("test_command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("[tests_select] needs a non-empty `test_command`")
    always = table.get("always", [])
    if not isinstance(always, list) or not all(isinstance(x, str) for x in always):
        raise ValueError("[tests_select] `always` must be a list of test ids")
    return Settings(
        test_command=command,
        coverage_db=str(table.get("coverage_db", ".coverage")),
        base=str(table.get("base", "HEAD")),
        always=tuple(always),
    )


def _lines_of(numbits: bytes) -> set[int]:
    """Coverage's bitset: bit `k` of byte `j` is line `j*8 + k + 1`."""
    lines: set[int] = set()
    for byte_index, value in enumerate(numbits):
        for bit in range(8):
            if value & (1 << bit):
                lines.add(byte_index * 8 + bit + 1)
    return lines


def read_contexts(db: Path) -> dict[str, set[str]]:
    """test id -> the files it executed, from a coverage database.

    Raises ValueError when the database has no usable context data, which is a
    refusal: selecting from an empty map would skip every test.
    """
    if not db.is_file():
        raise ValueError(
            f"coverage database {db} does not exist. Run the suite once with "
            "`--cov --cov-context=test` (or `coverage run --context=test`) so "
            "there is a test-to-file map to select from."
        )
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = connection.execute(
            "SELECT f.path, c.context, lb.numbits FROM line_bits lb "
            "JOIN file f ON f.id = lb.file_id JOIN context c ON c.id = lb.context_id"
        ).fetchall()
        connection.close()
    except sqlite3.Error as exc:
        raise ValueError(f"cannot read coverage database {db}: {exc}") from None
    mapping: dict[str, set[str]] = {}
    for path, context, numbits in rows:
        if not numbits or not _lines_of(numbits):
            continue
        mapping.setdefault(_test_of(str(context)), set()).add(str(path))
    if not mapping:
        raise ValueError(
            f"coverage database {db} records no per-test contexts. Run with "
            "`--cov-context=test` so each test's executed files are recorded."
        )
    return mapping


def _changed(root: Path, base: str) -> set[str]:
    done = subprocess.run(
        ["git", "diff", "--name-only", base, "--"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise ValueError(f"cannot diff against {base!r}: {done.stderr.strip()}")
    return {line for line in done.stdout.splitlines() if line}


def select(
    mapping: dict[str, set[str]], changed: set[str], always: tuple[str, ...]
) -> tuple[list[str], list[str], str]:
    """(selected, skipped, reason) - and a reason when everything is selected."""
    tests = sorted(mapping)
    if not changed:
        return tests, [], "no changed files: nothing can be excluded"
    if any(Path(name).name.startswith("test_") or name.startswith("tests/") for name in changed):
        return tests, [], "a test file changed: run everything"
    covered = {name for name, files in mapping.items() if files & changed}
    unprotected = sorted(changed - {f for files in mapping.values() for f in files})
    if unprotected:
        return (
            tests,
            [],
            f"changed file(s) no test executed: {', '.join(unprotected[:5])}",
        )
    selected = sorted(covered | {t for t in always if t in mapping})
    skipped = [t for t in tests if t not in selected]
    return selected, skipped, ""


def run(root: Path, settings: Settings) -> int:
    """Select, report, and run. 0 all passed, 1 a failure or nothing ran, 2 refusal."""
    try:
        mapping = read_contexts(root / settings.coverage_db)
        changed = _changed(root, settings.base)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    selected, skipped, reason = select(mapping, changed, settings.always)
    if reason:
        print(f"  note  {reason}")
    print(f"  selected {len(selected)} of {len(mapping)} test(s), skipping {len(skipped)}")
    if skipped:
        for name in skipped:
            print(f"        skip {name}")
    if not selected:
        print(
            "ERROR: the selection is empty, so the gate would verify nothing. "
            "That is a failure, not a pass.",
            file=sys.stderr,
        )
        return 1
    command = " ".join([settings.test_command, *(shlex.quote(t) for t in selected)])
    print(f"  run   {command}")
    done = subprocess.run(command, shell=True, cwd=root, check=False)
    return 0 if done.returncode == 0 else 1


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llocal-ci test-select")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--config", default=None, help="the ci.toml the CLI loaded")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    try:
        settings = _settings(root, Path(args.config) if args.config else None)
    except (OSError, ValueError, KeyError) as exc:
        print(f"test-select config error: {exc}")
        return 2
    return run(root, settings)


if __name__ == "__main__":
    raise SystemExit(main())
