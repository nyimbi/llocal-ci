"""The register gate, checked against a register that is wrong on purpose.

`scripts/ci_register.py` is the checker that vouches for the document every
other claim is read through, so its own blindness is the most expensive kind.
It had one: a citation has two spellings — `` `test_x.py::test_y` `` and a bare
`` `test_x.py` `` — and the extractor matched only the first, so a row citing a
file that does not exist passed. This file pins the widened extractor by giving
it a register containing exactly that defect.

The tests call the script's own functions rather than re-deriving its regexes:
a test that reimplements the extraction agrees with itself and proves nothing
about the script. `main` is reached only on the paths that return before it
shells out to pytest, so nothing here runs a nested test session.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _register_module() -> ModuleType:
    """Import `scripts/ci_register.py`, which is not on the import path."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "ci_register.py"
    spec = importlib.util.spec_from_file_location("ci_register_under_test", path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def reg() -> ModuleType:
    return _register_module()


# ── the two spellings ───────────────────────────────────────────────────────


def test_a_bare_file_citation_is_extracted(reg: ModuleType) -> None:
    rows = ["| A1 a claim | `mod.py` `thing` | `test_alpha.py` |"]
    assert reg._test_files(rows) == ["test_alpha.py"]


def test_an_id_citation_also_yields_its_file(reg: ModuleType) -> None:
    """The id form is a file claim too, and `_check_ids` only checks the id.

    Both spellings must reach `_check_test_files`, or the file half of an id
    citation goes unchecked whenever the file is named once, with an id.
    """
    rows = ["| A1 a claim | `mod.py` `thing` | `test_alpha.py::test_one` |"]
    assert reg._test_files(rows) == ["test_alpha.py"]


def test_the_same_file_named_twice_is_extracted_once(reg: ModuleType) -> None:
    rows = [
        "| A1 | `mod.py` `thing` | `test_alpha.py` |",
        "| A2 | `mod.py` `thing` | `test_alpha.py::test_one` |",
    ]
    assert reg._test_files(rows) == ["test_alpha.py"]


def test_a_missing_bare_citation_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """The defect, as a test: the bare spelling must be able to fail."""
    (tmp_path / "tests").mkdir()
    assert reg._check_test_files(tmp_path, ["test_absent.py"]) == [
        "MISSING FILE   tests/test_absent.py"
    ]


def test_a_present_bare_citation_is_not_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """The check's default, verified against known-good input.

    A checker that flags correct content teaches its operator to ignore it.
    """
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_here.py").write_text("def test_one():\n    pass\n")
    assert reg._check_test_files(tmp_path, ["test_here.py"]) == []


# ── the extraction guard ────────────────────────────────────────────────────


def test_main_fails_when_a_bare_citation_names_nothing(
    reg: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end, through `main`, on a register carrying the planted defect.

    The register carries a *resolving* id citation as well as the bad bare one.
    That is load-bearing, not decoration: without it `_test_ids` is empty, the
    empty-extraction guard fires, and `main` returns 1 for a reason that has
    nothing to do with the planted file — a test that passes for the wrong
    reason, which the first version of this test did until a canary caught it.
    The stdout assertion pins the reason, not just the exit code.
    """
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_real.py").write_text("def test_one():\n    pass\n")
    (tmp_path / "src" / "llocal_ci").mkdir(parents=True)
    (tmp_path / "src" / "llocal_ci" / "mod.py").write_text("def thing():\n    pass\n")
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    (tmp_path / "docs" / "improvements" / "STATUS.md").write_text(
        "| A1 a claim | `mod.py` `thing` | `test_real.py::test_one` |\n"
        "| A2 a claim | `mod.py` `thing` | `test_this_file_does_not_exist.py` |\n",
        encoding="utf-8",
    )
    assert reg.main(["ci_register.py", str(tmp_path)]) == 1
    assert "MISSING FILE   tests/test_this_file_does_not_exist.py" in capsys.readouterr().out


def test_main_fails_when_the_extraction_finds_nothing(reg: ModuleType, tmp_path: Path) -> None:
    """A checker that matched zero rows has not passed; it has failed to look."""
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    (tmp_path / "docs" / "improvements" / "STATUS.md").write_text(
        "Prose, and not one table row.\n", encoding="utf-8"
    )
    assert reg.main(["ci_register.py", str(tmp_path)]) == 1


def test_the_register_this_repo_ships_names_files_that_exist(reg: ModuleType) -> None:
    """Against the real register: every spelling it uses resolves.

    This is the check the gate exists for, run as an assertion so the tree
    cannot be committed with a rotted citation even if the gate is not invoked.
    """
    root = Path(__file__).resolve().parent.parent
    files = reg._test_files(reg._rows(root))
    assert files, "the real register yielded no test file citations"
    assert reg._check_test_files(root, files) == []


# ── the construct search ────────────────────────────────────────────────────


def test_a_construct_in_scripts_resolves(reg: ModuleType, tmp_path: Path) -> None:
    """The register cites this tool's own scripts, not only the package.

    Scoped to `src/llocal_ci` the search called `scripts/ci_register.py` a
    missing file — a false alarm about correct content.
    """
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ci_register.py").write_text("def main(argv):\n    return 0\n")
    assert reg._check_constructs(tmp_path, [("ci_register.py", "main")]) == []


def test_a_construct_in_neither_tree_is_still_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """The widened search must not become a search that accepts anything."""
    assert reg._check_constructs(tmp_path, [("nowhere.py", "main")]) == [
        "MISSING FILE   nowhere.py"
    ]


def test_the_register_this_repo_ships_names_constructs_that_resolve(reg: ModuleType) -> None:
    """Every construct the real register cites, including its own scripts."""
    root = Path(__file__).resolve().parent.parent
    pairs = reg._constructs(reg._rows(root))
    assert pairs, "the real register yielded no construct citations"
    assert reg._check_constructs(root, pairs) == []


# ── the audit documents' line citations ─────────────────────────────────────


def test_line_citations_are_extracted(reg: ModuleType) -> None:
    text = "`ratchet.py:52-92` and `runner.py:794` but not `x.py` alone"
    assert reg._line_cites(text) == [("ratchet.py", 52), ("runner.py", 794)]


def test_a_citation_past_the_end_of_its_file_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """The defect this check exists for: a file shrinks under a citation."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "small.py").write_text("x = 1\n")
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    for name in reg.AUDITS:
        (tmp_path / name).write_text("see `small.py:99`\n", encoding="utf-8")
    failures = reg._check_line_cites(tmp_path)
    assert any("PAST EOF" in f and "small.py:99" in f for f in failures), failures


def test_a_citation_to_a_file_that_does_not_exist_is_a_failure(
    reg: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    for name in reg.AUDITS:
        (tmp_path / name).write_text("see `nosuch.py:1`\n", encoding="utf-8")
    failures = reg._check_line_cites(tmp_path)
    assert any("MISSING FILE" in f and "nosuch.py" in f for f in failures), failures


def test_an_audit_document_with_no_citations_is_a_broken_extraction(
    reg: ModuleType, tmp_path: Path
) -> None:
    """A document whose extraction found nothing has not passed, it has failed
    to look — the same guard the register's own sets carry."""
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    for name in reg.AUDITS:
        (tmp_path / name).write_text("prose with no citations at all\n", encoding="utf-8")
    failures = reg._check_line_cites(tmp_path)
    assert len([f for f in failures if "NO CITATIONS" in f]) == len(reg.AUDITS), failures


def test_the_audits_this_repo_ships_cite_lines_that_exist(reg: ModuleType) -> None:
    """Against the real tree: every `file.py:line` in the three audit docs.

    These documents date themselves to a commit, and their citations are exact
    at that commit. This asserts the weaker property that is still true today
    and still worth a machine: the file exists and the line is within it. The
    check that would need judgement — that the line says what the doc claims —
    is not one a script can own.
    """
    root = Path(__file__).resolve().parent.parent
    for name in reg.AUDITS:
        assert (root / name).is_file(), f"missing audit document: {name}"
        assert reg._line_cites((root / name).read_text()), f"no citations extracted from {name}"
    assert reg._check_line_cites(root) == []


def test_main_reports_a_bad_audit_citation(
    reg: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Through `main`, not just the function: the check must be *wired*.

    Every test above calls `_check_line_cites` directly, and a canary that
    unwired it from `main` left all of them passing — the same "a control that
    exists is not a control that is applied" defect this file is about, in this
    file. This case fails if the wiring goes, which is the property that
    matters.
    """
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_real.py").write_text("def test_one():\n    pass\n")
    (tmp_path / "src" / "llocal_ci").mkdir(parents=True)
    (tmp_path / "src" / "llocal_ci" / "mod.py").write_text("def thing():\n    pass\n")
    (tmp_path / "docs" / "improvements").mkdir(parents=True)
    (tmp_path / reg.REGISTER).write_text(
        "| A1 a claim | `mod.py` `thing` | `test_real.py::test_one` |\n", encoding="utf-8"
    )
    # A file that exists but is shorter than the line the audit names.
    (tmp_path / "src" / "llocal_ci" / "short.py").write_text("x = 1\n")
    for name in reg.AUDITS:
        (tmp_path / name).write_text("see `short.py:99`\n", encoding="utf-8")

    assert reg.main(["ci_register.py", str(tmp_path)]) == 1
    assert "PAST EOF" in capsys.readouterr().out


# ── the count table ─────────────────────────────────────────────────────────


def _counted_tree(reg: ModuleType, root: Path, count: int) -> None:
    """A minimal tree whose count table asserts `count` for every label.

    The documents are small enough to count by hand: 2 features, 1 roadmap
    bullet, 1 defect section, 1 construct, 1 test id, 1 phase row, 1 test in
    `test_phase0.py`. Anything the table says besides those is the test's
    planted error.
    """
    (root / "docs" / "improvements").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "tests" / "test_phase0.py").write_text("def test_one():\n    pass\n")
    (root / "src" / "llocal_ci").mkdir(parents=True)
    (root / "src" / "llocal_ci" / "mod.py").write_text("def thing():\n    pass\n")
    (root / "docs/improvements/FEATURES.md").write_text(
        "**A1. one.**\n**A2. two.**\n", encoding="utf-8"
    )
    (root / "docs/improvements/ROADMAP.md").write_text("- **B7 one**\n", encoding="utf-8")
    (root / "docs/improvements/DEFECTS.md").write_text(
        "### D1. one\n\n> **Status (2026-10-16):** closed.\n", encoding="utf-8"
    )
    (root / reg.REGISTER).write_text(
        "| A1 a claim | `mod.py` `thing` | `test_phase0.py::test_one` |\n\n"
        "## Is the backlog empty?\n\n"
        "| Claim | Count | Check |\n|---|---|---|\n"
        f"| `FEATURES.md` ids | {count} | x |\n"
        f"| `ROADMAP.md` ids | {count} | x |\n"
        f"| `DEFECTS.md` sections | {count} | x |\n"
        f"| Construct citations in the rows | {count} | x |\n"
        f"| Test citations in the rows | {count} | x |\n"
        f"| Phase exit criteria | {count} | x |\n"
        f"| Phase 0 tests | {count} | x |\n\n"
        "## The register re-checked\n\n"
        "| Claim | Count | Check |\n|---|---|---|\n"
        f"| test files cited | {count} | x |\n"
        f"| cited tests | {count} | x |\n"
        f"| whole suite | {count} | x |\n"
        # The real register states these two in both tables. The fixture does
        # too, so the duplicate-label check has something to disagree with.
        f"| Construct citations in the rows | {count} | x |\n"
        f"| Test citations in the rows | {count} | x |\n\n"
        "## Next\n\n"
        "| 0 | a criterion | **met** |\n",
        encoding="utf-8",
    )


def test_a_stale_count_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """The defect: a number in prose with no owner.

    Every label is right at 1 except `FEATURES.md` ids, which is 2 — so the
    check must report exactly that row and leave the rest alone. A checker that
    flagged every row would pass this test for the wrong reason, so the count
    of failures is asserted, not just their presence.
    """
    _counted_tree(reg, tmp_path, count=1)
    rows = reg._rows(tmp_path)
    failures = reg._check_counts(tmp_path, rows)
    assert len(failures) == 1, failures
    assert "STALE COUNT" in failures[0] and "`FEATURES.md` ids" in failures[0], failures
    assert "table says 1, tree has 2" in failures[0], failures


def test_a_correct_count_table_passes(reg: ModuleType, tmp_path: Path) -> None:
    """The control: the same tree with the right numbers is clean.

    Without this the test above proves only that the checker can fail, not that
    it can distinguish a stale count from a fresh one.
    """
    _counted_tree(reg, tmp_path, count=1)
    text = (
        (tmp_path / reg.REGISTER)
        .read_text()
        .replace("| `FEATURES.md` ids | 1 |", "| `FEATURES.md` ids | 2 |")
    )
    (tmp_path / reg.REGISTER).write_text(text)
    assert reg._check_counts(tmp_path, reg._rows(tmp_path)) == []


def test_a_count_row_with_no_counter_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """A new row must come with something that recomputes it.

    This is the direction that keeps the table from growing past the check: a
    label the script does not know is a number nobody verifies, which is where
    the original six figures came from.
    """
    _counted_tree(reg, tmp_path, count=1)
    text = (
        (tmp_path / reg.REGISTER)
        .read_text()
        .replace(
            "| Phase 0 tests | 1 | x |", "| Phase 0 tests | 1 | x |\n| Something new | 3 | x |"
        )
    )
    (tmp_path / reg.REGISTER).write_text(text)
    failures = reg._check_counts(tmp_path, reg._rows(tmp_path))
    assert any("NO COUNTER" in f and "Something new" in f for f in failures), failures


def test_a_counter_with_no_row_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """And the other direction: deleting a row must not silently drop a claim."""
    _counted_tree(reg, tmp_path, count=1)
    text = (tmp_path / reg.REGISTER).read_text().replace("| Phase 0 tests | 1 | x |\n", "")
    (tmp_path / reg.REGISTER).write_text(text)
    failures = reg._check_counts(tmp_path, reg._rows(tmp_path))
    assert any("NO ROW" in f and "Phase 0 tests" in f for f in failures), failures


def test_a_register_with_no_count_table_is_a_failure(reg: ModuleType, tmp_path: Path) -> None:
    """A table that cannot be found has not passed; it has failed to look."""
    _counted_tree(reg, tmp_path, count=1)
    (tmp_path / reg.REGISTER).write_text("| A1 | x | `mod.py` `thing` |\n")
    failures = reg._check_counts(tmp_path, reg._rows(tmp_path))
    assert len(failures) == 1 and "NO COUNT TABLE" in failures[0], failures


def _corrected_tree(reg: ModuleType, root: Path) -> None:
    """`_counted_tree` at 1 with the one row that is genuinely 2 corrected.

    `FEATURES.md` holds two entries in the fixture, so `count=1` is stale there
    by construction. Every test that plants its *own* error starts from this,
    or it measures the fixture's error instead.
    """
    _counted_tree(reg, root, count=1)
    text = (
        (root / reg.REGISTER)
        .read_text()
        .replace("| `FEATURES.md` ids | 1 |", "| `FEATURES.md` ids | 2 |")
    )
    (root / reg.REGISTER).write_text(text)


def test_the_recheck_table_is_counted_too(reg: ModuleType, tmp_path: Path) -> None:
    """The figures in the re-check paragraph are claims like any other.

    They were the last ones with no owner: the table under
    `## The register re-checked` said 1034 cited-file tests and 1046 in the
    whole suite while the tree held 1037 and 1049, and nothing objected for
    two passes. A counter added for them is only wired if a stale figure
    there fails the gate — this plants one.
    """
    _corrected_tree(reg, tmp_path)
    text = (
        (tmp_path / reg.REGISTER).read_text().replace("| cited tests | 1 |", "| cited tests | 99 |")
    )
    (tmp_path / reg.REGISTER).write_text(text)
    failures = reg._check_counts(tmp_path, reg._rows(tmp_path))
    assert len(failures) == 1, failures
    assert "STALE COUNT" in failures[0] and "cited tests" in failures[0], failures


def test_a_label_stated_in_both_tables_must_agree_with_itself(
    reg: ModuleType, tmp_path: Path
) -> None:
    """The same figure asserted twice is two claims, and a dict would keep one.

    `declared` is keyed by label, so the second row used to overwrite the first
    silently — a stale copy of a correct figure passed by being listed after it.
    """
    _corrected_tree(reg, tmp_path)
    text = (
        (tmp_path / reg.REGISTER)
        .read_text()
        .replace(
            "| Test citations in the rows | 1 | x |",
            "| Test citations in the rows | 2 | x |",
            1,  # the first table only; the second keeps the true value
        )
    )
    (tmp_path / reg.REGISTER).write_text(text)
    failures = reg._check_counts(tmp_path, reg._rows(tmp_path))
    assert any("DISAGREEING ROWS" in f and "Test citations in the rows" in f for f in failures), (
        failures
    )


def test_the_register_this_repo_ships_counts_agree_with_the_tree(reg: ModuleType) -> None:
    """Against the real documents: every figure in the table is recomputed."""
    root = Path(__file__).resolve().parent.parent
    assert reg._check_counts(root, reg._rows(root)) == []


def test_main_reports_a_stale_count(
    reg: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Through `main`: the count check must be wired, not merely present.

    The register carries a resolving construct and id so the empty-extraction
    guard does not fire first and return 1 for an unrelated reason.
    """
    _counted_tree(reg, tmp_path, count=1)
    text = (
        (tmp_path / reg.REGISTER)
        .read_text()
        .replace("| `FEATURES.md` ids | 1 |", "| `FEATURES.md` ids | 99 |")
    )
    (tmp_path / reg.REGISTER).write_text(text, encoding="utf-8")
    assert reg.main(["ci_register.py", str(tmp_path)]) == 1
    assert "STALE COUNT" in capsys.readouterr().out
