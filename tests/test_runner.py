"""The runner must fail loudly, skip visibly, and never fail open.

The canary here is the important one: a dispatcher that has never been watched
failing is not evidence it can fail. `--canary` replaces every command with
`false`, and the runner must report FAIL for each and exit non-zero.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.config import Gate, Project
from llocal_ci.registry import decide
from llocal_ci.requires import Requirement
from llocal_ci.runner import Run, run_gates


def _project(tmp_path: Path, gates: tuple[Gate, ...]) -> Project:
    (tmp_path / "ci.toml").write_text("")
    return Project(project="demo", gates=gates, source=tmp_path / "ci.toml")


def test_a_failing_gate_fails_the_run(tmp_path):
    gate = Gate(name="boom", run="exit 3", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert [r.name for r in run.failed] == ["boom"]


def test_canary_reports_failure_for_every_gate(tmp_path):
    """Every command is replaced with `false`; the runner must not report a pass."""
    gates = (
        Gate(name="a", run="true", tier="fast"),
        Gate(name="b", run="true", tier="fast"),
    )
    project = _project(tmp_path, gates)
    run = run_gates(
        project,
        decide(gates, probe=lambda _: True),
        run_dir=tmp_path / "runs",
        canary=True,
    )
    assert run.exit_code() == 1
    assert {r.name for r in run.failed} == {"a", "b"}
    assert not run.passed


def test_a_skip_is_not_counted_as_a_pass(tmp_path):
    gate = Gate(name="dockerish", run="true", tier="fast", needs=("docker",))
    project = _project(tmp_path, (gate,))
    run = run_gates(
        project,
        decide((gate,), probe=lambda need: need != "docker"),
        run_dir=tmp_path / "runs",
    )
    assert run.passed == []
    assert [r.reason for r in run.skipped] == ["docker not installed"]


def test_the_guard_fails_the_gate_before_running_it(tmp_path):
    """A protected DSN fails the gate with no command executed."""
    (tmp_path / "ci.toml").write_text("")
    marker = tmp_path / "ran"
    gate = Gate(name="migrate", run=f"touch {marker}", tier="fast")
    project = Project(
        project="demo",
        gates=(gate,),
        env={"DATABASE_URL": "postgresql://localhost:5432/demo"},
        source=tmp_path / "ci.toml",
    )
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert "protected database" in run.failed[0].detail
    assert not marker.exists(), "the command must not run when the guard refuses"


def test_a_gate_with_no_output_still_passes(tmp_path):
    gate = Gate(name="quiet", run="true", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 0
    assert [r.name for r in run.passed] == ["quiet"]


def test_a_gates_own_env_is_guarded(tmp_path, monkeypatch):
    """A per-gate DSN override is exactly what the guard exists for.

    Guarding only the project defaults would let a gate's own `env` point a
    destructive suite at production while the run reported a clean pass.
    """
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "production")
    (tmp_path / "ci.toml").write_text("")
    marker = tmp_path / "ran"
    gate = Gate(
        name="suite",
        run=f"touch {marker}",
        tier="fast",
        env={"DATABASE_URL": "postgresql://localhost:5432/production"},
    )
    project = Project(project="demo", gates=(gate,), source=tmp_path / "ci.toml")
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert "protected database" in run.failed[0].detail
    assert not marker.exists(), "the command must not run when the guard refuses"


def test_a_gates_own_env_wins_over_the_operators(tmp_path, monkeypatch):
    """A gate's `env` is a requirement, so ambient state must not override it.

    A developer with a dev `DATABASE_URL` exported must not have a
    `drop_all`-ing service suite run against it; the gate names the database
    the suite may touch, and that wins.
    """
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:5432/ambient_dev")
    gate = Gate(
        name="suite",
        run='printf %s "$DATABASE_URL" > "$OUT"',
        tier="fast",
        env={"DATABASE_URL": "postgresql://localhost:5432/gate_scratch", "OUT": "out.txt"},
    )
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 0
    assert (tmp_path / "out.txt").read_text() == "postgresql://localhost:5432/gate_scratch"


def test_a_loader_variable_reaches_the_gate_through_the_shell(tmp_path, monkeypatch):
    """macOS's SIP strips `DYLD_*` when `/bin/sh` execs a child.

    The runner runs every gate through `shell=True`, so a project that needs
    `DYLD_FALLBACK_LIBRARY_PATH` — WeasyPrint dlopening pango/harfbuzz — would
    never see it: the certificate endpoint degrades to HTML and the tests fail
    with no clue why. The value must survive the shell, and this asserts it does
    by having the gate write what its own child saw.

    Canaried: remove the `_prefix_loader_vars` call and this fails.
    """
    monkeypatch.setenv("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib")
    probe = "import os;print(os.environ.get('DYLD_FALLBACK_LIBRARY_PATH',''))"
    gate = Gate(
        name="needs-a-native-lib",
        run=f'python3 -c "{probe}" > "$OUT"',
        tier="fast",
        env={"OUT": "loader.txt"},
    )
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 0
    assert (tmp_path / "loader.txt").read_text().strip() == "/opt/homebrew/lib"


def test_loader_prefix_quotes_and_skips_unset():
    from llocal_ci.runner import _prefix_loader_vars

    assert _prefix_loader_vars("true", {}) == "true"
    assert _prefix_loader_vars("true", {"DYLD_LIBRARY_PATH": ""}) == "true"
    out = _prefix_loader_vars("true", {"LD_LIBRARY_PATH": "/a b/lib"})
    assert out == "LD_LIBRARY_PATH='/a b/lib' true"
    quoted = _prefix_loader_vars("true", {"DYLD_LIBRARY_PATH": "/it's/lib"})
    assert quoted == "DYLD_LIBRARY_PATH='/it'\\''s/lib' true"


def test_the_spicedb_probe_reads_the_configured_endpoint(monkeypatch):
    """The `spicedb` need probes `SPICEDB_ENDPOINT`, not a fixed port.

    A gate that skipped because it looked at the wrong port would report
    "unavailable" for a server that is running — and a skip is not a pass, so
    the schema gate would silently stop verifying anything.
    """
    from llocal_ci import registry

    seen: list[tuple[str, int]] = []

    def fake_tcp(host: str, port: int, timeout: float = 0.5) -> bool:
        seen.append((host, port))
        return True

    monkeypatch.setattr(registry, "_tcp", fake_tcp)
    monkeypatch.setenv("SPICEDB_ENDPOINT", "spicedb.internal:9999")
    assert registry.default_probe("spicedb") is True
    assert seen == [("spicedb.internal", 9999)]

    monkeypatch.delenv("SPICEDB_ENDPOINT")
    seen.clear()
    assert registry.default_probe("spicedb") is True
    assert seen == [("localhost", 50051)]


def test_the_spicedb_skip_reason_names_the_endpoint(monkeypatch):
    from llocal_ci.registry import _reason

    monkeypatch.setenv("SPICEDB_ENDPOINT", "spicedb.internal:9999")
    assert _reason("spicedb") == "no SpiceDB on spicedb.internal:9999"


def test_a_run_that_verified_nothing_exits_non_zero(tmp_path):
    """Every gate skipped → exit 1, not 0.

    The operator asked for a verification and got none; exiting 0 would report
    success for an empty result.
    """
    gate = Gate(name="dockerish", run="true", tier="fast", needs=("docker",))
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: False), run_dir=tmp_path / "runs")
    assert run.passed == []
    # `3`, not `1`: no gate failed. The tree may be fine; the machine has no
    # database. A wrapper script reading `$?` needs to tell those apart, because
    # one is a defect to fix in the repository and the other is not.
    assert run.exit_code() == 3


def test_an_empty_gate_set_is_nothing_verified(tmp_path):
    """No gates selected is `3`, not `0`.

    It asserted `0` and called it "a no-op", which made `--json` publish
    `"exit_code": 0` for a run the CLI exited `1` on — and `1` was wrong too:
    nothing failed, so a wrapper could not tell an empty selection from a broken
    tree and would go looking for a failure that does not exist. The tool's own
    table settles it: `3` is "nothing failed, and nothing was verified", and the
    constant's docstring already named "the selection was empty" as that case.
    """
    run = run_gates(_project(tmp_path, ()), [], run_dir=tmp_path / "runs")
    assert run.exit_code() == Run.EXIT_NOTHING_VERIFIED == 3


# ── D10: two different non-zero codes ───────────────────────────────────────


def test_a_failed_gate_and_an_unverified_run_are_distinguishable(tmp_path):
    """They shared exit 1, and a wrapper reading `$?` could not tell them apart.
    They call for different actions: one is a defect in the tree, the other is a
    missing capability — a Makefile target reported a broken build for a
    database that was not running."""
    boom = Gate(name="boom", run="false", tier="fast")
    failed = run_gates(
        _project(tmp_path, (boom,)),
        decide((boom,), probe=lambda _: True),
        run_dir=tmp_path / "r1",
    )
    skip = Gate(name="s", run="true", tier="fast", needs=("docker",))
    unverified = run_gates(
        _project(tmp_path, (skip,)),
        decide((skip,), probe=lambda _: False),
        run_dir=tmp_path / "r2",
    )
    assert failed.exit_code() == Run.EXIT_FAILED == 1
    assert unverified.exit_code() == Run.EXIT_NOTHING_VERIFIED == 3
    assert failed.exit_code() != unverified.exit_code()


def test_a_failure_outranks_nothing_verified(tmp_path):
    """A run with one real failure and one skip is a failed run, whatever the
    skip count: the actionable finding wins."""
    boom = Gate(name="boom", run="false", tier="fast")
    skip = Gate(name="s", run="true", tier="fast", needs=("docker",))
    run = run_gates(
        _project(tmp_path, (boom, skip)),
        decide((boom, skip), probe=lambda need: need != "docker"),
        run_dir=tmp_path / "runs",
    )
    assert run.exit_code() == Run.EXIT_FAILED


def test_three_is_not_two(tmp_path):
    """`2` already means a config error at the CLI boundary. A run that started
    and verified nothing is a different finding from a config that never
    loaded."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text('project = "d"\n[[gates]]\nname = "g"\nrun = "true"\nnotakey = 1\n')
    assert main(["--config", str(config)]) == 2
    assert Run.EXIT_NOTHING_VERIFIED == 3


