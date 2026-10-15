"""Cost accounting: duration alone prices the wrong gate.

A two-minute gate holding the `db` lease blocks every other database gate for
those two minutes; a five-minute gate holding nothing blocks nobody. Cost is
duration times what the gate monopolised, and the second factor is what a
duration-only view throws away.

The rules pinned here are the ones a naive ledger gets wrong: a cached gate
costs nothing (it did not run), an unpriced lease is reported rather than
silently weighted 1.0, and the total is printed beside the shares.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llocal_ci.cli import main
from llocal_ci.config import ConfigError, load
from llocal_ci.cost import Cost, Ledger, measure, report


def _config(tmp_path: Path, gates: str, extra: str = "") -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(f'project = "d"\nschema_version = 9\n{gates}{extra}', encoding="utf-8")
    return path


def _gate(name: str, run: str = "true", **kw) -> str:
    lines = [f'[[gates]]\nname = "{name}"\nrun = "{run}"\ntier = "fast"']
    for key, value in kw.items():
        lines.append(f'{key} = "{value}"' if isinstance(value, str) else f"{key} = {value}")
    return "\n".join(lines) + "\n"


def _manifest(run_dir: Path, run_id: str, gates: list[dict], **extra) -> Path:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    path = directory / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "started": f"2026-01-0{len(list(run_dir.iterdir()))}T00:00:00Z",
                "gates": gates,
                **extra,
            }
        ),
        encoding="utf-8",
    )
    return path


def _obs(name: str, seconds: float, status: str = "PASS") -> dict:
    return {"name": name, "status": status, "seconds": seconds}


def _project(tmp_path: Path, gates: str, extra: str = ""):
    return load(_config(tmp_path, gates, extra))


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


# ── the weights ─────────────────────────────────────────────────────────────


def test_a_declared_weight_prices_a_lease(tmp_path):
    """Duration alone says a 120s `db` gate and a 120s `cpu` gate cost the
    same. The db gate blocks every other database gate for those two minutes."""
    project = _project(
        tmp_path,
        _gate("db-gate", resource="db:wakili") + _gate("lint", resource="cpu"),
        "\n[cost]\nweights = { db = 4.0, cpu = 0.5 }\n",
    )
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("db-gate", 120.0), _obs("lint", 120.0)])
    ledger = measure(project, run_dir)
    by_name = {c.gate: c for c in ledger.costs}
    assert by_name["db-gate"].total == pytest.approx(480.0)
    assert by_name["lint"].total == pytest.approx(60.0)
    assert by_name["db-gate"].weighted and by_name["lint"].weighted


def test_an_unpriced_lease_is_weighted_one_and_said_so(tmp_path):
    """A cost report that quietly assumes a database lease is free is a report
    that recommends removing the wrong gate."""
    project = _project(tmp_path, _gate("db-gate", resource="db:wakili"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("db-gate", 120.0)])
    ledger = measure(project, run_dir)
    assert ledger.costs[0].weight == 1.0
    assert not ledger.costs[0].weighted
    assert ledger.unweighted() == ledger.costs
    text = report(ledger)
    assert "(unweighted)" in text
    assert "not a measurement" in text


def test_a_gate_with_no_lease_is_not_reported_as_unweighted(tmp_path):
    """`unweighted` means "holds an unpriced lease". A gate holding nothing is
    not an assumption — it blocks nobody, which is a fact."""
    project = _project(tmp_path, _gate("lint"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("lint", 10.0)])
    ledger = measure(project, run_dir)
    assert ledger.unweighted() == []
    assert "(unweighted)" not in report(ledger)


def test_the_class_not_the_instance_is_priced(tmp_path):
    """`db:wakili` and `db:other` conflict over different instances but cost the
    same kind of thing, and pricing per instance would price them differently
    for no reason a reader could defend."""
    project = _project(
        tmp_path,
        _gate("a", resource="db:wakili") + _gate("b", resource="db:other"),
        "\n[cost]\nweights = { db = 4.0 }\n",
    )
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 10.0), _obs("b", 10.0)])
    ledger = measure(project, run_dir)
    assert all(c.weight == 4.0 and c.weighted for c in ledger.costs)


# ── what is counted ─────────────────────────────────────────────────────────


def test_a_cached_gate_costs_nothing(tmp_path):
    """It did not run, so it consumed no time and no lease. Counting its
    recorded duration makes a gate look expensive in proportion to how often it
    was *avoided*, which inverts the whole question."""
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 100.0, "CACHED")])
    _manifest(run_dir, "r2", [_obs("a", 5.0)])
    ledger = measure(project, run_dir)
    assert ledger.costs[0].seconds == 5.0
    assert ledger.costs[0].runs == 1


def test_a_skipped_gate_costs_nothing(tmp_path):
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 100.0, "SKIP")])
    assert measure(project, run_dir).costs == []


def test_a_failing_gate_still_costs(tmp_path):
    """A gate that fails after four minutes spent four minutes. Excluding
    failures would make a broken gate look free, which is when it is most
    expensive."""
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 240.0, "FAIL")])
    assert measure(project, run_dir).costs[0].seconds == 240.0


def test_flaky_and_unstable_runs_both_count(tmp_path):
    """Both ran. An unstable gate that ran five times cost five runs' worth."""
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 30.0, "FLAKY")])
    _manifest(run_dir, "r2", [_obs("a", 30.0, "UNSTABLE")])
    cost = measure(project, run_dir).costs[0]
    assert cost.seconds == 60.0 and cost.runs == 2


