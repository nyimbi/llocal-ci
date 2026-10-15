"""Refuse to point a gate at a database it must never touch.

The failure this exists for: a CI run resolves a DSN to a database holding
real data — a production restore on a developer's laptop, a shared staging
box — and the first DB-backed gate drops or recreates every table in it. The
gate reports green. The data is gone.

Two rules, both deliberately explicit:

* **An empty value is a refusal, not a pass.** A gate handed no DSN measures
  nothing, and a check that measures nothing must fail rather than report
  success. (`psql` will happily connect to a default local database when
  given an empty DSN, which is how a "0 mismatches" report gets produced from
  the wrong database entirely.)
* **The database name is checked against a denylist.** A denylist is chosen
  over "must match the test pattern" on purpose: a pattern that is a strict
  subset of what it should match fails *open* — it reports clean for exactly
  the case it was written to catch. A denylist fails closed for the names you
  list and is trivially extendable.

The maintenance database `postgres` is refused unconditionally: a gate that
migrates or drops tables against `postgres` is a mistake in every project.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

#: Always refused, whatever the project's denylist says. A schema-mutating
#: gate against the maintenance database is wrong in every project.
ALWAYS_PROTECTED = frozenset({"postgres", "template0", "template1"})

#: The variable naming the project's own protected databases. Comma-separated.
PROTECTED_ENV = "CI_PROTECTED_DATABASES"


#: Not a frozen dataclass. `@dataclass(frozen=True)` on an exception class
#: makes `exc.__traceback__ = ...` raise `FrozenInstanceError`, and that
#: assignment is what pytest, `contextlib`'s re-raise, and `with_traceback()`
#: all do. The failure is not in the tool — it is in every *harness* that
#: touches the exception, and it masks the real error: a `ConfigError` raised
#: inside `pytest.raises` surfaces as `FrozenInstanceError` instead of the
#: message. Reproduced before changing this, with the same assignment the
#: context manager performs.
@dataclass
class GuardError(Exception):
    """A DSN that must not be used, with the reason a reader can act on."""

    variable: str
    value: str
    reason: str

    def __str__(self) -> str:  # noqa: D105 — the message is the report
        shown = _redact(self.value) if self.value else "(empty)"
        return f"{self.variable}={shown}: {self.reason}"


#: Query-string keys whose value is a credential. `asyncpg` and SQLAlchemy
#: both accept these, and a DSN written that way puts the password somewhere
#: `urlsplit(...).password` does not look — so the redaction missed it and the
#: credential was printed into the terminal and the scrollback.
SECRET_QUERY_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "sslpassword",
        "sslcertkey",
        "secret",
        "token",
        "apikey",
        "api_key",
    }
)


def _redact(dsn: str) -> str:
    """A DSN with every credential replaced, for printing.

    Two places a password hides: the userinfo (`user:pass@`) and the query
    string (`?password=...`). Redacting only the first is how a guard's own
    error message leaks the credential it refused to use.
    """
    parts = urlsplit(dsn)
    netloc = parts.netloc
    if parts.password is not None:
        netloc = netloc.replace(f":{parts.password}@", ":***@", 1)
    if parts.query:
        pairs = []
        for pair in parts.query.split("&"):
            key, sep, _ = pair.partition("=")
            pairs.append(f"{key}=***" if sep and key.lower() in SECRET_QUERY_KEYS else pair)
        parts = parts._replace(query="&".join(pairs))
    return parts._replace(netloc=netloc).geturl()


def database_name(dsn: str) -> str:
    """The database a DSN names, in the form the driver will resolve it.

    Empty string when the DSN names none — `postgresql://host/` and
    `postgresql://host` both select a database the driver defaults, which is
    not a database this runner chose and so is not one it may touch.

    The path is **percent-decoded**, because that is what the driver does.
    `urlsplit` leaves `%73` alone, so an undecoded comparison sees
    `postgre%73` where libpq sees `postgres`:

        $ psql "postgresql:///postgre%73" -c "select current_database()"
        postgres

    Comparing names in a different normal form from the one the driver
    resolves is the whole defect — the guard was the only parser in the chain
    that did not decode. Decoding is RFC 3986 behaviour and libpq is the
    reference implementation, so this is not a driver quirk.

    Nothing else is normalised. libpq does *not* collapse a trailing slash or
    a `.` segment: `postgresql:///postgres/` looks for a database literally
    named `postgres/` and fails to connect. Refusing those would be
    over-refusal — a guard's job is to refuse connections that would work.
    """
    return unquote(urlsplit(dsn).path.lstrip("/"))


def protected_databases(project: str = "") -> frozenset[str]:
    """The names this run must refuse: the built-in set plus the project's.

    `CI_PROTECTED_DATABASES` is a comma-separated list, so a project adds its
    own names without editing the tool.
    """
    extra = {name.strip() for name in os.environ.get(PROTECTED_ENV, "").split(",") if name.strip()}
    if project:
        extra.add(project)
    return ALWAYS_PROTECTED | extra


def guard_dsn(variable: str, value: str | None, project: str = "") -> str:
    """Return `value` if it is safe to use, else raise `GuardError`.

    Applied to every DSN the runner exports, before any command runs, so a
    refusal costs nothing and issues no DDL.
    """
    if not value or not value.strip():
        raise GuardError(
            variable,
            value or "",
            "unset or empty. A gate pointed at no database measures nothing, so "
            "this is a refusal rather than a skip.",
        )
    name = database_name(value)
    if not name:
        raise GuardError(
            variable,
            value,
            "names no database (the driver would default to one this runner did "
            "not choose). Name the database explicitly.",
        )
    if name in protected_databases(project):
        listed = ", ".join(sorted(protected_databases(project)))
        raise GuardError(
            variable,
            value,
            f"names the protected database {name!r}. This run may only touch a "
            f"scratch database. Protected: {listed}. Override the list with "
            f"{PROTECTED_ENV} only if you are certain.",
        )
    return value
