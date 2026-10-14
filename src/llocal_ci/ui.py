"""A live view of a run, so a hung gate is visible while it hangs.

The run's output is already a stream of events (`--events`), and the terminal
already prints a line per transition. Both are *transition*-driven, which is
exactly wrong for the failure this exists to catch: a gate that hangs emits
`start` and then nothing, so a terminal showing "RUN integration" for eleven
minutes is indistinguishable from a terminal showing "RUN integration" for
eleven seconds. The operator's only signal that something is wrong is that the
run has not ended — which arrives at the same moment it would have arrived with
no output at all.

So this view is driven by a **clock**, not only by events. A daemon thread
redraws on an interval, and every running gate shows its elapsed time counting
up. A number that stops advancing, or one that has used most of the gate's own
`timeout`, is the signal, and it is on screen for the whole of the approach
rather than after it.

Three rules, each a way a live view goes wrong:

**It refuses a stream that is not a terminal.** The control codes it writes are
not output, and a run redirected to a file (`llocal-ci --ui > run.log`) would
get a log full of cursor movements and no readable record. That is a worse
artifact than the plain line-per-gate output, and it is silent — the operator
finds out when they read the file. `UiError` names the fix.

**It draws on stderr, never stdout.** stdout is the report: the summary, the
`--json` document, the event stream. A view that shared it would either corrupt
a machine-readable mode or be corrupted by one, and the two have different
audiences. Redirecting stdout to a log then still captures the record, while the
terminal gets the live view.

**The last frame is erased, not left behind.** The summary that follows is
authoritative and per-gate; leaving the transient frame above it prints every
result twice, and the second copy is the one with a stale elapsed time. The view
owns the screen only while the run owns the screen.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import TextIO

from .runner import SLOW_FRACTION

#: How often the clock-driven redraw happens. Fast enough that a stuck gate's
#: counter looks live, slow enough that the redraw is not itself the load.
INTERVAL = 0.1

#: Terminal control. Kept minimal and named, because a stray code here corrupts
#: a terminal in a way the operator cannot scroll out of.
_HIDE_CURSOR = "\x1b[?25l"
_SHOW_CURSOR = "\x1b[?25h"
_UP = "\x1b[{n}A"
_CLEAR_LINE = "\x1b[2K"

#: The column the gate's own command starts in, and the widest name shown before
#: it is elided. Fixed so the view does not reflow as gates start and finish.
_NAME_WIDTH = 24
_ELAPSED_WIDTH = 7
_STATUS_WIDTH = 8

#: The label for a gate that has used most of its own timeout. Shared with the
#: post-run summary's warning, so the live view and the summary make the same
#: claim about the same gate rather than two different ones.
_NEARLY = "NEARLY"


class UiError(Exception):
    """The view cannot be drawn, with the reason named."""


def _elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m{rest:02d}s"


def _last_line(tail: object) -> str:
    """The last non-blank line of a gate's log tail, or nothing.

    The row shows one line, so the whole tail cannot go on it. The last line is
    the one that usually names the failure — an assertion, an error, a traceback
    terminator — and it is more useful than the first, which for a test run is
    the banner. `redact_log` has already run upstream, so this never widens what
    reaches the screen.
    """
    if not isinstance(tail, str):
        return ""
    for line in reversed(tail.splitlines()):
        if line.strip():
            return line.strip()
    return ""


@dataclass
class _Row:
    """One gate's live state. Mutated by the run's threads, read by the ticker."""

    name: str
    command: str
    status: str = "pending"
    started: float | None = None
    seconds: float = 0.0
    detail: str = ""
    timeout: float | None = None


@dataclass
class Live:
    """A live per-gate view, drawn from the event stream on a clock.

    `stream` is where the frames are written; it must be a terminal. `gates` is
    the ordered `(name, command)` list, so the display order is the declaration
    order and does not shuffle as gates start.
    """

    gates: list[tuple[str, str]]
    stream: TextIO = field(default_factory=lambda: sys.stderr)
    interval: float = INTERVAL
    clock: object = time.monotonic
    title: str = ""

    _rows: dict[str, _Row] = field(default_factory=dict, init=False)
    _order: list[str] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _drawn: int = field(default=0, init=False)
    _closed: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        if not _isatty(self.stream):
            raise UiError(
                "the live view needs a terminal, and this stream is not one. "
                "Its control codes are not output: redirected to a file they "
                "produce a log of cursor movements instead of a record. Drop "
                "`--ui` (the run already prints a line per gate), or redirect "
                "stdout and leave the view on the terminal."
            )
        self._order = [name for name, _ in self.gates]
        self._rows = {name: _Row(name=name, command=command) for name, command in self.gates}

    # ── lifecycle ───────────────────────────────────────────────────────────

    def start(self) -> None:
        """Begin drawing. Safe to call before any event arrives."""
        if self._thread is not None:
            return
        try:
            self.stream.write(_HIDE_CURSOR)
            self.stream.flush()
        except (OSError, ValueError):
            # Already dead. The view is inert from here; `_draw` will keep
            # failing silently and the run is unaffected.
            self._closed = True
            return
        self._thread = threading.Thread(target=self._tick, name="llocal-ci-ui", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the clock, erase the frame, restore the cursor.

        Idempotent, and it never raises. The CLI calls it from a `finally`, and
        an exception here would *replace* the run's own — a run that failed for
        a real reason would report a broken pipe instead. A dead stream is the
        expected case (a closed pane), and the record on stdout still arrives.
        """
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._erase()
        try:
            self.stream.write(_SHOW_CURSOR)
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def __enter__(self) -> "Live":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ── the event sink ──────────────────────────────────────────────────────

    def sink(self, event: dict) -> None:
        """Consume one runner event. The runner calls this instead of printing.

        Unknown event kinds are ignored rather than refused: the runner may grow
        an event this view does not know, and a live view that crashed a run for
        that reason would be the tail wagging the dog. The gate's state simply
        does not change.
        """
        kind = str(event.get("event") or "")
        name = str(event.get("gate") or "")
        with self._lock:
            row = self._rows.get(name)
            if row is None:
                # An event for a gate this view was not built with. Recorded
                # rather than dropped, so the count in the footer stays honest.
                row = _Row(name=name, command="")
                self._rows[name] = row
                self._order.append(name)
            if kind == "start":
                row.status = "running"
                row.started = self._now()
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
                row.detail = str(event.get("detail") or _last_line(event.get("tail")))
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
            elif kind == "retry":
                row.detail = str(event.get("detail") or "")
        self._draw()

    # ── drawing ─────────────────────────────────────────────────────────────

    def _now(self) -> float:
        return float(self.clock())  # type: ignore[operator]

    def _tick(self) -> None:
        while not self._stop.wait(self.interval):
            self._draw()

    def lines(self, width: int) -> list[str]:
        """The frame as plain text, with no control codes.

        Separated from the drawing so a test can read what would be on screen
        without a terminal, and so the redraw path has exactly one renderer.
        """
        with self._lock:
            rows = [self._rows[name] for name in self._order if name in self._rows]
            now = self._now()
            header = self.title
            body = [self._line(row, now, width) for row in rows]
            footer = self._footer(rows)
        out = []
        if header:
            out.append(header[:width])
        out.extend(body)
        out.append(footer[:width])
        return out

    def _line(self, row: _Row, now: float, width: int) -> str:
        if row.started is not None:
            shown = now - row.started
        else:
            shown = row.seconds
        # A running gate that has used most of its own timeout is marked, because
        # this is the last moment the operator can act: the runner kills the
        # process group the instant the bound elapses, so a mark at 100% would
        # appear in the same frame as the kill and be a post-mortem. The
        # threshold is the runner's, shared, so the view and the post-run summary
        # do not disagree about what "close to the bound" means.
        nearly = (
            row.status == "running"
            and row.timeout is not None
            and shown > float(row.timeout) * SLOW_FRACTION
        )
        status = _NEARLY if nearly else row.status.upper()
        elapsed = _elapsed(shown)
        name = row.name
        if len(name) > _NAME_WIDTH:
            name = name[: _NAME_WIDTH - 1] + "…"
        prefix = f"  {status:<{_STATUS_WIDTH}} {elapsed:>{_ELAPSED_WIDTH}}  {name:<{_NAME_WIDTH}}"
        detail = row.detail or (row.command if row.status == "running" else "")
        room = width - len(prefix) - 2
        if room > 0 and detail:
            detail = detail.replace("\n", " ")
            if len(detail) > room:
                detail = detail[: max(0, room - 1)] + "…"
            return f"{prefix}  {detail}"
        return prefix.rstrip()

    def _footer(self, rows: list[_Row]) -> str:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.status.upper()] = counts.get(row.status.upper(), 0) + 1
        # A gate past `SLOW_FRACTION` of its timeout is still *running*, and is
        # counted as running here: the footer counts finished gates, and the
        # mark that it is nearly out of room belongs on the row, not in a bucket
        # that would read as a verdict.
        done = sum(v for k, v in counts.items() if k != "RUNNING" and k != "PENDING")
        parts = [f"{done}/{len(rows)} done"]
        for status in ("PASS", "FAIL", "FLAKY", "UNSTABLE", "CACHED", "SKIP"):
            if counts.get(status):
                parts.append(f"{counts[status]} {status.lower()}")
        return "  " + " · ".join(parts)

    def _draw(self) -> None:
        if self._closed:
            return
        width = _width(self.stream)
        lines = self.lines(width)
        try:
            out = []
            if self._drawn:
                out.append(_UP.format(n=self._drawn))
            for line in lines:
                out.append(_CLEAR_LINE + line + "\n")
            self.stream.write("".join(out))
            self.stream.flush()
        except (OSError, ValueError):
            # The terminal went away mid-run (a closed pane, a broken pipe). The
            # run must not die because its display did; the summary on stdout is
            # the record and it still arrives.
            self._closed = True
            return
        self._drawn = len(lines)

    def _erase(self) -> None:
        if not self._drawn:
            return
        try:
            self.stream.write(_UP.format(n=self._drawn))
            for _ in range(self._drawn):
                self.stream.write(_CLEAR_LINE + "\n")
            self.stream.write(_UP.format(n=self._drawn))
            self.stream.flush()
        except (OSError, ValueError):
            pass
        self._drawn = 0


def _isatty(stream: TextIO) -> bool:
    """Whether `stream` is a terminal, tolerating a stream that cannot say.

    A `StringIO` has no `isatty`, and neither does a stream a test replaced; the
    answer for those is "no", which is the safe direction — the view refuses
    rather than writing control codes somewhere that cannot interpret them.
    """
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def _width(_stream: TextIO) -> int:
    """The terminal's width, or a readable default.

    Read from the process's terminal rather than from `stream`, because
    `shutil.get_terminal_size` consults the standard streams; a view drawn on
    stderr wants the same width the terminal has either way, and a test that
    passes a `StringIO` still gets a usable number.
    """
    try:
        return shutil.get_terminal_size((100, 24)).columns
    except (OSError, ValueError):  # pragma: no cover - terminal size is total
        return 100
