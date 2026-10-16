"""Observed inputs: the difference between a checker and a guess.

`touches` is written by hand before anyone watched the gate run, and it is the
key to two other features — the cache and `--coverage`. Observing the opens is
how a declaration stops being a guess.

The rules pinned here are the ones that decide whether the observation is worth
believing. A failed open is not a read (`= -1 ENOENT` is a gate probing for a
file that is not there). A path outside the repository is not an input. A
snapshot cannot see reads, and reporting its empty read set as "this gate reads
nothing" is a confident wrong answer. And the declaration is never silently
replaced by the observation, because a gate that reads a fixture only on its
failing branch would then be cached green for the tree that fails.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from llocal_ci import observe
from llocal_ci.cli import main
from llocal_ci.observe import Observation, Snapshot

# ── the parse ───────────────────────────────────────────────────────────────


def _strace(root: Path) -> str:
    """A captured `strace` for a gate run in `root`.

    Interpolated rather than a fixed `/tmp/proj`: the parser resolves every path
    and keeps only what is under the root, so a trace naming a different
    directory parses to nothing — which is the correct behaviour and would make
    every test below a test of the empty case.
    """
    return (
        f"/bin/sh: line 1: cd {root} && pytest -q\n"
        f'openat(AT_FDCWD, "{root}/src/app.py", O_RDONLY|O_CLOEXEC) = 3\n'
        f'openat(AT_FDCWD, "{root}/pyproject.toml", O_RDONLY) = 4\n'
        f'openat(AT_FDCWD, "{root}/.ci-runs/trace.out", O_WRONLY|O_CREAT, 0644) = 5\n'
        f'openat(AT_FDCWD, "{root}/src/new.py", O_WRONLY|O_CREAT|O_TRUNC, 0644) = 6\n'
        f'openat(AT_FDCWD, "{root}/missing.ini", O_RDONLY) = -1 ENOENT '
        "(No such file or directory)\n"
        'openat(AT_FDCWD, "/etc/hosts", O_RDONLY) = 7\n'
        'openat(AT_FDCWD, "/usr/lib/libz.so.1", O_RDONLY|O_CLOEXEC) = 8\n'
    )


@pytest.fixture
def trace_root(tmp_path):
    """A root that exists, so `Path.resolve()` does not fail on a missing parent."""
    (tmp_path / "src").mkdir()
    return tmp_path


def test_a_read_is_a_read_and_a_write_is_a_write(trace_root):
    reads, writes = observe.parse_trace(_strace(trace_root), trace_root)
    assert "src/app.py" in reads
    assert "pyproject.toml" in reads
    assert writes == ["src/new.py"]


def test_a_failed_open_is_not_an_input(trace_root):
    """`= -1 ENOENT` is a gate probing for an optional file. Counting it makes
    a gate's input set grow with every path it looks for and does not find, and
    the cache then invalidates on files that do not exist."""
    reads, _ = observe.parse_trace(_strace(trace_root), trace_root)
    assert "missing.ini" not in reads


def test_a_path_outside_the_repository_is_not_an_input(trace_root):
    """`/etc/hosts` and the shared libraries are read by every process. An input
    set containing them is an input set that never changes, and a cache keyed on
    it is a cache that never misses."""
    reads, _ = observe.parse_trace(_strace(trace_root), trace_root)
    assert "hosts" not in reads
    assert not any("libz" in r for r in reads)


def test_the_trace_file_is_not_an_input_of_every_gate(trace_root):
    """The tracer opens and writes it. Left in, every gate ever traced would
    appear to have read `.ci-runs/trace.out`."""
    reads, writes = observe.parse_trace(_strace(trace_root), trace_root)
    assert not any(r.startswith(".ci-runs") for r in reads)
    assert not any(w.startswith(".ci-runs") for w in writes)


def test_dtruss_output_parses_too(trace_root):
    """macOS's tracer writes a different shape — the path is NUL-terminated and
    the flags are positional. A parser that only understands `strace` silently
    reports nothing on the platform this tool mostly runs on."""
    text = (
        f'open("{trace_root}/src/app.py\\0", 0x0, 0x1B6) = 3 0\n'
        f'open("{trace_root}/out.txt\\0", 0x601, 0x1B6) = 4 0\n'
    )
    reads, writes = observe.parse_trace(text, trace_root)
    assert reads == ["src/app.py"]
    assert writes == ["out.txt"]


def test_a_line_with_no_quoted_path_is_skipped(tmp_path):
    """A trace contains `write(1, ...)`, `mmap(...)`, signal lines. A parser
    that assumes every line has a path raises on the first one that does not."""
    reads, writes = observe.parse_trace('write(1, "hello", 5) = 5\n', tmp_path)
    assert reads == [] and writes == []


def test_a_relative_path_in_a_trace_is_ignored(tmp_path):
    """The trace records absolute paths; a relative one in the text is a string
    the program printed, not a file it opened. Resolving it against the current
    directory would invent an input."""
    reads, _ = observe.parse_trace('openat(AT_FDCWD, "src/app.py", O_RDONLY) = 3\n', tmp_path)
    assert reads == []


# ── the snapshot ────────────────────────────────────────────────────────────


def test_a_snapshot_sees_a_written_file(tmp_path):
    (tmp_path / "a.txt").write_text("one", encoding="utf-8")
    before = Snapshot.take(tmp_path)
    time.sleep(0.01)
    (tmp_path / "a.txt").write_text("two", encoding="utf-8")
    assert before.changed(Snapshot.take(tmp_path)) == ["a.txt"]


def test_a_snapshot_sees_a_created_and_a_removed_file(tmp_path):
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    before = Snapshot.take(tmp_path)
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "new.txt").write_text("y", encoding="utf-8")
    assert before.changed(Snapshot.take(tmp_path)) == ["gone.txt", "new.txt"]


def test_an_untouched_tree_has_no_changes(tmp_path):
    (tmp_path / "a.txt").write_text("one", encoding="utf-8")
    before = Snapshot.take(tmp_path)
    assert before.changed(Snapshot.take(tmp_path)) == []


def test_a_snapshot_skips_a_virtualenv(tmp_path):
    """A venv is thirty thousand files of other people's code. A snapshot that
    walks it takes longer than the gate it is observing."""
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "x.py").write_text("x", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a", encoding="utf-8")
    stamps = Snapshot.take(tmp_path).stamps
    assert "src/a.py" in stamps
    assert not any(s.startswith(".venv") for s in stamps)


def test_a_snapshot_skips_a_git_ignored_tree(tmp_path):
    """An ignored tree is somebody else's state, and walking it blames the gate.

    Measured on this repo: a `--observe` run reported `undeclared-write …
    .zvec-grep/locks/daemon.json` against the `tests` gate. That file is a
    code-search daemon's lock, 95 of the 183 paths the snapshot walked were
    that daemon's index, and the gate had written none of it. A snapshot that
    includes another process's state reports a write the gate did not make —
    and `undeclared-write` is the finding that says two runs of the same tree
    are not the same run.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("index/\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a", encoding="utf-8")
    (tmp_path / "index" / "deep").mkdir(parents=True)
    (tmp_path / "index" / "deep" / "shard.zvec").write_text("x", encoding="utf-8")
    stamps = Snapshot.take(tmp_path).stamps
    assert "src/a.py" in stamps
    assert not any(s.startswith("index") for s in stamps)


