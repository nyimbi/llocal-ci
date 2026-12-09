"""`--explain`: why a gate has the status it has, and why it was selected.

Two modes, one flag. A recorded run answers the past ("this gate was CACHED
because..."); a planned run answers the future ("this gate would run in wave
2, would skip without a database, and the guard passes it"). The mode is
chosen by evidence, not by preference: recorded when a run resolves, planned
with a note when none does. `why` is deterministic text derived from the
status and reason fields — never a guess, and never a prose interpretation of
a log.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Gate, Project


class ExplainError(Exception):
    """A named run-id or manifest that cannot be read."""


def recorded_rows(run_dir: Path, run_id: str) -> tuple[str, list[dict[str, Any]]]:
    """One explanation row per gate of a recorded run.

    The row carries the manifest's own fields (status, reason, detail,
    attempts, ...) plus `why`: the deterministic sentence a wrapper should
    branch on instead of re-deriving a mapping from prose.
    """
    path = run_dir / run_id / "manifest.json"
    if not path.is_file():
        raise ExplainError(f"no manifest for run {run_id!r} under {run_dir}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExplainError(f"cannot read the manifest for run {run_id!r}: {exc}") from exc
    from .history import gate_rows

    rows = [recorded_row(entry) for entry in gate_rows(manifest)]
    if not rows:
        raise ExplainError(f"run {run_id!r} recorded no gate results")
    return run_id, rows


def recorded_row(entry: dict[str, Any]) -> dict[str, Any]:
    """The manifest entry as an explanation row, with `why` attached."""
    row: dict[str, Any] = {
        "name": entry.get("name", ""),
        "status": entry.get("status", ""),
        "reason": entry.get("reason", ""),
        "detail": entry.get("detail", ""),
        "attempts": entry.get("attempts", 1),
        "seconds": entry.get("seconds", 0.0),
        "start_offset": entry.get("start_offset", 0.0),
        "cached_from": entry.get("cached_from", ""),
        "quarantined_until": entry.get("quarantined_until", ""),
        "contract_breach": bool(entry.get("contract_breach", False)),
        "cancelled": bool(entry.get("cancelled", False)),
        "inputs": entry.get("inputs", ""),
        "requirements": entry.get("requirements", []),
        "log": entry.get("log"),
    }
    row["why"] = _why(row)
    return row


def _why(row: dict[str, Any]) -> str:
    """The deterministic sentence for a recorded result.

    Derived from the status and reason fields only. A log is evidence for a
    human, not input to a contract: two runs of the same status must produce
    the same `why`, or wrappers cannot branch on it.
    """
    status = row["status"]
    reason = str(row.get("reason", ""))
    detail = str(row.get("detail", ""))
    if status == "PASS":
        base = "passed: the gate ran and exited 0"
    elif status == "CACHED":
        base = (
            f"cached: identical declared inputs; original run {row['cached_from']}"
            if row["cached_from"]
            else "cached: a matching cache entry existed; this gate did not run"
        )
    elif status == "FLAKY":
        base = (
            f"flaky: failed {int(row['attempts']) - 1} time(s), then passed on "
            "retry; not a plain pass"
        )
    elif status == "UNSTABLE":
        base = "unstable: repeated runs disagreed; the run fails on this"
    elif status == "SKIP":
        base = f"skipped, not passed: {reason or 'an unmet need or unavailable capability'}"
    elif status == "FAIL":
        base = f"failed: {reason or detail or 'the command exited non-zero'}"
    else:
        base = f"status {status!r} reported with reason {reason!r}"
    notes: list[str] = []
    if row["quarantined_until"]:
        notes.append(
            f"quarantined until {row['quarantined_until']}: excused from exit, still reported"
        )
    if row["contract_breach"]:
        notes.append("contract breach: the gate exited a code it did not declare")
    if row["cancelled"]:
        notes.append("cancelled mid-run; a cancelled gate fails the run")
    if reason and status not in ("SKIP", "FAIL") and reason not in base:
        notes.append(f"reason: {reason}")
    return "; ".join([base, *notes]) if notes else base


def planned_rows(
    project: Project,
    gates: tuple[Gate, ...],
    root: Path,
    *,
    selection_note: str,
    run_dir: Path | None,
) -> list[dict[str, Any]]:
    """One explanation row per *selected* gate, for a tree with no run yet.

    Every field is computed, not guessed: the wave from the declared
    `depends_on`, the skip verdict from the registry probe, the cache key from
    the same function the run will call, the guard and sandbox verdicts from
    the shared `gate_plan`.
    """
    from . import cache, registry
    from .doctor import gate_plan

    by_name = {g.name: g for g in project.gates}
    decisions = {d.gate.name: d for d in registry.decide(gates, env=project.env)}
    trust_state = _trust_state(project, run_dir)

    rows: list[dict[str, Any]] = []
    for gate in gates:
        plan = gate_plan(project, gate, root)
        decision = decisions.get(gate.name)
        would_skip = bool(decision and not decision.run)
        rows.append(
            {
                "name": gate.name,
                "selected": True,
                "selection": selection_note,
                "would_skip": would_skip,
                "would_skip_reason": decision.reason if would_skip and decision else "",
                "wave": _wave(gate, by_name),
                "depends_on": list(gate.depends_on),
                "resource": gate.resource,
                "touches": list(gate.touches),
                "cacheable": cache.key(root, gate) is not None,
                "cache_key": cache.key(root, gate),
                "guard": "REFUSES" if plan.guard_refusals else "passes",
                "sandbox": "confined" if plan.confinement.confined else "unconfined",
                "trust": trust_state,
            }
        )
    return rows


def _wave(gate: Gate, by_name: dict[str, Gate]) -> int:
    """The gate's earliest wave: one past the deepest declared prerequisite.

    Depth-first over the declared `depends_on` graph. A prerequisite outside
    the project's gate set contributes nothing (it cannot be named), and a
    cycle is cut at the revisit: `schedule` refuses cycles before any run,
    so the cut is unreachable in practice and deterministic if it is not.
    """

    def depth_of(g: Gate, seen: frozenset[str]) -> int:
        if g.name in seen:
            return 0  # a cycle: cut it, the schedule refuses cycles anyway
        deps = [depth_of(by_name[d], seen | {g.name}) for d in g.depends_on if d in by_name]
        # A gate with no declared prerequisite is in wave 0; the wave is the
        # number of prerequisite layers below it, not a count of the gate.
        return 1 + max(deps) if deps else 0

    return depth_of(gate, frozenset())


def document(
    mode: str,
    *,
    project: str,
    config: str,
    rows: list[dict[str, Any]],
    run_id: str = "",
    note: str = "",
) -> dict[str, Any]:
    """The `--explain --json` document: `kind`, `exit_code`, and the rows."""
    doc: dict[str, Any] = {
        "kind": "explain",
        "exit_code": 0,
        "mode": mode,
        "project": project,
        "config": config,
        "gates": rows,
    }
    if run_id:
        doc["run_id"] = run_id
    if note:
        doc["note"] = note
    return doc


def render(mode: str, rows: list[dict[str, Any]], *, run_id: str = "", note: str = "") -> str:
    """The human report: one block per gate, `why`/verdict first."""
    lines: list[str] = []
    if note:
        lines.append(f"note: {note}")
    if mode == "recorded":
        lines.append(f"explain: recorded run {run_id}")
        for row in rows:
            lines.append(f"\n{row['name']}  [{row['status']}]")
            lines.append(f"  why    {row['why']}")
            if row["detail"]:
                lines.append(f"  detail {row['detail']}")
            if row["log"]:
                lines.append(f"  log    {row['log']}")
    else:
        lines.append("explain: planned (no recorded run; this is what a run would do)")
        for row in rows:
            skip = f" would SKIP: {row['would_skip_reason']}" if row["would_skip"] else ""
            lines.append(f"\n{row['name']}  (wave {row['wave']}, {row['selection']}){skip}")
            lines.append(
                f"  depends {', '.join(row['depends_on']) or '(none)'}  "
                f"resource {row['resource'] or '(none)'}"
            )
            lines.append(
                f"  cache  {'cacheable' if row['cacheable'] else 'not cacheable'}  "
                f"guard {row['guard']}  sandbox {row['sandbox']}  trust {row['trust']}"
            )
    return "\n".join(lines)


def _trust_state(project: Project, run_dir: Path | None) -> str:
    """`acknowledged`, `changed`, or `no-record` — what the trust boundary says."""
    if run_dir is None or not run_dir.is_dir():
        return "no-record"
    from . import trust as trust_mod

    try:
        known = trust_mod.load(run_dir)
        changes = trust_mod.unacknowledged(project, run_dir)
    except trust_mod.TrustError:
        return "no-record"
    if not known:
        return "no-record"
    return "changed" if changes else "acknowledged"
