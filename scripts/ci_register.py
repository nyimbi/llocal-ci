#!/usr/bin/env python3
"""Check that every claim `docs/improvements/STATUS.md` makes about this tree holds.

The register is the document that vouches for the other documents, so a citation
in it that rots is worse than a rotted citation anywhere else: everything below
it inherits the error. Four claims are checkable without judgement, and this
script checks exactly those four:

1. Every `` `module.py` `symbol` `` pair in a table row resolves to a real
   def/class/assignment in that module.
2. Every `` `test_file.py::test_name` `` in a table row resolves to a real test
   function in a real file.
3. Those tests *pass* when run. Resolving is not passing, and the register's
   own sentence claims the second.
4. Every number in the register's count table equals what the tree contains.
   The table said 50, 28, 26, 56, 75 and 37 while the tree held 51, 27, 28, 65,
   78 and 45 — each figure right when written and stale the moment the next
   item landed, because nothing recomputed it. A count is a claim like any
   other, and the ones in prose are the ones nobody owns.

Reading the rows and judging them plausible is what let four invented construct
names through in one pass, so none of this is done by reading.

Exits 1 when anything does not resolve or fails, and — the part that is easy to
forget — also when it extracted *no* candidates. A checker whose extraction
matched zero lines once printed `FAIL=0` and reported success; a re-check that
checks nothing is this project's defect class wearing the harness's clothes.

Usage: ``uv run python scripts/ci_register.py [project-root]``
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

#: The register. Its rows are the input; its prose is not, which is why every
#: extraction below is scoped to lines starting with `|`. A bare grep over the
#: whole file also matches the placeholder `test_file.py` in the prose, and
#: pytest then exits 4 ("file not found") — a clean-looking failure that is
#: really the extraction being wrong.
REGISTER = "docs/improvements/STATUS.md"

#: The three audit documents. They cite source by `file.py:line`, and those are
#: the citations nothing checked: the register itself names constructs rather
#: than lines (a line number rots the moment the file above it grows), but the
#: audits were written against a pinned commit and cite lines throughout. A
#: doc that dates itself can afford a line number; a doc that is *read as
#: current* cannot, which is why the audits get this check and the register
#: gets the construct check.
AUDITS = (
    "docs/improvements/DEFECTS.md",
    "docs/improvements/FEATURES.md",
    "docs/improvements/ROADMAP.md",
)

#: A row whose Evidence cell is marked this names a construct that is *gone*,
#: so it cannot resolve by definition and must not be looked for.
DELETED = "(deleted)"


def _rows(root: pathlib.Path) -> list[str]:
    path = root / REGISTER
    if not path.is_file():
        print(f"no register at {path} — nothing to check", file=sys.stderr)
        sys.exit(1)
    return [line for line in path.read_text().splitlines() if line.startswith("|")]


def _line_cites(text: str) -> list[tuple[str, int]]:
    """Every `` `file.py:12` `` in a document, as (basename, line)."""
    found: list[tuple[str, int]] = []
    for m in re.finditer(r"`([a-z_][a-z0-9_/]*\.py):(\d+)", text):
        found.append((pathlib.Path(m.group(1)).name, int(m.group(2))))
    return found


#: The register's own count table. Its rows are ``| <label> | <count> | ... |``,
#: and each label is the key of a counter in `_counts`. The table said 50, 28,
#: 26, 56, 75 and 37 for a while — every one correct when written, every one
#: stale the moment `F51`, `D29` and `D30` landed, because a number in prose has
#: no owner. Here the table *is* the assertion: a row whose count disagrees with
#: the tree fails the gate, and a label with no counter fails too, so a new row
#: cannot be added without something to recompute it.
COUNT_TABLE = "## Is the backlog empty?"

#: The re-check paragraph's own table. Same contract as `COUNT_TABLE` — its
#: labels are counter keys — because the figures there were the ones with no
#: owner: `1034` cited-file tests and `1046` whole-suite, against a tree that
#: held 1037 and 1049 by the eleventh pass. A figure nobody recounts is stale
#: by default, and this one had been for two passes.
RECHECK_TABLE = "## The register re-checked"


def _counts(root: pathlib.Path, rows: list[str]) -> dict[str, int]:
    """Recompute every quantity the register's count table asserts.

    Each value is derived from the documents and the tree, never from the table
    — a counter that read the number it checks would agree with itself.
    """
    status = (root / REGISTER).read_text()
    features = (root / "docs/improvements/FEATURES.md").read_text()
    roadmap = (root / "docs/improvements/ROADMAP.md").read_text()
    defects = (root / "docs/improvements/DEFECTS.md").read_text()
    return {
        "`FEATURES.md` ids": len(set(re.findall(r"^\*\*([A-Z]\d+)\.", features, re.M))),
        "`ROADMAP.md` ids": len(set(re.findall(r"^- \*\*([A-Z]\d+)", roadmap, re.M))),
        "`DEFECTS.md` sections": len(re.findall(r"^### (D\d+)\.", defects, re.M)),
        "Construct citations in the rows": len(set(_constructs(rows))),
        "Test citations in the rows": len(set(_test_ids(rows))),
        "Phase exit criteria": len(re.findall(r"^\| [0-6] \|.*\*\*met\*\*", status, re.M)),
        "Phase 0 tests": _collected(root, "tests/test_phase0.py"),
        # The re-check paragraph, not the table. It carried six figures that
        # nothing recomputed, and by the eleventh pass four were stale. The
        # labels below are the paragraph's own phrasing, matched literally:
        # a reworded paragraph fails here rather than silently passing.
        "test files cited": len(set(_test_files(rows))),
        "cited tests": _collected(root, *_test_file_args(rows)),
        "whole suite": _collected(root),
    }


def _test_file_args(rows: list[str]) -> tuple[str, ...]:
    """The cited test files, as paths pytest can collect from."""
    return tuple(f"tests/{f}" for f in sorted(set(_test_files(rows))))


def _collected(root: pathlib.Path, *rels: str) -> int:
    """How many tests pytest collects from these files, parametrisation included.

    Counting `def test_` lines undercounts: one of `test_phase0.py`'s functions
    is parametrised over seven counter shapes, so the file has 39 definitions
    and 45 collected cases, and a table claiming 37 is describing a quantity
    nobody runs. pytest is asked, because pytest is what decides.

    No `rels` means the whole suite — the one figure in the register that is
    not derived from the rows.
    """
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *rels],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    m = re.search(r"^(\d+) tests? collected", out.stdout, re.M)
    if m is None:
        what = ", ".join(rels) if rels else "the suite"
        raise SystemExit(f"cannot collect {what}: {out.stdout[-400:]}{out.stderr[-400:]}")
    return int(m.group(1))


def _check_counts(root: pathlib.Path, rows: list[str]) -> list[str]:
    """Every counted row in the register, recomputed. Returns one line per failure.

    Two tables are counted: the backlog table under `COUNT_TABLE` and the
    re-check table under `RECHECK_TABLE`. Both are scanned *in full* — a row
    whose label has no counter is a failure, not a row to skip, so scoping the
    scan by the labels `_counts` happens to return would hide exactly the new
    row this check exists to catch.
    """
    status = (root / REGISTER).read_text()
    for heading in (COUNT_TABLE, RECHECK_TABLE):
        if heading not in status:
            return [f"NO COUNT TABLE  {REGISTER}: {heading!r} is gone"]
    declared: dict[str, int] = {}
    # A label stated in both tables must agree with itself: the second row
    # overwriting the first would let one of the two be stale and still pass.
    # `actual` holds one counter per label, so a duplicated label is checked
    # once — but against both stated values.
    duplicates: list[str] = []
    for heading in (COUNT_TABLE, RECHECK_TABLE):
        section = status.split(heading, 1)[1].split("\n## ", 1)[0]
        for line in section.splitlines():
            m = re.match(r"\| ([^|]+?) \| (\d+) ", line)
            if m:
                label, n = m.group(1).strip(), int(m.group(2))
                if label in declared and declared[label] != n:
                    duplicates.append(
                        f"DISAGREEING ROWS  {label}: {heading} says {n}, "
                        f"an earlier table says {declared[label]}"
                    )
                declared.setdefault(label, n)
    if not declared:
        return [f"NO COUNTS  {REGISTER}: the tables extracted zero rows"]

    actual = _counts(root, rows)
    failures = list(duplicates)
    failures += [
        f"STALE COUNT  {label}: table says {n}, tree has {actual[label]}"
        for label, n in declared.items()
        if label in actual and n != actual[label]
    ]
    failures += [
        f"NO COUNTER  {label}: the table asserts a count nothing recomputes"
        for label in declared
        if label not in actual
    ]
    failures += [
        f"NO ROW  {label}: a counter exists that the table does not assert"
        for label in actual
        if label not in declared
    ]
    return failures


def _source_index(root: pathlib.Path) -> dict[str, pathlib.Path]:
    """Every source file in the tree by basename, largest first.

    Largest first because a basename can repeat — `runner.py` exists once here
    but `__init__.py` does not, and picking the wrong one turns a correct
    citation into a reported failure. The tie is broken toward the file that
    could contain the line the doc names.
    """
    index: dict[str, list[pathlib.Path]] = {}
    for path in root.rglob("*.py"):
        if any(part in {".venv", "__pycache__", ".git", "node_modules"} for part in path.parts):
            continue
        index.setdefault(path.name, []).append(path)
    return {
        name: max(paths, key=lambda p: len(p.read_text(errors="replace").splitlines()))
        for name, paths in index.items()
    }


def _check_line_cites(root: pathlib.Path) -> list[str]:
    """Resolve the audits' `file.py:line` citations against this tree.

    In-range only. Checking that the *content* matches would require reading
    each doc's claim, which is judgement; checking the line exists is the part
    a machine owns, and it is the part that catches a file being deleted or
    shrunk out from under a citation. A citation to a line past the end of the
    file is unambiguous: it names something that is not there.
    """
    index = _source_index(root)
    failures: list[str] = []
    for rel in AUDITS:
        path = root / rel
        if not path.is_file():
            failures.append(f"MISSING FILE   {rel}")
            continue
        cites = _line_cites(path.read_text())
        if not cites:
            failures.append(
                f"NO CITATIONS   {rel} — the extraction found none, which is a "
                "broken extraction, not a clean document"
            )
            continue
        for name, line in cites:
            target = index.get(name)
            if target is None:
                failures.append(f"MISSING FILE   {rel}: {name}")
                continue
            total = len(target.read_text(errors="replace").splitlines())
            if line > total:
                failures.append(f"PAST EOF       {rel}: {name}:{line} ({total} lines)")
    return failures


def _constructs(rows: list[str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for line in rows:
        if DELETED in line:
            continue
        for m in re.finditer(r"`([a-z_/]+\.py)`\s+`([A-Za-z_][A-Za-z0-9_.]*)`", line):
            pairs.append((m.group(1), m.group(2)))
    return pairs


def _test_ids(rows: list[str]) -> list[tuple[str, str]]:
    ids: list[tuple[str, str]] = []
    for line in rows:
        for m in re.finditer(r"`(test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)`", line):
            ids.append((m.group(1), m.group(2)))
    return ids


def _test_files(rows: list[str]) -> list[str]:
    """Every test file named in a row, whether or not an id follows it.

    A citation has two spellings — `` `test_x.py::test_y` `` and a bare
    `` `test_x.py` `` — and this script matched only the first for a while, so
    the 35 bare ones in the features table were never checked. A row citing a
    file that does not exist passed the gate. That is the "one of the two ways
    to write X" defect wearing the gate's clothes, and the fix is to enumerate
    the file in both spellings: the bare form is a claim in its own right, and
    the id form has already been checked by `_test_ids`.
    """
    seen: list[str] = []
    for line in rows:
        for m in re.finditer(r"`(test_[a-z0-9_]+\.py)\b", line):
            if m.group(1) not in seen:
                seen.append(m.group(1))
    return seen


def _check_test_files(root: pathlib.Path, files: list[str]) -> list[str]:
    return [f"MISSING FILE   tests/{f}" for f in files if not (root / "tests" / f).is_file()]


def _check_constructs(root: pathlib.Path, pairs: list[tuple[str, str]]) -> list[str]:
    failures: list[str] = []
    for mod, sym in pairs:
        # The register cites this tool's own scripts as well as the package, so
        # the search spans both. Scoped to `src/llocal_ci` it reported
        # `scripts/ci_register.py` as a missing file — a false alarm about
        # correct content, which is how a checker teaches its operator to
        # ignore it.
        base = pathlib.Path(mod).name
        found = next(
            (
                c
                for c in (
                    root / "src/llocal_ci" / base,
                    root / "src/llocal_ci/gates" / base,
                    root / "scripts" / base,
                )
                if c.is_file()
            ),
            None,
        )
        if found is None:
            failures.append(f"MISSING FILE   {mod}")
            continue
        top = sym.split(".")[0]
        # Indented too: a method or a class attribute is a real construct, and a
        # pattern anchored at column 0 reports `History.pass_rate` as missing —
        # a false alarm about correct content, which is how a checker teaches its
        # operator to ignore it.
        pattern = (
            rf"^\s*(async def|def|class) {re.escape(top)}\b"
            rf"|^\s*{re.escape(top)}\s*[:=]"
            rf"|^\s*{re.escape(top)}:"
        )
        if not re.search(pattern, found.read_text(), re.M):
            failures.append(f"MISSING SYMBOL {mod} :: {sym}")
    return failures


def _check_ids(root: pathlib.Path, ids: list[tuple[str, str]]) -> list[str]:
    failures: list[str] = []
    for filename, name in ids:
        path = root / "tests" / filename
        if not path.is_file():
            failures.append(f"MISSING FILE {filename}")
        elif f"def {name}(" not in path.read_text():
            failures.append(f"MISSING TEST {filename}::{name}")
    return failures


def _run_ids(root: pathlib.Path, ids: list[tuple[str, str]]) -> int:
    """Run exactly the cited tests. Returns pytest's exit code."""
    nodes = [f"tests/{f}::{n}" for f, n in ids]
    print(f"running {len(nodes)} cited test(s)")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *nodes], cwd=root, check=False
    ).returncode


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[1] if len(argv) > 1 else ".").resolve()
    rows = _rows(root)
    constructs, ids, files = _constructs(rows), _test_ids(rows), _test_files(rows)

    # Before the loop, not after: a checker that found nothing has not passed,
    # it has failed to look.
    if not constructs or not ids or not files:
        print(
            f"extraction found {len(constructs)} construct(s), {len(ids)} test id(s) "
            f"and {len(files)} test file(s) in the register's rows — the extraction "
            "is broken, not the document",
            file=sys.stderr,
        )
        return 1

    failures = (
        _check_constructs(root, constructs)
        + _check_ids(root, ids)
        + _check_test_files(root, files)
        + _check_line_cites(root)
        + _check_counts(root, rows)
    )
    for f in failures:
        print(f)
    print(
        f"checked {len(constructs)} construct(s), {len(ids)} test id(s) and "
        f"{len(files)} test file(s) in the register, the line citations in "
        f"{len(AUDITS)} audit document(s), and the register's count table, "
        f"{len(failures)} unresolved"
    )
    if failures:
        return 1

    return _run_ids(root, ids)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