def test_a_snapshot_skips_a_nested_git_ignored_tree(tmp_path):
    """`ls-files` reports `a/b/` for a nested ignored directory, so a check
    against the bare name prunes the top level and walks into every nested one.
    The ignored tree here is one level down, which is where a name-only test
    stops working."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "sub").mkdir()
    (tmp_path / ".gitignore").write_text("sub/cache/\n", encoding="utf-8")
    (tmp_path / "sub" / "a.py").write_text("a", encoding="utf-8")
    (tmp_path / "sub" / "cache").mkdir()
    (tmp_path / "sub" / "cache" / "blob").write_text("x", encoding="utf-8")
    stamps = Snapshot.take(tmp_path).stamps
    assert "sub/a.py" in stamps
    assert not any(s.startswith("sub/cache") for s in stamps)


def test_a_snapshot_walks_everything_when_git_cannot_answer(tmp_path):
    """The fallback direction is the safe one. A directory that is not a git
    repository still gets walked, because "I cannot tell what is ignored" must
    report more writes rather than fewer — a snapshot that prunes more than it
    should sees less than it claims to."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a", encoding="utf-8")
    (tmp_path / "loose").mkdir()
    (tmp_path / "loose" / "b.txt").write_text("b", encoding="utf-8")
    stamps = Snapshot.take(tmp_path).stamps
    assert "src/a.py" in stamps
    assert "loose/b.txt" in stamps


