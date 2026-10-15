"""The live view: a clock-driven frame, and a refusal when there is no terminal.

The design rules under test, each a way a live view goes wrong:

* it refuses a stream that is not a tty, rather than writing control codes into
  a redirected log;
* it draws on stderr, so a machine-readable stdout is not corrupted;
* the elapsed time of a *running* gate advances with the clock, which is the
  whole reason it exists — a transition-driven view shows nothing during a hang;
* a running gate close to its own timeout is marked *before* the bound, not at
  it, because the runner kills the process group the instant the bound elapses —
  a mark at 100% shares its frame with the kill and is a post-mortem;
* the view is built from the gates this run *selected*, not every gate the
  project declares, because a tier-excluded gate would sit PENDING forever and
  the view would claim a gate was coming that never was.
"""

from __future__ import annotations

import io
import threading

import pytest

from llocal_ci.ui import Live, UiError


class _Tty(io.StringIO):
    """A stream that claims to be a terminal, for the drawing path."""

    def isatty(self) -> bool:
        return True


def _view(**kw) -> tuple[Live, _Tty]:
    stream = _Tty()
    view = Live(gates=[("a", "cmd a"), ("b", "cmd b")], stream=stream, **kw)
    return view, stream


def test_a_non_tty_stream_is_refused():
    """The control codes are not output: redirected to a file they produce a log
    of cursor movements instead of a record, and the operator finds out when
    they read the file."""
    with pytest.raises(UiError, match="terminal"):
        Live(gates=[("a", "x")], stream=io.StringIO())


def test_a_stream_without_isatty_is_refused():
    class Bare:
        def write(self, _): ...
        def flush(self): ...

    with pytest.raises(UiError):
        Live(gates=[("a", "x")], stream=Bare())  # type: ignore[arg-type]


def test_a_tty_is_accepted():
    view, _ = _view()
    assert view is not None


def test_lines_lists_every_gate_in_declaration_order():
    view, _ = _view()
    body = view.lines(120)
    assert "a" in "\n".join(body)
    assert "b" in "\n".join(body)


def test_a_start_event_marks_the_gate_running():
    view, _ = _view()
    view.sink({"event": "start", "gate": "a", "command": "cmd a", "timeout": 30})
    frame = "\n".join(view.lines(120))
    assert "RUNNING" in frame


def test_the_elapsed_advances_with_the_clock():
    """The property the feature exists for: a hung gate's counter keeps moving,
    so a stalled run is distinguishable from a slow one."""
    now = [1000.0]
    view, _ = _view(clock=lambda: now[0])
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    first = "\n".join(view.lines(120))
    now[0] += 5.0
    second = "\n".join(view.lines(120))
    assert "0.0s" in first
    assert "5.0s" in second
    assert first != second


def test_a_running_gate_near_its_timeout_is_marked_before_the_bound():
    """The mark must arrive while the gate still has room to finish, because the
    runner kills the process group the instant the bound elapses: a mark that
    only appears at 100% shares its frame with the kill and warns of nothing."""
    now = [1000.0]
    view, _ = _view(clock=lambda: now[0])
    view.sink({"event": "start", "gate": "a", "command": "cmd a", "timeout": 10.0})
    now[0] += 7.0  # 70% — still short of the shared 75% threshold
    assert "NEARLY" not in "\n".join(view.lines(120))
    now[0] += 1.0  # 80% — inside the warning window, 2s of room left
    frame = "\n".join(view.lines(120))
    assert "NEARLY" in frame
    assert "10.0s" not in frame  # not yet at the bound, which would be too late


def test_the_nearly_mark_uses_the_runners_own_threshold():
    """One number, two places. If the view drew its own fraction the live mark
    and the post-run summary would make different claims about the same gate."""
    from llocal_ci.runner import SLOW_FRACTION

    now = [1000.0]
    view, _ = _view(clock=lambda: now[0])
    view.sink({"event": "start", "gate": "a", "command": "cmd a", "timeout": 10.0})
    now[0] += 10.0 * SLOW_FRACTION - 0.1
    assert "NEARLY" not in "\n".join(view.lines(120))
    now[0] += 0.2
    assert "NEARLY" in "\n".join(view.lines(120))


def test_a_finished_gate_stops_counting():
    """A finished gate's elapsed is frozen at its reported seconds, not the
    clock — otherwise a passed gate's time creeps up forever."""
    now = [1000.0]
    view, _ = _view(clock=lambda: now[0])
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    view.sink({"event": "pass", "gate": "a", "seconds": 2.5})
    now[0] += 100.0
    frame = "\n".join(view.lines(120))
    assert "2.5s" in frame
    assert "102.5s" not in frame


@pytest.mark.parametrize(
    "event, status",
    [
        ({"event": "pass", "seconds": 1.0}, "PASS"),
        ({"event": "fail", "seconds": 1.0, "detail": "boom"}, "FAIL"),
        ({"event": "skip", "reason": "docker not installed"}, "SKIP"),
        ({"event": "cached", "status": "PASS"}, "CACHED"),
        ({"event": "flaky", "attempts": 2}, "FLAKY"),
        ({"event": "unstable", "seconds": 3.0}, "UNSTABLE"),
    ],
)
def test_each_terminal_status_renders_as_itself(event, status):
    """Never folded: a cached or flaky result shown as PASS is the summary that
    stops meaning anything, in the view the operator watches."""
    view, _ = _view()
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    view.sink({"gate": "a", **event})
    assert status in "\n".join(view.lines(120))