def test_the_sink_receives_events_even_without_events_flag(tmp_path):
    """`--events` and a live view are different consumers of the same dict: the
    first writes a machine-readable stream to stdout, the second draws on
    stderr. A run may want either, both, or neither, so the sink must fire when
    `events` is false — otherwise `--ui` alone would draw nothing."""
    gate = Gate(name="a", run="true", tier="fast")
    seen: list[dict] = []
    run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        events=False,
        sink=seen.append,
    )
    assert [e["event"] for e in seen] == ["start", "pass"]


def test_a_cached_gate_reaches_the_sink(tmp_path):
    """A cache hit is a *result*, and a subscriber that never hears about it
    shows the gate as still running.

    This is the case the test above could not see: it uses a gate that passes,
    so it never enters the cached branch — and three `_emit` sites in
    `execute_gate` omitted `sink=sink`, so a cache hit reached `--events` on
    stdout and nothing else. Measured before the fix, a second run's sink
    received `[]` and the live view's footer read "0/1 done" on a finished run.

    A second run is the only way to reach it: the cache is keyed on the inputs
    `touches` declares, so a gate that declares none is never served from it.
    """
    (tmp_path / "thing.txt").write_text("hello")
    gate = Gate(name="a", run="true", tier="fast", touches=("thing.txt",))
    project = _project(tmp_path, (gate,))
    decisions = decide((gate,), probe=lambda _: True)

    first: list[dict] = []
    run_gates(project, decisions, run_dir=tmp_path / "runs", sink=first.append)
    assert [e["event"] for e in first] == ["start", "pass"], "the first run must not be cached"

    second: list[dict] = []
    run = run_gates(project, decisions, run_dir=tmp_path / "runs", sink=second.append)
    assert [r.status for r in run.results] == ["CACHED"], "the second run must be a cache hit"
    assert [e["event"] for e in second] == ["cached"], (
        "the cached event did not reach the sink — a live view would show this "
        "gate as pending forever, and the footer would count it as unfinished"
    )