def test_a_snapshot_observation_reports_no_reads_and_says_why(tmp_path):
    """It cannot see reads. That is a limitation of the method, and reporting
    its empty read set as "this gate reads nothing" is a confident wrong answer
    about a gate nobody watched."""
    before = Snapshot.take(tmp_path)
    (tmp_path / "out.txt").write_text("x", encoding="utf-8")
    seen = observe.observe_snapshot(before, Snapshot.take(tmp_path), gate="g")
    assert seen.method == observe.SNAPSHOT
    assert seen.reads == ()
    assert not seen.can_see_reads()
    assert "cannot see reads" in seen.why


# ── matching a declaration ──────────────────────────────────────────────────


def test_a_glob_matches():
    assert observe.matches("src/a/b.py", ("src/**",))
    assert not observe.matches("docs/x.md", ("src/**",))


def test_a_directory_name_covers_what_is_under_it():
    """`Path.match("src/a/b.py", "src")` is False, so a declaration naming a
    directory would be read as covering nothing. A checker that reads the
    declaration more narrowly than the operator means it reports gaps that are
    not there, which is how a warning gets ignored."""
    assert observe.matches("src/a/b.py", ("src",))
    assert observe.matches("src/a.py", ("src",))
    assert not observe.matches("srcs/a.py", ("src",))


def test_an_exact_name_matches():
    assert observe.matches("alembic.ini", ("alembic.ini",))
    assert not observe.matches("other.ini", ("alembic.ini",))


# ── the discrepancies ───────────────────────────────────────────────────────


def _observation(gate="g", reads=(), writes=(), method=observe.TRACED, declared=(), why=""):
    return Observation(
        gate=gate,
        method=method,
        reads=tuple(reads),
        writes=tuple(writes),
        why=why,
        declared=tuple(declared),
    )


def test_a_read_outside_the_declaration_is_reported():
    """This is the finding: the cache is keyed on the declaration, so a change
    to a file the gate reads but did not declare does not invalidate it, and the
    run reports CACHED for a tree whose inputs moved."""
    found = observe.discrepancies(
        [_observation(reads=["alembic.ini", "src/a.py"])], {"g": ("src/**",)}
    )
    kinds = {(d.kind, d.path) for d in found}
    assert ("undeclared-read", "alembic.ini") in kinds
    assert ("undeclared-read", "src/a.py") not in kinds


def test_a_write_outside_the_declaration_is_reported():
    """A gate that writes outside its declared inputs means two runs of the same
    tree are not the same run."""
    found = observe.discrepancies([_observation(writes=["tmp/db.sqlite"])], {"g": ("src/**",)})
    assert [d.kind for d in found] == ["undeclared-write"]


def test_a_declared_but_unread_path_is_reported_as_waste_not_defect():
    """The cache re-runs the gate for changes that cannot affect it. Waste
    rather than a defect, and the note says so — a report that called this a
    defect would be crying wolf about a conservative declaration."""
    found = observe.discrepancies(
        [_observation(reads=["src/a.py"], declared=["src/**", "docs/**"])],
        {"g": ("src/**", "docs/**")},
    )
    kinds = {d.kind: d.note for d in found}
    assert "declared-but-unread" in kinds
    assert "waste" in kinds["declared-but-unread"]


def test_a_declared_but_unread_check_is_not_made_from_a_snapshot():
    """A snapshot cannot see reads, so every declared path would look unread.
    Reporting the whole declaration as waste from a method that cannot observe
    reads is the instrument's limitation printed as a finding about the gate."""
    found = observe.discrepancies(
        [_observation(reads=[], declared=["src/**"], method=observe.SNAPSHOT)],
        {"g": ("src/**",)},
    )
    assert [d.kind for d in found] == []


def test_the_declaration_is_never_replaced_by_the_observation():
    """A gate that reads a fixture only on the branch where a test fails will
    not have read it on a green run, and a cache keyed on the observed set would
    serve a green result for the tree that fails. The observation is reported;
    the declaration stays the key."""
    observed = _observation(reads=["src/a.py"], declared=["src/**", "tests/fixtures/**"])
    found = observe.discrepancies([observed], {"g": ("src/**", "tests/fixtures/**")})
    assert all(d.kind != "undeclared-read" for d in found)
    # And the declaration is what the cache would use, unchanged.
    assert observed.declared == ("src/**", "tests/fixtures/**")