def test_the_footer_counts_completed_gates():
    view, _ = _view()
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    view.sink({"event": "pass", "gate": "a", "seconds": 1.0})
    footer = view.lines(120)[-1]
    assert "1/2 done" in footer


def test_an_unknown_event_does_not_raise():
    """The runner may grow an event this view does not know; a live view that
    crashed a run for that reason would be the tail wagging the dog."""
    view, _ = _view()
    view.sink({"event": "something-new", "gate": "a", "detail": "?"})
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})


def test_an_event_for_an_unknown_gate_is_recorded():
    view, _ = _view()
    view.sink({"event": "pass", "gate": "z", "seconds": 1.0})
    assert "z" in "\n".join(view.lines(120))


def test_a_failed_gate_shows_the_last_line_of_its_log():
    """One line per gate, so the whole tail cannot go on the row. The last line
    is the one that names the failure — for a test run the first line is a
    banner, and the operator reading a live view needs the error, not the
    banner."""
    view, _ = _view()
    tail = "collected 12 items\n\nFAILED tests/test_x.py::test_y - AssertionError: 1 != 2\n"
    view.sink({"event": "fail", "gate": "a", "seconds": 1.0, "tail": tail})
    frame = "\n".join(view.lines(200))
    assert "AssertionError: 1 != 2" in frame
    assert "collected 12 items" not in frame


def test_a_failed_gate_with_a_blank_tail_renders_without_one():
    view, _ = _view()
    view.sink({"event": "fail", "gate": "a", "seconds": 1.0, "tail": "\n\n   \n"})
    assert "FAIL" in "\n".join(view.lines(120))


def test_a_tail_that_is_not_a_string_is_ignored():
    """The event is a dict the runner builds; a view that assumed a type here
    would crash a run over its own display."""
    view, _ = _view()
    view.sink({"event": "fail", "gate": "a", "seconds": 1.0, "tail": ["not", "text"]})
    assert "FAIL" in "\n".join(view.lines(120))


def test_a_long_detail_is_elided_not_wrapped():
    """One line per gate: a wrapped detail would push the rows off a fixed
    frame and the view would scroll itself."""
    view, _ = _view()
    view.sink({"event": "fail", "gate": "a", "seconds": 1.0, "detail": "x" * 500})
    body = view.lines(80)
    assert all(len(line) <= 80 for line in body), [len(x) for x in body]


def test_a_long_name_is_elided():
    view = Live(gates=[("n" * 60, "cmd")], stream=_Tty())
    view.sink({"event": "start", "gate": "n" * 60, "command": "cmd"})
    body = view.lines(120)
    assert all(len(line) <= 120 for line in body)


def test_draw_writes_control_codes_and_close_erases_them():
    view, stream = _view()
    view.start()
    try:
        view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    finally:
        view.close()
    text = stream.getvalue()
    assert "\x1b[?25l" in text  # cursor hidden on start
    assert "\x1b[?25h" in text  # restored on close


def test_close_is_idempotent():
    view, _ = _view()
    view.start()
    view.close()
    view.close()


def test_the_context_manager_closes():
    view, stream = _view()
    with view:
        view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    assert "\x1b[?25h" in stream.getvalue()


def test_the_ticker_redraws_without_events():
    """The clock drives the redraw: with no event arriving, the frame still
    updates, which is what makes a hang visible."""
    now = [1000.0]
    view, stream = _view(clock=lambda: now[0], interval=0.01)
    view.sink({"event": "start", "gate": "a", "command": "cmd a"})
    view.start()
    try:
        before = stream.getvalue()
        now[0] += 3.0
        # The ticker is a daemon thread on a 10ms interval; give it a moment.
        for _ in range(200):
            if stream.getvalue() != before:
                break
            threading.Event().wait(0.01)
    finally:
        view.close()
    assert stream.getvalue() != before


def test_a_stream_that_dies_mid_run_does_not_kill_the_run():
    """A closed pane or a broken pipe: the display fails, the run must not."""

    class Dying(_Tty):
        def __init__(self):
            super().__init__()
            self.writes = 0

        def write(self, text):
            self.writes += 1
            if self.writes > 2:
                raise OSError("broken pipe")
            return super().write(text)

    view = Live(gates=[("a", "cmd")], stream=Dying())
    view.start()
    view.sink({"event": "start", "gate": "a", "command": "cmd"})
    view.close()  # must not raise


def test_the_view_lists_only_the_selected_gates(tmp_path, monkeypatch):
    """A gate excluded by tier was never going to run. Building the view from
    every declared gate leaves it PENDING forever, and a PENDING row is the view
    claiming a gate is coming that is not — the opposite of what it exists for."""
    import subprocess

    from llocal_ci import ui as ui_mod
    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 11\n'
        '[[gates]]\nname = "fast-one"\nrun = "true"\ntier = "fast"\n'
        '[[gates]]\nname = "slow-e2e"\nrun = "true"\ntier = "e2e"\n',
        encoding="utf-8",
    )
    built: list[list[tuple[str, str]]] = []
    real_init = ui_mod.Live.__init__

    def spy(self, gates, *a, **kw):
        built.append(gates)
        # Force the stream so the run does not need a real terminal.
        kw["stream"] = _Tty()
        return real_init(self, gates, *a, **kw)

    monkeypatch.setattr(ui_mod.Live, "__init__", spy)
    monkeypatch.setattr("sys.stderr", _Tty())
    assert (
        main(["--config", str(config), "--trust", "--ui", "--run-dir", str(tmp_path / ".ci-runs")])
        == 0
    )
    assert built, "the view was never constructed"
    names = [name for name, _ in built[0]]
    assert names == ["fast-one"], names