def test_the_per_run_cost_is_the_question_about_frequency(tmp_path):
    """A gate costing 30s on every commit and one costing 4 minutes on a nightly
    tier are different propositions, and only the frequency distinguishes
    them."""
    project = _project(tmp_path, _gate("a") + _gate("b"))
    run_dir = _run_dir(tmp_path)
    for index in range(1, 5):
        _manifest(run_dir, f"r{index}", [_obs("a", 30.0)])
    _manifest(run_dir, "nightly", [_obs("b", 240.0)])
    by_name = {c.gate: c for c in measure(project, run_dir).costs}
    assert by_name["a"].total == 120.0 and by_name["a"].runs == 4
    assert by_name["b"].total == 240.0 and by_name["b"].runs == 1
    assert by_name["a"].per_run == pytest.approx(30.0)
    assert by_name["b"].per_run == pytest.approx(240.0)


def test_a_gate_in_the_config_but_never_run_costs_nothing(tmp_path):
    """Absent from the ledger, not present at zero. A gate that never ran has no
    cost to report, and a zero row would read as a measurement of one."""
    project = _project(tmp_path, _gate("never") + _gate("ran"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("ran", 5.0)])
    assert [c.gate for c in measure(project, run_dir).costs] == ["ran"]


def test_a_gate_dropped_from_the_config_is_still_priced(tmp_path):
    """It ran, so it cost. Dropping the declaration does not unspend the time,
    and the history is the only place that still knows about it."""
    project = _project(tmp_path, _gate("current"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("removed", 60.0), _obs("current", 5.0)])
    names = [c.gate for c in measure(project, run_dir).costs]
    assert "removed" in names, "the gate that was removed is the one worth pricing"


# ── the report ──────────────────────────────────────────────────────────────


def test_the_ranking_is_most_expensive_first(tmp_path):
    project = _project(tmp_path, _gate("cheap") + _gate("dear"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("cheap", 5.0), _obs("dear", 500.0)])
    assert [c.gate for c in measure(project, run_dir).costs] == ["dear", "cheap"]


def test_the_total_is_printed_beside_the_shares(tmp_path):
    """A gate that is 12% of the wall clock sounds cheap until the number it is
    12% of is printed next to it."""
    project = _project(tmp_path, _gate("a") + _gate("b"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 25.0), _obs("b", 75.0)])
    text = report(measure(project, run_dir))
    assert "1m40.0s of weighted gate time" in text
    assert "1 recorded run(s)" in text
    assert "25.0%" in text and "75.0%" in text


def test_an_unreadable_duration_is_excluded_not_priced_at_zero(tmp_path):
    """`seconds_of(entry) or 0.0` priced an unmeasured run at zero.

    A manifest whose `seconds` is a string is a duration nobody measured, and
    the ledger is the document that decides which gate gets removed. Priced at
    zero, a gate whose every duration was unreadable ranked last at `0.0s` —
    so the recommendation read "remove the others". It is excluded from the sum
    and the total is labelled a floor.
    """
    project = _project(tmp_path, _gate("a") + _gate("b"))
    run_dir = _run_dir(tmp_path)
    _manifest(
        run_dir,
        "r1",
        [
            _obs("a", 60.0),
            {"name": "b", "status": "PASS", "seconds": "2m"},
        ],
    )
    ledger = measure(project, run_dir)
    by_name = {c.gate: c for c in ledger.costs}
    assert by_name["a"].seconds == 60.0 and by_name["a"].unreadable == 0
    assert by_name["b"].seconds == 0.0 and by_name["b"].unreadable == 1
    assert by_name["b"].runs == 1, "it ran; the run is counted even unmeasured"

    text = report(ledger)
    assert "lower bound" in text
    assert "b" in text and "not record" in text
    # The row itself must not print a bare `0.0s` for a gate that ran.
    row = next(line for line in text.splitlines() if line.startswith("b "))
    assert "+" in row, row