# ── the report ──────────────────────────────────────────────────────────────


def test_the_report_names_the_method_per_gate():
    text = observe.report(
        [
            _observation(method=observe.SNAPSHOT, why="no tracer"),
            _observation(method=observe.TRACED),
        ],
        [],
    )
    assert "snapshot" in text and "traced" in text


def test_the_report_warns_that_a_snapshot_read_column_is_not_an_empty_input_set():
    """The single most dangerous reading available in this output."""
    text = observe.report([_observation(method=observe.SNAPSHOT, why="no tracer")], [])
    assert "do not read it as an empty input set" in text


def test_a_traced_report_does_not_carry_the_snapshot_warning():
    """A warning printed when it does not apply is a warning that gets ignored
    when it does."""
    text = observe.report([_observation(method=observe.TRACED)], [])
    assert "do not read it as an empty input set" not in text


def test_nothing_observed_is_not_a_clean_result():
    text = observe.report([], [])
    assert "no gate was observed" in text


# ── the recorded observations ───────────────────────────────────────────────


def test_observations_round_trip(tmp_path):
    observations = [_observation(gate="g", reads=["src/a.py"], writes=["out.txt"])]
    observe.record(tmp_path, observations)
    loaded = observe.load_recorded(tmp_path)
    assert loaded[0].reads == ("src/a.py",)
    assert loaded[0].writes == ("out.txt",)
    assert loaded[0].method == observe.TRACED


def test_recording_replaces_rather_than_appends(tmp_path):
    """An observation is a property of this machine's tracer on this tree. A
    stale one read as current is a discrepancy report about a gate's command as
    it was three refactors ago."""
    observe.record(tmp_path, [_observation(gate="old")])
    observe.record(tmp_path, [_observation(gate="new")])
    assert [o.gate for o in observe.load_recorded(tmp_path)] == ["new"]


def test_no_recorded_observations_is_an_empty_list_not_an_error(tmp_path):
    assert observe.load_recorded(tmp_path) == []


def test_a_truncated_record_is_an_empty_list(tmp_path):
    """A record read as a crash would take down a run that has nothing to do
    with it."""
    (tmp_path / observe.OBSERVATIONS_NAME).write_text("[{", encoding="utf-8")
    assert observe.load_recorded(tmp_path) == []


def test_a_reads_field_that_is_a_string_is_not_a_set_of_characters(tmp_path):
    """`tuple(value or ())` accepted anything iterable, so a `reads` recorded as
    the string `"src/x.py"` became `('s','r','c',...)` — a read set of
    single-character paths that silently replaces the real one. Nothing raises:
    `cache_on_observed` keys the cache over paths that do not exist, so the gate
    is never cached and the trace the operator recorded to enable caching is
    discarded without a word.
    """
    from llocal_ci.observe import load_recorded

    run_dir = tmp_path / "runs"
    run_dir.mkdir()
    (run_dir / "observed.json").write_text(
        json.dumps(
            [
                {"gate": "g", "method": "strace", "reads": "src/x.py", "writes": ["a.py", 7]},
            ]
        ),
        encoding="utf-8",
    )
    (row,) = load_recorded(run_dir)
    assert row.reads == ()
    assert row.writes == ("a.py",)


def test_a_record_that_is_not_a_list_is_an_empty_list(tmp_path):
    """`null` and `42` parse, and iterating them raised `TypeError`.

    The truncated-record test above covers the file that does not parse. These
    do parse and are not lists — what a hand-written or half-replaced file
    looks like — and the `TypeError` escaped the ordinary run path, where
    `main` reports it as exit **1**: "a gate failed, the tree is broken", from
    a file in the run directory. Same reading as the parse failure: no rows
    that can be read means no observations.

    Canary: drop the `isinstance(rows, list)` guard and this raises.
    """
    for body in ("null", "42", '"a string"', '{"gate": "g"}'):
        (tmp_path / observe.OBSERVATIONS_NAME).write_text(body, encoding="utf-8")
        assert observe.load_recorded(tmp_path) == [], body


def test_the_json_shape_is_stable():
    document = observe.as_json([_observation(reads=["a"])], [])
    assert set(document) == {"observations", "discrepancies"}
    assert set(document["observations"][0]) == {
        "gate",
        "method",
        "reads",
        "writes",
        "canSeeReads",
        "why",
    }


