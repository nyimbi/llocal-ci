"""`--plan`: the run, computed before it runs.

The plan document answers "what would this invocation do" — selection, waves,
resolved commands, need probes, guard verdicts, sandbox confinement, timeout
bounds and their sources, and cache status — without executing a gate command
and without requiring a trust acknowledgement. Capability probes (the
registry's TCP/binary checks) are allowed: they are read-only questions about
the machine, not executions of declared commands.

No secret value appears: env is reported as keys, never values, and every log
or DSN-shaped string stays behind the guard's redaction.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Gate, Project


def build(
    project: Project,
    config_path: Path,
    gates: tuple[Gate, ...],
    *,
    root: Path,
    run_dir: Path,
    selection: dict[str, Any],
    cache_store: Path | None = None,
) -> dict[str, Any]:
    """The plan document for the selected gates, in wave order.

    Every number is the run's own: the timeout bound comes from
    `history.timeout_for` (the same call the runner makes), the cache status
    from `cache.lookup` against the cache store the run will use, the guard
    and sandbox verdicts from the shared `gate_plan`.
    """
    from . import cache, registry
    from .doctor import gate_plan
    from .history import timeout_for
    from .runner import DEFAULT_TIMEOUT
    from .schedule import _waves

    waves = _waves(list(gates))
    wave_of = {gate.name: index for index, wave in enumerate(waves) for gate in wave}

    only = set(selection.get("only") or ())
    tier = str(selection.get("tier", "default"))

    rows: list[dict[str, Any]] = []
    for gate in gates:
        plan = gate_plan(project, gate, root)
        dsn = gate.env.get("DATABASE_URL") or project.env.get("DATABASE_URL")
        need_status = {
            need: ("ok" if registry.default_probe(need, dsn) else "unavailable")
            for need in gate.needs
        }
        bound, origin = timeout_for(run_dir, gate, DEFAULT_TIMEOUT)
        shared = cache_store is not None
        store = cache_store if shared else (run_dir / cache.CACHE_DIR)
        scope = project.project if shared else ""
        key = cache.key(root, gate, full=shared, scope=scope)
        if key is None:
            cache_state: dict[str, Any] = {
                "status": "unkeyed",
                "key": None,
                "would_reuse": "",
                "source": "shared" if shared else "local",
            }
        else:
            entry = cache.lookup(store, root, gate, full=shared, scope=scope)
            cache_state = {
                "status": "hit" if entry else "miss",
                "key": key,
                "would_reuse": (entry.detail if entry else ""),
                "source": "shared" if shared else "local",
            }
        rows.append(
            {
                "name": gate.name,
                "selected": True,
                # The selection's own vocabulary: a named gate was chosen by
                # name, and everything else by the tier expression.
                "reason": f"only:{gate.name}" if gate.name in only else f"tier:{tier}",
                "wave": wave_of.get(gate.name, 0),
                "depends_on": list(gate.depends_on),
                "resource": gate.resource,
                "resolved_command": gate.run,
                "needs": list(gate.needs),
                "need_status": need_status,
                "guard": "refused" if plan.guard_refusals else "passes",
                "sandbox": {
                    "confined": plan.confinement.confined,
                    "reason": plan.confinement.reason,
                },
                "timeout_seconds": bound,
                "timeout_source": origin,
                "cache": cache_state,
                "touches": list(gate.touches),
                "env_keys": sorted(plan.env),
            }
        )
    rows.sort(key=lambda row: (row["wave"], row["name"]))

    return {
        "kind": "plan",
        "exit_code": 0,
        "project": project.project,
        "config": str(config_path),
        "selection": selection,
        "gates": rows,
        "counts": {"selected": len(rows), "skipped": 0},
    }


def render(doc: dict[str, Any]) -> str:
    """The human plan: one block per gate, in wave order."""
    lines = [
        f"plan: {doc['project']} ({doc['config']}) — {doc['counts']['selected']} gate(s)",
        f"selection: {doc['selection']}",
    ]
    for row in doc["gates"]:
        cache = row["cache"]
        lines.append(f"\n{row['name']}  (wave {row['wave']}, {row['reason']})")
        lines.append(f"  run      {row['resolved_command']}")
        if row["depends_on"]:
            lines.append(f"  after    {', '.join(row['depends_on'])}")
        if row["needs"]:
            needs = ", ".join(f"{n}={s}" for n, s in row["need_status"].items())
            lines.append(f"  needs    {needs}")
        lines.append(
            f"  guard    {row['guard']}   sandbox "
            f"{'confined' if row['sandbox']['confined'] else 'unconfined'}   "
            f"timeout  {row['timeout_seconds']:g}s ({row['timeout_source']})"
        )
        lines.append(
            f"  cache    {cache['status']}" + (f" (key {cache['key']})" if cache["key"] else "")
        )
    return "\n".join(lines)
