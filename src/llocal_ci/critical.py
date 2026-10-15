"""Which gate determined the run's duration, and what changing it would buy.

A duration alone cannot answer this. Three gates of 10s are 30s serially and 10s
in parallel, and every per-gate duration is identical in both cases — so tuning
by "slowest gate" optimises the wrong thing whenever the answer is the
*schedule* rather than the gate. What separates them is the interval each gate
occupied, which is why the runner records a start offset alongside the duration.

Two numbers come out, and they answer different questions:

* **The critical path** — the longest dependency chain by wall-clock, which is
  the floor a perfect scheduler could reach. It is computed over the *observed*
  intervals, not over a model of them: a gate that was slow because it queued
  behind a resource lease is on the path for a reason a duration-only analysis
  would miss.
* **The unattributed time** — the run's wall clock minus the union of the
  intervals. Time inside no gate is time the runner spent, and a report that
  omits it attributes the runner's own overhead to the gates.
"""

from __future__ import annotations

from dataclasses import dataclass

from .runner import Result


@dataclass(frozen=True)
class Report:
    """The timing shape of one run."""

    wall: float
    #: Time covered by at least one running gate — the union of the intervals.
    busy: float
    #: The sum of gate durations: what a sequential run would have cost. Not the
    #: union. Conflating the two made the speedup below read 1.0x for every run,
    #: including a three-way parallel one, because the union *is* the wall clock
    #: whenever the machine is saturated.
    serial: float
    #: Gates on the longest chain, in the order they ran.
    path: tuple[str, ...]
    path_seconds: float
    #: Gates that ran concurrently with at least one other.
    overlapped: tuple[str, ...]

    @property
    def speedup(self) -> float:
        """How much concurrency bought, against the same gates run serially."""
        return self.serial / self.wall if self.wall else 1.0

    @property
    def unattributed(self) -> float:
        return max(0.0, self.wall - self.busy)


def _union(intervals: list[tuple[float, float]]) -> float:
    """Total time covered by at least one interval. O(n log n) in the sort."""
    if not intervals:
        return 0.0
    ordered = sorted(intervals)
    total = 0.0
    start, end = ordered[0]
    for lo, hi in ordered[1:]:
        if lo > end:
            total += end - start
            start, end = lo, hi
        else:
            end = max(end, hi)
    return total + (end - start)


def _longest_chain(results: list[Result]) -> tuple[str, ...]:
    """The longest chain of gates that did not overlap, by wall-clock.

    A greedy walk over start order: each gate extends the chain if it started at
    or after the previous one ended. It is exact when gates run in waves (the
    scheduler's shape) and a good lower bound otherwise, which is the honest
    claim — an approximation stated as exact is worse than a bound stated as
    one.
    """
    timed = sorted(results, key=lambda r: (r.start_offset, r.name))
    chain: list[Result] = []
    for result in timed:
        # A cached result carries the *earlier* run's duration with a
        # `start_offset` of 0.0, so it is not an interval this run observed —
        # and admitting it made every cached gate trivially overlap every other
        # and appear on the critical path of a run that did no work at all.
        if result.seconds <= 0 or result.status == "CACHED":
            continue
        if not chain or result.start_offset >= chain[-1].start_offset + chain[-1].seconds:
            chain.append(result)
        elif result.seconds > chain[-1].seconds:
            chain[-1] = result  # same slot, a longer occupant
    return tuple(r.name for r in chain)


def analyze(results: list[Result], wall: float) -> Report:
    """The timing report for one run's results."""
    timed = [r for r in results if r.seconds > 0 and r.status != "CACHED"]
    intervals = [(r.start_offset, r.start_offset + r.seconds) for r in timed]
    busy = _union(intervals)

    overlapped = []
    for result in timed:
        lo, hi = result.start_offset, result.start_offset + result.seconds
        if any(
            other is not result
            and other.start_offset < hi
            and lo < other.start_offset + other.seconds
            for other in timed
        ):
            overlapped.append(result.name)

    chain = _longest_chain(timed)
    by_name = {r.name: r for r in timed}
    path_seconds = sum(by_name[n].seconds for n in chain if n in by_name)

    return Report(
        wall=wall,
        busy=busy,
        serial=sum(r.seconds for r in timed),
        path=chain,
        path_seconds=path_seconds,
        overlapped=tuple(sorted(overlapped)),
    )


def render(report: Report) -> str:
    """The printable form. Empty when there is nothing worth saying."""
    lines: list[str] = []
    if report.serial <= 0:
        return ""
    if len(report.overlapped) >= 2:
        lines.append(
            f"  {report.serial:.1f}s of gate time in {report.wall:.1f}s wall "
            f"({report.speedup:.1f}x, {len(report.overlapped)} gates overlapped)"
        )
    if report.path:
        lines.append(f"  critical path: {' -> '.join(report.path)} ({report.path_seconds:.1f}s)")
    if report.unattributed > 0.5:
        # Named, because time inside no gate is the runner's own cost and a
        # report that omits it attributes overhead to the gates.
        lines.append(f"  unattributed: {report.unattributed:.1f}s outside any gate")
    return "\n".join(lines)
