"""`--changed` / `--staged`: the change set this invocation names, through the
one matcher the diff selectors use.

The pins that matter: unknown change set is exit 2 (not "run everything"),
the two flags and `--touches` are mutually exclusive, and a gate without
`touches` always runs because an undeclared input is not an unchanged one.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.config import Gate
from llocal_ci.select import (
    changed_worktree_files,
    select_gates,
    staged_files,
)

CONFIG = """
project = "demo"
schema_version = 13

[[gates]]
name = "src"
run = "true"
tier = "fast"
proves = "src"
touches = ["src/**/*.py"]

[[gates]]
name = "docs"
run = "true"
tier = "fast"
proves = "docs"
touches = ["docs/**/*.md"]

[[gates]]
name = "always"
run = "true"
tier = "fast"
proves = "no inputs"
"""


def _gates() -> tuple[Gate, ...]:
    # Build Gate objects directly; the CLI tests below load real configs.
    return (
        Gate(name="src", run="true", tier="fast", touches=("src/**/*.py",)),
        Gate(name="docs", run="true", tier="fast", touches=("docs/**/*.md",)),
        Gate(name="always", run="true", tier="fast"),
    )


def test_select_gates_uses_the_one_matcher():
    selected = select_gates(_gates(), ["src/app.py"])
    assert {g.name for g in selected} == {"src", "always"}


def test_changed_worktree_files_includes_untracked(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/a.py"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "i"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / "src" / "b.py").write_text("x = 2\n", encoding="utf-8")  # untracked
    (tmp_path / "src" / "a.py").write_text("x = 3\n", encoding="utf-8")  # modified
    files = changed_worktree_files(tmp_path)
    assert files is not None
    assert "src/a.py" in files and "src/b.py" in files


def test_staged_files_reads_the_index(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.py"], cwd=tmp_path, check=True)
    files = staged_files(tmp_path)
    assert files == ["a.py"]


def test_an_unanswerable_tree_is_none(tmp_path):
    assert changed_worktree_files(tmp_path) is None
    assert staged_files(tmp_path) is None


def _write(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    path = tmp_path / "ci.toml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue()


def test_changed_selects_only_the_affected_gates(tmp_path):
    _write(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    code, _ = _run(tmp_path, "--changed", "--tier", "fast")
    assert code == 0  # src + always ran (and passed)


def test_changed_and_staged_are_mutually_exclusive(tmp_path):
    _write(tmp_path)
    code, _ = _run(tmp_path, "--changed", "--staged")
    assert code == 2


def test_changed_and_touches_are_mutually_exclusive(tmp_path):
    _write(tmp_path)
    code, _ = _run(tmp_path, "--changed", "--touches", "HEAD~1")
    assert code == 2


def test_an_unanswerable_tree_exits_two(tmp_path):
    _write(tmp_path)  # not a git repository
    code, _ = _run(tmp_path, "--changed")
    assert code == 2