def test_an_unmet_requirement_reaches_the_sink(tmp_path):
    """The other sink-less site. A gate refused for an unmet requirement emits
    `fail`, and a live view that never hears it shows a run that has a failure
    in it as still running."""
    gate = Gate(
        name="a",
        run="true",
        tier="fast",
        requires=(Requirement(repo="../absent", gate="types", sha="deadbeef"),),
    )
    seen: list[dict] = []
    run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        sink=seen.append,
    )
    assert [e["event"] for e in seen] == ["fail"], seen
    # The event carries the requirement's own reason; the "unmet requirement —"
    # prefix is added by the terminal line, not by the event. Asserted on what
    # the event actually holds rather than on the sentence the operator reads.
    assert "is not a directory" in seen[0]["detail"]
    assert seen[0]["requires"], "the event should carry the resolved evidence"


def test_the_fail_event_carries_the_log_tail(tmp_path):
    """The live view shows one line per gate, and for a failure that line should
    be what the gate said, not just its exit code. The tail is built once, in
    the runner, and redacted before it is emitted — a view that re-read the log
    itself would have to re-implement the redaction, and the one that forgot
    would put a credential on the screen."""
    gate = Gate(name="boom", run="echo 'AssertionError: 1 != 2'; exit 1", tier="fast")
    seen: list[dict] = []
    run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        sink=seen.append,
    )
    fail = [e for e in seen if e["event"] == "fail"]
    assert fail, seen
    assert "AssertionError: 1 != 2" in fail[0]["tail"]


