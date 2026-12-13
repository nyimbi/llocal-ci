"""`--watch`: the tree watcher's pieces, tested without a wall clock.

The loop is a parent of full runs; what it adds is the questions "did the tree
move" and "is the move settled". Both are pure functions here, and the loop
itself is tested with an injected runner and sleeper — a watcher whose only
test is a real subprocess would be a watcher nobody can pin.
"""

from __future__ import annotations

import time
from pathlib import Path

from llocal_ci.watch import (
    build_excludes,
    has_changed,
    snapshot,
    strip_watch_flags,
    watch,
)


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref\n", encoding="utf-8")
    (tmp_path / ".ci-runs").mkdir()
    (tmp_path / ".ci-runs" / "manifest.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("x\n", encoding="utf-8")
    return tmp_path


EXCLUDES = build_excludes(
    scratch=("node_modules", ".venv", ".next"), copy_excludes=("data",), run_dir_name=".ci-runs"
)


def test_snapshot_sees_files_and_prunes_excluded_dirs(tmp_path):
    root = _tree(tmp_path)
    snap = snapshot(root, EXCLUDES)
    assert "src/a.py" in snap
    # The git dir, the run dir, and scratch excludes are never counted.
    assert not any(name.startswith(".git") for name in snap)
    assert not any(name.startswith(".ci-runs") for name in snap)
    assert not any(name.startswith("node_modules") for name in snap)


def test_snapshot_counts_a_change_as_a_change(tmp_path):
    root = _tree(tmp_path)
    before = snapshot(root, EXCLUDES)
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    after = snapshot(root, EXCLUDES)
    assert has_changed(before, after)


def test_snapshot_counts_a_new_file_as_a_change(tmp_path):
    root = _tree(tmp_path)
    before = snapshot(root, EXCLUDES)
    (root / "src" / "b.py").write_text("y = 1\n", encoding="utf-8")
    assert has_changed(before, snapshot(root, EXCLUDES))


def test_snapshot_counts_a_deletion_as_a_change(tmp_path):
    root = _tree(tmp_path)
    before = snapshot(root, EXCLUDES)
    (root / "src" / "a.py").unlink()
    assert has_changed(before, snapshot(root, EXCLUDES))


def test_identical_snapshots_are_not_a_change(tmp_path):
    root = _tree(tmp_path)
    assert not has_changed(snapshot(root, EXCLUDES), snapshot(root, EXCLUDES))


def test_strip_watch_flags_removes_the_loop_and_keeps_the_run():
    argv = ["--watch", "--tier", "fast", "--interval", "2.5", "--changed", "--json"]
    assert strip_watch_flags(argv) == ["--tier", "fast", "--changed", "--json"]
    assert strip_watch_flags(["--interval=0.5", "--tier", "fast"]) == ["--tier", "fast"]


class _End(Exception):
    """Raised by a test runner to end the loop deterministically."""


def _mutate_soon(root: Path, delay: float = 0.3):
    """Change the tree from a background thread, after the watcher has taken
    its baseline. A mutation from the runner itself would land *before* the
    baseline snapshot and the loop would never see it — which is the exact
    failure this helper exists to avoid."""
    import threading

    def mutate():
        (root / "src" / "a.py").write_text("x = changed\n", encoding="utf-8")

    timer = threading.Timer(delay, mutate)
    timer.daemon = True
    timer.start()
    return timer


def test_the_loop_reruns_on_a_settled_change(tmp_path):
    """Cycle one runs, the tree moves, the debounce settles, cycle two runs.
    The tree is mutated from a background thread after the baseline; the
    runner raises `_End` on its second call, which ends the loop."""
    root = _tree(tmp_path)
    runs: list[list[str]] = []

    def runner(argv):
        runs.append(list(argv))
        if len(runs) == 1:
            _mutate_soon(root)
            return 0
        raise _End()

    try:
        watch(
            ["--tier", "fast"],
            root,
            interval=0.05,
            excludes=EXCLUDES,
            runner=runner,
            sleeper=time.sleep,
        )
    except _End:
        pass
    assert len(runs) == 2


def test_a_config_error_stops_the_watch(tmp_path):
    root = _tree(tmp_path)
    runs: list[list[str]] = []

    def runner(argv):
        runs.append(list(argv))
        return 2  # the child refused: config or invocation problem

    code = watch(["--tier", "fast"], root, interval=0.2, excludes=EXCLUDES, runner=runner)
    assert code == 2
    assert len(runs) == 1  # no polling loop after a refusal


def test_config_change_stops_watch_with_exit_2(tmp_path, capsys):
    """Plan: config change stops the watcher and asks for a restart (exit 2)."""
    root = _tree(tmp_path)
    cfg = root / "ci.toml"
    cfg.write_text("schema_version = 14\nproject='x'\n", encoding="utf-8")
    runs: list[list[str]] = []

    def runner(argv):
        runs.append(list(argv))
        if len(runs) == 1:
            import threading

            def mutate():
                (root / "src" / "a.py").write_text("changed\n", encoding="utf-8")
                cfg.write_text("schema_version = 14\nproject='changed'\n", encoding="utf-8")

            t = threading.Timer(0.3, mutate)
            t.daemon = True
            t.start()
            return 0
        return 0

    code = watch(
        ["--tier", "fast"],
        root,
        interval=0.05,
        excludes=EXCLUDES,
        config=cfg,
        runner=runner,
        sleeper=time.sleep,
    )
    assert code == 2
    assert len(runs) == 1
    err = capsys.readouterr().err
    assert "config changed; restart watch after review" in err


def test_a_tree_failure_keeps_the_watch_going(tmp_path):
    """Exit 1 is a fact about the tree the watch exists to re-measure, not a
    reason to stop: after a failing run the loop polls again, and a later
    change brings another cycle."""
    root = _tree(tmp_path)
    runs: list[list[str]] = []

    def runner(argv):
        runs.append(list(argv))
        if len(runs) == 1:
            _mutate_soon(root)
            return 1  # the tree is broken; keep watching
        raise _End()

    try:
        watch(
            ["--tier", "fast"],
            root,
            interval=0.05,
            excludes=EXCLUDES,
            runner=runner,
            sleeper=time.sleep,
        )
    except _End:
        pass
    assert len(runs) == 2


def test_snapshot_skips_an_entry_it_cannot_stat(tmp_path):
    """A dangling symlink is listed by the walk and cannot be stat'ed. It is
    skipped, not fatal: a watcher that crashes on one broken link watches
    nothing."""
    root = _tree(tmp_path)
    (root / "src" / "gone.py").symlink_to(root / "src" / "never-existed.py")
    snap = snapshot(root, EXCLUDES)
    assert "src/a.py" in snap
    assert "src/gone.py" not in snap


def test_config_hash_of_an_unreadable_file_is_empty(tmp_path):
    from llocal_ci.watch import _config_hash

    cfg = tmp_path / "ci.toml"
    cfg.write_text('project = "x"\n', encoding="utf-8")
    assert _config_hash(cfg)
    cfg.chmod(0o000)
    try:
        assert _config_hash(cfg) == ""
    finally:
        cfg.chmod(0o644)
    assert _config_hash(None) == ""
    assert _config_hash(tmp_path / "absent.toml") == ""


def test_the_debounce_waits_while_the_tree_is_still_moving(tmp_path):
    """A second scan one interval later that disagrees means the change is in
    flight; the loop must not run on half of it."""
    root = _tree(tmp_path)
    runs: list[list[str]] = []
    calls = {"n": 0}

    def sleeper(_interval):
        calls["n"] += 1
        if calls["n"] == 1:
            (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        elif calls["n"] == 2:
            (root / "src" / "a.py").write_text("x = 3\n", encoding="utf-8")

    def runner(argv):
        runs.append(list(argv))
        if len(runs) == 1:
            return 0
        raise _End()

    try:
        watch(
            ["--tier", "fast"],
            root,
            interval=0.01,
            excludes=EXCLUDES,
            runner=runner,
            sleeper=sleeper,
        )
    except _End:
        pass
    assert len(runs) == 2
    # Two scans that saw the tree still moving, then one that agreed.
    assert calls["n"] == 3


def test_ctrl_c_stops_cleanly(tmp_path, capsys):
    """SIGINT sets the stop flag; the loop exits 0 and says it stopped."""
    import os
    import signal

    root = _tree(tmp_path)
    runs: list[list[str]] = []

    def sleeper(_interval):
        os.kill(os.getpid(), signal.SIGINT)

    def runner(argv):
        runs.append(list(argv))
        return 0

    code = watch(
        ["--tier", "fast"],
        root,
        interval=0.01,
        excludes=EXCLUDES,
        runner=runner,
        sleeper=sleeper,
    )
    assert code == 0
    assert "watch stopped" in capsys.readouterr().out
    assert len(runs) == 1


def test_a_refusal_after_a_change_stops_the_watch(tmp_path):
    root = _tree(tmp_path)
    runs: list[list[str]] = []

    def runner(argv):
        runs.append(list(argv))
        if len(runs) == 1:
            _mutate_soon(root)
            return 0
        return 2  # refused on the second cycle

    code = watch(
        ["--tier", "fast"],
        root,
        interval=0.05,
        excludes=EXCLUDES,
        runner=runner,
        sleeper=time.sleep,
    )
    assert code == 2
    assert len(runs) == 2


def test_run_child_invokes_the_real_cli():
    from llocal_ci.watch import _run_child

    # `--schema` answers before any config is read and exits 0.
    assert _run_child(["--schema"]) == 0
