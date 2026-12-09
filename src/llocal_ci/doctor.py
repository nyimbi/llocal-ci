"""`--doctor`: preflight validation without running gates.

`--list --verbose` answers "what will this gate run"; doctor answers the
question behind it: "will the run work at all, and what should I fix first".
The two share `gate_plan()` so a check cannot drift between the view an
operator reads and the document an agent parses.

Doctor executes nothing. Every check is a read of config, tree, or machine
state — the needs probe is a TCP connect, the guard check is a string
inspection, the sandbox check is the same `sandbox.plan` the run will use.
That is what makes it safe to dispatch before the trust boundary.

Severity contract: `error` is a provable structural fault (a falsify target
that does not exist, a DSN the guard will refuse) and exits 2. Everything
else — a heuristic, an advisory, a machine state the operator cannot fix from
the config — is `warning` or `note` and exits 0, unless `--strict`.
"""

from __future__ import annotations

import glob
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Gate, Project
from .observe import discrepancies, load_recorded
from .sandbox import Plan


@dataclass(frozen=True)
class Finding:
    """One doctor finding: a stable code, a severity, and the evidence."""

    severity: str  # "error" | "warning" | "note"
    code: str  # stable id, e.g. "falsify.target_missing"
    gate: str = ""  # empty for project-level findings
    message: str = ""
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "code": self.code,
            "gate": self.gate,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class GatePlan:
    """The structured per-gate planning rows, shared with `--list --verbose`.

    One computation, two readers: the verbose list prints these rows, doctor
    turns them into findings. A gate that would drift between the two would
    make the preview lie, which is the defect class `--list --verbose` exists
    to close.
    """

    gate: Gate
    env: dict[str, str]
    declared_env: dict[str, str]
    guard_refusals: list[str]
    guard_dsn_keys: list[str]
    confinement: Plan
    contract: list[str]
    requires_lines: list[str]
    requires_unmet: bool


def gate_plan(project: Project, gate: Gate, root: Path | None) -> GatePlan:
    """Everything `--list --verbose` prints and `--doctor` checks, computed once.

    `root` is the project source parent (the repo root), or None when the
    config declares no source. Nothing here executes a gate command.
    """
    from . import contract, guard, sandbox
    from . import requires as requires_mod
    from .runner import ENV_ALLOWLIST, LOADER_VARS, build_env

    inherited = {k for k in (*ENV_ALLOWLIST, *LOADER_VARS) if k in os.environ}
    env = build_env(project, gate.env)
    declared = {k: v for k, v in env.items() if k not in inherited}

    # The guard's verdict, on the same inputs the run will guard.
    refusals: list[str] = []
    dsn_keys = sorted(k for k in env if k.endswith(("_URL", "_DSN", "_CONN", "_URI")))
    for key in dsn_keys:
        try:
            guard.guard_dsn(key, env[key], project=project.project)
        except guard.GuardError as exc:
            refusals.append(str(exc))

    confinement = sandbox.plan(gate, root)
    findings = contract.findings(gate)

    requires_lines: list[str] = []
    requires_unmet = False
    if gate.requires:
        found = requires_mod.check(gate.requires, root=root)
        requires_lines = [evidence.line() for evidence in found]
        # `unmet` returns the unmet evidence (or False); doctor only needs the
        # boolean, and the evidence lines are already in `requires_lines`.
        requires_unmet = bool(requires_mod.unmet(found))

    return GatePlan(
        gate=gate,
        env=env,
        declared_env=declared,
        guard_refusals=refusals,
        guard_dsn_keys=dsn_keys,
        confinement=confinement,
        contract=findings,
        requires_lines=requires_lines,
        requires_unmet=requires_unmet,
    )


#: Tokens that look like repo-relative paths: a known directory prefix, or a
#: file suffix with a separator. Deliberately conservative — a false positive
#: here teaches the operator to ignore doctor.
_PATH_PREFIXES = ("./", "src/", "tests/", "scripts/", "docs/")
_PATH_SUFFIXES = (".py", ".sh", ".toml", ".yml", ".yaml", ".json")
_GLOB_CHARS = frozenset("*?[]")


