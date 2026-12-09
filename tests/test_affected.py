"""`--affected`: how far a diff-based selection propagates.

`direct` runs what the change touched; `deps` adds everything that depends on
what was touched, transitively. The flag applies only to a diff-based
selection: without a change set there is nothing to propagate through, and a
flag that reads as applied and is not is this tool's defining defect.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
from pathlib import Path

from llocal_ci.cli import main

CONFIG = """
project = "demo"
schema_version = 13

[[gates]]
name = "base"
run = "true"
tier = "fast"
proves = "base"
touches = ["src/base.py"]

[[gates]]
name = "mid"
run = "true"
tier = "fast"
proves = "mid"
touches = ["src/mid.py"]
depends_on = ["base"]

[[gates]]
name = "leaf"
run = "true"
tier = "fast"
proves = "leaf"
touches = ["src/leaf.py"]
depends_on = ["mid"]
"""


def _setup(tmp_path: Path) -> None:
    for name in ("base", "mid", "leaf"):
        (tmp_path / "src").mkdir(exist_ok=True)
        (tmp_path / "src" / f"{name}.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(CONFIG, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base"],
        cwd=tmp_path,
        check=True,
    )


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), "--list", *flags])
    return code, out.getvalue()


def test_direct_runs_only_the_touched_gate(tmp_path):
    _setup(tmp_path)
    (tmp_path / "src" / "base.py").write_text("x = 2\n", encoding="utf-8")
    import json

    code, text = _run(tmp_path, "--changed", "--affected", "direct", "--json")
    assert code == 0
    doc = json.loads(text)
    names = {g["name"] for g in doc["gates"]}
    # Only the gate whose touches match the change; mid/leaf are untouched.
    assert names == {"base"}


def test_deps_adds_the_transitive_dependents(tmp_path):
    _setup(tmp_path)
    (tmp_path / "src" / "base.py").write_text("x = 2\n", encoding="utf-8")
    import json

    code, text = _run(tmp_path, "--changed", "--affected", "deps", "--json")
    assert code == 0
    doc = json.loads(text)
    names = {g["name"] for g in doc["gates"]}
    # base changed -> mid depends on base -> leaf depends on mid.
    assert names == {"base", "mid", "leaf"}


def test_deps_without_a_diff_selection_is_exit_two(tmp_path):
    _setup(tmp_path)
    code, _ = _run(tmp_path, "--affected", "deps")
    assert code == 2


def test_direct_is_the_default_and_harmless(tmp_path):
    _setup(tmp_path)
    code, _ = _run(tmp_path, "--affected", "direct")
    assert code == 0