def test_a_fully_measured_ledger_is_not_labelled_a_floor(tmp_path):
    """The control: "lower bound" must mean something, so a clean ledger must
    not carry it."""
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 60.0)])
    text = report(measure(project, run_dir))
    assert "lower bound" not in text
    assert "1m00.0s of weighted gate time" in text


def test_the_wall_clock_is_gate_duration_not_run_duration(tmp_path):
    """A parallel run's wall clock is shorter than the work it did, and a share
    computed against it would overstate every gate's part."""
    project = _project(tmp_path, _gate("a") + _gate("b"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 60.0), _obs("b", 60.0)], elapsed=61.0)
    ledger = measure(project, run_dir)
    assert ledger.wall_seconds == 120.0
    assert ledger.share(ledger.costs[0]) == pytest.approx(0.5)


def test_minutes_are_rendered_as_minutes(tmp_path):
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 150.0)])
    assert "2m30.0s" in report(measure(project, run_dir))


def test_no_observed_gate_is_not_a_zero_cost(tmp_path):
    """The reading that must never be available for "nothing ran" is "free"."""
    project = _project(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 10.0, "CACHED")])
    text = report(measure(project, run_dir))
    assert "no cost to report" in text
    assert "not the same as costing nothing" in text


def test_an_empty_ledger_does_not_divide_by_zero():
    assert Ledger().share(Cost("a", 1.0, 1)) == 0.0


# ── the config refuses a bad weight ─────────────────────────────────────────


def test_an_unknown_resource_class_is_refused(tmp_path):
    with pytest.raises(ConfigError) as exc:
        _project(tmp_path, _gate("a"), "\n[cost]\nweights = { database = 4.0 }\n")
    assert "unknown resource class" in str(exc.value)


def test_a_non_numeric_weight_is_refused(tmp_path):
    with pytest.raises(ConfigError) as exc:
        _project(tmp_path, _gate("a"), '\n[cost]\nweights = { db = "lots" }\n')
    assert "must be a number" in str(exc.value)


def test_a_boolean_weight_is_refused(tmp_path):
    """`bool` is an `int` in Python, so `db = true` would otherwise be a weight
    of 1 and a typo would reorder the whole report."""
    with pytest.raises(ConfigError) as exc:
        _project(tmp_path, _gate("a"), "\n[cost]\nweights = { db = true }\n")
    assert "must be a number" in str(exc.value)


def test_a_zero_weight_is_refused(tmp_path):
    """A lease priced at zero is a gate recommended for removal on no evidence."""
    with pytest.raises(ConfigError) as exc:
        _project(tmp_path, _gate("a"), "\n[cost]\nweights = { db = 0 }\n")
    assert "must be positive" in str(exc.value)


def test_an_unknown_cost_key_is_refused(tmp_path):
    with pytest.raises(ConfigError) as exc:
        _project(tmp_path, _gate("a"), "\n[cost]\nrate = 2.0\n")
    assert "unknown key" in str(exc.value)


def test_cost_requires_a_schema_that_has_it(tmp_path):
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n'
        "\n[cost]\nweights = { db = 4.0 }\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "cost" in str(exc.value)


# ── the CLI ─────────────────────────────────────────────────────────────────


def test_the_cli_reports_cost(tmp_path, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = _config(tmp_path, _gate("a", "sleep 0.05"), "\n[cost]\nweights = { cpu = 2.0 }\n")
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--cost"]) == 0
    out = capsys.readouterr().out
    assert "gate" in out and "share" in out
    assert "of weighted gate time" in out


def test_cost_does_not_run_any_gate(tmp_path, capsys):
    """It reads history. Running the suite to price the suite would make the
    measurement cost the thing it measures."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = _config(tmp_path, _gate("a"))
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--cost"]) == 0
    out = capsys.readouterr().out
    assert "RUN   a" not in out
    assert "no cost to report" in out


def test_cost_does_not_require_the_trust_check(tmp_path, capsys):
    """It executes nothing, so there is nothing to acknowledge."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = _config(tmp_path, _gate("a"))
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    config.write_text(
        'project = "d"\nschema_version = 9\n[[gates]]\nname = "a"\nrun = "false"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--cost"]) == 0


def test_the_cli_cost_says_how_many_manifests_it_could_not_read(tmp_path, capsys):
    """The ledger is what decides which gate gets removed, and a damaged
    manifest is a run whose cost nobody measured — not a cheap one."""
    config = _config(tmp_path, _gate("a"))
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_obs("a", 30.0)])
    bad = run_dir / "r2"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")

    assert main(["--config", str(config), "--cost", "--run-dir", str(run_dir)]) == 0
    err = capsys.readouterr().err
    assert "r2" in err and "cannot be read" in err
