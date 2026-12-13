"""The event stream reduced to gate state, once, for every view that renders it.

The runner emits nine kinds of event (`start`, `pass`, `fail`, `skip`, `cached`,
`flaky`, `unstable`, `retry`, and whatever it grows next), and every consumer of
them has to answer the same question: given what has arrived, what is each gate
doing right now. The terminal view answers it, a web view would answer it, and a
second implementation of that reduction is how the two drift — which is not
hypothetical here. `runner._emit` feeds the terminal view through a `sink`, and
three of its twelve call sites forgot to pass it, so a cached gate, an unmet
requirement and a retry never arrived at all. One reducer, in one place, is the
answer to that class of defect rather than to that instance of it.

Two properties the state has, both of which the views depend on:

**Seeded from the gate list, not from the events.** A gate appears the moment the
view is built, so a subscriber that joins late — a browser opened after the run
started, a cache hit that emits no `start` — still sees every gate. A reducer
that learned gates from events would silently omit them, and the count would be
wrong in the direction that reads as success.

**Clock-injectable.** The elapsed time shown for a running gate is derived from a
clock at render time, not accumulated from events, because a gate that hangs
emits `start` and then nothing. That is the failure the whole live-view idea
exists to make visible, and it is why `clock` is a parameter rather than a call
to `time.monotonic` inside the reducer.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field


@dataclass
class Row:
    """One gate's live state. Mutated by the run's threads, read by a renderer."""

    name: str
    command: str
    status: str = "pending"
    started: float | None = None
    seconds: float = 0.0
    detail: str = ""
    tail: str = ""
    timeout: float | None = None


def last_line(tail: object) -> str:
    """The last non-blank line of a log tail, or `""` if it is not a string.

    A failing gate's detail is its own last word, and a tail is arbitrary bytes
    from a failing suite. A non-string is not a tail, so it contributes nothing
    rather than being stringified into a line of noise.
    """
    if isinstance(tail, str):
        for line in reversed(tail.splitlines()):
            if line.strip():
                return line.strip()
    return ""


@dataclass
class RunState:
    """Every gate's state, reduced from the runner's events.

    Thread-safe: `sink` is called from the run's worker threads (`jobs > 1` means
    a pool) while a renderer reads `snapshot` from its own. The lock guards the
    rows and the order; a renderer that took a copy without it would iterate a
    dict another thread is inserting into.
    """

    gates: list[tuple[str, str]] = field(default_factory=list)
    clock: object = time.monotonic

    _rows: dict[str, Row] = field(default_factory=dict, init=False)
    _order: list[str] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        self._order = [name for name, _ in self.gates]
        self._rows = {name: Row(name=name, command=command) for name, command in self.gates}

    def now(self) -> float:
        return float(self.clock())  # type: ignore[operator]

    def sink(self, event: dict) -> None:
        """Reduce one runner event. The runner calls this instead of printing.

        Unknown event kinds are ignored rather than refused: the runner may grow
        an event this reducer does not know, and a live view that crashed a run
        for that reason would be the tail wagging the dog. The gate's state
        simply does not change.
        """
        kind = str(event.get("event") or "")
        name = str(event.get("gate") or "")
        with self._lock:
            row = self._rows.get(name)
            if row is None:
                # An event for a gate this reducer was not built with. Recorded
                # rather than dropped, so the count in the footer stays honest.
                row = Row(name=name, command="")
                self._rows[name] = row
                self._order.append(name)
            if kind == "start":
                row.status = "running"
                row.started = self.now()
                row.timeout = event.get("timeout")
                if event.get("command"):
                    row.command = str(event["command"])
            elif kind == "pass":
                row.status = "PASS"
                row.started = None
                row.seconds = float(event.get("seconds") or 0.0)
            elif kind == "fail":
                row.status = "FAIL"
                row.started = None
                row.seconds = float(event.get("seconds") or row.seconds)
                row.detail = str(event.get("detail") or "")
                tail = event.get("tail")
                # Kept as the tail, not collapsed to its last line: which line a
                # reader wants is a rendering decision, and a terminal wants the
                # last while a browser can show the whole thing. A non-string is
                # not a tail and contributes nothing.
                row.tail = tail if isinstance(tail, str) else ""
            elif kind == "skip":
                row.status = "SKIP"
                row.detail = str(event.get("reason") or "")
            elif kind == "cached":
                row.status = "CACHED"
                row.started = None
                row.detail = str(event.get("status") or "")
            elif kind == "flaky":
                row.status = "FLAKY"
                row.started = None
                row.detail = f"attempt {event.get('attempts')}"
            elif kind == "unstable":
                row.status = "UNSTABLE"
                row.started = None
                row.seconds = float(event.get("seconds") or 0.0)
            elif kind == "cancelled":
                row.status = "CANCELLED"
                row.started = None
                row.seconds = float(event.get("seconds") or row.seconds)
                row.detail = "stopped"
                tail = event.get("tail")
                row.tail = tail if isinstance(tail, str) else ""
            elif kind == "retry":
                row.detail = str(event.get("detail") or "")

    def snapshot(self) -> list[Row]:
        """The rows in declaration order, as copies.

        Copies, not the live objects: a renderer formats a row over several
        steps, and handing it the object the run is mutating gives it a row that
        changes underneath — a status and an elapsed time from two different
        instants, rendered as one line.
        """
        with self._lock:
            return [
                Row(
                    name=row.name,
                    command=row.command,
                    status=row.status,
                    started=row.started,
                    seconds=row.seconds,
                    detail=row.detail,
                    tail=row.tail,
                    timeout=row.timeout,
                )
                for row in (self._rows[name] for name in self._order if name in self._rows)
            ]

    def elapsed(self, row: Row) -> float:
        """How long this gate has been running, or took if it has finished.

        Derived from the clock at call time rather than stored, so a hung gate's
        number keeps advancing with no further events.
        """
        if row.started is not None:
            return self.now() - row.started
        return row.seconds

    def done(self) -> tuple[int, int]:
        """`(finished, total)`. The same rule the footer counts by.

        A gate is finished when it is neither running nor pending. Kept here
        rather than in a renderer because a web view's progress bar and a
        terminal's footer must not disagree about whether a run is over — and
        the defect this module exists for is exactly that: the terminal view
        counted a cached gate as unfinished, so a finished run read `0/1 done`.
        """
        rows = self.snapshot()
        finished = sum(1 for r in rows if r.status.upper() not in ("RUNNING", "PENDING"))
        return finished, len(rows)

    @classmethod
    def from_manifest(cls, data: dict, clock: object = time.monotonic) -> RunState:
        """A finished run's state, from its manifest.

        The same `Row` shape a live run produces, so a view has one document to
        render whether the run is in flight or was recorded last week. Two shapes
        for "a run" is how a front end grows two code paths and then two bugs,
        and the two sources genuinely differ: a live run has events and no
        manifest — `write_manifest` runs only after the gates finish — while a
        recorded run has a manifest and no events left to reduce.

        `tail` is deliberately left empty. A manifest records a *path* to each
        gate's log, and reading every log here would make this document O(history)
        in bytes for a page that shows one line per gate; the log route reads the
        one that was asked for.
        """
        from .history import gate_rows

        state = cls(clock=clock)
        for entry in gate_rows(data):
            name = str(entry.get("name"))
            row = Row(
                name=name,
                command=str(entry.get("command") or ""),
                status=str(entry.get("status") or "pending"),
                seconds=float(entry.get("seconds") or 0.0),
                detail=str(entry.get("detail") or entry.get("reason") or ""),
                timeout=entry.get("timeout"),
            )
            state._rows[name] = row
            state._order.append(name)
        return state

    def as_dict(self) -> dict:
        """The state as a document, for a poller.

        `started` is not published: it is a raw `time.monotonic` value, which
        means nothing outside this process and would be read as a timestamp by
        anything that saw it. `elapsed` is what a reader wants and it is derived
        here, against this process's clock.

        One snapshot for the whole document. The first version built the gate
        rows from one snapshot and then read `done()` (two more snapshots) for
        the counts, so a poller could receive `done == total` beside a gate
        still marked pending - the run looks over and one row says it is not.
        A document is a claim about one instant, so it is derived from one.
        """
        rows = self.snapshot()
        finished = sum(1 for r in rows if r.status.upper() not in ("RUNNING", "PENDING"))
        return {
            "gates": [
                {
                    "name": row.name,
                    "command": row.command,
                    "status": row.status,
                    "seconds": round(self.elapsed(row), 3),
                    "detail": row.detail,
                    "timeout": row.timeout,
                }
                for row in rows
            ],
            "done": finished,
            "total": len(rows),
        }
