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

from .live import Row, RunState, last_line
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

#: How many lines of a gate's log the expanded row shows. Enough to see a
#: traceback's tail without turning the frame into a scroll, and the frame is
#: rewritten in place on every tick, so a larger number would redraw the whole
#: terminal on every one of them.
_EXPANDED_LINES = 12

#: The keys the interactive view understands, as the bytes they arrive as in
#: cbreak mode. Named rather than inlined so the help line and the handler read
#: from one list.
_KEYS = {
    b"q": "quit",
    b" ": "pause",
    b"\r": "expand",
    b"\n": "expand",
    b"j": "down",
    b"k": "up",
    b"c": "cancel",
}

#: What the keys do, shown under the frame. On screen rather than only in
#: `--help`, because a control nobody knows about is a control nobody uses — and
#: the operator is looking at the view, not at the help.
_HELP = "  q quit view · space pause · enter log · j/k select · c cancel run"


class UiError(Exception):
    """The view cannot be drawn, with the reason named."""


def _elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m{rest:02d}s"


@dataclass
class Live:
    """A live per-gate view, drawn from the event stream on a clock.

    `stream` is where the frames are written; it must be a terminal. `gates` is
    the ordered `(name, command)` list, so the display order is the declaration
    order and does not shuffle as gates start.

    The state itself lives in a `RunState`, shared with every other renderer of
    the same events. This class owns only what is specific to a terminal: the
    frame, the control codes, and the redraw clock.
    """

    gates: list[tuple[str, str]]
    stream: TextIO = field(default_factory=lambda: sys.stderr)
    interval: float = INTERVAL
    clock: object = time.monotonic
    title: str = ""
    interactive: bool = False
    #: Where keystrokes are read from. Only consulted when `interactive`. Not a
    #: parameter in the ordinary sense: it is `sys.stdin`, and it is a field so a
    #: test can drive the view without a terminal.
    keys: TextIO = field(default_factory=lambda: sys.stdin)
    #: Set when the operator asks to stop the run. The CLI hands this to
    #: `run_gates`, which kills the gate in flight; the view does not stop the
    #: run itself, because a view that killed gates would be a view with
    #: authority over the thing it is watching.
    cancel: threading.Event = field(default_factory=threading.Event, init=False)

    _state: RunState = field(default=None, init=False)  # type: ignore[assignment]
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _reader: threading.Thread | None = field(default=None, init=False)
    _drawn: int = field(default=0, init=False)
    _closed: bool = field(default=False, init=False)
    _paused: bool = field(default=False, init=False)
    _selected: int = field(default=0, init=False)
    _expanded: bool = field(default=False, init=False)
    _saved_tty: object = field(default=None, init=False)
    _quit: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        if not _isatty(self.stream):
            raise UiError(
                "the live view needs a terminal, and this stream is not one. "
                "Its control codes are not output: redirected to a file they "
                "produce a log of cursor movements instead of a record. Drop "
                "`--ui` (the run already prints a line per gate), or redirect "
                "stdout and leave the view on the terminal."
            )
        if self.interactive and not _isatty(self.keys):
            # Refused rather than silently downgraded: the operator asked to
            # drive the view and would otherwise get a still frame with no
            # indication that their keys were going nowhere.
            raise UiError(
                "`--ui-interactive` needs a terminal on stdin to read keys from, "
                "and stdin is not one. Drop the flag for the plain live view, or "
                "run it with the terminal attached."
            )
        self._state = RunState(gates=self.gates, clock=self.clock)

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
        if self.interactive:
            self._enter_cbreak()
            self._reader = threading.Thread(
                target=self._read_keys, name="llocal-ci-keys", daemon=True
            )
            self._reader.start()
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
        self._restore_tty()
        self._erase()
        try:
            self.stream.write(_SHOW_CURSOR)
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def __enter__(self) -> Live:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ── terminal input ──────────────────────────────────────────────────────

    def _enter_cbreak(self) -> None:
        """Take the terminal out of line mode, saving the mode to restore.

        cbreak, not raw: raw disables the terminal's own signal generation, so
        Ctrl-C would arrive as a byte instead of a SIGINT and the operator would
        lose the interrupt that stops a run. cbreak leaves signals alone and only
        stops the terminal from buffering a line before handing it over, which is
        what makes a single keypress readable.

        Never fatal. A terminal that refuses to change mode (a stream that is not
        really a tty, a platform without `termios`) leaves the view drawing
        without keys, which is the plain `--ui` behaviour and is still useful.
        """
        try:
            import termios
            import tty

            fileno = self.keys.fileno()
            self._saved_tty = (fileno, termios.tcgetattr(fileno))
            tty.setcbreak(fileno)
        except Exception:  # noqa: BLE001 - any failure means "no keys", not "no view"
            self._saved_tty = None

    def _restore_tty(self) -> None:
        """Put the terminal back exactly as it was found.

        In `close`, which the CLI calls from a `finally`, and it never raises: a
        terminal left in cbreak mode is one the operator has to fix by hand, so
        this runs even when the run itself blew up — and a failure here must not
        replace the run's own exception.
        """
        if self._saved_tty is None:
            return
        fileno, attrs = self._saved_tty  # type: ignore[misc]
        self._saved_tty = None
        try:
            import termios

            termios.tcsetattr(fileno, termios.TCSADRAIN, attrs)
        except Exception:  # noqa: BLE001 - a dead terminal is the expected case
            pass

    def _read_keys(self) -> None:
        """Read one key at a time until the view closes or the operator quits.

        A daemon thread blocked in `read` on a terminal: it ends when the process
        does, and `close` does not join it, because a join here would block on a
        read that has no reason to return. The run's exit is the run's, not the
        reader's.
        """
        while not self._stop.is_set() and not self._quit:
            try:
                chunk = self.keys.read(1)
            except (OSError, ValueError):
                return
            if not chunk:
                # EOF: stdin was closed under us. Nothing to read from, and
                # spinning on it would burn a core for the rest of the run.
                return
            self._key(chunk.encode("utf-8", "ignore"))

    def _key(self, chunk: bytes) -> None:
        """Act on one keypress."""
        action = _KEYS.get(chunk)
        if action == "quit":
            # Quit the *view*, not the run: the run is what the operator asked
            # for, and a key that killed it would make reading the display a
            # decision with a side effect. `c` is the key that stops the run.
            self._quit = True
            self._stop.set()
        elif action == "pause":
            self._paused = not self._paused
        elif action == "expand":
            self._expanded = not self._expanded
        elif action == "down":
            self._move(1)
        elif action == "up":
            self._move(-1)
        elif action == "cancel":
            self.cancel.set()
        self._draw()

    def _move(self, step: int) -> None:
        """Move the selection, staying inside the gate list."""
        total = len(self._state.snapshot())
        if total:
            self._selected = max(0, min(total - 1, self._selected + step))

    # ── the event sink ──────────────────────────────────────────────────────

    def sink(self, event: dict) -> None:
        """Consume one runner event, then redraw.

        The reduction itself is `RunState.sink` — shared with every other
        renderer, so a view cannot drift from the others about what an event
        means. What is local to this class is the redraw: the terminal is
        repainted on arrival, and the clock keeps repainting it after.
        """
        self._state.sink(event)
        self._draw()

    # ── drawing ─────────────────────────────────────────────────────────────

    def _now(self) -> float:
        return self._state.now()

    def _tick(self) -> None:
        while not self._stop.wait(self.interval):
            # A paused view still redraws on the keys that change it — `_key`
            # draws directly — so pausing stops the clock, not the display. That
            # is the point: a counter the operator froze on purpose must stay
            # frozen while they read it.
            if not self._paused:
                self._draw()

    def lines(self, width: int) -> list[str]:
        """The frame as plain text, with no control codes.

        Separated from the drawing so a test can read what would be on screen
        without a terminal, and so the redraw path has exactly one renderer.
        """
        rows = self._state.snapshot()
        now = self._now()
        header = self.title
        body: list[str] = []
        for index, row in enumerate(rows):
            # The selection marker goes in only when the operator can move it.
            # A caret in a view that ignores `j`/`k` would advertise a control
            # that does not exist.
            marker = "› " if (self.interactive and index == self._selected) else "  "
            body.append(marker + self._line(row, now, width - len(marker)))
            if self._expanded and index == self._selected:
                body.extend(self._detail_lines(row, width))
        footer = self._footer(rows)
        out = []
        if header:
            out.append(header[:width])
        out.extend(body)
        out.append(footer[:width])
        if self.interactive:
            out.append(_HELP[:width])
        return out

    def _detail_lines(self, row: Row, width: int) -> list[str]:
        """The selected gate's log tail, indented under its row.

        The tail is already redacted — `runner.redact_log` runs before the event
        is emitted — so showing more of it than the one-line row does not widen
        what reaches the screen. Only shown for the selected row: a frame that
        expanded every failure would be a scroll rather than a view.
        """
        text = row.tail or row.detail
        if not text:
            return ["      (no output recorded)"]
        lines = [line for line in text.splitlines() if line.strip()]
        shown = lines[-_EXPANDED_LINES:]
        return [f"      {line[: max(0, width - 6)]}" for line in shown]

    def _line(self, row: Row, now: float, width: int) -> str:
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
        # The row shows one line, so a failure with no explicit detail falls back
        # to the last line of its log — the one that usually names the failure,
        # where the first is a banner. `redact_log` has already run upstream, so
        # this never widens what reaches the screen. The state keeps the whole
        # tail; collapsing it is this renderer's decision, not the reducer's.
        detail = (
            row.detail or last_line(row.tail) or (row.command if row.status == "running" else "")
        )
        room = width - len(prefix) - 2
        if room > 0 and detail:
            detail = detail.replace("\n", " ")
            if len(detail) > room:
                detail = detail[: max(0, room - 1)] + "…"
            return f"{prefix}  {detail}"
        return prefix.rstrip()

    def _footer(self, rows: list[Row]) -> str:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.status.upper()] = counts.get(row.status.upper(), 0) + 1
        # The finished count comes from the state, not from a second copy of the
        # rule here: the reducer's `done` and this footer disagreeing about
        # whether a run is over is precisely the defect that put a cached gate
        # in the unfinished bucket and printed `0/1 done` on a finished run.
        done, total = self._state.done()
        parts = [f"{done}/{total} done"]
        if self._paused:
            parts.append("PAUSED")
        for status in ("PASS", "FAIL", "CANCELLED", "FLAKY", "UNSTABLE", "CACHED", "SKIP"):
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
