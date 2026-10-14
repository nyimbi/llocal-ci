"""Content-addressed logs: identical output is stored once, the path stays.

A run keeps every gate's output forever, and that is deliberate — the recorded
incident is a re-run destroying the evidence of the failure it was run to
inspect. The cost is that a 40-gate suite run fifty times a day accumulates two
thousand files, and almost all of them are the same few: a passing gate that
prints nothing, a `ruff check` that prints `All checks passed!`, a suite whose
output is identical on an unchanged tree.

So the content is stored once under a digest and every log with that content is
a hard link to it. The path a human reads does not change, so the report's log
reference still opens, and the disk holds one copy.

Three rules, each a way this goes wrong. The path stays: content-addressing that
rewrites the manifest to a blob path trades a readable log for a hash, and the
whole value of the log is that the failing gate's output is readable where the
report said it was. A hard link, not a symlink: a symlink into a store a cleanup
pass removes is a log that disappears. And a failure to link is not a failure to
log — across filesystems `os.link` raises, and the answer is to leave the file
exactly where it is, because a deduplication that can lose a log is worse than
the disk it saves.
"""

from __future__ import annotations

from pathlib import Path

from llocal_ci.blobs import BLOB_DIR, MIN_BYTES, address

BIG = "x" * (MIN_BYTES + 1)


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / ".ci-runs" / "20260101T000000-abc"
    run_dir.mkdir(parents=True)
    return run_dir


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


# ── what it saves ───────────────────────────────────────────────────────────


def test_identical_logs_share_one_copy(tmp_path):
    """The finding the module exists for: 40 gates run 50 times a day should not
    accumulate 2,000 copies of the same six lines."""
    run_dir = _run_dir(tmp_path)
    first = _write(run_dir / "a.log", BIG)
    second = _write(run_dir / "b.log", BIG)
    tally = address([first, second], run_dir)
    assert tally.unique == 1 and tally.shared == 1
    assert tally.bytes_saved == len(BIG.encode())
    assert first.stat().st_ino == second.stat().st_ino, "one inode, two names"


def test_different_logs_are_stored_separately(tmp_path):
    run_dir = _run_dir(tmp_path)
    first = _write(run_dir / "a.log", BIG)
    second = _write(run_dir / "b.log", BIG.replace("x", "y", 1))
    tally = address([first, second], run_dir)
    assert tally.unique == 2 and tally.shared == 0
    assert first.stat().st_ino != second.stat().st_ino


def test_the_saving_is_measured_not_claimed(tmp_path):
    run_dir = _run_dir(tmp_path)
    logs = [_write(run_dir / f"{n}.log", BIG) for n in "abc"]
    tally = address(logs, run_dir)
    assert "1 unique" in tally.describe() and "2 shared" in tally.describe()
    assert "KiB not stored twice" in tally.describe()


# ── the path survives ───────────────────────────────────────────────────────


def test_the_log_path_still_holds_the_content(tmp_path):
    """The whole value of the log is that the failing gate's output is readable
    at the path the report printed. Rewriting the manifest to a blob path
    trades that for a hash."""
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", BIG)
    address([log], run_dir)
    assert log.is_file() and log.read_text(encoding="utf-8") == BIG
    assert not log.is_symlink(), "a hard link, not a pointer into a store"


def test_the_blob_lives_under_the_run_directory(tmp_path):
    """So it is covered by the same `*` ignore rule and a run directory copied
    elsewhere still resolves."""
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", BIG)
    address([log], run_dir)
    blobs = list((run_dir / BLOB_DIR).iterdir())
    assert len(blobs) == 1
    assert blobs[0].read_text(encoding="utf-8") == BIG


def test_addressing_twice_does_not_move_anything(tmp_path):
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", BIG)
    address([log], run_dir)
    before = log.stat().st_ino
    tally = address([log], run_dir)
    assert log.stat().st_ino == before
    assert tally.shared == 1 and tally.unique == 0


def test_a_removed_store_leaves_the_log_readable(tmp_path):
    """A hard link *is* the content. A symlink into a store a cleanup pass
    removed is a log that disappears — and it would be the failing one."""
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", BIG)
    address([log], run_dir)
    import shutil

    shutil.rmtree(run_dir / BLOB_DIR)
    assert log.read_text(encoding="utf-8") == BIG


