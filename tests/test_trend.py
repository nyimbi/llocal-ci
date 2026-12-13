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


# ── rendering and the statistics behind it ────────────────────────────────


def test_render_prints_the_window_regressions_and_rows():
    from llocal_ci.trend import render

    doc = {
        "window": {"since": "last-green", "size_a": 2, "size_b": 2, "baseline_run_id": "r0"},
        "regressions": [{"message": "unit failed in window A but not in window B"}],
        "gates": [
            {
                "name": "unit",
                "window_a": {"pass_rate": 0.5, "p95_seconds": 4.0},
                "window_b": {"pass_rate": 1.0, "p95_seconds": 1.0},
                "delta": {"pass_rate": -0.5, "p95_seconds": 3.0},
            }
        ],
    }
    text = render(doc)
    assert "trend since last-green (A=2 runs, B=2 runs)" in text
    assert "baseline: r0" in text
    assert "- unit failed in window A but not in window B" in text
    assert "unit" in text and "4.00s" in text


def test_render_says_none_detected():
    from llocal_ci.trend import render

    text = render({"window": {"since": 3}, "gates": []})
    assert "regressions: none detected" in text


def test_since_zero_is_refused():
    import pytest as _pytest

    from llocal_ci.trend import _parse_since

    with _pytest.raises(TrendError, match="positive integer"):
        _parse_since("0")


def test_last_green_with_no_green_run_uses_the_whole_history(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    _write_manifest(run_dir, "r02", 1, [_gate("unit", "FAIL")])
    _write_manifest(run_dir, "r01", 1, [_gate("unit", "PASS")])
    doc = build(run_dir, since="last-green")
    assert doc["window"]["baseline_run_id"] is None
    assert doc["window"]["size_a"] == 2


def test_stats_skip_malformed_rows_and_count_observed_only(tmp_path):
    from llocal_ci.trend import _gate_stats

    manifests = [
        {
            "gates": [
                {"name": "", "status": "PASS"},
                {"name": 5, "status": "PASS"},
                {"name": "unit", "status": "CACHED", "seconds": 9},
                {"name": "unit", "status": "SKIP", "seconds": 9},
                {"name": "unit", "status": "PASS", "seconds": 1},
                {"name": "unit", "status": "FAIL", "seconds": 3},
            ]
        }
    ]
    stats = _gate_stats(manifests)["unit"]
    # four rows seen, but only PASS and FAIL are observations
    assert stats["runs"] == 4
    assert stats["observed"] == 2
    assert stats["pass_rate"] == 0.5
    assert stats["p95_seconds"] == 3.0  # fewer than five samples: the max


def test_stats_p95_needs_five_samples_and_uses_the_index():
    from llocal_ci.trend import _gate_stats

    gates = [{"name": "g", "status": "PASS", "seconds": float(n)} for n in range(1, 21)]
    stats = _gate_stats([{"gates": gates}])["g"]
    series = sorted(float(n) for n in range(1, 21))
    assert stats["p95_seconds"] == series[min(len(series) - 1, int(len(series) * 0.95))]
    assert stats["median_seconds"] == series[len(series) // 2]


def test_run_id_falls_back_to_the_manifest_path():
    from llocal_ci.trend import _run_id

    assert _run_id({"run_id": "named"}) == "named"
    assert _run_id({"_path": "/runs/20260101T000000-abc/manifest.json"}) == "20260101T000000-abc"
    assert _run_id({}) == ""


def test_a_flake_rate_rise_is_a_regression(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    _write_manifest(run_dir, "r04", 1, [_gate("unit", "FAIL")])  # A
    _write_manifest(run_dir, "r03", 1, [_gate("unit", "FLAKY")])  # A
    _write_manifest(run_dir, "r02", 0, [_gate("unit", "PASS")])  # green boundary
    _write_manifest(run_dir, "r01", 0, [_gate("unit", "PASS")])  # B
    doc = build(run_dir, since="last-green")
    kinds = {item["kind"] for item in doc["regressions"]}
    assert "flake_rate" in kinds