# ── the tracer ──────────────────────────────────────────────────────────────


def test_no_tracer_is_a_refusal_not_an_empty_read_set(monkeypatch):
    """'The gate read nothing' and 'we could not watch it' are different
    findings, and only one of them is about the gate."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    assert observe.tracer() is None
    with pytest.raises(observe.ObserveError) as exc:
        observe.traced("true", Path("."), timeout=5)
    assert "no tracer" in str(exc.value)


def test_a_tracer_that_cannot_attach_says_it_never_ran_the_command(tmp_path, monkeypatch):
    """Measured on this machine, not assumed: `dtruss` without the DTrace
    entitlement prints 'DTrace requires additional privileges', exits 1, creates
    no output file, and never execs the command under it. An empty trace read as
    'the gate opened nothing' is a wrong answer about a gate nobody watched —
    and so is a `ran` flag that stops the fallback running it."""
    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/dtruss" if name == "dtruss" else None
    )

    def fake_run(argv, **kwargs):
        # The trace path is deliberately never created — that is the measurement.
        return subprocess.CompletedProcess(argv, 1, "", "DTrace requires additional privileges")

    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    with pytest.raises(observe.ObserveError) as exc:
        observe.traced("true", tmp_path, timeout=5)
    assert "failed before running the command" in str(exc.value)
    # It never ran, so the caller must run it to have anything to observe.
    assert exc.value.ran is False


def test_a_tracer_that_creates_its_output_and_writes_nothing_did_run(tmp_path, monkeypatch):
    """The other branch, and the reason `ran` is not simply "the tracer exited
    non-zero". A tracer that got as far as creating its output file launched the
    command; the command ran; running it again to build a fallback would execute
    a gate twice."""
    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/dtruss" if name == "dtruss" else None
    )

    def fake_run(argv, **kwargs):
        Path(argv[argv.index("-o") + 1]).write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    with pytest.raises(observe.ObserveError) as exc:
        observe.traced("true", tmp_path, timeout=5)
    assert "produced no trace output" in str(exc.value)
    assert exc.value.ran is True


def test_a_tracer_runs_the_command_through_a_shell(tmp_path, monkeypatch):
    """A gate's `run` may use `cd`, `&&` or a pipe, and the runner executes it
    through `shell=True`. A tracer handed an argv list would execute a different
    thing than the runner does, and the observation would be of a command nobody
    wrote."""
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        Path(kwargs["cwd"])  # the call passes cwd; assert it did
        trace = Path(argv[argv.index("-o") + 1])
        trace.parent.mkdir(parents=True, exist_ok=True)
        trace.write_text(
            f'openat(AT_FDCWD, "{tmp_path}/src/a.py", O_RDONLY) = 3\n', encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/strace" if name == "strace" else None
    )
    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    seen = observe.traced("cd sub && pytest -q", tmp_path, timeout=5, gate="g")
    assert captured["argv"][-3:] == ["/bin/sh", "-c", "cd sub && pytest -q"]
    assert seen.reads == ("src/a.py",)
    assert seen.gate == "g"


def test_the_trace_file_is_cleaned_up(tmp_path, monkeypatch):
    def fake_run(argv, **kwargs):
        trace = Path(argv[argv.index("-o") + 1])
        trace.parent.mkdir(parents=True, exist_ok=True)
        trace.write_text('openat(AT_FDCWD, "/x/y", O_RDONLY) = 3\n', encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/strace" if name == "strace" else None
    )
    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    observe.traced("true", tmp_path, timeout=5)
    assert not (tmp_path / ".ci-runs" / "trace.out").exists()


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\ntouches = ["src/**"]\n',
        encoding="utf-8",
    )
    return config


def test_the_cli_observes_and_records(tmp_path, capsys, monkeypatch):
    """On this machine no tracer can attach, so the fallback is what runs — and
    the output must say so rather than printing an empty read set as a fact."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    (tmp_path / "src").mkdir()
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    out = capsys.readouterr().out
    assert "snapshot" in out
    assert "do not read it as an empty input set" in out
    assert (run_dir / observe.OBSERVATIONS_NAME).is_file()


