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


def _stable_interpreter(text: str) -> str:
    """Normalise the running interpreter's path out of a command.

    `uses` gates resolve to `<sys.executable> -m <module>`, and the same
    virtualenv answers to both `.../bin/python` and `.../bin/python3` depending
    on how the tool was invoked. Hashing the raw path made trust churn between
    two names for one interpreter, which trains the operator to re-acknowledge
    without reading. The interpreter is the machine, not the command.
    """
    import os
    import sys

    for candidate in {sys.executable, os.path.realpath(sys.executable)}:
        if candidate:
            text = text.replace(candidate, "<python>")
    return text


def config_hash(project: Project) -> str:
    """A digest of the commands/config a run would execute.

    Covers fully-resolved gate execution fields (including matrix-expanded
    names/commands/env/depends/touches/resources/requires/falsify). A change to
    what executes or what gates exist must invalidate trust.
    """
    gates = []
    for g in project.gates:
        gates.append(
            {
                "name": g.name,
                "run": _stable_interpreter(g.run),
                "uses": g.uses,
                "env": sorted(g.env.items()),
                "timeout": g.timeout,
                "depends_on": list(g.depends_on),
                "touches": list(g.touches),
                "resource": g.resource,
                "needs": list(g.needs),
                "denies": list(g.denies),
                "retries": g.retries,
                "quarantine_until": g.quarantine_until,
                "exits": list(g.exits),
                "expects": g.expects,
                "cache_on_observed": g.cache_on_observed,
                "requires": [r.__dict__ for r in g.requires],
                "falsify": g.falsify,
                "tier": g.tier,
            }
        )
    material = json.dumps(
        {
            "project": project.project,
            "gates": sorted(gates, key=lambda x: x["name"]),
            "scan_dsns": project.scan_dsns,
            "require_falsification": project.require_falsification,
            "copy_excludes": list(project.copy_excludes),
            "cache_dir": project.cache_dir,
        },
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
    out = [Change(name, "added", after=after[name]) for name in sorted(set(after) - set(before))]
    out += [
        Change(name, "removed", before=before[name]) for name in sorted(set(before) - set(after))
    ]
    out += [
        Change(name, "changed", before=before[name], after=after[name])
        for name in sorted(set(before) & set(after))
        if before[name] != after[name]
    ]
    return out


def _store(run_dir: Path) -> Path:
    return run_dir / ACK_NAME


class TrustError(Exception):
    """The acknowledgement record exists but cannot be read.

    Distinct from "there is no record", which is a fresh clone and is not a
    refusal. The two were one value — `{}` — and that is this tool's own defect
    class arriving at its most consequential gate: the CLI reads an empty record
    as "first run, nothing acknowledged yet" and *acknowledges the current
    config*. A corrupt `trust.json` therefore made the run that the trust gate
    exists to stop proceed, execute the unreviewed command, and rewrite the
    record to include it — so the bypass outlived the corruption.

    An absent file is a question not yet asked; a file that cannot be read is a
    question that was answered and the answer was destroyed. Only the first is
    safe to treat as "no record".
    """


def load(run_dir: Path) -> dict:
    """The acknowledged record, `{}` when none exists, or `TrustError`.

    `{}` is returned **only** for a record that is not there. A file that
    exists and cannot be parsed, or that parses to something other than an
    object, raises: both are cases where a record was written and its contents
    are unknown, and answering "no record" is what let a corrupt file excuse an
    unreviewed command.
    """
    path = _store(run_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrustError(
            f"{path} exists but cannot be read ({exc}). The record of which "
            "commands you acknowledged is unreadable, so this run cannot tell "
            "whether the config changed since you last looked at it. Delete the "
            "file to treat this as a first run, or pass --trust to read the "
            "config now and record it."
        ) from exc
    if not isinstance(data, dict):
        raise TrustError(
            f"{path} parses as {type(data).__name__}, not an object, so it "
            "records nothing about what was acknowledged. Delete it to treat "
            "this as a first run, or pass --trust."
        )
    return data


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

    A record that exists and cannot be read is **not** `[]`: `load` raises
    `TrustError` before this returns, because "the config matches" and "there is
    no record" are the two answers that let a run proceed, and an unreadable
    record is neither of them.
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
