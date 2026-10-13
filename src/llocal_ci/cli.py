"""`llocal-ci` — run a project's CI locally, from its `ci.toml`."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from . import config as config_mod
from .config import TIERS, ConfigError, Project
from .registry import decide
from .runner import run_gates, summarize

#: Gates the tool ships, declared in ci.toml as `uses = "<name>"`. Resolved to
#: a `python -m` invocation of the shipped module, so a project never copies
#: the implementation and the two copies cannot drift.
LIBRARY = {
    "ratchet": "llocal_ci.gates.ratchet",
    "secrets": "llocal_ci.gates.secrets",
}


def _resolve_uses(project: Project) -> Project:
    """Replace each `uses = "<name>"` gate's command with the shipped module."""
    resolved = []
    for gate in project.gates:
        if not gate.uses:
            resolved.append(gate)
            continue
        module = LIBRARY.get(gate.uses)
        if module is None:
            raise ConfigError(
                f"gate {gate.name!r}: `uses = {gate.uses!r}` is not a gate this tool ships. "
                f"Known: {', '.join(sorted(LIBRARY))}."
            )
        command = f'{sys.executable} -m {module} --project-root "$PWD"'
        resolved.append(dataclasses.replace(gate, run=command))
    return dataclasses.replace(project, gates=tuple(resolved))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llocal-ci",
        description="Run a project's CI locally. No hosted runner.",
    )
    parser.add_argument("--config", default=config_mod.CONFIG_NAME, help="path to ci.toml")
    parser.add_argument(
        "--tier",
        default="default",
        choices=TIERS,
        help="which tier to run (default includes fast)",
    )
    parser.add_argument("--only", default=None, help="run one gate by name")
    parser.add_argument(
        "--canary",
        action="store_true",
        help="replace every command with `false`; proves the runner reports failure",
    )
    parser.add_argument("--list", action="store_true", help="list gates and exit")
    parser.add_argument("--run-dir", default=None, help="where gate logs are written")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Line-buffered: a full run takes many minutes and its progress is the
    # point. Python block-buffers stdout when it is not a tty, so redirecting a
    # run to a file (`llocal-ci > run.log`) otherwise shows nothing until the
    # process exits — and a progress report that only appears at the end is not
    # a progress report.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)

    args = _parser().parse_args(argv)
    path = Path(args.config).resolve()

    try:
        project = _resolve_uses(config_mod.load(path))
    except ConfigError as exc:
        print(f"ci.toml error: {exc}", file=sys.stderr)
        return 2

    gates = project.tier(args.tier)
    if args.only:
        try:
            gates = (project.by_name(args.only),)
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if args.list:
        for gate in gates:
            print(f"{gate.tier:9} {gate.name:22} {gate.proves or gate.run}")
        return 0

    print(f"llocal-ci — {project.project} — tier {args.tier} ({len(gates)} gates)")
    print(f"config: {path}")
    print()

    run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
    decisions = decide(gates)
    outcome = run_gates(project, decisions, run_dir=run_dir, canary=args.canary, only=args.only)
    summarize(outcome)

    # Asked to run something, ran nothing: that is a failure, not a pass. A
    # runner that exits 0 having verified nothing is the whole defect class.
    if not outcome.results:
        print("no gates ran. Refusing to report success.", file=sys.stderr)
        return 1
    return outcome.exit_code()


if __name__ == "__main__":
    raise SystemExit(main())