def test_a_failed_gate_with_no_output_has_an_empty_tail(tmp_path):
    """Not absent: the key is always present, so a consumer does not have to
    guess between "no output" and "an older runner"."""
    gate = Gate(name="quiet", run="exit 1", tier="fast")
    seen: list[dict] = []
    run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        sink=seen.append,
    )
    fail = [e for e in seen if e["event"] == "fail"][0]
    assert fail["tail"] == ""


# ── F45: the derived bound reaches the run ──────────────────────────────────


def test_adaptive_timeouts_thread_through_to_the_bound(tmp_path, monkeypatch):
    """The wiring, not the arithmetic. `timeout_for` is correct in isolation;
    this asserts the runner consults it — a feature that computes a number and
    never uses it is the appearance of a feature."""
    from llocal_ci import history as history_mod

    seen: list[tuple[str, float, str]] = []
    real = history_mod.timeout_for

    def spy(run_dir, gate, default, *, enabled=True):
        result = real(run_dir, gate, default, enabled=enabled)
        seen.append((gate.name, result[0], result[1]))
        return result

    monkeypatch.setattr(history_mod, "timeout_for", spy)
    gate = Gate(name="g", run="true", tier="fast")
    run = run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        adaptive=True,
    )
    assert run.exit_code() == 0
    assert seen, "the runner never consulted the history"


def test_without_the_flag_the_history_is_not_consulted(tmp_path, monkeypatch):
    """Opt-in. A bound silently derived from history on every run would change
    what the tool does between two runs of an unchanged tree."""
    from llocal_ci import history as history_mod

    called: list[str] = []
    monkeypatch.setattr(
        history_mod, "timeout_for", lambda *a, **kw: called.append("x") or (1.0, "default")
    )
    gate = Gate(name="g", run="true", tier="fast")
    run_gates(
        _project(tmp_path, (gate,)),
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
    )
    assert called == []


def test_the_manifest_records_the_diff_the_run_was_selected_from(tmp_path):
    """F46's denominator is the input set, and a verdict with no record of what
    was under test cannot answer "which gates failed when *these* files moved".
    Carried on the Run rather than re-derived later, because the diff at the
    time of the run is not recoverable from a manifest that does not hold it."""
    from llocal_ci.runner import write_manifest

    gate = Gate(name="g", run="true", tier="fast")
    (tmp_path / "ci.toml").write_text("")
    project = Project(project="demo", gates=(gate,), source=tmp_path / "ci.toml")
    run = run_gates(
        project,
        decide((gate,), probe=lambda _: True),
        run_dir=tmp_path / "runs",
        changed=["a.py", "b/c.py"],
    )
    assert run.changed == ["a.py", "b/c.py"]
    path = write_manifest(run, project, tmp_path / "ci.toml")
    assert path is not None
    assert json.loads(path.read_text())["changed"] == ["a.py", "b/c.py"]


def test_a_run_with_no_diff_records_none(tmp_path):
    """A full run has no base to compare against. An empty list is the honest
    record of that, and F46 must not read it as "no file changed" — which is
    why `predict_failures` skips a manifest whose `changed` is absent or empty
    rather than treating it as a run where nothing moved."""
    gate = Gate(name="g", run="true", tier="fast")
    (tmp_path / "ci.toml").write_text("")
    project = Project(project="demo", gates=(gate,), source=tmp_path / "ci.toml")
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.changed == []


