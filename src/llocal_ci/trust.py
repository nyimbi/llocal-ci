"""Refuse to run a `ci.toml` that changed without being looked at.

A gate's `run` is an arbitrary shell command read from a file in the repository.
Checking out a branch someone else wrote and running `llocal-ci` executes their
commands with your environment, your SSH agent, your credentials — and the
config is the last thing anyone reads, because it looks like configuration.

The tool already treats the gate as untrusted in the ways it can: the
environment is allowlisted, the DSNs are guarded, the logs are redacted. What
none of that covers is *which commands you agreed to run*.

The mechanism is a hash of the config's content, compared against the last hash
this operator acknowledged. Content, not a git blob — a working-tree edit is
exactly as unreviewed as a fetched commit, and a blob hash would miss the file
the operator actually has. An unacknowledged change stops the run and prints the
gates that were added, removed, or rewritten, because "something changed" is not
actionable and "these three commands are new" is.

**A run with no acknowledgement yet is not refused.** Refusing the first run on
a fresh clone would make the tool unusable in the one case where the operator is
obviously reading the file — they just wrote it. The record is written on that
run, so the *next* change is the one that stops.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .config import Project

ACK_NAME = "trust.json"


def config_hash(project: Project) -> str:
    """A digest of the commands a run would execute.

    Not the whole file: a comment edit or a `proves` rewording is not a change
    to what executes, and a gate that stops the run for a comment is a gate that
    gets acknowledged without being read — which is worse than none, because it
    trains the reflex the gate exists to interrupt.
    """
    material = json.dumps(
        sorted(
            (g.name, g.run, g.uses, sorted(g.env.items()), g.timeout)
            for g in project.gates
        ),
        default=str,
        sort_keys=True,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Change:
    """One gate that differs between the acknowledged config and this one."""

    name: str
    kind: str  # added | removed | changed
    before: str = ""
    after: str = ""


def _commands(project: Project) -> dict[str, str]:
    return {g.name: g.run or g.uses for g in project.gates}


def diff(before: dict[str, str], after: dict[str, str]) -> list[Change]:
    """Added, removed, and rewritten gates, in a stable order."""
    out = [
        Change(name, "added", after=after[name])
        for name in sorted(set(after) - set(before))
    ]
    out += [
        Change(name, "removed", before=before[name])
        for name in sorted(set(before) - set(after))
    ]
    out += [
        Change(name, "changed", before=before[name], after=after[name])
        for name in sorted(set(before) & set(after))
        if before[name] != after[name]
    ]
    return out


def _store(run_dir: Path) -> Path:
    return run_dir / ACK_NAME


def load(run_dir: Path) -> dict:
    path = _store(run_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}  # an unreadable record is no record; it must not crash a run
    return data if isinstance(data, dict) else {}


def acknowledge(run_dir: Path, project: Project) -> Path:
    path = _store(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "hash": config_hash(project),
                "commands": _commands(project),
                "source": str(project.source or ""),
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return path


def unacknowledged(project: Project, run_dir: Path) -> list[Change]:
    """The gates this operator has not seen. Empty when the config is known.

    `[]` in two distinct cases that must not be conflated downstream: the config
    matches the record, and there is no record yet. The caller distinguishes
    them by `load(run_dir)` being empty — see `cli.py`.
    """
    record = load(run_dir)
    if not record:
        return []
    if record.get("hash") == config_hash(project):
        return []
    before = record.get("commands") or {}
    if not isinstance(before, dict):
        before = {}
    return diff(before, _commands(project))


def report(changes: list[Change]) -> str:
    lines = [
        "ci.toml changed since it was last acknowledged. A gate's `run` is an",
        "arbitrary shell command, so this run would execute commands nobody read.",
        "",
    ]
    for change in changes:
        if change.kind == "added":
            lines.append(f"  + {change.name}: {change.after}")
        elif change.kind == "removed":
            lines.append(f"  - {change.name}: {change.before}")
        else:
            lines.append(f"  ~ {change.name}:")
            lines.append(f"      was: {change.before}")
            lines.append(f"      now: {change.after}")
    lines.append("")
    lines.append("Read them, then re-run with --trust.")
    return "\n".join(lines)
