"""The quality ratchet gate: counts may not increase over a baseline.

The design rule under test is the one the module states: the ratchet only ever
reads the baseline, so it cannot silently loosen. Every way that could happen is
a test here: a check that did not run must not count as zero (which would read
as an improvement), a count with no baseline entry must not pass unenforced, and
a baseline that cannot be read must not be treated as all-zeros.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from llocal_ci.gates import ratchet
from llocal_ci.gates.ratchet import Check, MeasurementError, measure, run


def _check(run_cmd: str, count: str, **kw) -> Check:
    return Check(name="c", run=run_cmd, count=count, **kw)


# ── measure: the counters ──────────────────────────────────────────────────


def test_json_array_counts_elements(tmp_path):
    assert measure(_check("printf '[1,2,3]'", "json-array"), tmp_path) == 3


def test_json_array_empty_output_is_zero(tmp_path):
    assert measure(_check("true", "json-array"), tmp_path) == 0


def test_json_array_non_json_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not JSON"):
        measure(_check("printf 'nope'", "json-array"), tmp_path)


def test_json_array_non_array_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not a JSON array"):
        measure(_check("printf '{}'", "json-array"), tmp_path)


def test_pyright_reads_the_summary(tmp_path):
    cmd = """printf '{"summary": {"errorCount": 4}}'"""
    assert measure(_check(cmd, "pyright"), tmp_path) == 4


def test_pyright_missing_summary_is_zero(tmp_path):
    assert measure(_check("printf '{}'", "pyright"), tmp_path) == 0


def test_pyright_empty_output_is_zero(tmp_path):
    assert measure(_check("true", "pyright"), tmp_path) == 0


def test_pyright_non_json_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not JSON"):
        measure(_check("printf 'nope'", "pyright"), tmp_path)


def test_stdout_int_empty_output_is_zero(tmp_path):
    assert measure(_check("true", "stdout-int"), tmp_path) == 0


def test_pyright_non_object_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not a pyright object"):
        measure(_check("printf '[1,2,3]'", "pyright"), tmp_path)


def test_pyright_summary_not_an_object_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="summary is"):
        measure(_check("""printf '{"summary": 3}'""", "pyright"), tmp_path)


def test_pyright_boolean_error_count_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="errorCount"):
        measure(_check("""printf '{"summary": {"errorCount": true}}'""", "pyright"), tmp_path)


def test_stdout_int(tmp_path):
    assert measure(_check("echo 7", "stdout-int"), tmp_path) == 7


def test_stdout_int_non_integer_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not an integer"):
        measure(_check("echo nope", "stdout-int"), tmp_path)


def test_regex_captures_group_one(tmp_path):
    check = _check("printf '3 files would be reformatted\\n'", r"regex:^(\d+) files? would")
    assert measure(check, tmp_path) == 3


def test_regex_with_no_match_is_zero(tmp_path):
    assert measure(_check("printf 'ok\\n'", r"regex:^(\d+) files?"), tmp_path) == 0


def test_regex_invalid_pattern_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not a valid pattern"):
        measure(_check("true", "regex:(["), tmp_path)


def test_regex_without_group_one_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="no capture group"):
        measure(_check("printf 'x'", "regex:x"), tmp_path)


def test_regex_non_integer_group_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="not an integer"):
        measure(_check("printf 'x'", "regex:(x)"), tmp_path)


def test_unknown_counter_is_a_measurement_error(tmp_path):
    with pytest.raises(MeasurementError, match="unknown count"):
        measure(_check("true", "lines"), tmp_path)


def test_a_disallowed_exit_code_is_a_measurement_error_not_zero(tmp_path):
    """A crashed tool must not read as an improvement over a non-zero baseline."""
    with pytest.raises(MeasurementError, match="exited 2"):
        measure(_check("exit 2", "stdout-int"), tmp_path)


def test_allow_exit_widens_what_counts_as_measured(tmp_path):
    assert measure(_check("echo 1; exit 2", "stdout-int", allow_exit=(0, 1, 2)), tmp_path) == 1


# ── run: baseline comparison ──────────────────────────────────────────────


def _baseline(tmp_path: Path, data) -> Path:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_missing_baseline_fails_with_a_hint(tmp_path, capsys):
    assert run(tmp_path, tmp_path / "missing.json", []) == 1
    out = capsys.readouterr().out
    assert "missing" in out
    assert "only ever reads it" in out


def test_unreadable_baseline_is_exit_2(tmp_path, capsys):
    path = tmp_path / "baseline.json"
    path.write_text("{broken", encoding="utf-8")
    assert run(tmp_path, path, []) == 2
    assert "not valid JSON" in capsys.readouterr().out


def test_non_object_baseline_is_exit_2(tmp_path):
    assert run(tmp_path, _baseline(tmp_path, [1, 2]), []) == 2


def test_a_check_that_cannot_measure_is_exit_2(tmp_path, capsys):
    checks = [_check("exit 3", "stdout-int")]
    assert run(tmp_path, _baseline(tmp_path, {"c": 0}), checks) == 2
    assert "measurement failed" in capsys.readouterr().err


def test_a_check_with_no_baseline_entry_is_not_enforced_and_fails(tmp_path, capsys):
    checks = [_check("echo 0", "stdout-int")]
    assert run(tmp_path, _baseline(tmp_path, {"other": 1}), checks) == 1
    assert "no baseline for" in capsys.readouterr().err


def test_an_increase_fails(tmp_path, capsys):
    checks = [_check("echo 4", "stdout-int")]
    assert run(tmp_path, _baseline(tmp_path, {"c": 3}), checks) == 1
    assert "counts increased" in capsys.readouterr().err


def test_equal_and_lower_counts_pass(tmp_path):
    assert run(tmp_path, _baseline(tmp_path, {"c": 3}), [_check("echo 3", "stdout-int")]) == 0
    assert run(tmp_path, _baseline(tmp_path, {"c": 3}), [_check("echo 1", "stdout-int")]) == 0


def test_the_report_prints_baseline_and_actual(tmp_path, capsys):
    run(tmp_path, _baseline(tmp_path, {"c": 1}), [_check("echo 1", "stdout-int")])
    doc = json.loads(capsys.readouterr().out)
    assert doc == {"baseline": {"c": 1}, "actual": {"c": 1}}


# ── config parsing ────────────────────────────────────────────────────────


def _config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_missing_ratchet_table_is_a_config_error(tmp_path):
    path = _config(tmp_path, 'project = "d"\n')
    with pytest.raises(ValueError, match="no \\[ratchet\\] table"):
        ratchet._from_config(tmp_path, path)


def test_an_unknown_counter_is_refused_at_load(tmp_path):
    path = _config(
        tmp_path,
        '[ratchet]\n[[ratchet.checks]]\nname = "c"\nrun = "true"\ncount = "lines"\n',
    )
    with pytest.raises(ValueError, match="unknown count"):
        ratchet._from_config(tmp_path, path)


def test_no_checks_is_refused(tmp_path):
    path = _config(tmp_path, "[ratchet]\n")
    with pytest.raises(ValueError, match="declares no checks"):
        ratchet._from_config(tmp_path, path)


def test_checks_parse_with_defaults(tmp_path):
    path = _config(
        tmp_path,
        '[ratchet]\nbaseline = "b.json"\n'
        '[[ratchet.checks]]\nname = "a"\nrun = "true"\n'
        '[[ratchet.checks]]\nname = "b"\nrun = "true"\ncount = "stdout-int"\nallow_exit = [0]\n',
    )
    baseline, checks = ratchet._from_config(tmp_path, path)
    assert baseline == tmp_path / "b.json"
    assert checks[0].count == "stdout-int"  # the default counter
    assert checks[0].allow_exit == (0, 1)
    assert checks[1].allow_exit == (0,)


# ── main: the module entry point the CLI invokes ──────────────────────────


def test_main_reports_a_config_error_as_exit_2(tmp_path, capsys):
    path = _config(tmp_path, 'project = "d"\n')
    assert ratchet.main(["--project-root", str(tmp_path), "--config", str(path)]) == 2
    assert "config error" in capsys.readouterr().out


def test_main_runs_the_checks(tmp_path):
    _config(
        tmp_path,
        '[ratchet]\nbaseline = "b.json"\n'
        '[[ratchet.checks]]\nname = "n"\nrun = "echo 2"\ncount = "stdout-int"\n',
    )
    (tmp_path / "b.json").write_text('{"n": 1}', encoding="utf-8")
    assert ratchet.main(["--project-root", str(tmp_path)]) == 1
    (tmp_path / "b.json").write_text('{"n": 2}', encoding="utf-8")
    config = tmp_path / "ci.toml"
    assert ratchet.main(["--project-root", str(tmp_path), "--config", str(config)]) == 0


def test_the_gate_module_is_runnable_as_the_cli_invokes_it(tmp_path):
    import subprocess

    (tmp_path / "ci.toml").write_text(
        '[ratchet]\nbaseline = "b.json"\n'
        '[[ratchet.checks]]\nname = "n"\nrun = "echo 0"\ncount = "stdout-int"\n',
        encoding="utf-8",
    )
    (tmp_path / "b.json").write_text('{"n": 0}', encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.gates.ratchet",
            "--project-root",
            str(tmp_path),
            "--config",
            str(tmp_path / "ci.toml"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
