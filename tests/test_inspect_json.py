"""`--json` on the question-answering inspection modes.

Each mode emits one document with `kind` and `exit_code` matching the process
exit; the human output is unchanged without `--json`; `--events` stays
refused. The exit semantics are the modes' own (coverage 1/3/0, history 3 on
damaged-only, order/clusters 3 on no history), and the documents must carry
them rather than flatten them to 0.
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

[[gates]]
name = "tests"
run = "true"
tier = "default"
proves = "the tree works"
touches = ["src/**/*.py"]
"""


def _setup(tmp_path: Path, body: str = CONFIG) -> Path:
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ci.toml").write_text(body, encoding="utf-8")
    return tmp_path / "ci.toml"


def _run(tmp_path: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), *flags])
    return code, out.getvalue()


def _doc(tmp_path: Path, *flags: str) -> dict:
    code, text = _run(tmp_path, *flags)
    doc = json.loads(text)
    assert doc["exit_code"] == code, f"{flags}: exit_code must match the process exit"
    return doc


def test_list_json(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--list", "--json")
    assert doc["kind"] == "list"
    names = {g["name"] for g in doc["gates"]}
    assert names == {"lint", "tests"}


def test_list_verbose_json_carries_the_guard_rows(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--list", "--verbose", "--json")
    row = doc["gates"][0]
    assert row["guard"] in ("passes", "refused")
    assert "sandbox" in row
    assert "env_keys" in row


def test_coverage_json_no_history_is_three(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--coverage", "--json")
    assert doc["kind"] == "coverage"
    assert doc["exit_code"] == 3  # no pair had enough history to compare


def test_coverage_json_undeclared_input_is_one(tmp_path):
    body = CONFIG.replace('touches = ["src/**/*.py"]', 'touches = ["src/**/*.py"]', 1)
    # A gate whose command runs a script its touches do not name.
    body = body.replace(
        'run = "true"\ntier = "fast"', 'run = "python3 scripts/missing.py"\ntier = "fast"', 1
    )
    _setup(tmp_path, body)
    doc = _doc(tmp_path, "--coverage", "--json")
    assert doc["exit_code"] == 1
    assert doc["undeclared"]


def test_timeouts_json(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--timeouts", "--json")
    assert doc["kind"] == "timeouts"
    assert {g["name"] for g in doc["gates"]} == {"lint", "tests"}
    assert doc["thin"]  # fresh tree: no p99 to derive from


def test_health_json(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--health", "--json")
    assert doc["kind"] == "health"
    assert {g["name"] for g in doc["gates"]} == {"lint", "tests"}
    assert all("score" in g and "verdict" in g for g in doc["gates"])


def test_history_json_no_history_yet(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--history", "--json")
    assert doc["kind"] == "history"
    assert doc["exit_code"] == 0
    assert doc["gates"] == []
    assert "no history" in doc["note"]


def test_clusters_json_no_history_is_three(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--clusters", "--json")
    assert doc["kind"] == "clusters"
    assert doc["exit_code"] == 3
    assert doc["clusters"] == []


def test_order_json_no_history_is_three(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--order", "--json")
    assert doc["kind"] == "order"
    assert doc["exit_code"] == 3
    assert doc["edges"] == []


def test_cost_json(tmp_path):
    _setup(tmp_path)
    doc = _doc(tmp_path, "--cost", "--json")
    assert doc["kind"] == "cost"
    assert doc["runs"] == 0
    assert doc["costs"] == []


def test_events_are_refused_for_every_json_mode(tmp_path):
    _setup(tmp_path)
    for flag in (
        "--list",
        "--history",
        "--health",
        "--coverage",
        "--timeouts",
        "--cost",
        "--clusters",
        "--order",
    ):
        err = subprocess.run(
            [
                sys.executable,
                "-m",
                "llocal_ci.cli",
                flag,
                "--events",
                "--config",
                str(tmp_path / "ci.toml"),
            ],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert err.returncode == 2, flag
        assert "--events" in err.stderr


def test_human_output_unchanged_without_json(tmp_path):
    _setup(tmp_path)
    code, text = _run(tmp_path, "--health")
    assert code == 0
    assert "gate" in text and "score" in text
    assert not text.lstrip().startswith("{")