# ── the boundaries ──────────────────────────────────────────────────────────


def test_a_tiny_log_is_left_alone(tmp_path):
    """The directory entry for a link costs an inode and a name; linking a
    20-byte log saves nothing and makes the store harder to read."""
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", "ok\n")
    tally = address([log], run_dir)
    assert tally.addressed == 0 and tally.skipped == 1
    assert not (run_dir / BLOB_DIR).exists(), "no store for a log not worth linking"
    assert "no log was content-addressed" in tally.describe()


def test_a_missing_log_is_skipped_not_fatal(tmp_path):
    """A log that is already gone is not one to address, and the campaign must
    not die on it — the remaining logs are the evidence."""
    run_dir = _run_dir(tmp_path)
    present = _write(run_dir / "a.log", BIG)
    tally = address([run_dir / "gone.log", present], run_dir)
    assert tally.skipped == 1 and tally.unique == 1
    assert present.read_text(encoding="utf-8") == BIG


def test_an_unlinkable_log_keeps_its_content(tmp_path, monkeypatch):
    """Across filesystems `os.link` raises, and a deduplication that can lose a
    log is worse than the disk it saves."""
    run_dir = _run_dir(tmp_path)
    log = _write(run_dir / "a.log", BIG)
    import llocal_ci.blobs as module

    def refuse(*_a, **_k):
        raise OSError(18, "Cross-device link")

    monkeypatch.setattr(module.os, "link", refuse)
    tally = address([log], run_dir)
    assert tally.addressed == 0 and tally.skipped == 1
    assert log.is_file(), "the log is back where it was"
    assert log.read_text(encoding="utf-8") == BIG, "with its content"


def test_three_identical_logs_share_one_inode(tmp_path):
    run_dir = _run_dir(tmp_path)
    logs = [_write(run_dir / f"{n}.log", BIG) for n in "xyz"]
    address(logs, run_dir)
    inodes = {log.stat().st_ino for log in logs}
    assert len(inodes) == 1
    assert len(list((run_dir / BLOB_DIR).iterdir())) == 1


# ── the runner actually calls it ────────────────────────────────────────────


def _run(tmp_path: Path, body: str) -> int:
    import subprocess

    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r")])


def test_a_real_run_stores_identical_gate_output_once(tmp_path, capsys):
    """The wiring is the part that rots: the module can be correct and never
    called, which is a control that exists and is not applied."""
    body = (
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "echo %s"\ntier = "fast"\n'
        '[[gates]]\nname = "b"\nrun = "echo %s"\ntier = "fast"\n' % (BIG, BIG)
    )
    assert _run(tmp_path, body) == 0
    out = capsys.readouterr().out
    assert "1 unique, 1 shared" in out, out
    logs = sorted((tmp_path / "r").glob("**/*.log"))
    assert len(logs) == 2, [p.name for p in logs]
    assert len({p.stat().st_ino for p in logs}) == 1, "one inode behind two names"


def test_a_real_run_with_distinct_output_says_nothing(tmp_path, capsys):
    """The line is printed only when something was actually shared, so it does
    not become noise an operator learns to skip."""
    body = (
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "echo %s"\ntier = "fast"\n'
        '[[gates]]\nname = "b"\nrun = "echo %s"\ntier = "fast"\n' % (BIG, "y" * 600)
    )
    assert _run(tmp_path, body) == 0
    assert "content-addressed" not in capsys.readouterr().out


def test_a_failing_log_is_still_readable_after_addressing(tmp_path):
    """The log that matters most. Addressing must not cost the operator the
    output of the run they are about to read."""
    body = (
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "echo %s; exit 1"\ntier = "fast"\n'
        '[[gates]]\nname = "b"\nrun = "echo %s; exit 1"\ntier = "fast"\n' % (BIG, BIG)
    )
    assert _run(tmp_path, body) == 1
    logs = sorted((tmp_path / "r").glob("**/*.log"))
    assert logs and all(BIG in log.read_text(encoding="utf-8") for log in logs)
