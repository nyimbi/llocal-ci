"""Hermetic replay: re-run a recorded run and see what fails to reproduce.

A manifest says what a run observed; it cannot say whether the observation
repeats, and "it passed when I ran it" is the sentence every flaky gate is
built on. Replay re-runs the recorded gates against the same tree and compares
verdicts, so non-determinism becomes a measurement rather than a suspicion.

The three rules this file exists to pin down, each a way the naive version
lies: the cache is off, because a served cache hit would report SAME for a gate
that never executed; the tree is checked first, because a comparison of two
trees is not a replay of one; and a record of cached and skipped gates compares
nothing, which exits 3 rather than 0.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from llocal_ci.cli import main

GATES = (
    'project = "d"\nschema_version = 6\n'
    '[[gates]]\nname = "a"\nrun = "{a}"\ntier = "fast"\n'
    '[[gates]]\nname = "b"\nrun = "{b}"\ntier = "fast"\n'
)


def _write(tmp_path: Path, body: str) -> Path:
    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return config


def _git(tmp_path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True)


def _repo(tmp_path: Path, body: str) -> Path:
    """A git repo with a config, committed — so `tree_hash` is a real value."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    config = _write(tmp_path, body)
    (tmp_path / "file.txt").write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", "--", "ci.toml", "file.txt")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return config


def _manifest(run_dir: Path, run_id: str, gates: list[tuple[str, str]], **extra) -> Path:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    # A real run states its own ignore rule before it writes anything. Without
    # it the manifest is an untracked file, `tree_hash` digests
    # `git status --porcelain`, and the tree differs between the two halves of
    # a test that is supposed to hold it fixed.
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    body = {
        "run_id": run_id,
        "started": "2026-01-01T00:00:00Z",
        "finished": "2026-01-01T00:00:01Z",
        "gates": [{"name": name, "status": status, "seconds": 0.1} for name, status in gates],
        **extra,
    }
    path = directory / "manifest.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _replay(tmp_path: Path, config: Path, run_id: str = "latest", *extra: str) -> int:
    return main(
        [
            "--config",
            str(config),
            "--trust",
            "--run-dir",
            str(tmp_path / ".ci-runs"),
            "--run-id",
            run_id,
            "--replay",
            *extra,
        ]
    )


# ── what reproduces ─────────────────────────────────────────────────────────


def test_a_passing_record_reproduces(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")])
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "SAME" in out and "All 2 comparable gate(s) reproduced" in out


def test_a_failing_record_reproduces(tmp_path, capsys):
    """A recorded FAIL that fails again is a reproduction, not a finding. The
    whole point is which verdicts *changed*, and a gate that keeps failing has
    the same verdict it had."""
    config = _repo(tmp_path, GATES.format(a="false", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "FAIL"), ("b", "PASS")])
    assert _replay(tmp_path, config, "r1") == 0
    assert "All 2 comparable gate(s) reproduced" in capsys.readouterr().out


