"""`uses = "types-daemon"`: keep the type checker warm between runs.

A type checker's cost is mostly startup when the gate is short: the analysis of
a small tree takes less time than building its world. A daemon keeps that world
in memory, so a repeated check pays only for what changed. The evidence and the
bound are in docs/research/run-time-100x/SYNTHESIS.md.

This gate is the orchestration, not the checker. It runs the configured daemon
client (mypy's `dmypy` by default) when it is on `PATH`, and otherwise runs the
configured plain command, saying so: a missing daemon is a slower answer, not a
skipped check. It never reports a pass it did not get from an exit status.

Config:

    [types_daemon]
    command     = "uv run pyright"   # required: the plain, always-correct check
    daemon_args = "."               # arguments for `dmypy run --`
    daemon      = "dmypy"            # the client binary to look for
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    command: str
    daemon: str = "dmypy"
    daemon_args: str = "."


def _settings(root: Path, config_path: Path | None) -> Settings:
    path = config_path or (root / "ci.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    table = raw.get("types_daemon")
    if not isinstance(table, dict):
        raise ValueError(f"{path} has no [types_daemon] table")
    command = table.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("[types_daemon] needs a non-empty `command` (the plain check)")
    daemon = table.get("daemon", "dmypy")
    daemon_args = table.get("daemon_args", ".")
    if not isinstance(daemon, str) or not isinstance(daemon_args, str):
        raise ValueError("[types_daemon] `daemon` and `daemon_args` must be strings")
    return Settings(command=command, daemon=daemon, daemon_args=daemon_args)


def run(root: Path, settings: Settings) -> int:
    """Run the daemon if present, else the plain command. 0 pass, 1 fail."""
    client = shutil.which(settings.daemon)
    if client is None:
        print(
            f"  note  {settings.daemon} not found: running the plain command "
            f"({settings.command}) instead of a warm daemon"
        )
        done = subprocess.run(settings.command, shell=True, cwd=root, check=False)
        return 0 if done.returncode == 0 else 1
    argv = [client, "run", "--", *shlex.split(settings.daemon_args)]
    print(f"  run   {' '.join(argv)} (persistent {settings.daemon})")
    done = subprocess.run(argv, cwd=root, check=False)
    if done.returncode != 0:
        print(
            f"  note  the daemon check exited {done.returncode}; "
            f"the plain check is {settings.command!r}",
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llocal-ci types-daemon")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--config", default=None, help="the ci.toml the CLI loaded")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    try:
        settings = _settings(root, Path(args.config) if args.config else None)
    except (OSError, ValueError, KeyError) as exc:
        print(f"types-daemon config error: {exc}")
        return 2
    return run(root, settings)


if __name__ == "__main__":
    raise SystemExit(main())