# ── the guard is part of building the environment ───────────────────────────


def test_gate_environment_refuses_a_dsn_the_guard_refuses(tmp_path):
    """`build_env` and `guard_dsn` were separate steps a caller had to
    remember, and three callers did not: `--falsify`, `--mutate` and
    `--attribute` each built the env themselves. Pairing them in one function
    is what makes the guard unskippable rather than remembered."""
    import pytest

    from llocal_ci.runner import GuardedRefusal, gate_environment

    project = Project(
        project="demo",
        gates=(),
        source=tmp_path / "ci.toml",
        env={"DATABASE_URL": "postgresql://u:pw@db.internal/"},
    )
    gate = Gate(name="g", run="true", tier="fast")
    with pytest.raises(GuardedRefusal, match="names no database"):
        gate_environment(project, gate)


def test_gate_environment_still_builds_a_usable_one(tmp_path):
    """The refusal must not have swallowed the ordinary case: a guard that
    refuses everything is not a guard, and every gate would stop running."""
    from llocal_ci.runner import gate_environment

    project = Project(
        project="demo",
        gates=(),
        source=tmp_path / "ci.toml",
        env={"DATABASE_URL": "postgresql://u:pw@127.0.0.1:5432/scratch"},
    )
    gate = Gate(name="g", run="true", tier="fast", env={"EXTRA": "1"})
    env = gate_environment(project, gate)
    assert env["DATABASE_URL"] == "postgresql://u:pw@127.0.0.1:5432/scratch"
    assert env["EXTRA"] == "1"


def test_no_module_builds_a_gate_env_without_the_guard():
    """The call-site count, as a test.

    The guard's hole was not in `guard_dsn` — that function was correct and
    tested. It was that three modules built the environment without calling it.
    A fix at the two sites inside `run_gate` would leave the hole open, so this
    pins the *shape*: no module outside `runner` may call `build_env`, and
    every one that executes a gate goes through `gate_environment`.
    """
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src" / "llocal_ci"
    offenders = []
    for path in sorted(src.rglob("*.py")):
        if path.name in ("runner.py", "cli.py", "doctor.py"):
            # `runner` defines both; `cli`'s use is the `--list --verbose`
            # preview and `doctor`'s is the preflight, both of which execute
            # nothing and print/report the guard's verdict per key — the same
            # category of exemption: the hole was in modes that *execute*.
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"\bbuild_env\s*\(", text):
            offenders.append(path.name)
    assert offenders == [], f"these build a gate env without the guard: {offenders}"


def test_manifest_records_timeout_source(tmp_path):
    gate = Gate(name="ok", run="python3 -c 'print(1)'", tier="fast")
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    result = run.results[0]
    assert result.timeout_source == "default"
    assert result.timeout_seconds > 0
    doc = run.as_dict("demo", "ci.toml")
    fields = doc["gates"][0]
    assert fields["timeout_source"] == "default"
    assert fields["timeout_seconds"] == result.timeout_seconds


def test_shards_run_as_separate_gates_with_their_own_environment(tmp_path):
    """Each shard is its own gate: it gets its index/count in the env, and its
    verdict is reported (and counted) on its own."""
    gate = Gate(
        name="half",
        run="test $LLOCAL_CI_SHARD_INDEX -eq 0",
        tier="fast",
        env={"LLOCAL_CI_SHARD_INDEX": "0", "LLOCAL_CI_SHARD_COUNT": "2"},
    )
    other = Gate(
        name="half[shard=1/2]",
        run="test $LLOCAL_CI_SHARD_INDEX -eq 0",
        tier="fast",
        env={"LLOCAL_CI_SHARD_INDEX": "1", "LLOCAL_CI_SHARD_COUNT": "2"},
    )
    project = _project(tmp_path, (gate, other))
    run = run_gates(
        project,
        decide((gate, other), probe=lambda _: True),
        run_dir=tmp_path / "runs",
    )
    status = {r.name: r.status for r in run.results}
    assert status == {"half": "PASS", "half[shard=1/2]": "FAIL"}