def test_latest_picks_the_newest_record(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    run_dir = tmp_path / ".ci-runs"
    _manifest(run_dir, "r1", [("a", "FAIL"), ("b", "PASS")])
    path = _manifest(run_dir, "r2", [("a", "PASS"), ("b", "PASS")])
    body = json.loads(path.read_text(encoding="utf-8"))
    body["started"] = "2026-02-02T00:00:00Z"
    path.write_text(json.dumps(body), encoding="utf-8")
    assert _replay(tmp_path, config) == 0
    assert "replay of r2" in capsys.readouterr().out


# ── the finding ─────────────────────────────────────────────────────────────


def test_a_gate_that_differs_is_the_finding(tmp_path, capsys):
    """The case the module exists for: the record says it passed on this tree
    and it does not pass now, so the gate is not deterministic."""
    config = _repo(tmp_path, GATES.format(a="false", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")])
    assert _replay(tmp_path, config, "r1") == 1
    out = capsys.readouterr().out
    assert "DIFFERED" in out and "a" in out
    assert "not deterministic" in out


def test_a_gate_that_differs_the_other_way_is_the_same_finding(tmp_path, capsys):
    """Recorded FAIL, now PASS. Reading only one direction would miss the gate
    that stops failing, which is what a fix looks like and also what a gate
    whose trigger was deleted looks like."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "FAIL"), ("b", "PASS")])
    assert _replay(tmp_path, config, "r1") == 1
    assert "FAIL -> PASS" in capsys.readouterr().out


# ── the cache is off ────────────────────────────────────────────────────────


def test_replay_never_serves_a_cache_hit(tmp_path, capsys):
    """A cache hit is a claim about a previous run, so a replay that served one
    would report SAME for a gate that never executed — this tool's own defect
    class, inside the mode written to detect it.

    The gate declares `touches`, because a gate that declares none is never
    cached (`cache._inputs` returns None and `lookup` refuses). Without that the
    test would pass on a path where a cache hit is impossible, which is a test
    that agrees with the code by construction rather than by checking it.
    """
    body = (
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\ntouches = ["file.txt"]\n'
    )
    config = _repo(tmp_path, body)
    run_dir = tmp_path / ".ci-runs"
    # The first run stores a PASS for `a`; the second is served from it, which
    # proves the cache is live on this gate before the replay is asked about it.
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    assert main(["--config", str(config), "--run-dir", str(run_dir)]) == 0
    assert "CACHED a" in capsys.readouterr().out, (
        "the cache must be live for this test to mean anything"
    )
    recorded = run_dir / "r1"
    recorded.mkdir()
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    (recorded / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "r1",
                "started": "2026-01-01T00:00:00Z",
                "tree": _tree(tmp_path),
                "gates": [{"name": "a", "status": "PASS"}],
            }
        ),
        encoding="utf-8",
    )
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "CACHED" not in out, out
    assert "RUN   a" in out, "the gate must actually execute on a replay"


def _tree(tmp_path: Path) -> str:
    from llocal_ci.runner import tree_hash

    return tree_hash(tmp_path)


# ── the tree is checked first ───────────────────────────────────────────────


def test_a_changed_tree_refuses_rather_than_reports_a_difference(tmp_path, capsys):
    """`your gate is flaky` and `you edited the file since` are different
    findings, and the second is not a defect in the gate. Refused by name."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")], tree="deadbeef")
    assert _replay(tmp_path, config, "r1") == 2
    out = capsys.readouterr().out
    assert "cannot replay" in out and "deadbeef" in out
    assert "DIFFERED" not in out


def test_replay_force_compares_anyway(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")], tree="deadbeef")
    assert _replay(tmp_path, config, "r1", "--replay-force") == 0
    assert "All 2 comparable gate(s) reproduced" in capsys.readouterr().out


def test_a_record_with_no_tree_is_compared_and_says_the_check_was_skipped(tmp_path, capsys):
    """An older manifest predating the tree field. The tree check is a refusal
    to *compare two trees*; a record that names none is not that case, and
    refusing it would make the mode unusable on any history but today's.

    But an absent digest is not agreement. The comparison goes ahead and the
    output names the claim the reader is holding: verdicts against whatever tree
    is checked out now, not a replay of a known one. `attest` refuses the same
    manifest outright — an attestation names an artifact, and this does not.
    """
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")], tree="")
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "records no tree digest" in out
    assert "not a replay of a known one" in out


def test_a_tree_that_cannot_be_read_is_not_a_clean_tree(tmp_path):
    """A failing `git status` hashes exactly like a clean tree.

    The digest is `sha256(HEAD + porcelain)`. `git status --porcelain` that
    *fails* writes nothing to stdout, so hashing it gives the digest of a clean
    tree at that HEAD, byte for byte — a repository with an unreadable index
    (a stale `index.lock`, a bad permission, a corrupt index) reported a dirty
    tree as clean, and nothing downstream could tell: the value is a plausible
    hex string. `attest` emitted a statement naming a tree that does not exist;
    `replay` accepted a manifest recorded on a different tree as a replay.

    `nogit` is the module's word for "no digest", and both readers already
    refuse it. Canary: drop `status.returncode != 0` from the guard and the two
    hashes below come out equal.
    """
    from llocal_ci.runner import tree_hash

    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    assert config  # the repo is built; the config path itself is not under test
    (tmp_path / "file.txt").write_text("edited\n", encoding="utf-8")
    dirty = tree_hash(tmp_path)
    assert dirty != "nogit", "a readable repo still names its tree"

    # Break the index so `git status` fails while `git rev-parse HEAD` succeeds.
    (tmp_path / ".git" / "index").write_bytes(b"not an index")
    assert tree_hash(tmp_path) == "nogit", (
        "a tree whose status cannot be read is not the clean tree at that HEAD"
    )


def test_a_dirty_tree_and_a_clean_one_do_not_share_a_digest(tmp_path):
    """The control for the guard above: the two really are different, so the
    `nogit` in that test is the failure being caught and not a value that would
    have come out anyway."""
    from llocal_ci.runner import tree_hash

    _repo(tmp_path, GATES.format(a="true", b="true"))
    clean = tree_hash(tmp_path)
    (tmp_path / "file.txt").write_text("edited\n", encoding="utf-8")
    assert tree_hash(tmp_path) != clean


# ── nothing comparable is not success ───────────────────────────────────────


def test_a_record_of_cached_gates_compares_nothing_and_exits_three(tmp_path, capsys):
    """A cache hit is a claim about an earlier run, so it cannot be reproduced.
    Folding that into `all reproduced` is the failure this tool exists to
    catch, one level up."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "CACHED"), ("b", "CACHED")])
    assert _replay(tmp_path, config, "r1") == 3
    out = capsys.readouterr().out
    assert "EXCUSED" in out
    assert "Nothing was comparable" in out


def test_a_record_of_skipped_gates_excuses_with_the_reason(tmp_path, capsys):
    """A gate dropped from a comparison without a line saying why is a gate the
    reader will assume was compared."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "SKIP"), ("b", "SKIP")])
    assert _replay(tmp_path, config, "r1") == 3
    assert "a fact about the machine, not about the tree" in capsys.readouterr().out


def test_an_excused_row_does_not_print_an_observed_status(tmp_path, capsys):
    """The status column is where the eye goes, and it said the opposite.

    `Comparison.line()` renders `recorded -> observed` whenever `observed` is
    non-empty, and the EXCUSED branch filled it with the replay's own result. So
    a cached record printed `EXCUSED  a  CACHED -> PASS` — a green status the
    record never asserted, on the row whose entire meaning is that no comparison
    was made. GONE and ADDED already leave `observed` empty; EXCUSED now does too.
    """
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "CACHED"), ("b", "PASS")])
    _replay(tmp_path, config, "r1")
    out = capsys.readouterr().out
    assert "CACHED -> PASS" not in out
    assert "CACHED" in out and "a claim about an earlier run" in out