def command_path_references(command: str) -> set[str]:
    """Repo-relative path tokens in a command, best-effort.

    Shells quote and expand; doctor reads tokens, not semantics. On a parse
    failure the answer is the empty set — a command doctor cannot tokenize is
    a command doctor does not judge.
    """
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return set()
    out: set[str] = set()
    for word in words:
        if word.startswith("-") or "://" in word or "$" in word:
            continue
        if any(ch in word for ch in _GLOB_CHARS):
            continue
        candidate = word[2:] if word.startswith("./") else word
        if not (candidate.startswith(_PATH_PREFIXES) or candidate.endswith(_PATH_SUFFIXES)):
            continue
        if "/" not in candidate:
            continue
        out.add(candidate)
    return out


def empty_touch_globs(gate: Gate, root: Path) -> list[str]:
    """The declared touches patterns that match no file under the root.

    Per-pattern granularity for the finding `touches.no_match` states at the
    gate level: a config with four globs of which three are dead has three
    wrong entries, and naming them is what makes the warning fixable.
    """
    out: list[str] = []
    for pattern in gate.touches:
        hits = [
            hit for hit in glob.glob(str(root / pattern), recursive=True) if os.path.isfile(hit)
        ]
        if not hits:
            out.append(pattern)
    return out


def touch_reference_findings(gate: Gate, root: Path) -> list[Finding]:
    """Paths the command demonstrably runs that no touches glob names.

    The reverse of `command.missing_path`: the path exists, so the command
    reads as runnable, but the selector cannot see it — a change to it will
    not select this gate, and the run will read clean over a verdict that
    should have been re-taken. Only existing references are reported; a
    missing one is `command.missing_path`'s finding, and reporting both would
    make one defect wear two codes.
    """
    from .globs import matches

    out: list[Finding] = []
    if not gate.touches:
        # A gate with no touches always runs by design; there is no
        # jurisdiction for a reference to fall outside of.
        return out
    for ref in sorted(command_path_references(gate.run)):
        if not (root / ref).exists():
            continue
        if not matches(ref, gate.touches):
            out.append(
                Finding(
                    "warning",
                    "touches.command_ref",
                    gate.name,
                    f"the command runs {ref!r}, which no touches glob names: a "
                    "change to it will not select this gate, and the run reads "
                    "clean over a stale verdict",
                    {"path": ref},
                )
            )
    return out


def _touches_match_nothing(gate: Gate, root: Path) -> bool:
    """Every declared touches glob matched zero files: the selector will skip
    this gate for every change, and the run reads clean over an unwatched tree."""
    if not gate.touches:
        return False
    for pattern in gate.touches:
        for hit in glob.glob(str(root / pattern), recursive=True):
            if os.path.isfile(hit):
                return False
    return True


def _falsify_findings(gate: Gate, root: Path) -> list[Finding]:
    falsify = gate.falsify or {}
    target = falsify.get("file", "")
    find = falsify.get("find", "")
    replace = falsify.get("replace", "")
    out: list[Finding] = []
    if not target:
        return out
    path = root / target
    if not path.is_file():
        out.append(
            Finding(
                "error",
                "falsify.target_missing",
                gate.name,
                f"falsify names {target!r}, which does not exist — the mutation "
                "this gate is proved by cannot be applied",
                {"file": target},
            )
        )
        return out
    if find:
        count = path.read_text(encoding="utf-8", errors="replace").count(find)
        if count != 1:
            out.append(
                Finding(
                    "error",
                    "falsify.not_unique" if count > 1 else "falsify.find_missing",
                    gate.name,
                    f"falsify find-string occurs {count} time(s) in {target}; a "
                    "mutation must apply exactly once or the proof is not the proof",
                    {"file": target, "count": count},
                )
            )
    if find and find == replace:
        out.append(
            Finding(
                "error",
                "falsify.noop_mutation",
                gate.name,
                f"falsify replace equals find in {target}; the mutation would "
                "change nothing, so the gate cannot be shown to fail",
                {"file": target},
            )
        )
    return out


def _command_path_findings(gate: Gate, root: Path) -> list[Finding]:
    out: list[Finding] = []
    for ref in sorted(command_path_references(gate.run)):
        if not (root / ref).exists():
            out.append(
                Finding(
                    "warning",
                    "command.missing_path",
                    gate.name,
                    f"the command names {ref!r}, which does not exist under the project root",
                    {"path": ref},
                )
            )
    return out


