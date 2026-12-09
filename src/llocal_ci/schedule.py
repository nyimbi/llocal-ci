"""Order gates by dependency, then group the independent ones into waves.

Two things live here, and the second is the one that makes the first safe.

**Ordering.** A gate may declare `depends_on = ["db-prepare"]`. Without it,
ordering is positional — `db-prepare` runs first only because of where it sits
in the file — and inserting a gate in the wrong place silently reorders the run.
The graph is validated at load (`config.py`), so a cycle is a config error and
never a scheduler hang.

**Resource leases.** A gate may declare `resource = "db:wakili_svc"`. Two gates
holding the same lease never run concurrently. This is not a nicety bolted onto
parallelism; it is the condition under which parallelism is correct. The
recorded failure is a killed `ci.sh` leaving `pytest` running against the same
Postgres while a second run started, which surfaced as `DeadlockDetectedError`
in tables the change never touched. Nothing in a type system sees a database
deadlock — only a scheduler that knows the gates share a resource does.

Gates with no declared resource are treated as exclusive-by-default *only* when
they declare no `touches` either: a gate that touches the filesystem broadly is
one whose concurrency cannot be reasoned about. The conservative default is to
serialise; `--jobs` is an explicit opt-in to the opposite.
"""

from __future__ import annotations

from .config import Gate
from .registry import Decision


def with_dependencies(declared: tuple[Gate, ...], selected: tuple[Gate, ...]) -> tuple[Gate, ...]:
    """`selected` plus every gate it transitively `depends_on`, in declaration order.

    A dependency is a prerequisite, not a suggestion: a selection that omits
    it runs the dependent against state nobody prepared.
    """
    by_name = {g.name: g for g in declared}
    wanted = {g.name for g in selected}
    stack = list(wanted)
    while stack:
        for dep in by_name[stack.pop()].depends_on:
            if dep not in wanted:
                wanted.add(dep)
                stack.append(dep)
    return tuple(g for g in declared if g.name in wanted)


def with_dependents(declared: tuple[Gate, ...], selected: tuple[Gate, ...]) -> tuple[Gate, ...]:
    """Every gate that depends on a selected gate, transitively.

    Diff selection asks "what did this change touch"; affected propagation
    asks "what depends on what was touched". A gate whose prerequisite moved
    may well break even when its own inputs did not, and a selection that
    stops at the touched files reports the run clean over exactly that defect.

    The fixpoint preserves declaration order and introduces no duplicates; a
    cycle is cut at the revisit (the scheduler refuses cycles before any run,
    so the cut is unreachable in practice and deterministic if it is not).
    """
    wanted = {g.name for g in selected}
    changed = True
    while changed:
        changed = False
        for g in declared:
            if g.name in wanted:
                continue
            if any(dep in wanted for dep in g.depends_on):
                wanted.add(g.name)
                changed = True
    return tuple(g for g in declared if g.name in wanted)


def _waves(gates: list[Gate]) -> list[list[Gate]]:
    """Group gates into dependency waves, preserving declaration order.

    Every gate in a wave has all of its `depends_on` satisfied by earlier waves,
    so a wave can run concurrently and the waves run in sequence. Ordering
    within a wave follows the registry, which keeps a parallel run's *report*
    in the order the operator declared — the results list is stable even when
    the execution is not.
    """
    remaining = list(gates)
    # A dependency outside this set was skipped or not selected; the runner
    # reports the dependent as blocked, so for ordering it counts as settled.
    done: set[str] = {d for g in gates for d in g.depends_on} - {g.name for g in gates}
    waves: list[list[Gate]] = []
    while remaining:
        ready = [g for g in remaining if all(d in done for d in g.depends_on)]
        if not ready:  # a cycle; `config.load` refuses these, so this is unreachable
            raise RuntimeError("dependency cycle reached the scheduler")
        waves.append(ready)
        done.update(g.name for g in ready)
        remaining = [g for g in remaining if g.name not in done]
    return waves


def _split_by_resource(wave: list[Gate], max_width: int) -> list[list[Gate]]:
    """Pack one dependency wave into sub-waves that respect resource leases.

    The invariant is *at most one gate per lease per sub-wave*, and at most
    `max_width` gates in total. Two gates holding the same lease therefore never
    overlap; gates holding different leases, or none, share a sub-wave.

    The first version of this put every distinct lease in its own sub-wave,
    which serialised gates that had nothing in common — the opposite of the
    point. A lease partitions gates into conflict classes, and gates in
    *different* classes are exactly the ones that may run together.
    """
    sub: list[list[Gate]] = []
    used: list[set[str]] = []  # the leases each sub-wave has already spent
    for gate in wave:
        placed = False
        for index, group in enumerate(sub):
            if len(group) >= max_width:
                continue
            if gate.resource and gate.resource in used[index]:
                continue  # same lease already in this sub-wave
            group.append(gate)
            if gate.resource:
                used[index].add(gate.resource)
            placed = True
            break
        if not placed:
            sub.append([gate])
            used.append({gate.resource} if gate.resource else set())
    return [s for s in sub if s]


def schedule(decisions: list[Decision], jobs: int) -> list[list[Decision]]:
    """Decisions grouped into runnable sub-waves, dependencies and leases honoured."""
    by_name = {d.gate.name: d for d in decisions}
    waves = _waves([d.gate for d in decisions])
    out: list[list[Decision]] = []
    for wave in waves:
        for group in _split_by_resource(wave, max_width=max(1, jobs)):
            out.append([by_name[g.name] for g in group])
    return out