def test_a_flaky_record_is_excused_not_compared(tmp_path, capsys):
    """The record already says the gate disagrees with itself. Reproducing that
    is not evidence and failing to is not a finding."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "FLAKY"), ("b", "PASS")])
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "EXCUSED" in out and "disagrees with itself" in out
    assert "All 1 comparable gate(s) reproduced" in out


# ── the record and the config can disagree ──────────────────────────────────


def test_a_gate_the_config_dropped_is_gone(tmp_path, capsys):
    """The row missing from a comparison is the one the reader never learns was
    missing."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS"), ("gone", "PASS")])
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "GONE" in out and "no longer declares this gate" in out


def test_a_gate_the_record_never_ran_is_added(tmp_path, capsys):
    """The comparison is partial and says so, which is the difference between a
    report and a reassurance."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS")])
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "ADDED" in out and "not in the record, so not compared" in out


def test_a_record_of_no_gate_is_a_config_error(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [])
    assert _replay(tmp_path, config, "r1") == 2
    assert "records no gate" in capsys.readouterr().out


def test_a_record_of_entirely_unknown_gates_is_a_config_error(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [("x", "PASS"), ("y", "PASS")])
    assert _replay(tmp_path, config, "r1") == 2
    assert "none of its 2 gate(s) are declared" in capsys.readouterr().out


def test_a_missing_run_id_names_the_path(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    (tmp_path / ".ci-runs").mkdir()
    assert _replay(tmp_path, config, "nope") == 2
    assert "no manifest at" in capsys.readouterr().out


def test_no_history_at_all_is_reported_not_crashed(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    assert _replay(tmp_path, config) == 2
    assert "no recorded run under" in capsys.readouterr().out


def test_a_corrupt_manifest_is_not_a_crash(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{not json", encoding="utf-8")
    assert _replay(tmp_path, config, "r1") == 2
    assert "not readable as a manifest" in capsys.readouterr().out


def test_an_unnamed_gate_entry_is_refused(tmp_path, capsys):
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    _manifest(tmp_path / ".ci-runs", "r1", [])
    path = tmp_path / ".ci-runs" / "r1" / "manifest.json"
    path.write_text(json.dumps({"run_id": "r1", "gates": [{"status": "PASS"}]}), encoding="utf-8")
    assert _replay(tmp_path, config, "r1") == 2
    assert "gate entry with no name" in capsys.readouterr().out


# ── the round trip ──────────────────────────────────────────────────────────


def test_a_real_run_replays_itself(tmp_path, capsys):
    """The whole loop, with no hand-written manifest: run, then replay the run
    that was just recorded. This is what rots — the module can be correct and
    the manifest not carry what replay reads."""
    config = _repo(tmp_path, GATES.format(a="true", b="false"))
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 1
    capsys.readouterr()
    run_id = sorted(p.name for p in run_dir.iterdir() if p.is_dir())[0]
    assert _replay(tmp_path, config, run_id) == 0
    assert "All 2 comparable gate(s) reproduced" in capsys.readouterr().out


def test_a_real_run_of_a_nondeterministic_gate_differs(tmp_path, capsys):
    """The end-to-end version of the finding: a gate whose verdict depends on
    something outside the tree, recorded as PASS, caught by replay.

    The marker is outside the repository on purpose. An untracked file *inside*
    it is part of the tree — `tree_hash` digests `git status --porcelain`, which
    lists it — so removing one would move the hash and the replay would refuse
    for the tree rather than report the difference. This is the boundary the two
    rules meet on, and it is worth having a test that sits on it.
    """
    marker = tmp_path / "marker"
    body = (
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "coin"\n'
        f'run = "test -f {marker}"\ntier = "fast"\n'
    )
    root = tmp_path / "repo"
    config = _repo(root, body)
    marker.write_text("", encoding="utf-8")
    run_dir = root / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    run_id = sorted(p.name for p in run_dir.iterdir() if p.is_dir())[0]
    marker.unlink()
    assert _replay(root, config, run_id) == 1
    assert "DIFFERED" in capsys.readouterr().out


def test_the_replay_writes_its_own_manifest(tmp_path):
    """A replay is a run and leaves the same evidence a run does — otherwise the
    comparison it just made is the one thing it did not record."""
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    run_dir = tmp_path / ".ci-runs"
    _manifest(run_dir, "r1", [("a", "PASS"), ("b", "PASS")], tree=_tree(tmp_path))
    assert _replay(tmp_path, config, "r1") == 0
    directories = sorted(p.name for p in run_dir.iterdir() if p.is_dir())
    assert len(directories) == 2, directories
    new = run_dir / [d for d in directories if d != "r1"][0]
    data = json.loads((new / "manifest.json").read_text(encoding="utf-8"))
    assert [g["name"] for g in data["gates"]] == ["a", "b"]
    assert data["tree"] == _tree(tmp_path)


def test_replay_is_not_exempt_from_the_trust_check(tmp_path, capsys):
    """Replay executes the recorded gates, so it must pass through the
    acknowledgement that governs executing a repo's commands. A mode that runs
    code while exempting itself from the control written for running code is
    the control's own blind spot.

    A *fresh* run dir auto-acknowledges — the first run in one is the act of
    adopting the config — so the check only bites after the commands change.
    """
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    run_id = sorted(p.name for p in run_dir.iterdir() if p.is_dir())[0]
    # Same gate name, different command: an unread command is the thing the
    # check exists for, and a rename is not.
    config.write_text(GATES.format(a="false", b="true"), encoding="utf-8")
    code = main(
        [
            "--config",
            str(config),
            "--run-dir",
            str(run_dir),
            "--run-id",
            run_id,
            "--replay",
        ]
    )
    assert code == 2
    assert "re-run with --trust" in capsys.readouterr().err


# ── the timing comparison ───────────────────────────────────────────────────


def test_an_unreadable_recorded_duration_is_named_not_read_as_zero(tmp_path, capsys):
    """A manifest that records `"12s"` used to load as `0.0`, `_timing` bailed
    on `before < 0.5`, and a real ten-fold slowdown was reported as *no timing
    change at all*. A fabricated zero does not merely drop a finding — it
    manufactures the silence that hides one, and a replay exists precisely to
    notice that the same verdict now costs more.
    """
    config = _repo(tmp_path, GATES.format(a="true", b="true"))
    path = _manifest(tmp_path / ".ci-runs", "r1", [("a", "PASS"), ("b", "PASS")])
    body = json.loads(path.read_text(encoding="utf-8"))
    body["gates"][0]["seconds"] = "12s"
    path.write_text(json.dumps(body), encoding="utf-8")
    assert _replay(tmp_path, config, "r1") == 0
    out = capsys.readouterr().out
    assert "SAME" in out
    assert "no readable duration" in out, out
    assert "slower" not in out


def test_a_readable_recorded_duration_still_reports_the_slowdown(tmp_path):
    """The other side of the same bound: when the record *does* carry a
    duration, the comparison it was written for still fires. Pinning only the
    unreadable case would pass against a `_timing` that never compares."""
    from llocal_ci.replay import Recorded, _timing

    class Now:
        seconds = 120.0

    recorded = Recorded(
        run_id="r1",
        path=tmp_path,
        tree="",
        config_sha256="",
        started="",
        statuses={"a": "PASS"},
        seconds={"a": 12.0},
    )
    assert _timing(recorded, "a", Now()) == "same verdict, 10.0x slower (12.0s -> 120.0s)"

    class Barely:
        seconds = 12.5

    assert _timing(recorded, "a", Barely()) == ""
