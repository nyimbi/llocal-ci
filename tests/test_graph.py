"""`--graph`: the selection's dependency structure, as JSON or DOT.

The graph is a projection of `depends_on` and the scheduler's own waves, so
the pins are structural: declaration order, one edge per declared dependency
(prerequisite -> dependent), and a critical path only where a recorded run
matches the selection — never a fabricated one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.config import Gate
from llocal_ci.graph import build, render_dot

CONFIG = """
project = "demo"
schema_version = 13

[[gates]]
name = "lint"
run = "true"
tier = "fast"
proves = "lint"

[[gates]]
name = "tests"
run = "true"
tier = "fast"
proves = "tests"
depends_on = ["lint"]
resource = "db:demo"

[[gates]]
name = "docs"
run = "true"
tier = "fast"
proves = "docs"
"""


def _setup(tmp_path: Path, body: str = CONFIG) -> Path:
    (tmp_path / "ci.toml").write_text(body, encoding="utf-8")
    return tmp_path / "ci.toml"


def _gates() -> tuple[Gate, ...]:
    return (
        Gate(name="lint", run="true", tier="fast"),
        Gate(name="tests", run="true", tier="fast", depends_on=("lint",), resource="db:demo"),
        Gate(name="docs", run="true", tier="fast"),
    )


def test_build_nodes_and_edges():
    doc = build(_gates())
    assert doc["kind"] == "graph"
    assert doc["exit_code"] == 0
    names = [n["name"] for n in doc["nodes"]]
    assert names == ["lint", "tests", "docs"]  # declaration order
    edges = {(e["from"], e["to"]) for e in doc["edges"]}
    assert edges == {("lint", "tests")}
    tests = next(n for n in doc["nodes"] if n["name"] == "tests")
    assert tests["resource"] == "db:demo"
    assert tests["wave"] == 1
    assert doc["note"]  # no recorded run: the critical path says so


def test_dot_is_deterministic_and_escaped():
    doc = build(_gates())
    first = render_dot(doc)
    assert first == render_dot(build(_gates()))  # byte-identical across builds
    assert "digraph llocal_ci {" in first
    assert '"lint" -> "tests"' in first
    # A quote in a name cannot break the document.
    weird = build((Gate(name='we"ird', run="true", tier="fast"),))
    dot = render_dot(weird)
    assert '\\"' in dot


def test_critical_path_requires_a_matching_recorded_run(tmp_path):
    """No recorded run: every node is `critical_path: false`, and the document
    says why — a missing flag, not a silent one."""
    doc = build(_gates(), run_dir=None)
    assert all(not n["critical_path"] for n in doc["nodes"])
    assert "no recorded run" in doc["note"]


def test_cli_graph_json(tmp_path):
    _setup(tmp_path)
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), "--graph", "json"])
    assert code == 0
    doc = json.loads(out.getvalue())
    assert doc["kind"] == "graph"
    assert [n["name"] for n in doc["nodes"]] == ["lint", "tests", "docs"]


def test_cli_graph_dot(tmp_path):
    _setup(tmp_path)
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--config", str(tmp_path / "ci.toml"), "--graph", "dot"])
    assert code == 0
    assert out.getvalue().startswith("digraph llocal_ci {")


def test_cli_graph_refuses_json_and_events(tmp_path):
    _setup(tmp_path)
    for flag in ("--json", "--events"):
        err = subprocess.run(
            [
                sys.executable,
                "-m",
                "llocal_ci.cli",
                "--graph",
                "json",
                flag,
                "--config",
                str(tmp_path / "ci.toml"),
            ],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert err.returncode == 2, flag
        assert flag in err.stderr


def test_a_matching_recorded_run_marks_the_critical_path(tmp_path):
    """A recorded run whose gate set matches the selection supplies the path."""
    run_dir = tmp_path / ".ci-runs"
    d = run_dir / "20260101T000000-abc" / "manifest.json"
    d.parent.mkdir(parents=True)
    d.write_text(
        json.dumps(
            {
                "run_id": "20260101T000000-abc",
                "started": "2026-01-01T00:00:00Z",
                "finished": "2026-01-01T00:00:20Z",
                "exit_code": 0,
                "gates": [
                    {"name": "lint", "status": "PASS", "seconds": 5.0, "start_offset": 0.0},
                    {"name": "tests", "status": "PASS", "seconds": 10.0, "start_offset": 5.0},
                    {"name": "docs", "status": "PASS", "seconds": 2.0, "start_offset": 0.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    doc = build(_gates(), run_dir=run_dir)
    critical = {n["name"] for n in doc["nodes"] if n["critical_path"]}
    assert critical == {"lint", "tests"}
    assert doc["note"] == ""
    dot = render_dot(doc)
    assert 'color="red"' in dot


def test_a_recorded_run_over_other_gates_does_not_supply_a_path(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    d = run_dir / "20260101T000000-abc" / "manifest.json"
    d.parent.mkdir(parents=True)
    d.write_text(
        json.dumps(
            {
                "run_id": "20260101T000000-abc",
                "started": "2026-01-01T00:00:00Z",
                "finished": "2026-01-01T00:00:20Z",
                "exit_code": 0,
                "gates": [{"name": "other", "status": "PASS", "seconds": 5.0}],
            }
        ),
        encoding="utf-8",
    )
    doc = build(_gates(), run_dir=run_dir)
    assert all(not n["critical_path"] for n in doc["nodes"])
    assert "no recorded run" in doc["note"]


def test_an_unreadable_run_dir_is_no_path_not_an_error(tmp_path):
    doc = build(_gates(), run_dir=tmp_path / "nowhere")
    assert all(not n["critical_path"] for n in doc["nodes"])


def test_a_corrupt_manifest_row_is_no_path_not_an_exception(tmp_path):
    """`seconds` that is not a number must not escape as a crash (exit 1)."""
    run_dir = tmp_path / ".ci-runs"
    d = run_dir / "20260101T000000-abc" / "manifest.json"
    d.parent.mkdir(parents=True)
    d.write_text(
        json.dumps(
            {
                "run_id": "20260101T000000-abc",
                "started": "2026-01-01T00:00:00Z",
                "finished": "2026-01-01T00:00:20Z",
                "exit_code": 0,
                "gates": [
                    {"name": "lint", "status": "PASS", "seconds": "abc"},
                    {"name": "tests", "status": "PASS", "seconds": 1.0},
                    {"name": "docs", "status": "PASS", "seconds": 1.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    doc = build(_gates(), run_dir=run_dir)
    assert all(not n["critical_path"] for n in doc["nodes"])