def _observe_drift_findings(
    project: Project, gates: tuple[Gate, ...], run_dir: Path
) -> list[Finding]:
    """P2-I3: surface undeclared reads/writes from the recorded observe run.

    Reuses the existing `observed.json` record (`observe.record`/
    `observe.load_recorded`) and `observe.discrepancies()` — no second truth
    source. Only selected gates are reported. No record means no finding: the
    absence of observation is not a defect.
    """
    observations = [o for o in load_recorded(run_dir) if o.gate in {g.name for g in gates}]
    if not observations:
        return []
    declared = {g.name: g.touches for g in project.gates}
    out: list[Finding] = []
    for discrepancy in discrepancies(observations, declared):
        # declared-but-unread is waste (the cache over-invalidates); report it
        # as a note, not a warning. Undeclared reads/writes are the coverage
        # hazard the plan calls out.
        severity = "note" if discrepancy.kind == "declared-but-unread" else "warning"
        code = {
            "undeclared-read": "observe.undeclared_read",
            "undeclared-write": "observe.undeclared_write",
            "declared-but-unread": "observe.declared_unread",
        }.get(discrepancy.kind, f"observe.{discrepancy.kind.replace('-', '_')}")
        out.append(
            Finding(
                severity,
                code,
                discrepancy.gate,
                f"{discrepancy.path!r}: {discrepancy.note}",
                {"path": discrepancy.path, "kind": discrepancy.kind},
            )
        )
    return out


def collect(
    project: Project,
    config_path: Path,
    gates: tuple[Gate, ...],
    *,
    run_dir: Path | None = None,
) -> list[Finding]:
    """Every doctor finding, in the fixed check order the plan defines.

    Order is the report: config-level and selection-level findings first, then
    per-gate findings gate by gate, each gate's findings in the order the plan
    lists them. Deterministic order is what makes the JSON diffable across runs.
    """
    root = project.source.parent if project.source else Path(config_path).parent
    out: list[Finding] = []

    if not gates:
        out.append(
            Finding(
                "warning",
                "selection.empty",
                "",
                "the selection is empty: no gate will run and the run verifies "
                "nothing (exit 3 at run time)",
                {},
            )
        )

    from . import registry
    from .coverage import undeclared_inputs

    undeclared = {u.gate: u.path for u in undeclared_inputs(project.gates)}

    for gate in gates:
        plan = gate_plan(project, gate, root)

        for finding in plan.contract:
            out.append(
                Finding(
                    "warning",
                    "contract.proves",
                    gate.name,
                    finding,
                )
            )

        if gate.name in undeclared:
            out.append(
                Finding(
                    "warning",
                    "touches.undeclared_input",
                    gate.name,
                    f"{undeclared[gate.name]!r} is an input by demonstration "
                    "(command or falsify) that `touches` does not name",
                    {"path": undeclared[gate.name]},
                )
            )

        if _touches_match_nothing(gate, root):
            out.append(
                Finding(
                    "warning",
                    "touches.no_match",
                    gate.name,
                    f"none of {len(gate.touches)} touches pattern(s) match a file "
                    "under the project root; the selector skips this gate for "
                    "every change",
                    {"touches": list(gate.touches)},
                )
            )

        for pattern in empty_touch_globs(gate, root):
            out.append(
                Finding(
                    "warning",
                    "touches.glob_empty",
                    gate.name,
                    f"touches pattern {pattern!r} matches no file under the project root",
                    {"pattern": pattern},
                )
            )

        out.extend(touch_reference_findings(gate, root))
        out.extend(_falsify_findings(gate, root))
        out.extend(_command_path_findings(gate, root))

        decisions = registry.decide((gate,), env=project.env)
        if decisions and not decisions[0].run:
            out.append(
                Finding(
                    "warning",
                    "needs.unavailable",
                    gate.name,
                    f"will SKIP at run time: {decisions[0].reason}",
                    {"needs": list(gate.needs)},
                )
            )

        if run_dir is not None and gate.timeout is None:
            # The advisory the timeout policy asks for: a gate whose own tail
            # outgrows the default, with enough samples to say so, and no
            # adaptive bound enabled. A warning, because the machine is the
            # authority on its own load and the default may be right anyway.
            from .history import MIN_TIMEOUT_SAMPLES, suggested_timeouts
            from .runner import DEFAULT_TIMEOUT

            stats = suggested_timeouts(run_dir).get(gate.name)
            if (
                stats
                and stats.get("samples", 0) >= MIN_TIMEOUT_SAMPLES
                and stats["p99"] * 1.5 > DEFAULT_TIMEOUT
            ):
                out.append(
                    Finding(
                        "warning",
                        "timeout.adaptive_advisory",
                        gate.name,
                        f"this gate's p99 ({stats['p99']:.1f}s over "
                        f"{int(stats['samples'])} runs) implies a bound above the "
                        f"{DEFAULT_TIMEOUT:g}s default; declare a `timeout` or run "
                        "with adaptive timeouts enabled",
                        {"p99": stats["p99"], "samples": stats["samples"]},
                    )
                )

        if gate.cache_on_observed:
            # The hazard the opt-in carries, stated once per gate: the read set
            # must be stable across the outcomes the gate can produce, and a
            # trace recorded before the command changed is a trace of a command
            # that no longer runs. Over-invalidation is the safe direction; the
            # warning exists so the opt-in is never silent.
            out.append(
                Finding(
                    "warning",
                    "cache.observed_hazard",
                    gate.name,
                    "observed-cache is opt-in: safe only when the read set is "
                    "stable across pass/fail branches, and it needs a traced "
                    "--observe record. A trace recorded before a command/env/"
                    "touches change may be stale; re-run --observe after changes.",
                    {},
                )
            )

        for refusal in plan.guard_refusals:
            out.append(
                Finding(
                    "error",
                    "guard.refused",
                    gate.name,
                    refusal,
                )
            )
        if plan.guard_dsn_keys and not plan.guard_refusals:
            out.append(
                Finding(
                    "note",
                    "guard.passes",
                    gate.name,
                    f"{len(plan.guard_dsn_keys)} DSN-shaped value(s) pass the guard",
                    {"keys": plan.guard_dsn_keys},
                )
            )

        if gate.denies:
            # Only a gate that declares a denial has a confinement question.
            # A note on every gate with no `denies` is noise the operator learns
            # to skip, and the first note skipped is the one that matters.
            out.append(
                Finding(
                    "note",
                    "sandbox.confined" if plan.confinement.confined else "sandbox.unconfined",
                    gate.name,
                    (
                        "confined"
                        if plan.confinement.confined
                        else f"unconfined: {plan.confinement.reason}"
                    ),
                    {"denies": list(gate.denies)},
                )
            )

    if run_dir is not None:
        out.extend(_observe_drift_findings(project, gates, run_dir))
    return out


