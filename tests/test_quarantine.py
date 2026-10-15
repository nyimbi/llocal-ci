"""Quarantine with an expiry: a bounded, visible deferral, not a deletion.

The design rule is one sentence: **a quarantined gate still runs, still fails,
and still reports — it just does not fail the build, until a date.** That is the
whole difference between this and a skip. A skip is a fact about this machine; a
quarantine is a fact about the gate, and the gate is still exercised so the
expiry is measured against evidence rather than against a memory.

Every test here is about the boundary. An expiry that never lapses is a
deletion with extra steps, and an expiry that lapses silently is a gate nobody
notices has gone red.
"""

from __future__ import annotations

import datetime
import json
import subprocess
from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, load
from llocal_ci.runner import Result, Run, _quarantine


def _repo(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, body in (files or {"a.py": "x = 1\n"}).items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return tmp_path


def _run(tmp_path: Path, body: str, *flags: str) -> int:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r"), *flags])


def _days(offset: int) -> str:
    return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()


# ── the expiry arithmetic ───────────────────────────────────────────────────


def test_a_future_date_quarantines():
    assert _quarantine(Gate(name="g", run="false", tier="fast", quarantine_until=_days(1)))


def test_today_still_quarantines():
    """The date is inclusive, which is the reading an operator writing a date in
    a config expects. An exclusive reading expires a day early and there is no
    way to write "through the end of the 14th"."""
    assert _quarantine(Gate(name="g", run="false", tier="fast", quarantine_until=_days(0)))


def test_yesterday_does_not():
    """The boundary that makes it a deferral rather than a deletion."""
    assert _quarantine(Gate(name="g", run="false", tier="fast", quarantine_until=_days(-1))) == ""


def test_no_declaration_does_not():
    assert _quarantine(Gate(name="g", run="false", tier="fast")) == ""


def test_an_unparseable_date_does_not_excuse():
    """`config.load` refuses these, so this is the belt to that pair of braces.
    The direction matters: a value the runner cannot read must fail the build,
    because the alternative is a malformed date silently excusing a gate
    forever."""
    gate = Gate(name="g", run="false", tier="fast", quarantine_until="soon")
    assert _quarantine(gate) == ""


# ── the declaration is validated ────────────────────────────────────────────


def test_an_unparseable_expiry_is_refused_at_load(tmp_path):
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "false"\nquarantine_until = "soon"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "quarantine_until" in str(exc.value)


def test_a_non_string_expiry_is_refused(tmp_path):
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "false"\nquarantine_until = 30\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "quarantine_until" in str(exc.value)


def test_the_key_needs_schema_five(tmp_path):
    """A config declaring 4 and using it would have the declaration dropped by
    an older build and run as though the gate were not quarantined."""
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 4\n'
        f'[[gates]]\nname = "g"\nrun = "false"\nquarantine_until = "{_days(1)}"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "quarantine_until" in str(exc.value)


# ── the exit code, which is the whole point ─────────────────────────────────


GOOD = '[[gates]]\nname = "good"\nrun = "true"\ntier = "fast"\n'
BROKEN = '[[gates]]\nname = "broken"\nrun = "false"\ntier = "fast"\n'
HEAD = 'project = "d"\nschema_version = 5\n'


def test_a_quarantined_failure_does_not_fail_the_run(tmp_path):
    body = HEAD + GOOD + BROKEN + f'quarantine_until = "{_days(7)}"\n'
    assert _run(_repo(tmp_path), body) == 0


def test_the_same_gate_past_its_expiry_fails_the_run(tmp_path):
    """The canary for the test above, and it has to be *this* pair: a single-gate
    run exits 1 either way, so the two cases would be indistinguishable and the
    canary would prove nothing. One passing gate holds the run's verdict still
    while the second gate's expiry moves under it."""
    body = HEAD + GOOD + BROKEN + f'quarantine_until = "{_days(-1)}"\n'
    assert _run(_repo(tmp_path), body) == 1


def test_an_unquarantined_failure_still_fails_the_run(tmp_path):
    """The control: the deferral must not leak to gates that did not ask."""
    assert _run(_repo(tmp_path), HEAD + GOOD + BROKEN) == 1


def test_the_gate_still_ran(tmp_path):
    """A quarantine that skips the gate is a deletion. The run must have
    produced a log for it, with the gate's own output in it."""
    root = _repo(tmp_path)
    body = (
        HEAD
        + GOOD
        + '[[gates]]\nname = "broken"\nrun = "echo evidence; false"\ntier = "fast"\n'
        + f'quarantine_until = "{_days(7)}"\n'
    )
    assert _run(root, body) == 0
    logs = list((root / "r").glob("**/broken*"))
    assert any("evidence" in p.read_text(encoding="utf-8") for p in logs), logs


# ── visibility: an excused failure must not become invisible ────────────────


def test_the_summary_names_the_quarantine_and_its_date(tmp_path, capsys):
    body = HEAD + GOOD + BROKEN + f'quarantine_until = "{_days(7)}"\n'
    _run(_repo(tmp_path), body)
    out = capsys.readouterr().out
    assert "QUARANTINED" in out
    assert _days(7) in out
    assert "0 failed" in out and "1 quarantined" in out


def test_the_manifest_records_the_expiry(tmp_path):
    """A JSON consumer must be able to see the excuse too, or the machine-
    readable report says green for a gate that failed."""
    root = _repo(tmp_path)
    body = HEAD + GOOD + BROKEN + f'quarantine_until = "{_days(7)}"\n'
    _run(root, body)
    manifest = json.loads(
        sorted((root / "r").glob("**/manifest.json"))[-1].read_text(encoding="utf-8")
    )
    broken = [g for g in manifest["gates"] if g["name"] == "broken"][0]
    assert broken["status"] == "FAIL"
    assert broken["quarantined_until"] == _days(7)
    assert manifest["counts"]["quarantined"] == 1


def test_a_run_whose_only_result_is_quarantined_verified_nothing():
    """The deferral excuses a failure; it cannot manufacture a verification. A
    run whose only gate is quarantined-and-failing checked nothing, and exiting
    0 for that is the empty-result success this tool exists to prevent."""
    run = Run(results=[Result("g", "FAIL", 1.0, quarantined_until=_days(7))])
    assert run.exit_code() == Run.EXIT_NOTHING_VERIFIED


def test_quarantine_does_not_excuse_a_flaky_gate(tmp_path):
    """FLAKY is not FAIL. A gate that passed on retry is not a failure to defer,
    and excusing it would fold the flake into green by another route."""
    body = (
        HEAD
        + '[[gates]]\nname = "flappy"\n'
        + 'run = "echo t >> t.txt; test $(wc -l < t.txt) -ge 2"\n'
        + 'retries = 2\ntier = "fast"\n'
        + f'quarantine_until = "{_days(7)}"\n'
    )
    assert _run(_repo(tmp_path), body) == 1


def test_quarantine_does_not_excuse_a_guard_refusal(tmp_path):
    """The guard fires before the gate runs. Excusing a DSN refusal would make
    the quarantine a way to point a gate at production for a week, which is the
    one declaration in the file that must never be deferrable."""
    body = (
        HEAD
        # A fixture string written into a generated ci.toml and never connected
        # to; the assertion is about the refusal, not about reaching a database.
        + '[env]\nDATABASE_URL = "postgresql://u:p@localhost/postgres"\n'  # ci-dsn-ok: fixture
        + '[[gates]]\nname = "risky"\nrun = "true"\ntier = "fast"\n'
        + f'quarantine_until = "{_days(7)}"\n'
    )
    assert _run(_repo(tmp_path), body) == 1
