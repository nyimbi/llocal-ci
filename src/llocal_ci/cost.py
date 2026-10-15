"""What each gate costs, so a gate is removed on evidence rather than on impatience.

Every suite accumulates gates nobody chose. They were added for a reason that
was real at the time, and the only number anyone has about them is how long they
feel. Duration is the wrong number on its own: a two-minute gate holding the
`db` lease blocks every other database gate for those two minutes, while a
five-minute gate that holds nothing blocks nobody. Cost is duration *times* what
the gate monopolises while it runs, and the second factor is what a
duration-only view throws away.

The resource class carries a weight, declared in the config rather than guessed
here:

    [cost]
    weights = { db = 4.0, docker = 3.0, network = 1.0 }

A class with no declared weight is 1.0 and is *reported as unweighted* rather
than silently priced at one — a cost report that quietly assumes a database
lease is free is a report that recommends removing the wrong gate.

Four rules, each a way a cost report lies:

**A cached or skipped gate costs nothing.** It did not run, so it consumed no
time and no lease. Counting its recorded duration would make a gate look
expensive in proportion to how often it was *avoided*, which inverts the whole
question.

**Wall-clock, not CPU.** The resource a CI run contends for on a developer's
machine is the machine, and a suite that spends its time waiting on a database
is holding the lease just as much as one burning CPU.

**Per-commit as well as per-run.** "What does this gate cost us" is asked about
a period, and the answer over a period is the per-run cost times how often it
ran. A gate costing 30s on every commit and one costing 4 minutes on a nightly
tier are different propositions, and only the frequency distinguishes them.

**The total is reported beside the parts.** A gate that is 12% of the wall clock
sounds cheap until the number it is 12% *of* is printed next to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Project
from .history import EXECUTED, _manifests, gate_rows, seconds_of

#: The weight of a resource class the config does not price. Not zero: an
#: unpriced lease is still a lease, and pricing it at zero would recommend
#: removing exactly the gates that block the most.
DEFAULT_WEIGHT = 1.0


@dataclass(frozen=True)
class Cost:
    gate: str
    #: Weighted seconds. A **lower bound** whenever `unreadable` is non-zero:
    #: an unreadable duration is left out of the sum rather than added as zero.
    seconds: float
    runs: int
    resource: str = ""
    weight: float = DEFAULT_WEIGHT
    #: Whether the weight came from the config or from the default. Reported, so
    #: a reader can tell a priced lease from an assumed one.
    weighted: bool = False
    #: Runs of this gate whose recorded duration could not be read. Counted so
    #: the total can be labelled a floor instead of a measurement.
    unreadable: int = 0

    @property
    def total(self) -> float:
        """Weighted seconds: duration times what the gate monopolised."""
        return self.seconds * self.weight

    @property
    def per_run(self) -> float:
        return self.total / self.runs if self.runs else 0.0


@dataclass(frozen=True)
class Ledger:
    costs: list[Cost] = field(default_factory=list)
    wall_seconds: float = 0.0
    runs: int = 0

    @property
    def total(self) -> float:
        return sum(c.total for c in self.costs)

    def unmeasured(self) -> list[Cost]:
        """Gates with a run whose duration the manifest does not record."""
        return [c for c in self.costs if c.unreadable]

    def share(self, cost: Cost) -> float:
        """This gate's fraction of the weighted total, 0 when nothing measured."""
        total = self.total
        return cost.total / total if total else 0.0

    def unweighted(self) -> list[Cost]:
        """Gates holding an unpriced lease. Named, because the ranking of every
        gate below them depends on a weight nobody chose."""
        return [c for c in self.costs if c.resource and not c.weighted]


def _weights(project: Project) -> dict[str, float]:
    """Declared weights, from the config. A bad value is refused at load."""
    return dict(getattr(project, "cost_weights", {}) or {})


def _resource_class(resource: str) -> str:
    """The class part of a lease: `db:wakili_svc` is a `db` lease.

    The instance is what makes two gates conflict; the class is what makes the
    cost comparable. Pricing per instance would price `db:wakili_svc` and
    `db:other` differently for no reason a reader could defend.
    """
    return resource.split(":", 1)[0] if resource else ""


