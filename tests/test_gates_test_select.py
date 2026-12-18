"""The `test-select` gate: run only the tests a change can affect.

The rules under test are the conservative ones: it never skips a test it cannot
rule out (a changed test file, a changed file no test executed, a new test the
database predates), it refuses when it has no map at all, and a selection that
would run nothing is a failure, not a pass.
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

import pytest

from llocal_ci.gates.test_select import Settings, main, read_contexts, run, select


def _numbits(lines: list[int]) -> bytes:
    out = bytearray(max(lines) // 8 + 1 if lines else 0)
    for line in lines:
        out[(line - 1) // 8] |= 1 << ((line - 1) % 8)
    return bytes(out)


def _coverage_db(root: Path, entries: list[tuple[str, str, list[int]]]) -> Path:
    """A coverage-shaped SQLite database: (file, context, executed lines)."""
    path = root / ".coverage"
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE context (id INTEGER PRIMARY KEY, context TEXT);"
        "CREATE TABLE file (id INTEGER PRIMARY KEY, path TEXT);"
        "CREATE TABLE line_bits (file_id INTEGER, context_id INTEGER, numbits BLOB);"
    )
    files: dict[str, int] = {}
    contexts: dict[str, int] = {}
    for name, context, lines in entries:
        fid = files.setdefault(name, len(files) + 1)
        cid = contexts.setdefault(context, len(contexts) + 1)
        connection.execute("INSERT INTO line_bits VALUES (?, ?, ?)", (fid, cid, _numbits(lines)))
    for name, fid in files.items():
        connection.execute("INSERT INTO file VALUES (?, ?)", (fid, name))
    for context, cid in contexts.items():
        connection.execute("INSERT INTO context VALUES (?, ?)", (cid, context))
    connection.commit()
    connection.close()
    return path


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("y = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_b.py").write_text("def test_y(): pass\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text('[tests_select]\ntest_command = "echo"\n', encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


# ── the map ───────────────────────────────────────────────────────────────


def test_contexts_with_a_phase_suffix_map_to_the_test(tmp_path):
    _coverage_db(
        tmp_path,
        [
            ("src/a.py", "tests/test_a.py::test_x|run", [1]),
            ("src/b.py", "tests/test_b.py::test_y|setup", [2]),
        ],
    )
    mapping = read_contexts(tmp_path / ".coverage")
    assert mapping == {
        "tests/test_a.py::test_x": {"src/a.py"},
        "tests/test_b.py::test_y": {"src/b.py"},
    }


def test_a_missing_database_is_refused_with_instructions(tmp_path):
    with pytest.raises(ValueError, match="cov-context=test"):
        read_contexts(tmp_path / ".coverage")


def test_a_database_without_contexts_is_refused(tmp_path):
    _coverage_db(tmp_path, [])
    with pytest.raises(ValueError, match="no per-test contexts"):
        read_contexts(tmp_path / ".coverage")


# ── the selection rules ───────────────────────────────────────────────────


MAPPING = {
    "tests/test_a.py::test_x": {"src/a.py"},
    "tests/test_b.py::test_y": {"src/b.py"},
}


def test_no_change_selects_everything():
    selected, skipped, reason = select(MAPPING, set(), ())
    assert selected == sorted(MAPPING) and skipped == [] and "no changed files" in reason


def test_a_changed_source_file_selects_the_tests_that_executed_it():
    selected, skipped, reason = select(MAPPING, {"src/a.py"}, ())
    assert selected == ["tests/test_a.py::test_x"]
    assert skipped == ["tests/test_b.py::test_y"]
    assert reason == ""


def test_a_changed_test_file_runs_everything():
    selected, _skipped, reason = select(MAPPING, {"tests/test_a.py"}, ())
    assert selected == sorted(MAPPING) and "test file changed" in reason


def test_a_changed_file_no_test_executed_runs_everything():
    selected, _skipped, reason = select(MAPPING, {"src/new.py"}, ())
    assert selected == sorted(MAPPING)
    assert "src/new.py" in reason


def test_an_always_test_runs_even_when_nothing_it_covers_changed():
    selected, _skipped, _reason = select(MAPPING, {"src/b.py"}, ("tests/test_a.py::test_x",))
    assert selected == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]


# ── run: the gate's own contract ──────────────────────────────────────────


def _settings(**kw) -> Settings:
    return Settings(**{"test_command": "echo", **kw})


def test_run_executes_the_selected_tests(tmp_path, capsys):
    root = _repo(tmp_path)
    _coverage_db(
        root,
        [
            ("src/a.py", "tests/test_a.py::test_x|run", [1]),
            ("src/b.py", "tests/test_b.py::test_y|run", [1]),
        ],
    )
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert run(root, _settings()) == 0
    out = capsys.readouterr().out
    assert "run   echo tests/test_a.py::test_x" in out
    assert "skip tests/test_b.py::test_y" in out


def test_run_refuses_without_a_database(tmp_path, capsys):
    root = _repo(tmp_path)
    assert run(root, _settings()) == 2
    assert "ERROR" in capsys.readouterr().err


def test_run_reports_a_failing_test_command(tmp_path):
    root = _repo(tmp_path)
    _coverage_db(root, [("src/a.py", "tests/test_a.py::test_x|run", [1])])
    assert run(root, _settings(test_command="false")) == 1


def test_the_gate_main_reports_a_missing_table_as_config_error(tmp_path, capsys):
    config = tmp_path / "ci.toml"
    config.write_text('project = "d"\n', encoding="utf-8")
    assert main(["--project-root", str(tmp_path), "--config", str(config)]) == 2
    assert "config error" in capsys.readouterr().out


def test_the_gate_main_runs_with_the_loaded_config(tmp_path, capsys):
    root = _repo(tmp_path)
    _coverage_db(root, [("src/a.py", "tests/test_a.py::test_x|run", [1])])
    config = root / "ci.toml"
    assert main(["--project-root", str(root), "--config", str(config)]) == 0
    assert "tests/test_a.py::test_x" in capsys.readouterr().out


def test_the_gate_is_discovered_by_the_cli_registry():
    from llocal_ci import schema

    assert "test-select" in schema.SHIPPED_GATES
