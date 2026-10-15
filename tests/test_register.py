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
