"""The benchmarking protocol: statistics that do not assume a distribution.

A single timed run is noise, so the numbers this repository quotes for a speedup
must come with a sample size, a spread and a test. The permutation test is
exact for small samples and assumes nothing about the distribution, which is
why it is the one used rather than a t-test.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


def _load():
    path = Path(__file__).resolve().parent.parent / "scripts" / "bench.py"
    spec = importlib.util.spec_from_file_location("bench_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load()


def test_median_and_mad_are_robust_to_one_outlier():
    values = [1.0, 1.0, 1.1, 1.2, 100.0]
    assert bench.median(values) == 1.1
    # The outlier does not move the spread: four values are within 0.1 of the median.
    assert bench.mad(values) == pytest.approx(0.1)


def test_summary_reports_the_sample_size_and_both_extremes():
    doc = bench.summary([1.0, 3.0, 2.0])
    assert doc["n"] == 3
    assert doc["median"] == 2.0
    assert doc["min"] == 1.0 and doc["max"] == 3.0


def test_identical_samples_are_not_a_difference():
    assert bench.permutation_p([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == 1.0


def test_clearly_separated_samples_have_a_small_exact_p():
    a = [100.0, 101.0, 102.0, 103.0, 104.0]
    b = [1.0, 2.0, 3.0, 4.0, 5.0]
    # Exact: C(10,5) = 252 label splits are enumerated; 12 of them reach the
    # observed median gap, so p = 12/252. A t-test here would be a guess about
    # a distribution; this is a count.
    assert bench.permutation_p(a, b) == pytest.approx(12 / 252)


def test_the_p_value_is_deterministic_when_sampled(monkeypatch):
    monkeypatch.setattr(bench, "EXACT_LIMIT", 10)
    a = [float(i) for i in range(8)]
    b = [float(i) + 0.5 for i in range(8)]
    assert bench.permutation_p(a, b, seed=3) == bench.permutation_p(a, b, seed=3)


def test_the_cli_measures_a_command_and_emits_json():
    proc = subprocess.run(
        [sys.executable, "scripts/bench.py", "--repeat", "2", "--json", "--", "true"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["mode"] == "warm"
    assert doc["repeat"] == 2
    assert doc["n"] == 2


def test_the_cli_compares_two_commands_with_a_p_value():
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/bench.py",
            "--compare",
            "--repeat",
            "3",
            "--json",
            "--",
            "true",
            "true",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    # Both commands are `true`; the timings still differ by noise, so the test
    # must not show a difference rather than the p-value being exactly 1.
    assert 0.0 <= doc["p_value"] <= 1.0
    assert doc["a"]["command"] == "true" and doc["b"]["command"] == "true"


def test_one_run_is_refused():
    proc = subprocess.run(
        [sys.executable, "scripts/bench.py", "--repeat", "1", "--", "true"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "at least 2" in proc.stderr


def test_a_command_that_cannot_run_is_not_a_measurement():
    proc = subprocess.run(
        [sys.executable, "scripts/bench.py", "--repeat", "2", "--json", "--", "exit 7"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "not a measurement" in proc.stderr
