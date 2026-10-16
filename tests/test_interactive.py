"""The interactive live view: keys, the cancel they set, and what cancel costs.

The design rules under test, each a way an interactive view goes wrong:

* a view that reads the terminal must not leave the terminal in cbreak mode, or
  the operator has to fix their shell by hand after every run;
* `q` quits the *view*, not the run — reading a display must not be a decision
  with a side effect — while `c` is the key that stops the run;
* the keys do nothing unless the flag was given, so a caret and a help line
  never advertise a control that is not wired;
* a gate that reads stdin must still terminate when a view owns the terminal.

The last one is measured, not assumed. On this platform a gate whose stdin is
the terminal's tty blocks in `read` indefinitely: `Popen.wait(timeout=...)`
expires and the gate is killed, so a `read` in a gate is a gate that hangs for
its whole timeout and is then reported as a timeout failure. That is what
`gate_stdin=DEVNULL` prevents, and the test below pins it.
"""

from __future__ import annotations

import io
import subprocess
import threading

import pytest

from llocal_ci.runner import _attempt
from llocal_ci.ui import Live, UiError


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


class _Keys(io.StringIO):
    """A stdin that hands over one key at a time and then blocks."""

    def __init__(self, keys: bytes) -> None:
        super().__init__()
        self._keys = list(keys)
        self._index = 0
        self._gate = threading.Event()

    def isatty(self) -> bool:
        return True

    def read(self, size: int | None = -1) -> str:
        del size  # one key per call, whatever was asked for
        if self._index >= len(self._keys):
            self._gate.wait(5.0)
            return ""
        char = self._keys[self._index]
        self._index += 1
        return chr(char)

    def fileno(self) -> int:
        raise io.UnsupportedOperation("no fileno")


def _view(keys: bytes = b"", **kw) -> tuple[Live, _Tty]:
    stream = _Tty()
    view = Live(
        gates=[("a", "cmd a"), ("b", "cmd b")],
        stream=stream,
        keys=_Keys(keys),
        interactive=True,
        **kw,
    )
    return view, stream


def test_the_plain_view_advertises_no_keys():
    """No caret and no help line unless the flag was given: a control that is
    shown but not wired is worse than one that is absent."""
    view = Live(gates=[("a", "cmd a")], stream=_Tty())
    frame = "\n".join(view.lines(120))
    assert "quit view" not in frame
    assert "›" not in frame


def test_an_interactive_view_needs_a_terminal_on_stdin():
    """Refused, not silently downgraded: the operator asked to drive the view,
    and a still frame would not say their keys were going nowhere."""
    with pytest.raises(UiError) as caught:
        Live(gates=[("a", "cmd a")], stream=_Tty(), keys=io.StringIO(), interactive=True)
    assert "stdin" in str(caught.value)


def test_the_interactive_frame_shows_the_keys_and_a_selection():
    view, _ = _view()
    frame = view.lines(120)
    assert any("quit view" in line for line in frame)
    assert any(line.startswith("›") for line in frame), "the first row is selected"


def test_the_selection_moves_and_stops_at_the_ends():
    view, _ = _view()
    view._key(b"j")
    assert view._selected == 1
    view._key(b"j")
    assert view._selected == 1, "must not run off the end of the list"
    view._key(b"k")
    view._key(b"k")
    assert view._selected == 0, "must not go negative"


def test_space_pauses_the_clock_but_not_the_keys():
    """A counter the operator froze on purpose stays frozen while they read it,
    and the key that froze it still works."""
    view, _ = _view()
    view._key(b" ")
    assert view._paused
    assert "PAUSED" in view._footer(view._state.snapshot())
    view._key(b" ")
    assert not view._paused


def test_enter_expands_the_selected_gates_log():
    """The collapsed row already shows the tail's *last* line — that is what a
    terminal row is for. The expansion's job is the lines above it, which is
    where a traceback's cause sits."""
    view, _ = _view()
    view.sink(
        {
            "event": "fail",
            "gate": "a",
            "seconds": 1.0,
            "tail": "the cause is here\nnoise\nAssertionError: 1 != 2\n",
        }
    )
    before = "\n".join(view.lines(120))
    assert "AssertionError: 1 != 2" in before, "the row shows the last line"
    assert "the cause is here" not in before, "and not the rest of it"
    view._key(b"\r")
    after = "\n".join(view.lines(120))
    assert "the cause is here" in after, "the expanded row shows the whole tail"


def test_q_quits_the_view_and_does_not_cancel_the_run():
    """Reading the display must not be a decision with a side effect."""
    view, _ = _view()
    view._key(b"q")
    assert view._quit
    assert not view.cancel.is_set(), "q must not stop the run"


def test_c_cancels_the_run():
    view, _ = _view()
    view._key(b"c")
    assert view.cancel.is_set()


def test_an_unknown_key_changes_nothing():
    view, _ = _view()
    view._key(b"z")
    assert not view.cancel.is_set()
    assert not view._quit
    assert not view._paused


def test_a_gate_reading_stdin_blocks_without_the_redirect(tmp_path):
    """The hazard the redirect exists for, measured rather than assumed.

    With stdin inherited and the terminal owned by a view, a gate that reads
    blocks until its own timeout kills it — so a `read` in a gate is a gate that
    hangs for its whole bound and is then reported as a timeout. This test is
    the *control*: it shows the failure the fix prevents, and it fails if the
    platform ever stops behaving this way.
    """
    import os

    master, slave = os.openpty()
    log = tmp_path / "a.log"
    try:
        returncode, timed_out, cancelled = _attempt(
            "read x", {}, _project(tmp_path), log, timeout=1.0, gate_stdin=slave
        )
    finally:
        os.close(master)
        os.close(slave)
    assert timed_out, "a tty stdin should have made this gate block until its timeout"
    assert not cancelled


def test_a_gate_reading_stdin_terminates_with_the_redirect(tmp_path):
    """The fix. A gate that reads from a terminal must not hang the run."""
    import os

    master, slave = os.openpty()
    log = tmp_path / "a.log"
    try:
        returncode, timed_out, cancelled = _attempt(
            "read x; echo survived",
            {},
            _project(tmp_path),
            log,
            timeout=10.0,
            gate_stdin=subprocess.DEVNULL,
        )
    finally:
        os.close(master)
        os.close(slave)
    assert not timed_out, "with stdin on /dev/null the gate must not hang"
    assert not cancelled
    assert "survived" in log.read_text()


def test_a_cancel_kills_the_gate_and_says_so(tmp_path):
    """`c` must actually stop the gate, not merely mark the event."""
    cancel = threading.Event()
    log = tmp_path / "a.log"
    timer = threading.Timer(0.3, cancel.set)
    timer.start()
    try:
        returncode, timed_out, cancelled = _attempt(
            "sleep 30", {}, _project(tmp_path), log, timeout=30.0, cancel=cancel
        )
    finally:
        timer.cancel()
    assert cancelled, "the cancel event was set and the wait did not notice"
    assert not timed_out, "a cancel is not a timeout — the operator's next move differs"
    assert returncode == -9


def _project(tmp_path):
    """A `Project`-shaped object with only what `_attempt` reads: `source`."""
    from llocal_ci.config import Project

    (tmp_path / "thing.txt").write_text("x")
    return Project(project="t", source=tmp_path / "thing.txt", gates=())