def measure(project: Project, run_dir: Path) -> Ledger:
    """Cost per gate over every recorded run.

    Reads the manifests, so it is a measurement of what happened rather than a
    model of what should. A gate that was skipped in every run costs nothing,
    which is the truth about it.
    """
    weights = _weights(project)
    declared = {gate.name: gate for gate in project.gates}
    seconds: dict[str, float] = {}
    runs: dict[str, int] = {}
    unreadable: dict[str, int] = {}
    manifests = _manifests(run_dir)
    for manifest in manifests:
        for entry in gate_rows(manifest):
            name = entry.get("name", "")
            if not name:
                continue
            # Only what actually ran. A cached result consumed no time and no
            # lease, and counting its duration makes a gate look expensive in
            # proportion to how often it was avoided — the question inverted.
            # `EXECUTED` rather than the four names spelled out: this set is the
            # same one `observed` and `clusters` read, and a status added to it
            # must not have to be added here too.
            if entry.get("status") not in EXECUTED:
                continue
            duration = seconds_of(entry)
            if duration is None:
                # Left out of the sum, not added as zero. A manifest whose
                # `seconds` is a string, or missing, is a duration nobody
                # measured; the old `or 0.0` priced it at zero, so a gate whose
                # every duration was unreadable ranked last at `0.0s` and the
                # recommendation read "remove the others". Counted, so the
                # total is reported as the floor it is.
                unreadable[name] = unreadable.get(name, 0) + 1
            else:
                seconds[name] = seconds.get(name, 0.0) + duration
            runs[name] = runs.get(name, 0) + 1

    costs: list[Cost] = []
    for name in runs:
        gate = declared.get(name)
        resource = gate.resource if gate else ""
        klass = _resource_class(resource)
        weight = weights.get(klass, DEFAULT_WEIGHT)
        costs.append(
            Cost(
                gate=name,
                seconds=seconds.get(name, 0.0),
                runs=runs[name],
                resource=resource,
                weight=weight,
                weighted=klass in weights,
                unreadable=unreadable.get(name, 0),
            )
        )
    costs.sort(key=lambda c: (-c.total, c.gate))
    # The wall clock is the sum of every observed gate duration, not the sum of
    # the run durations: a parallel run's wall clock is shorter than the work it
    # did, and a share computed against it would overstate every gate's part.
    return Ledger(costs=costs, wall_seconds=sum(seconds.values()), runs=len(manifests))


def _seconds(value: float) -> str:
    if value < 60:
        return f"{value:.1f}s"
    minutes, rest = divmod(value, 60)
    return f"{int(minutes)}m{rest:04.1f}s"


def report(ledger: Ledger) -> str:
    if not ledger.costs:
        return (
            "no cost to report: no recorded run has a gate that actually ran. "
            "A cached or skipped gate consumes nothing, which is not the same "
            "as costing nothing."
        )
    lines = [
        f"{'gate':24} {'total':>10} {'runs':>5} {'per run':>9} {'share':>7}  resource",
    ]
    for cost in ledger.costs:
        # A gate with an unreadable run prints its total with a `+` rather than a
        # bare number. Excluding the unmeasured runs from the sum is right, but
        # the row is what a reader scans and ranks by: `0.0s` beside a gate that
        # ran reads as a measurement of zero, which is the same substitution the
        # module refuses everywhere else. `+` says "at least this much".
        floor = "+" if cost.unreadable else " "
        marker = "" if cost.weighted or not cost.resource else " (unweighted)"
        lines.append(
            f"{cost.gate:24} {floor}{_seconds(cost.total):>9} {cost.runs:>5} "
            f"{_seconds(cost.per_run):>9} {ledger.share(cost) * 100:>6.1f}%  "
            f"{cost.resource or '—'}{marker}"
        )
    lines.append("")
    unmeasured = ledger.unmeasured()
    lines.append(
        f"{_seconds(ledger.total)} of weighted gate time over {ledger.runs} recorded "
        f"run(s); {_seconds(ledger.wall_seconds)} of it was gate duration"
        + (
            f". {sum(c.unreadable for c in unmeasured)} run(s) record no readable "
            "duration, so this total is a lower bound — not a measurement of what "
            "the suite cost."
            if unmeasured
            else "."
        )
    )
    if unmeasured:
        lines.append(
            f"{len(unmeasured)} gate(s) have a run whose duration the manifest does "
            "not record ("
            + ", ".join(sorted(c.gate for c in unmeasured))
            + "). They are excluded from the total rather than priced at zero, so "
            "their rank below every measured gate is not a comparison."
        )
    unpriced = ledger.unweighted()
    if unpriced:
        lines.append(
            f"{len(unpriced)} gate(s) hold a lease the config does not price "
            f"({', '.join(sorted({_resource_class(c.resource) for c in unpriced}))}), "
            "so they are weighted 1.0. Their rank below every priced lease is an "
            "assumption, not a measurement — declare `[cost] weights` to replace it."
        )
    return "\n".join(lines)