def test_the_cli_reports_an_undeclared_write(tmp_path, capsys, monkeypatch):
    """The finding the unprivileged path can actually produce, and the one that
    matters on every platform: a gate writing outside its declaration means two
    runs of the same tree are not the same run."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "echo x > stray.txt"\n'
        'tier = "fast"\ntouches = ["src/**"]\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    out = capsys.readouterr().out
    assert "undeclared-write" in out
    assert "stray.txt" in out


def test_the_fallback_does_not_run_the_gate_a_second_time(tmp_path, capsys, monkeypatch):
    """A gate that writes to a database, a queue or a counter is not the same
    observation twice. When no tracer is available the command has not run yet,
    so the fallback runs it — once. Running it again because the tracer failed
    after attaching would execute a gate twice and report the second run."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "echo x >> counter.txt"\n'
        'tier = "fast"\ntouches = ["src/**"]\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    capsys.readouterr()
    assert (tmp_path / "counter.txt").read_text(encoding="utf-8").count("x") == 1


def test_a_tracer_that_attached_and_died_does_not_rerun_the_gate(tmp_path, monkeypatch):
    """`dtruss` on macOS attaches, prints 'DTrace requires additional privileges'
    and writes nothing — but the command under it has already run. The refusal
    says `ran`, and the caller must take that at its word."""
    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/dtruss" if name == "dtruss" else None
    )

    def fake_run(argv, **kwargs):
        Path(argv[argv.index("-o") + 1]).write_text("", encoding="utf-8")
        (tmp_path / "counter.txt").write_text("x", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 1, "", "DTrace requires additional privileges")

    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    with pytest.raises(observe.ObserveError) as exc:
        observe.traced("echo x >> counter.txt", tmp_path, timeout=5, gate="a")
    assert exc.value.ran is True


def test_a_tracer_that_never_creates_its_output_file_never_ran_the_command(tmp_path, monkeypatch):
    """`dtruss` without privileges fails this way: no output file, and the
    command never launched. The caller must run the gate itself, or the
    fallback reports an empty write set for a gate nobody watched."""
    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/strace" if name == "strace" else None
    )

    def fake_run(argv, **kwargs):
        # The trace path is deliberately never created.
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(observe.subprocess, "run", fake_run)
    with pytest.raises(observe.ObserveError) as exc:
        observe.traced("true", tmp_path, timeout=5, gate="a")
    assert "wrote no trace to" in str(exc.value)
    assert exc.value.ran is False


def test_the_cli_does_not_rerun_a_gate_the_tracer_already_ran(tmp_path, capsys, monkeypatch):
    """The `ran` flag is only worth carrying if the caller reads it. A tracer
    that attaches and produces nothing has already executed the gate; the
    fallback must take the after-snapshot and report the writes it produced,
    not execute the gate a second time to build a difference to look at."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "echo x >> counter.txt"\n'
        'tier = "fast"\ntouches = ["src/**"]\n',
        encoding="utf-8",
    )

    def ran_then_died(command, root, *, timeout, gate="", env=None):
        # The command executed; the tracer attached and said nothing.
        (root / "counter.txt").write_text("x", encoding="utf-8")
        raise observe.ObserveError("dtruss produced no trace output.", ran=True)

    monkeypatch.setattr(observe, "traced", ran_then_died)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "counter.txt").read_text(encoding="utf-8").count("x") == 1
    # And the write it did make is reported rather than lost.
    assert "undeclared-write" in out
    assert "counter.txt" in out
    assert "fell back to a snapshot" in out


def test_a_gate_the_tracer_never_ran_is_run_once_by_the_fallback(tmp_path, capsys, monkeypatch):
    """The end-to-end defect this `ran` flag was written for. `dtruss` without
    privileges creates no trace file and never execs the command, so the
    fallback has to run it — and the gate's write must then be *reported*.

    Before the fix this reported `writes = 0` for a gate that wrote a file:
    the fallback took its `before` snapshot, skipped the execution it believed
    had already happened, and took an `after` snapshot of an unchanged tree. A
    gate that writes outside its declaration is the one finding this method can
    produce unprivileged, and it was being lost.
    """
    monkeypatch.setattr(
        observe.shutil, "which", lambda name: "/usr/bin/dtruss" if name == "dtruss" else None
    )

    real_run = subprocess.run

    def never_attaches(argv, **kwargs):
        # The tracer: no trace file, and — as measured on this machine — no
        # execution of the command either. The fallback's own call is a string
        # through a shell, and that one must really execute.
        if isinstance(argv, str):
            return real_run(argv, **kwargs)
        return subprocess.CompletedProcess(argv, 1, "", "DTrace requires additional privileges")

    monkeypatch.setattr(observe.subprocess, "run", never_attaches)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "echo x >> stray.txt"\n'
        'tier = "fast"\ntouches = ["src/**"]\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "stray.txt").read_text(encoding="utf-8").count("x") == 1
    assert "undeclared-write" in out
    assert "stray.txt" in out


def test_the_cli_json_output_parses(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe", "--json"])
        == 0
    )
    document = json.loads(capsys.readouterr().out)
    assert document["observations"][0]["gate"] == "a"
    assert document["observations"][0]["canSeeReads"] is False


def test_the_cli_observes_nothing_when_no_gate_is_selected(tmp_path, capsys, monkeypatch):
    """An unknown `--only` name is a config error, so it exits `2` before the
    observation loop is reached. The *empty selection* case is the next test."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--observe",
                "--only",
                "nope",
            ]
        )
        == 2
    )


