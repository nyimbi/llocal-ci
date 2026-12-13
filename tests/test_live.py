"""The event stream reduced to gate state, once, for every renderer.

This reducer exists because the reduction was about to be written twice — once
for the terminal and once for a browser — and the two would have drifted. The
defect that motivated it is the proof: `runner._emit` has twelve call sites and
three of them omitted the `sink` argument, so a cached gate, an unmet
requirement and a retry never reached the live view at all. A second copy of
this logic is a second place for that to happen.

The properties under test, each one a way a live view goes wrong:

* a gate appears the moment the state is built, before any event — a subscriber
  that joins late (a browser opened mid-run, a cache hit that emits no `start`)
  must not omit gates, because the count is then wrong toward "success";
* an unknown event kind is ignored, not fatal — the runner may grow an event
  this reducer has not learned, and a view that crashed a run over its own
  display would be the tail wagging the dog;
* an event for a gate the state was not built with is recorded, not dropped, so
  the footer's count stays honest;
* a non-string tail contributes nothing rather than being stringified into a
  line of noise;
* the snapshot is a *copy*, so a renderer cannot format a row that the run's
  threads mutate underneath it;
* elapsed time is derived from a clock at read time, which is the entire reason
  the view is clock-driven — a hung gate emits `start` and then nothing.
"""

from __future__ import annotations

from llocal_ci.live import RunState, last_line


def _state(**kw) -> RunState:
    return RunState(gates=[("a", "cmd a"), ("b", "cmd b")], **kw)


def test_every_gate_is_present_before_any_event():
    """A late subscriber must see the whole run, not the part it watched.

    A gate seeded from events would be missing from the view until it started,
    and a gate that was served from cache never starts at all — so the footer
    would count a finished run as unfinished."""
    rows = _state().snapshot()
    assert [r.name for r in rows] == ["a", "b"]
    assert {r.status for r in rows} == {"pending"}


def test_a_cached_gate_is_not_pending():
    """The regression for the defect this module was extracted to prevent.

    Measured before the fix, a second run's sink received `[]` and the view
    showed the gate as pending forever."""
    state = _state()
    state.sink({"event": "cached", "gate": "a", "status": "PASS", "from": "2h ago"})
    row = {r.name: r for r in state.snapshot()}["a"]
    assert row.status == "CACHED"
    assert row.detail == "PASS", "a cache hit should say what it cached"


def test_a_start_records_the_command_and_the_bound():
    state = _state()
    state.sink({"event": "start", "gate": "a", "command": "pytest -q", "timeout": 30.0})
    row = {r.name: r for r in state.snapshot()}["a"]
    assert row.status == "running"
    assert row.command == "pytest -q"
    assert row.timeout == 30.0
    assert row.started is not None


def test_elapsed_advances_with_the_clock_while_a_gate_runs():
    """A hung gate emits `start` and then nothing. If elapsed were accumulated
    from events it would freeze at zero and the hang would be invisible — which
    is the failure the whole view exists to catch."""
    now = [100.0]
    state = _state(clock=lambda: now[0])
    state.sink({"event": "start", "gate": "a"})
    row = {r.name: r for r in state.snapshot()}["a"]
    assert state.elapsed(row) == 0.0
    now[0] = 112.5
    assert state.elapsed(row) == 12.5, "the number must move with no further events"


def test_a_finished_gate_reports_its_own_seconds_not_the_clock():
    now = [100.0]
    state = _state(clock=lambda: now[0])
    state.sink({"event": "start", "gate": "a"})
    state.sink({"event": "pass", "gate": "a", "seconds": 3.5})
    now[0] = 500.0
    row = {r.name: r for r in state.snapshot()}["a"]
    assert row.status == "PASS"
    assert state.elapsed(row) == 3.5, "a finished gate's time is fixed, not still running"


def test_an_unknown_event_kind_is_ignored_rather_than_fatal():
    state = _state()
    state.sink({"event": "teleported", "gate": "a"})
    assert {r.name: r.status for r in state.snapshot()}["a"] == "pending"


def test_an_event_for_an_unknown_gate_is_recorded_not_dropped():
    """Dropping it would make the footer's total disagree with the run's."""
    state = _state()
    state.sink({"event": "pass", "gate": "surprise", "seconds": 1.0})
    assert [r.name for r in state.snapshot()] == ["a", "b", "surprise"]


def test_a_non_string_tail_contributes_nothing():
    state = _state()
    state.sink({"event": "fail", "gate": "a", "seconds": 1.0, "tail": ["not", "text"]})
    row = {r.name: r for r in state.snapshot()}["a"]
    assert row.status == "FAIL"
    assert row.tail == ""


def test_the_row_keeps_the_whole_tail_and_not_only_its_last_line():
    """Collapsing the tail to one line is the terminal's decision, not the
    reducer's: a browser can show all of it, and a reducer that threw the rest
    away would make the JSON lossy exactly where a browser is better."""
    tail = "collected 12 items\n\nFAILED test_x.py::test_y - AssertionError: 1 != 2\n"
    state = _state()
    state.sink({"event": "fail", "gate": "a", "seconds": 1.0, "tail": tail})
    row = {r.name: r for r in state.snapshot()}["a"]
    assert row.tail == tail
    assert last_line(row.tail) == "FAILED test_x.py::test_y - AssertionError: 1 != 2"


def test_an_explicit_detail_wins_over_the_tail():
    state = _state()
    state.sink({"event": "fail", "gate": "a", "seconds": 1.0, "detail": "boom", "tail": "other\n"})
    assert {r.name: r for r in state.snapshot()}["a"].detail == "boom"


def test_the_snapshot_is_a_copy_not_the_live_row():
    """A renderer formats a row over several steps. Handing it the object the
    run's threads mutate gives it a status and an elapsed time from two
    different instants, rendered as one line."""
    state = _state()
    row = state.snapshot()[0]
    state.sink({"event": "pass", "gate": "a", "seconds": 9.0})
    assert row.status == "pending", "the earlier snapshot must not have moved"


def test_last_line_skips_blanks_and_tolerates_a_non_string():
    assert last_line("a\n\n   \nb\n") == "b"
    assert last_line("\n\n   \n") == ""
    assert last_line(None) == ""
    assert last_line(["not", "text"]) == ""


def test_a_document_is_derived_from_one_snapshot():
    """`done == total` must never sit beside a gate still marked pending.

    The counts and the rows used to come from separate snapshots, so a poller
    could read a document that said the run was over and one row that said it
    was not. A document is a claim about one instant.
    """
    state = _state()
    rows = iter(
        [
            state.snapshot(),  # pending gates
            [],  # a later instant: everything finished
        ]
    )
    calls: list[int] = []

    def snapshot():
        calls.append(1)
        return next(rows)

    state.snapshot = snapshot  # type: ignore[method-assign]
    document = state.as_dict()
    assert len(calls) == 1
    assert document["done"] < document["total"]
    assert all(g["status"].upper() in ("RUNNING", "PENDING") for g in document["gates"])
