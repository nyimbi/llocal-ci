"""P1-E2: --trend summarizes regressions across history windows."""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.trend import TrendError, build


def _write_manifest(run_dir: Path, run_id: str, exit_code: int, gates: list[dict]) -> None:
    path = run_dir / run_id / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "run_id": run_id,
        "project": "demo",
        "started": f"2026-01-01T00:00:{run_id[-2:]}Z",
        "finished": f"2026-01-01T00:00:{run_id[-2:]}Z",
        "exit_code": exit_code,
        "gates": gates,
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _gate(name: str, status: str, seconds: float = 1.0) -> dict:
    return {"name": name, "status": status, "seconds": seconds, "detail": status.lower()}


def test_trend_no_history_exits_3(tmp_path, capsys):
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    code = main(["--config", str(tmp_path / "ci.toml"), "--run-dir", str(run_dir), "--trend"])
    err = capsys.readouterr().err
    assert code == 3
    assert "no history" in err.lower()


def test_trend_json_no_history_exits_3(tmp_path, capsys):
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    code = main(
        [
            "--config",
            str(tmp_path / "ci.toml"),
            "--run-dir",
            str(run_dir),
            "--trend",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert code == 3
    assert doc["kind"] == "trend"
    assert doc["exit_code"] == 3


def test_trend_last_green_window_and_regression(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    # older baseline (green)
    _write_manifest(run_dir, "run-01", 0, [_gate("tests", "PASS", 1.0)])
    # middle (red) - after green => in window A
    _write_manifest(run_dir, "run-02", 1, [_gate("tests", "FAIL", 1.0)])
    # newest (red) - in window A
    _write_manifest(run_dir, "run-03", 1, [_gate("tests", "FAIL", 1.2)])

    doc = build(run_dir, since="last-green")
    assert doc["kind"] == "trend"
    assert doc["window"]["since"] == "last-green"
    assert doc["window"]["baseline_run_id"] == "run-01"
    assert doc["window"]["size_a"] == 2
    # B is previous same-size window (none before baseline except maybe none)
    gates = {row["name"]: row for row in doc["gates"]}
    assert gates["tests"]["window_a"]["fail_rate"] == 1.0
    assert gates["tests"]["window_b"]["fail_rate"] == 0.0
    kinds = {r["kind"] for r in doc["regressions"]}
    assert "new_failure" in kinds


def test_trend_since_n_and_slower_p95(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    # B window (older 2)
    _write_manifest(run_dir, "run-01", 0, [_gate("build", "PASS", 1.0)])
    _write_manifest(run_dir, "run-02", 0, [_gate("build", "PASS", 1.1)])
    # A window (newer 2)
    _write_manifest(run_dir, "run-03", 0, [_gate("build", "PASS", 5.0)])
    _write_manifest(run_dir, "run-04", 0, [_gate("build", "PASS", 5.2)])

    doc = build(run_dir, since="2")
    assert doc["window"] == {"since": 2, "baseline_run_id": None, "size_a": 2, "size_b": 2}
    row = {r["name"]: r for r in doc["gates"]}["build"]
    assert row["window_a"]["p95_seconds"] > row["window_b"]["p95_seconds"]
    assert any(r["kind"] == "slower_p95" and r["gate"] == "build" for r in doc["regressions"])


def test_trend_since_run_id(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    _write_manifest(run_dir, "run-01", 0, [_gate("lint", "PASS", 1.0)])
    _write_manifest(run_dir, "run-02", 0, [_gate("lint", "PASS", 1.0)])
    _write_manifest(run_dir, "run-03", 1, [_gate("lint", "FAIL", 1.0)])
    # since run-02 => A is [run-03], B is [run-02]
    doc = build(run_dir, since="run-02")
    assert doc["window"]["since"] == "run-02"
    assert doc["window"]["baseline_run_id"] == "run-02"
    assert doc["window"]["size_a"] == 1
    assert doc["window"]["size_b"] == 1


def test_trend_bad_run_id_raises(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    _write_manifest(run_dir, "run-01", 0, [_gate("lint", "PASS", 1.0)])
    try:
        build(run_dir, since="nope")
    except TrendError as exc:
        assert "nope" in str(exc)
    else:
        raise AssertionError("expected TrendError")


def test_trend_cli_json(tmp_path, capsys):
    run_dir = tmp_path / ".ci-runs"
    _write_manifest(run_dir, "run-01", 0, [_gate("tests", "PASS", 1.0)])
    _write_manifest(run_dir, "run-02", 1, [_gate("tests", "FAIL", 1.0)])
    code = main(
        [
            "--config",
            str(tmp_path / "ci.toml"),
            "--run-dir",
            str(run_dir),
            "--trend",
            "--since",
            "last-green",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert code == 0
    assert doc["kind"] == "trend"
    assert doc["exit_code"] == 0
    assert "gates" in doc and "regressions" in doc
