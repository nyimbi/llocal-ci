"""`depends_on` is a prerequisite: selected with its dependent, run first, and a gate."""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.cli import main


def _run(tmp_path: Path, prep_rc: int, *extra: str) -> tuple[int, str, list[str]]:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    # `use` is declared first, so declaration order alone would run it first.
    (tmp_path / "ci.toml").write_text(
        'project = "toy"\nschema_version = 14\n[[gates]]\n'
        'name = "use"\nrun = "echo use >> order.txt"\ntier = "fast"\n'
        'depends_on = ["prep"]\n[[gates]]\n'
        f'name = "prep"\nrun = "echo prep >> order.txt; exit {prep_rc}"\ntier = "default"\n',
        encoding="utf-8",
    )
    code = main(
        [
            "--config",
            str(tmp_path / "ci.toml"),
            "--run-dir",
            str(tmp_path / "runs"),
            "--trust",
            "--no-cache",
            *extra,
        ]
    )
    order = tmp_path / "order.txt"
    return code, "", order.read_text().split() if order.exists() else []


def test_a_dependency_runs_before_its_dependent(tmp_path):
    code, _, order = _run(tmp_path, 0)
    assert code == 0
    assert order == ["prep", "use"]


def test_a_failed_dependency_blocks_its_dependent(tmp_path, capsys):
    code, _, order = _run(tmp_path, 1)
    assert code == 1
    assert order == ["prep"]
    assert "use: not run: depends on prep, which did not pass" in capsys.readouterr().out


def test_only_carries_the_dependency(tmp_path):
    code, _, order = _run(tmp_path, 0, "--only", "use")
    assert code == 0
    assert order == ["prep", "use"]


def test_a_tier_carries_a_dependency_from_another_tier(tmp_path):
    code, _, order = _run(tmp_path, 0, "--tier", "fast")
    assert code == 0
    assert order == ["prep", "use"]
