"""The capability registry: what this machine can satisfy, and where it looks.

The defect these pin is a skip reason naming a host the gate never uses. A
probe aimed at a fixed `localhost:5432` reports "no database on localhost:5432"
for a gate pointed at a remote host, and that reason is the operator's only
clue — so it has to name the machine the gate would have opened.
"""

from __future__ import annotations

from llocal_ci.registry import _reason, db_target

# ── D12/D25: the probe checks the database the gate will open ───────────────


def test_the_db_probe_uses_the_configured_dsn(monkeypatch):
    """A fixed `localhost:5432` reports `SKIP: no database on localhost:5432`
    for a gate pointed at a remote host, and the skip reason is the operator's
    only clue — naming a host the gate never uses sends them to the wrong
    machine."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.internal:6543/app")
    assert db_target() == ("db.internal", 6543)


def test_a_bare_dsn_takes_the_default_port(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.internal/app")
    assert db_target() == ("db.internal", 5432)


def test_a_scheme_with_a_driver_suffix_is_read(monkeypatch):
    """`postgresql+asyncpg://` is what SQLAlchemy configs carry, and it is the
    form in the tool's own README."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db.internal:5555/app")
    assert db_target() == ("db.internal", 5555)


def test_no_dsn_falls_back_to_local(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert db_target() == ("localhost", 5432)


def test_an_unparseable_dsn_falls_back_rather_than_raising(monkeypatch):
    """The probe is total by contract: `Probe` is `Callable[[str], bool]`, and a
    probe that raises takes the whole run down. A malformed DSN is the guard's
    finding to report, not something a capability probe pre-empts with a crash."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://host:notaport/app")
    assert db_target() == ("localhost", 5432)


def test_the_skip_reason_names_the_probed_target(monkeypatch):
    """The reason and the probe read one function, or the reason comes to name
    a host the probe did not check."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.internal:6543/app")
    assert _reason("db") == "no database on db.internal:6543"


# ── the db probe checks the DSN the gate is handed ─────────────────────────


def _closed_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _listener():
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    return s


def test_the_db_probe_reads_the_project_env(monkeypatch):
    """`[env]` points at a closed port while the operator's DSN answers: skip."""
    from llocal_ci.config import Gate
    from llocal_ci.registry import decide

    with _listener() as up:
        monkeypatch.setenv("DATABASE_URL", f"postgresql://u@127.0.0.1:{up.getsockname()[1]}/x")
        closed = _closed_port()
        gate = Gate(name="g", run="true", tier="fast", needs=("db",))
        [d] = decide((gate,), env={"DATABASE_URL": f"postgresql://u@127.0.0.1:{closed}/x_ci"})
    assert not d.run
    assert d.reason == f"no database on 127.0.0.1:{closed}"


def test_the_gate_env_wins_over_the_project_env(monkeypatch):
    """A gate's own DSN is the one it opens, so it is the one probed."""
    from llocal_ci.config import Gate
    from llocal_ci.registry import decide

    monkeypatch.setenv("DATABASE_URL", f"postgresql://u@127.0.0.1:{_closed_port()}/op")
    with _listener() as up:
        port = up.getsockname()[1]
        gate = Gate(
            name="g",
            run="true",
            tier="fast",
            needs=("db",),
            env={"DATABASE_URL": f"postgresql://u@127.0.0.1:{port}/x_ci"},
        )
        [d] = decide((gate,), env={"DATABASE_URL": f"postgresql://u@127.0.0.1:{_closed_port()}/x"})
    assert d.run
