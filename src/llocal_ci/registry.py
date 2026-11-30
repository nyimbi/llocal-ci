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
from urllib.parse import urlsplit

from .config import Gate

#: How a capability is detected. Overridable in tests.
Probe = Callable[[str], bool]

#: The SpiceDB endpoint used when the project names none. One constant, so the
#: probe and the skip reason cannot disagree about which port was checked.
DEFAULT_SPICEDB_ENDPOINT = "localhost:50051"


class EndpointError(ValueError):
    """A `host:port` that cannot be parsed, with the reason stated."""


def parse_endpoint(value: str) -> tuple[str, int]:
    """Split `host:port` into its parts, or raise `EndpointError`.

    Accepts a bare `host:port`, a scheme-prefixed `grpc://host:port` (the
    SpiceDB client takes both), and a bracketed IPv6 literal
    `[::1]:50051`. A missing or non-numeric port is an error rather than a
    default: `localhost:abc` silently becoming `localhost:50051` would probe a
    server the project did not name, and a probe aimed at the wrong port
    reports "unavailable" for a service that is running.

    A `ValueError` here would escape `main` and run *no gates at all* — one
    malformed environment variable disabling the whole registry — so the
    failure is typed and the CLI turns it into a config error before any gate
    runs.
    """
    text = value.strip()
    if not text:
        raise EndpointError(f"{value!r} is empty")
    _, _, text = text.rpartition("://")  # drop any scheme
    if text.startswith("["):  # bracketed IPv6: [::1]:50051
        host, sep, port = text[1:].partition("]:")
        if not sep:
            raise EndpointError(f"{value!r} has no closing ']'")
    else:
        host, sep, port = text.rpartition(":")
        if not sep:
            raise EndpointError(f"{value!r} has no ':port'")
    if not host:
        raise EndpointError(f"{value!r} names no host")
    try:
        number = int(port)
    except ValueError:
        raise EndpointError(f"{value!r} has a non-numeric port {port!r}") from None
    if not 0 < number < 65536:
        raise EndpointError(f"{value!r} has a port outside 1-65535")
    return host, number


def configured_endpoint() -> tuple[str, int]:
    """The SpiceDB endpoint from the environment, or `EndpointError`."""
    return parse_endpoint(os.environ.get("SPICEDB_ENDPOINT", DEFAULT_SPICEDB_ENDPOINT))


@dataclass(frozen=True)
class Decision:
    gate: Gate
    run: bool
    reason: str = ""  # why it is skipped, when it is


#: Where the `db` capability is probed when the project names no DSN. One
#: constant, so the probe and the skip reason cannot disagree.
DEFAULT_DB_TARGET = ("localhost", 5432)


def db_target(dsn: str | None = None) -> tuple[str, int]:
    """The host and port the `db` probe should check.

    Taken from `DATABASE_URL` when one is configured, so the probe checks the
    database the gate will actually open. An unparseable or absent DSN falls
    back to the local default rather than raising: the probe is total by
    contract, and a malformed DSN is the guard's finding to report with its own
    message, not something a capability probe should pre-empt with a crash.
    """
    dsn = (dsn if dsn is not None else os.environ.get("DATABASE_URL", "")).strip()
    if not dsn:
        return DEFAULT_DB_TARGET
    try:
        parts = urlsplit(dsn)
    except ValueError:
        return DEFAULT_DB_TARGET
    if not parts.hostname:
        return DEFAULT_DB_TARGET
    try:
        port = parts.port or 5432
    except ValueError:  # a non-numeric port; `urlsplit` defers the error
        return DEFAULT_DB_TARGET
    return parts.hostname, port


def _tcp(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def default_probe(need: str, dsn: str | None = None) -> bool:
    """Whether this machine can satisfy `need` right now.

    Total by contract: `Probe` is `Callable[[str], bool]`, so a probe that
    raises violates its own type and — because `decide` is called from `main`
    with no handler — takes the whole run down with it, including gates that
    never needed the capability. A malformed `SPICEDB_ENDPOINT` is reported by
    `configured_endpoint` at config time; here it is an unavailability, which
    is the honest answer to "can this machine satisfy `spicedb`".
    """
    if need == "docker":
        return shutil.which("docker") is not None
    if need == "redis":
        return _tcp("localhost", 6379)
    if need == "db":
        # The DSN is validated separately by the guard; here we only ask whether
        # a database answers. But it must be the database the gate will *use*:
        # a fixed `localhost:5432` reports `SKIP: no database on localhost:5432`
        # for a gate pointed at a remote host, and the skip reason is the
        # operator's only clue — naming a host the gate never uses sends them to
        # the wrong machine.
        host, port = db_target(dsn)
        return _tcp(host, port)
    if need == "spicedb":
        # The endpoint is a host:port in `SPICEDB_ENDPOINT` (`spicedb:50051`
        # in-cluster, `localhost:50071` for a local in-memory server). Probe
        # the configured one, not a fixed port: a gate that skipped because it
        # looked at the wrong port would report "unavailable" for a service
        # that is running.
        try:
            host, port = configured_endpoint()
        except EndpointError:
            return False
        return _tcp(host, port)
    if need == "network":
        return _tcp("1.1.1.1", 53)
    return True


def _reason(need: str, dsn: str | None = None) -> str:
    endpoint = os.environ.get("SPICEDB_ENDPOINT", DEFAULT_SPICEDB_ENDPOINT)
    host, port = db_target(dsn)
    return {
        "docker": "docker not installed",
        "redis": "no redis on localhost:6379",
        # Named from the same function the probe uses. Two spellings of the
        # target, one file apart, is how the reason comes to name a host the
        # probe did not check.
        "db": f"no database on {host}:{port}",
        "spicedb": f"no SpiceDB on {endpoint}",
        "network": "no network",
    }.get(need, f"{need} unavailable")


def decide(
    gates: tuple[Gate, ...],
    probe: Probe | None = None,
    env: dict[str, str] | None = None,
) -> list[Decision]:
    """Resolve each gate to run-or-skip against the machine's capabilities.

    The `db` probe checks the DSN the gate will be handed: the gate's own
    `DATABASE_URL`, else the project's `[env]` one (`env`), else the operator's.
    Probing only the operator's environment checked `localhost:5432` for a gate
    whose config pointed elsewhere, and ran it against a database that was not
    there.
    """
    decisions: list[Decision] = []
    for gate in gates:
        dsn = gate.env.get("DATABASE_URL") or (env or {}).get("DATABASE_URL")
        check = probe or (lambda need, dsn=dsn: default_probe(need, dsn))
        missing = [n for n in gate.needs if not check(n)]
        if missing:
            decisions.append(Decision(gate, run=False, reason=_reason(missing[0], dsn)))
        else:
            decisions.append(Decision(gate, run=True))
    return decisions