def counts(findings: list[Finding]) -> dict[str, int]:
    out = {"error": 0, "warning": 0, "note": 0}
    for finding in findings:
        out[finding.severity] += 1
    return out


def exit_code(findings: list[Finding], *, strict: bool = False) -> int:
    tally = counts(findings)
    if tally["error"]:
        return 2
    if strict and tally["warning"]:
        return 2
    return 0


def document(
    project: Project,
    config_path: Path,
    gates: tuple[Gate, ...],
    findings: list[Finding],
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """The `--doctor --json` document: `kind`, `exit_code`, and the findings."""
    return {
        "kind": "doctor",
        "exit_code": exit_code(findings, strict=strict),
        "project": project.project,
        "config": str(config_path),
        "selected": len(gates),
        "counts": counts(findings),
        "findings": [f.as_dict() for f in findings],
    }


def render(
    project: Project, config_path: Path, gates: tuple[Gate, ...], findings: list[Finding]
) -> str:
    """The human report: findings grouped by severity, errors first."""
    tally = counts(findings)
    lines = [
        f"doctor: {project.project} ({config_path}) — {len(gates)} gate(s) selected",
        f"{tally['error']} error(s), {tally['warning']} warning(s), {tally['note']} note(s)",
    ]
    if not findings:
        lines.append("nothing to fix: config, touches, falsify proofs, guards, and")
        lines.append("sandbox plan are all consistent with what will run.")
        return "\n".join(lines)
    order = {"error": 0, "warning": 1, "note": 2}
    for finding in sorted(findings, key=lambda f: (order[f.severity], f.gate, f.code)):
        where = f"[{finding.gate}] " if finding.gate else ""
        lines.append(f"  {finding.severity.upper():7} {finding.code}  {where}{finding.message}")
    return "\n".join(lines)
