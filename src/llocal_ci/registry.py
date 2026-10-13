"""Decide which gates run, which skip, and why.

A gate is skipped only for a reason the operator can act on, and a skip is
never a pass. The two ways a run can fail open are both closed here:

* a gate whose declared `needs` is absent is reported `SKIP:<reason>` and is
  excluded from the pass tally, so the summary cannot claim it passed;
* the runner's exit code is computed from failures only, and a run in which
  every gate skipped still exits non-zero if it was asked to verify something
  and verified nothing.

`probe` is injected so the capability detection is testable without docker or
a live database present.
"""

from __future__ import annotations

import os
import shutil
import socket
from collections.abc import Callable
from dataclasses import dataclass

from .config import Gate

#: How a capability is detected. Overridable in tests.
Probe = Callable[[str], bool]


@dataclass(frozen=True)
class Decision:
    gate: Gate
    run: bool
    reason: str = ""  # why it is skipped, when it is


def _tcp(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def default_probe(need: str) -> bool:
    """Whether this machine can satisfy `need` right now."""
    if need == "docker":
        return shutil.which("docker") is not None
    if need == "redis":
        return _tcp("localhost", 6379)
    if need == "db":
        # The DSN is validated separately by the guard; here we only ask
        # whether *a* database answers, so the skip reason is honest.
        return _tcp("localhost", 5432)
    if need == "spicedb":
        # The endpoint is a host:port in `SPICEDB_ENDPOINT` (`spicedb:50051`
        # in-cluster, `localhost:50071` for a local in-memory server). Probe
        # the configured one, not a fixed port: a gate that skipped because it
        # looked at the wrong port would report "unavailable" for a service
        # that is running.
        host, _, port = os.environ.get("SPICEDB_ENDPOINT", "localhost:50051").rpartition(":")
        return _tcp(host or "localhost", int(port or 50051))
    if need == "network":
        return _tcp("1.1.1.1", 53)
    return True


def _reason(need: str) -> str:
    return {
        "docker": "docker not installed",
        "redis": "no redis on localhost:6379",
        "db": "no database on localhost:5432",
        "spicedb": f"no SpiceDB on {os.environ.get('SPICEDB_ENDPOINT', 'localhost:50051')}",
        "network": "no network",
    }.get(need, f"{need} unavailable")


def decide(gates: tuple[Gate, ...], probe: Probe = default_probe) -> list[Decision]:
    """Resolve each gate to run-or-skip against the machine's capabilities."""
    decisions: list[Decision] = []
    for gate in gates:
        missing = [n for n in gate.needs if not probe(n)]
        if missing:
            decisions.append(Decision(gate, run=False, reason=_reason(missing[0])))
        else:
            decisions.append(Decision(gate, run=True))
    return decisions