def test_observing_an_empty_selection_is_nothing_verified(tmp_path, capsys, monkeypatch):
    """`3`, matching `--mutate` and `--falsify`.

    All three modes produce evidence, and all three can be handed an empty
    selection by `--tier e2e` on a project with no e2e gates. `--mutate` and
    `--falsify` already returned `3`; `--observe` returned `0`, which told a
    wrapper that a run executing nothing had verified something. Not `1`:
    nothing failed.

    Canary: restore the bare `return 0` and this fails.
    """
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--tier",
                "e2e",
                "--observe",
            ]
        )
        == 3
    )
    out = capsys.readouterr().out
    assert "no gate was observed" in out
    assert not (run_dir / observe.OBSERVATIONS_NAME).exists(), (
        "an empty observation set is not a recorded observation"
    )


def test_an_empty_selection_does_not_erase_what_was_already_observed(tmp_path, capsys, monkeypatch):
    """The trace file is replaced by each `--observe`, so replacing it with
    nothing deletes the traces a previous run recorded.

    Those traces are the only thing that lets a `cache_on_observed` gate be
    cached, so `--observe --tier e2e` — which observes nothing — silently
    uncached every gate that had opted in, and the next ordinary run told the
    operator to "Run `--observe` first". They had. That is the same shape as
    `falsify_all` writing its proofs where no reader looked: the remedy for an
    unsatisfiable condition unable to satisfy it.

    Canary: call `record` unconditionally again and the trace file comes back
    as `[]`.
    """
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"

    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    capsys.readouterr()
    recorded = (run_dir / observe.OBSERVATIONS_NAME).read_text(encoding="utf-8")
    assert json.loads(recorded), "the fixture must have recorded something"

    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--tier",
                "e2e",
                "--observe",
            ]
        )
        == 3
    )
    capsys.readouterr()
    assert (run_dir / observe.OBSERVATIONS_NAME).read_text(encoding="utf-8") == recorded


def test_observe_gives_the_gate_the_environment_a_run_would(tmp_path, capsys, monkeypatch):
    """`--observe` audits what a gate can *reach*, so it must hand the gate the
    environment an ordinary run does.

    It launched the command with no `env`, inheriting the operator's whole
    shell — including every exported credential and the DSNs the guard exists to
    inspect. The audit then described a command nobody runs, which is worse than
    no audit: it is a clean answer about the wrong process.
    """
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    monkeypatch.setenv("OPERATOR_ONLY_SECRET", "leaked-if-inherited")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[env]\nDECLARED = "yes"\n'
        '[[gates]]\nname = "a"\n'
        'run = "printf \'%s|%s\' \\"$DECLARED\\" \\"$OPERATOR_ONLY_SECRET\\" > seen.txt"\n'
        'tier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    # The fallback runs the command directly when no tracer attaches, so the
    # gate's own observation of its environment is on disk.
    assert (tmp_path / "seen.txt").read_text(encoding="utf-8") == "yes|"


def test_observe_passes_through_the_trust_check(tmp_path, capsys, monkeypatch):
    """It executes the gates. A mode that runs a repository's commands while
    exempting itself from the acknowledgement that governs running them is the
    trust check's own blind spot."""
    monkeypatch.setattr(observe.shutil, "which", lambda name: None)
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--observe"]) == 0
    capsys.readouterr()
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "echo different"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--observe"]) == 2
    err = capsys.readouterr().err
    assert "new" in err or "changed" in err
