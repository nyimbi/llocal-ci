"""`--watch`: re-run the selection when the tree changes.

The watcher is a poller with a debounce, and a parent of full runs — not a
second runner. Each cycle is an ordinary `llocal-ci` invocation with the same
flags, so trust, guards, selection, the cache, and the manifest are exactly
the ones the tool already defines, and a cycle cannot drift from a manual run.

What the watcher adds is only the question "did the tree move", asked by
snapshotting `(relpath, mtime_ns, size)` over the repository, and "is the move
settled", answered by a second scan one interval later.

Two stop conditions, both honest:
* the user stops it (SIGINT): "watch stopped", exit 0 — the run in flight is
  terminated, because a partial run is not a verdict;
* the child exits 2: an invocation or config problem, which includes the plan's
  "config changed; restart watch after review". A tree failure (1) or an empty
  selection (3) is *not* a stop: those are facts about the tree the watch
  exists to re-measure.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

#: Directories the snapshot never walks into, on top of the tool's own scratch
#: excludes and the project's `copy_excludes`: the git directory (every commit
#: touches it, and a commit is not a change to measure), and the run directory
#: (every cycle writes to it, so including it would make the watcher see its
#: own output and re-run forever).
FIXED_EXCLUDES = frozenset({".git"})


def build_excludes(
    *,
    scratch: tuple[str, ...],
    copy_excludes: tuple[str, ...] = (),
    run_dir_name: str = ".ci-runs",
) -> frozenset[str]:
    """Everything the snapshot must not count: git, the run dir, and the
    directories no gate reads by declaration."""

    return FIXED_EXCLUDES | set(scratch) | set(copy_excludes) | {run_dir_name}


def snapshot(root: Path, excludes: frozenset[str]) -> dict[str, tuple[int, int]]:
    """`(relpath, mtime_ns, size)` for every file under `root`, POSIX-style.

    A file that cannot be stat'd is skipped rather than guessed at: a watcher
    that reports a change it cannot see is a watcher that cries wolf, and one
    that misses a change it cannot stat is the safer failure — the next stable
    change will trip it.
    """
    out: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        # Prune excluded directories in place, at every level: the exclude list
        # is directory *names*, which is also how `copy_excludes` and the
        # scratch excludes are spelled.
        dirnames[:] = [d for d in dirnames if d not in excludes]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                st = path.stat()
            except OSError:
                continue
            rel = (rel_dir / name).as_posix()
            out[rel] = (st.st_mtime_ns, st.st_size)
    return out


def has_changed(before: dict, after: dict) -> bool:
    """Whether two snapshots differ: a change, an addition, or a deletion."""
    return before != after


def _config_hash(path: Path | None) -> str:
    """The config's content hash, or "" when no config path is watched.

    Used only to detect that the operator changed what the gates *are* while a
    watch loop is running. A changed config is not "a new tree state to
    measure" — it may change the commands, and re-running commands the
    operator has not reviewed is exactly what the trust boundary exists to
    prevent. So the watcher stops and asks for a restart.
    """
    if path is None or not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def watch(
    argv: list[str],
    root: Path,
    *,
    interval: float = 1.0,
    excludes: frozenset[str],
    config: Path | None = None,
    runner=None,
    sleeper=time.sleep,
) -> int:
    """Run `argv` now, then again on every settled tree change.

    `runner` and `sleeper` are injectable so the loop is testable without a
    wall clock or a subprocess; production passes the real ones.
    """
    runner = runner or _run_child
    stop = {"flag": False}
    config_hash = _config_hash(config)

    def _sigint(_signum, _frame):
        stop["flag"] = True

    previous_handler = signal.signal(signal.SIGINT, _sigint)
    try:
        code = runner(argv)
        if code == 2:
            # An invocation or config problem, including a config change: the
            # plan's answer is to stop and make the operator review, not to
            # keep re-running a command the tool now refuses.
            return code
        while not stop["flag"]:
            ran_on = snapshot(root, excludes)
            moved = False
            # Poll until something moves, then debounce: two consecutive scans
            # must agree, or the change is still in flight (an editor writing a
            # file in chunks, a build directory filling) and running now would
            # measure half of it.
            #
            # `moved` is not decoration. The first version reset its reference
            # scan whenever a change was seen still moving, so a change that was
            # in flight on one scan and settled on the next was forgotten and
            # the watcher waited for yet another edit - the debounce swallowed
            # exactly the change it was debouncing. The flag keeps the fact
            # that something moved while the reference scan catches up.
            while not stop["flag"]:
                sleeper(interval)
                seen = snapshot(root, excludes)
                if has_changed(ran_on, seen):
                    ran_on = seen
                    moved = True
                    continue
                if not moved:
                    continue  # stable, and nothing changed since the last run
                break  # stable, and it moved: a settled change
            if stop["flag"]:
                break
            if config is not None and _config_hash(config) != config_hash:
                print(
                    "config changed; restart watch after review.",
                    file=sys.stderr,
                )
                return 2
            code = runner(argv)
            if code == 2:
                return code
        print("watch stopped")
        return 0
    finally:
        signal.signal(signal.SIGINT, previous_handler)


def _run_child(argv: list[str]) -> int:
    """One full `llocal-ci` invocation, in this process's own right.

    A subprocess rather than an in-process call: the child parses its own
    flags, applies trust and guards, runs the gates, writes the manifest, and
    exits with the tool's contract — the cycle is then indistinguishable from
    the manual run, which is the property that matters.
    """
    return subprocess.run([sys.executable, "-m", "llocal_ci.cli", *argv], check=False).returncode


def strip_watch_flags(argv: list[str]) -> list[str]:
    """The child's argv: the operator's flags minus the watch loop's own.

    `--watch` and `--interval` (with its value) belong to the watcher; the
    child must run the gates the operator asked for, not start a second loop.
    """
    out: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        if arg == "--watch":
            continue
        if arg == "--interval":
            skip_next = True
            continue
        if arg.startswith("--interval="):
            continue
        out.append(arg)
    return out
