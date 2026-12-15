"""The fail-open paths closed in Phase 0, each with a canary that was watched.

Every test here corresponds to a defect that made a gate report success while
verifying nothing, or made the run unbounded. The canary comment on each names
the edit that makes it fail — a test for a fix that was never watched failing
is not evidence the fix works.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, Project, load
from llocal_ci.guard import GuardError, guard_dsn
from llocal_ci.registry import EndpointError, decide, parse_endpoint
from llocal_ci.runner import build_env, run_gates


def _project(tmp_path: Path, gates: tuple[Gate, ...], env: dict[str, str] | None = None) -> Project:
    (tmp_path / "ci.toml").write_text("")
    return Project(project="demo", gates=gates, env=env or {}, source=tmp_path / "ci.toml")


def _run(tmp_path: Path, gate: Gate, **kw):
    project = _project(tmp_path, (gate,), kw.pop("env", None))
    return run_gates(
        project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs", **kw
    )


# ── D1: the guard bypass ────────────────────────────────────────────────────


def test_a_percent_encoded_protected_name_is_refused():
    """`postgre%73` reaches the `postgres` database; the guard must refuse it.

    Verified against libpq: `psql "postgresql:///postgre%73" -c "select
    current_database()"` answers `postgres`. `urlsplit` does not decode, so the
    guard compared `postgre%73` against `postgres` and allowed it.

    Canary: remove `unquote` from `database_name` and this fails.
    """
    for encoded in ("postgre%73", "%70ostgres", "wakil%69"):
        with pytest.raises(GuardError):
            guard_dsn(
                "DATABASE_URL", f"postgresql://u:p@localhost:5432/{encoded}", project="wakili"
            )


def test_a_trailing_slash_is_not_treated_as_a_bypass():
    """libpq does not normalise it, so refusing it would be over-refusal.

    `psql "postgresql:///postgres/"` fails with `database "postgres/" does not
    exist`. A guard's job is to refuse connections that would work; the
    trailing-slash form is not one.
    """
    from llocal_ci.guard import database_name

    assert database_name("postgresql://u@h:5432/postgres/") == "postgres/"


def test_a_query_string_password_is_redacted():
    """`?password=` is a credential `urlsplit(...).password` does not see.

    Canary: revert `_redact` to the userinfo-only form and this fails.
    """
    with pytest.raises(GuardError) as exc:
        dsn = "postgresql://u@localhost:5432/postgres?password=hunter2"  # ci-dsn-ok: redaction
        guard_dsn("DATABASE_URL", dsn)
    assert "hunter2" not in str(exc.value)
    assert "password=***" in str(exc.value)


# ── D2: the unbounded gate ──────────────────────────────────────────────────


def test_a_gate_that_hangs_is_killed_and_fails(tmp_path):
    """No `timeout=` means a hung gate holds the run forever.

    Canary: remove `timeout=timeout` from the `proc.wait` call and this hangs.
    """
    gate = Gate(name="hangs", run="sleep 300", tier="fast", timeout=1)
    started = time.monotonic()
    run = _run(tmp_path, gate)
    assert time.monotonic() - started < 30, "the gate was not killed at its timeout"
    assert run.exit_code() == 1
    assert run.results[0].timed_out is True
    assert "timeout" in run.results[0].detail


def test_a_timeout_kills_the_whole_process_group(tmp_path):
    """The gate is a shell; the real work is its grandchild.

    Killing only the shell leaves the child running against the same database,
    and the next run then fails with a deadlock in a table it never touches.
    Canary: replace `_kill_group` with `proc.kill()` and this fails.
    """
    marker = tmp_path / "orphan.pid"
    gate = Gate(
        name="spawns",
        run=f"sh -c 'echo $$ > {marker}; sleep 300'",
        tier="fast",
        timeout=1,
    )
    _run(tmp_path, gate)
    # The shell writes its own pid before sleeping; it must be gone.
    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert marker.exists(), "the gate never started"
    pid = int(marker.read_text().strip())
    time.sleep(0.5)
    alive = subprocess.run(["ps", "-p", str(pid)], capture_output=True, text=True)
    assert alive.returncode != 0, f"pid {pid} survived the timeout; the group was not killed"


# ── D3: the endpoint that took the run down ─────────────────────────────────


def test_an_unparseable_endpoint_is_a_typed_error_not_a_crash():
    """`int("abc")` escaping `default_probe` ran no gates at all."""
    for bad in ("localhost:abc", "localhost", ":", "localhost:99999", "localhost:0"):
        with pytest.raises(EndpointError):
            parse_endpoint(bad)


def test_an_endpoint_parses_its_accepted_forms():
    assert parse_endpoint("spicedb:50051") == ("spicedb", 50051)
    assert parse_endpoint("grpc://localhost:50071") == ("localhost", 50071)
    assert parse_endpoint("[::1]:50051") == ("::1", 50051)


def test_a_bad_endpoint_does_not_take_the_run_down(monkeypatch):
    """A malformed endpoint is an unavailability for a gate that needs it.

    It must not prevent a gate that never needed the capability from running.
    Canary: remove the `try/except EndpointError` in `default_probe` and this
    raises out of `decide`.
    """
    from llocal_ci.registry import default_probe

    monkeypatch.setenv("SPICEDB_ENDPOINT", "localhost:abc")
    assert default_probe("spicedb") is False
    assert default_probe("docker") in (True, False)  # still answers


def test_a_bad_endpoint_is_a_config_error_from_the_cli(tmp_path, monkeypatch, capsys):
    """Exit 2 with the reason, before any gate runs."""
    from llocal_ci.cli import main

    (tmp_path / "ci.toml").write_text(
        'project = "demo"\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n'
        'needs = ["spicedb"]\n'
    )
    monkeypatch.setenv("SPICEDB_ENDPOINT", "localhost:abc")
    code = main(["--config", str(tmp_path / "ci.toml")])
    assert code == 2
    assert "capability error" in capsys.readouterr().err


# ── D4: the ratchet reading a crash as zero ─────────────────────────────────


def test_a_crashed_count_command_is_a_measurement_failure(tmp_path):
    """Empty stdout with a non-zero exit is not a count of zero.

    Reading it as 0 against a baseline of 3 reports an *improvement*, which
    loosens the ratchet without any file being rewritten.
    Canary: remove the `allow_exit` check in `measure` and this returns 0.
    """
    from llocal_ci.gates.ratchet import Check, MeasurementError, measure

    with pytest.raises(MeasurementError) as exc:
        measure(Check(name="broken", run="exit 2", count="stdout-int"), tmp_path)
    assert "exited 2" in str(exc.value)


def test_a_ratchet_check_that_crashes_fails_the_gate(tmp_path):
    from llocal_ci.gates.ratchet import Check, run

    baseline = tmp_path / "b.json"
    baseline.write_text(json.dumps({"n": 3}))
    code = run(tmp_path, baseline, [Check(name="n", run="exit 2", count="stdout-int")])
    assert code == 2, "a check that measured nothing must not pass"


def test_a_legitimate_exit_1_still_counts(tmp_path):
    """Ruff exits 1 for findings; that is a count, not a failure."""
    from llocal_ci.gates.ratchet import Check, measure

    assert measure(Check(name="n", run="printf 4", count="stdout-int"), tmp_path) == 4
    assert measure(Check(name="n", run="exit 1", count="stdout-int"), tmp_path) == 0


@pytest.mark.parametrize(
    "stdout,count",
    [
        ("[1,2,3]", "pyright"),  # not an object
        ('{"summary": "x"}', "pyright"),  # summary not an object
        ('{"summary": {"errorCount": "3"}}', "pyright"),  # count not an int
        ('{"summary": {"errorCount": true}}', "pyright"),  # bool is not a count
        ("5 files", "regex:^\\d+ files"),  # no capture group
        ("abc", "regex:^(\\w+)"),  # group is not a number
        ("x", "regex:^(\\d+"),  # invalid pattern
    ],
)
def test_output_of_the_wrong_shape_is_a_measurement_failure(tmp_path, stdout, count):
    """A counter must refuse, not crash.

    `pyright` and `regex` were the two counters that could raise something
    `run` does not catch — `AttributeError`, `IndexError`, `ValueError`,
    `re.error` — and `run` catches only `MeasurementError`. An escape reaches
    `main`, which reports exit **1**, "a gate failed, the tree is broken", for
    a tool whose stdout merely changed shape. The check measured nothing, which
    is what exit 2 and `MeasurementError` are for.
    """
    from llocal_ci.gates.ratchet import Check, MeasurementError, measure

    with pytest.raises(MeasurementError):
        measure(Check(name="n", run=f"printf %s {stdout!r}", count=count), tmp_path)


def test_every_counter_still_reads_its_own_shape(tmp_path):
    """The refusals must not have swallowed the counts they were guarding.

    A gate scoped to the bug it found is not scoped to the class: the fix above
    could pass by refusing *everything*. These are the four counters' happy
    paths, one line each.
    """
    from llocal_ci.gates.ratchet import Check, measure

    assert measure(Check(name="n", run="echo '[1,2,3]'", count="json-array"), tmp_path) == 3
    assert measure(Check(name="n", run="echo '{}'", count="pyright"), tmp_path) == 0
    assert (
        measure(
            Check(name="n", run='echo \'{"summary": {"errorCount": 3}}\'', count="pyright"),
            tmp_path,
        )
        == 3
    )
    assert measure(Check(name="n", run="printf 4", count="stdout-int"), tmp_path) == 4
    assert (
        measure(
            Check(
                name="n",
                run="echo '5 files would be reformatted'",
                count="regex:^(\\d+) files? would be reformatted",
            ),
            tmp_path,
        )
        == 5
    )
    assert (
        measure(
            Check(
                name="n",
                run="echo 'nothing here'",
                count="regex:^(\\d+) files? would be reformatted",
            ),
            tmp_path,
        )
        == 0
    )


# ── D5: the gates reading a different config ────────────────────────────────


def test_uses_gates_receive_the_config_path(tmp_path):
    """`--config custom.toml` must reach the gate, not just the CLI.

    Canary: drop `--config` from the resolved command in `_resolve_uses` and
    the shipped gate reads a literal `ci.toml`.
    """
    from llocal_ci.cli import _resolve_uses
    from llocal_ci.config import load

    # The `[ratchet]` table is required now, and required for the reason this
    # test is about: a shipped gate reads its settings out of the config it is
    # handed, so a config without the table is a gate that cannot start.
    (tmp_path / "custom.toml").write_text(
        'project = "demo"\nschema_version = 13\n'
        '[[gates]]\nname = "r"\nuses = "ratchet"\ntier = "fast"\n'
        '[ratchet]\nbaseline = "b.json"\n[[ratchet.checks]]\n'
        'name = "n"\nrun = "printf 1"\ncount = "stdout-int"\n'
    )
    project = _resolve_uses(load(tmp_path / "custom.toml"), tmp_path / "custom.toml")
    assert f"--config {tmp_path / 'custom.toml'}" in project.gates[0].run


def test_a_shipped_gate_reads_the_config_it_is_given(tmp_path):
    """End to end: the ratchet reads `--config`, not a hardcoded `ci.toml`."""
    (tmp_path / "custom.toml").write_text(
        '[ratchet]\nbaseline = "b.json"\n[[ratchet.checks]]\n'
        'name = "n"\nrun = "printf 1"\ncount = "stdout-int"\n'
    )
    (tmp_path / "b.json").write_text(json.dumps({"n": 1}))
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.gates.ratchet",
            "--project-root",
            str(tmp_path),
            "--config",
            str(tmp_path / "custom.toml"),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ── D6: the report that was never written ───────────────────────────────────


def test_a_missing_scan_report_is_an_error_not_an_empty_result(tmp_path):
    """Absence of a report is not evidence of a clean tree.

    Canary: restore `return set()` for the missing-report branch and this fails.
    """
    from llocal_ci.gates.secrets import ScanError, scan

    fake = tmp_path / "gitleaks"
    fake.write_text("#!/bin/sh\nexit 0\n")  # exits 0, writes no report
    fake.chmod(0o755)
    (tmp_path / "cfg.toml").write_text("[extend]\n")
    import os

    os.environ["GITLEAKS_BIN"] = str(fake)
    try:
        with pytest.raises(ScanError) as exc:
            scan(tmp_path, tmp_path / "cfg.toml")
        assert "wrote no report" in str(exc.value)
    finally:
        del os.environ["GITLEAKS_BIN"]


# ── D7 / D23: the environment a gate receives ───────────────────────────────


def test_a_gate_does_not_inherit_the_operators_credentials(tmp_path, monkeypatch):
    """A gate is an arbitrary command from a repo file; it gets an allowlist.

    Canary: revert `build_env` to `**os.environ` and this fails.
    """
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "leaked")
    monkeypatch.setenv("GITHUB_TOKEN", "leaked")
    gate = Gate(name="env", run="env > gate-env.txt", tier="fast")
    _run(tmp_path, gate)
    content = (tmp_path / "gate-env.txt").read_text()
    assert "leaked" not in content
    assert "AWS_SECRET_ACCESS_KEY" not in content


def test_an_undeclared_dsn_is_still_guarded(tmp_path, monkeypatch):
    """`REPLICA_DATABASE_URL` must be guarded without the tool being told.

    Canary: revert `_guarded_names` to the three `GUARDED_VARS` and this runs.
    """
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "production")
    marker = tmp_path / "ran"
    gate = Gate(
        name="reads-replica",
        run=f"touch {marker}",
        tier="fast",
        env={"REPLICA_DATABASE_URL": "postgresql://localhost:5432/production"},
    )
    run = _run(tmp_path, gate)
    assert run.exit_code() == 1
    assert "protected database" in run.results[0].detail
    assert not marker.exists()


def test_the_allowlist_keeps_what_a_gate_needs():
    env = build_env(
        Project(project="d", gates=(), env={"DATABASE_URL": "postgresql://h:5432/db"}),
        {},
    )
    assert "PATH" in env
    assert env["DATABASE_URL"] == "postgresql://h:5432/db"
    assert env["ENVIRONMENT"] == "test"


# ── D18: two gate names, one log file ───────────────────────────────────────


def test_two_gate_names_that_sanitise_alike_get_distinct_logs(tmp_path):
    """`a-b` and `a_b` both sanitise to `a_b`; one log would replace the other."""
    from llocal_ci.runner import _log_name

    taken: set[str] = set()
    first = _log_name("a-b", taken)
    taken.add(first)
    second = _log_name("a_b", taken)
    assert first != second


# ── C16 / C15: run history and the manifest ─────────────────────────────────


def test_each_run_gets_its_own_directory(tmp_path):
    """The failing run's log must survive the re-run you did to read it."""
    gate = Gate(name="g", run="true", tier="fast")
    project = _project(tmp_path, (gate,))
    decisions = decide((gate,), probe=lambda _: True)
    run_dir = tmp_path / "runs"
    first = run_gates(project, decisions, run_dir=run_dir)
    time.sleep(1.1)
    second = run_gates(project, decisions, run_dir=run_dir)
    assert first.run_dir is not None and second.run_dir is not None
    assert first.run_dir != second.run_dir
    assert first.run_dir.is_dir() and second.run_dir.is_dir()


