"""`--graph`: the dependency structure of the current selection.

The graph is a read-only projection of `depends_on` and the scheduler's own
waves: no gate executes, and the structure cannot drift from the one the run
will use, because it is the same computation.

The critical path, where one exists, comes from a recorded run whose gate set
matches the selection exactly — a path over a different set of gates would be
a claim about a run that did not happen. Without such a run, every node is
marked `critical_path: false`, which is the honest answer, not a missing one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Gate


def _critical_names(run_dir: Path | None, names: set[str]) -> set[str]:
    """The gates on the longest chain of a recorded run, or the empty set.

    Only when the newest readable run's gate names match the selection: a
    critical path is a claim about *this* run's shape, and a recorded run over
    different gates answers a different question.
    """
    if run_dir is None:
        return set()
    # Imported outside the try: the except clause names `ExportError`, and a
    # name bound only inside the try is one pyright (rightly) calls possibly
    # unbound where it is used.
    from .export import ExportError, load_run
    from .history import gate_rows
    from .runner import Result

    try:
        manifest, _rid = load_run(run_dir, "latest")
    except (ExportError, OSError, ValueError):
        return set()
    rows = gate_rows(manifest)
    if {str(r.get("name", "")) for r in rows} != names:
        return set()
    try:
        # The conversion is inside the guard, not before it: a manifest row
        # with `"seconds": "abc"` raises ValueError from `float(...)`, and an
        # escaping exception out of a read-only graph mode is reported as exit
        # 1, "a gate failed", for a corrupt file that says nothing about the
        # tree. A row that cannot become a timing is no timing.
        results = [
            Result(
                str(r.get("name", "")),
                str(r.get("status", "")),
                float(r.get("seconds", 0) or 0),
                start_offset=float(r.get("start_offset", 0) or 0),
            )
            for r in rows
        ]
        from .critical import analyze

        return set(analyze(results, wall=0.0).path)
    except (TypeError, ValueError, OverflowError):
        # The graph still carries the structure, and the flag stays false.
        return set()


def build(
    gates: tuple[Gate, ...],
    *,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    """The graph document for the selected gates, in declaration order."""
    from .schedule import _waves

    names = {g.name for g in gates}
    waves = _waves(list(gates))
    wave_of = {g.name: index for index, wave in enumerate(waves) for g in wave}
    critical = _critical_names(run_dir, names)

    nodes = [
        {
            "name": g.name,
            "tier": g.tier,
            "resource": g.resource,
            "depends_on": list(g.depends_on),
            "wave": wave_of.get(g.name, 0),
            "critical_path": g.name in critical,
        }
        for g in gates
    ]
    # Edge direction is execution order: prerequisite -> dependent.
    edges = [
        {"from": dep, "to": g.name, "type": "depends_on"}
        for g in gates
        for dep in g.depends_on
        if dep in names
    ]
    return {
        "kind": "graph",
        "exit_code": 0,
        "gates": nodes,
        "nodes": nodes,
        "edges": edges,
        "note": (
            ""
            if critical
            else "critical_path is false everywhere: no recorded run matches this selection"
        ),
    }


def _dot_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def render_dot(doc: dict[str, Any]) -> str:
    """The same graph as a deterministic DOT document.

    Declaration order is the node order, and dependencies print before
    dependents, so two runs over the same config produce byte-identical output
    — the property that makes the file diffable in a review.
    """
    lines = ["digraph llocal_ci {", "  rankdir=LR;", "  node [shape=box];"]
    for node in doc["nodes"]:
        attrs = [f'label="{_dot_escape(node["name"])}\\n{_dot_escape(node["tier"])}"']
        if node["critical_path"]:
            attrs.append('color="red"')
            attrs.append("penwidth=2")
        if node["resource"]:
            attrs.append(f'tooltip="{_dot_escape(node["resource"])}"')
        lines.append(f'  "{_dot_escape(node["name"])}" [{", ".join(attrs)}];')
    for edge in doc["edges"]:
        lines.append(
            f'  "{_dot_escape(edge["from"])}" -> "{_dot_escape(edge["to"])}" '
            f'[label="{_dot_escape(edge["type"])}"];'
        )
    lines.append("}")
    return "\n".join(lines) + "\n"
