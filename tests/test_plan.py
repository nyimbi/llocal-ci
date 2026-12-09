"""`--plan`: the run computed before it runs.

The contract: the document is the run's own logic applied early (timeouts from
`timeout_for`, cache status from `cache.lookup`, guard/sandbox from
`gate_plan`), nothing executes, and an empty selection is exit 3.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

from llocal_ci.cli import main

CONFIG = """
project = "demo"
schema_version = 13

[[gates]]
name = "lint"
run = "true"
tier = "fast"
proves = "the tree lints"
touches = ["src/**/*.py"]
timeout = 42

[[gates]]
name = "after"
run = "true"
tier = "fast"
proves = "waits"
depends_on = ["lint"]
"""


def _setup(tmp_path: Path, body: str = CONFIG) -> Path:
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(body, encoding="utf-8")
    return tmp_path / "ci.toml"


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--plan", "--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue()


def test_plan_document_shape(tmp_path):
    _setup(tmp_path)
    code, text = _run(tmp_path, "--json")
    assert code == 0
    doc = json.loads(text)
    assert doc["kind"] == "plan"
    assert doc["exit_code"] == 0
    assert doc["project"] == "demo"
    assert doc["counts"]["selected"] == 2
    names = [g["name"] for g in doc["gates"]]
    assert names == ["lint", "after"]  # wave order, then declaration order


def test_plan_reports_waves_and_reasons(tmp_path):
    _setup(tmp_path)
    doc = json.loads(_run(tmp_path, "--json")[1])
    rows = {g["name"]: g for g in doc["gates"]}
    assert rows["lint"]["wave"] == 0
    assert rows["after"]["wave"] == 1
    assert rows["after"]["depends_on"] == ["lint"]
    assert rows["lint"]["reason"] == "tier:default"


def test_plan_timeout_comes_from_the_runs_own_logic(tmp_path):
    _setup(tmp_path)
    doc = json.loads(_run(tmp_path, "--json")[1])
    rows = {g["name"]: g for g in doc["gates"]}
    assert rows["lint"]["timeout_seconds"] == 42
    assert rows["lint"]["timeout_source"] == "declared"
    assert rows["after"]["timeout_source"] in ("default", "adaptive")


def test_plan_cache_status(tmp_path):
    _setup(tmp_path)
    doc = json.loads(_run(tmp_path, "--json")[1])
    rows = {g["name"]: g for g in doc["gates"]}
    # `after` declares no touches: no stable key, so `unkeyed`.
    assert rows["after"]["cache"]["status"] == "unkeyed"
    assert rows["after"]["cache"]["key"] is None
    # `lint` has touches and no cache entry yet: a miss with a key.
    assert rows["lint"]["cache"]["status"] == "miss"
    assert rows["lint"]["cache"]["key"]


def test_plan_reports_env_keys_not_values(tmp_path):
    body = (
        'project = "demo"\nschema_version = 13\n\n[env]\nAPI_KEY = "***"\n\n'
        '[[gates]]\nname = "lint"\nrun = "true"\ntier = "fast"\n'
        'proves = "lint"\ntouches = ["src/**/*.py"]\n'
    )
    _setup(tmp_path, body)
    text = _run(tmp_path, "--json")[1]
    assert "***" not in text
    assert "API_KEY" in text  # the key is reported; the value is not


def test_plan_executes_nothing(tmp_path):
    _setup(
        tmp_path,
        CONFIG.replace('run = "true"', 'run = "touch RAN_PLAN"'),
    )
    code, _ = _run(tmp_path)
    assert code == 0
    assert not (tmp_path / "RAN_PLAN").exists()


def test_an_empty_selection_is_exit_three(tmp_path):
    # Both gates declare touches, so a docs-only change empties the selection.
    body = CONFIG.replace(
        'depends_on = ["lint"]', 'depends_on = ["lint"]\ntouches = ["src/**/*.py"]'
    )
    _setup(tmp_path, body)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "d.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base"],
        cwd=tmp_path,
        check=True,
    )
    # A docs-only change, and every gate declares src-only touches.
    (tmp_path / "docs" / "d.md").write_text("hi again\n", encoding="utf-8")
    code, _ = _run(tmp_path, "--touches", "HEAD")
    assert code == 3


def test_events_are_refused(tmp_path):
    _setup(tmp_path)
    err = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.cli",
            "--plan",
            "--events",
            "--config",
            str(tmp_path / "ci.toml"),
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert err.returncode == 2
    assert "--events" in err.stderr


def test_human_plan_lists_gates_in_wave_order(tmp_path):
    _setup(tmp_path)
    code, text = _run(tmp_path)
    assert code == 0
    assert text.index("lint") < text.index("after")
    assert "timeout  42s (declared)" in text