def test_a_run_writes_a_manifest_naming_the_tree(tmp_path):
    from llocal_ci.runner import write_manifest

    gate = Gate(name="g", run="true", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    path = write_manifest(run, project, tmp_path / "ci.toml")
    assert path is not None and path.is_file()
    data = json.loads(path.read_text())
    assert data["run_id"] == run.run_id
    assert "tree" in data and data["exit_code"] == 0


# ── F37 / F38: machine-readable output ──────────────────────────────────────


def test_the_json_form_carries_every_result(tmp_path):
    gate = Gate(name="g", run="exit 2", tier="fast")
    run = _run(tmp_path, gate)
    data = run.as_dict("demo", "ci.toml")
    assert data["counts"]["failed"] == 1
    assert data["gates"][0]["name"] == "g"
    assert data["exit_code"] == 1


def test_events_are_one_json_object_per_line(tmp_path, capsys):
    gate = Gate(name="g", run="true", tier="fast")
    _run(tmp_path, gate, events=True, quiet=True)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    events = [json.loads(ln) for ln in lines]
    assert [e["event"] for e in events] == ["start", "pass"]


# ── config: the new fields and their refusals ───────────────────────────────


def test_refuses_an_unknown_dependency(tmp_path):
    body = (
        'project = "x"\nschema_version = 3\n'
        '[[gates]]\nname = "a"\nrun = "true"\ndepends_on = ["ghost"]\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "not declared" in str(exc.value)


def test_refuses_a_dependency_cycle(tmp_path):
    """A cycle met by a scheduler mid-run is a hang, not an error."""
    body = (
        'project = "x"\nschema_version = 3\n'
        '[[gates]]\nname = "a"\nrun = "true"\ndepends_on = ["b"]\n'
        '[[gates]]\nname = "b"\nrun = "true"\ndepends_on = ["a"]\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "cycle" in str(exc.value)


def test_refuses_a_non_positive_timeout(tmp_path):
    body = 'project = "x"\nschema_version = 3\n[[gates]]\nname = "a"\nrun = "true"\ntimeout = 0\n'
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "positive" in str(exc.value)


def test_reads_timeout_depends_on_touches_and_falsify(tmp_path):
    body = (
        'project = "x"\nschema_version = 3\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntimeout = 12.5\n'
        'depends_on = ["b"]\ntouches = ["src/**"]\n'
        'falsify = { file = "f.py", find = "x", replace = "y" }\n'
        '[[gates]]\nname = "b"\nrun = "true"\n'
    )
    project = load(_write(tmp_path, body))
    gate = project.by_name("a")
    assert gate.timeout == 12.5
    assert gate.depends_on == ("b",)
    assert gate.touches == ("src/**",)
    assert gate.falsify["file"] == "f.py"


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(body)
    return path


# ── D22: what a gate will run, without running it ───────────────────────────


def _verbose(tmp_path: Path, body: str, capsys) -> str:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    assert main(["--config", str(config), "--list", "--verbose"]) == 0
    return capsys.readouterr().out


def test_verbose_list_shows_the_resolved_command(tmp_path, capsys):
    """`--list` prints a name and a promise. The gap between that and the
    command is where the `uses`-resolves-against-the-wrong-config defect lived,
    and it is invisible in the summary."""
    out = _verbose(
        tmp_path,
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "pytest -q tests/x"\ntier = "fast"\n'
        'proves = "x works"\n',
        capsys,
    )
    assert "pytest -q tests/x" in out and "x works" in out


def test_verbose_list_names_a_guard_refusal_before_the_run(tmp_path, capsys):
    """The whole point of the flag: the operator finds out a gate points at a
    protected database without spending the wall clock to be told."""
    out = _verbose(
        tmp_path,
        'project = "demo"\nschema_version = 5\n'
        '[env]\nDATABASE_URL = "postgresql://u:p@localhost/demo"\n'
        '[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\n',
        capsys,
    )
    assert "GUARD    REFUSES" in out
    assert "names the protected database" in out


def test_the_refusal_does_not_print_the_credential(tmp_path, capsys):
    """A preview that leaks the password it refused to use is worse than no
    preview — this is the D21 shape, in the new code path."""
    out = _verbose(
        tmp_path,
        'project = "demo"\nschema_version = 5\n'
        '[env]\nDATABASE_URL = "postgresql://u:hunter2@localhost/demo"\n'
        '[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\n',
        capsys,
    )
    assert "hunter2" not in out and "***" in out


def test_a_typo_d_key_is_a_config_error_not_a_silent_no_op(tmp_path, capsys):
    """The gate that looked confined and was not. `--verbose` reports the
    confinement; the loader refuses the misspelling before it can be reported
    as absent."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\ndencies = ["network"]\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--list", "--verbose"]) == 2
    assert "dencies" in capsys.readouterr().err


def test_verbose_list_labels_the_confinement(tmp_path, capsys):
    """A `denies` the platform cannot enforce reads as a boundary that is not
    there, and the run itself says so on a line the operator has scrolled past."""
    from llocal_ci.config import Gate
    from llocal_ci.sandbox import plan

    expected = (
        "confined"
        if plan(Gate(name="g", run="pytest", tier="fast", denies=("network",)), tmp_path).confined
        else "NOT CONFINED"
    )
    out = _verbose(
        tmp_path,
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "pytest"\ntier = "fast"\ndenes = ["network"]\n'.replace(
            "denes", "denies"
        ),
        capsys,
    )
    assert f"network ({expected})" in out


def test_plain_list_stays_terse(tmp_path, capsys):
    """`--verbose` must not become the default: `--list` is the thing an
    operator reads to remember a gate's name, and a preview that prints six
    lines per gate is not that."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 5\n'
        '[[gates]]\nname = "g"\nrun = "pytest -q"\ntier = "fast"\nproves = "x"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--list"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == "fast      g                      x"


# ── D8 / D9: `--only` means one thing, and the help says what ───────────────


def test_only_is_applied_in_exactly_one_place(tmp_path):
    """The defect was two filters that had to agree about what `--only` means.
    The fix deleted one, and this asserts the property directly: `run_gates` has
    no way to filter by name, so the CLI's selection is the only selection.

    Canary: re-add an `only` parameter to `run_gates` and this fails.
    """
    import inspect

    from llocal_ci.runner import run_gates

    params = inspect.signature(run_gates).parameters
    assert "only" not in params, "run_gates filters by name again"


def test_only_overrides_the_tier_and_the_help_says_so(tmp_path, capsys):
    """`--only` on a gate outside the tier runs it — useful, and surprising
    unless stated. The help string carries the precedence, and the behaviour
    must match it: an e2e gate named by `--only` runs under `--tier fast`."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 11\n'
        '[[gates]]\nname = "fast-one"\nrun = "true"\ntier = "fast"\n'
        '[[gates]]\nname = "e2e-one"\nrun = "true"\ntier = "e2e"\n',
        encoding="utf-8",
    )
    # The help states the precedence. Argparse wraps it, so compare on
    # normalised whitespace — the claim is in the text, not in one line.
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "overrides --tier" in " ".join(capsys.readouterr().out.split())

    # And the behaviour honours it: the e2e gate runs under a fast tier.
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--tier",
                "fast",
                "--only",
                "e2e-one",
                "--run-dir",
                str(tmp_path / ".ci-runs"),
                "--json",
            ]
        )
        == 0
    )
    document = json.loads(capsys.readouterr().out)
    assert [g["name"] for g in document["gates"]] == ["e2e-one"]


def test_the_run_dir_gets_its_own_gitignore(tmp_path):
    """D19. `.ci-runs/` holds logs that can contain a DSN. The tool writes the
    ignore file itself rather than assuming the operator did — a run dir whose
    contents are not ignored is one `git add -A` from being committed."""
    gate = Gate(name="g", run="true", tier="fast")
    run_dir = tmp_path / "runs"
    _run(tmp_path, gate)
    ignore = run_dir / ".gitignore"
    assert ignore.is_file(), "the run dir was not given a .gitignore"
    assert ignore.read_text().strip() == "*"


def test_tail_streams_rather_than_materialising(tmp_path, monkeypatch):
    """D20. The property is bounded *memory*, not the text: any content
    assertion passes against `read_text().splitlines()[-40:]` too, so it would
    pin nothing. This hands `_tail` a handle that refuses `readlines()` and
    `read()`, and iterates correctly. A streaming implementation works; one that
    materialises the file to slice it raises, which is the defect.

    Canary: replace `deque(handle, maxlen=lines)` with
    `handle.readlines()[-lines:]` and this fails with the refusal.
    """
    from llocal_ci import runner

    class StreamingOnly:
        """Iterable, but any whole-file read is a defect signal."""

        def __init__(self, lines: list[str]) -> None:
            self._lines = lines

        def __iter__(self):
            return iter(self._lines)

        def readlines(self, *a, **kw):
            raise AssertionError("readlines() materialises the whole log")

        def read(self, *a, **kw):
            raise AssertionError("read() materialises the whole log")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    total = 5000
    handle = StreamingOnly([f"line {i}\n" for i in range(total)])

    real_open = Path.open

    def fake_open(self, *a, **kw):
        if self == tmp_path / "big.log":
            return handle
        return real_open(self, *a, **kw)

    monkeypatch.setattr(Path, "open", fake_open)
    tail = runner._tail(tmp_path / "big.log", lines=40)
    assert tail.splitlines()[-1] == f"line {total - 1}"
    assert len(tail.splitlines()) == 40


def test_a_manifest_can_declare_when_its_claims_expire(tmp_path):
    from datetime import UTC, datetime, timedelta

    from llocal_ci.runner import write_manifest

    gate = Gate(name="g", run="true", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    path = write_manifest(run, project, tmp_path / "ci.toml", expires_after_days=7)
    assert path is not None
    data = json.loads(path.read_text())
    expected = (datetime.now(UTC) + timedelta(days=7)).date().isoformat()
    assert data["expires"] == expected
    # No declaration: the field exists and is empty, so readers can .get it.
    plain = write_manifest(run, project, tmp_path / "ci.toml")
    assert plain is not None and json.loads(plain.read_text())["expires"] == ""
