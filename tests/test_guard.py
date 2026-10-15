"""The guard's contract: refuse what must be refused, allow what must be allowed.

The allow cases matter as much as the refusals — a guard that refuses
everything is as broken as one that refuses nothing, and it is the failure
that gets the guard deleted.
"""

from __future__ import annotations

import pytest

from llocal_ci.guard import GuardError, database_name, guard_dsn

SCRATCH = "postgresql+asyncpg://wakili:wakili@localhost:5432/wakili_test"


def test_refuses_the_protected_production_database(monkeypatch):
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "wakili")
    with pytest.raises(GuardError) as exc:
        guard_dsn("DATABASE_URL", "postgresql+asyncpg://wakili:wakili@localhost:5432/wakili")
    assert "protected database 'wakili'" in str(exc.value)


def test_refuses_an_empty_value():
    """An empty DSN measures nothing; it must fail, not pass."""
    for value in ("", "   ", None):
        with pytest.raises(GuardError) as exc:
            guard_dsn("DATABASE_URL", value)
        assert "unset or empty" in str(exc.value)


def test_refuses_the_maintenance_database():
    with pytest.raises(GuardError):
        dsn = "postgresql://localhost:5432/postgres"  # ci-dsn-ok: the refused input
        guard_dsn("DATABASE_URL", dsn)


def test_refuses_a_dsn_that_names_no_database():
    with pytest.raises(GuardError) as exc:
        guard_dsn("DATABASE_URL", "postgresql://localhost:5432")
    assert "names no database" in str(exc.value)


def test_allows_the_scratch_database(monkeypatch):
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "wakili")
    assert guard_dsn("TEST_DATABASE_URL", SCRATCH) == SCRATCH


def test_allows_a_migration_scratch_database(monkeypatch):
    """The migration test names its clone `<app>_migchain_<pid>_<uuid>`."""
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "wakili")
    dsn = "postgresql+asyncpg://wakili:wakili@localhost:5432/wakili_test_migchain_42_ab12cd"
    assert guard_dsn("ADMIN_DATABASE_URL", dsn) == dsn


def test_a_denylist_does_not_match_by_substring(monkeypatch):
    """`wakili` must not match `wakili_test` — the failure mode is over-refusal."""
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "wakili")
    assert database_name(SCRATCH) == "wakili_test"
    guard_dsn("DATABASE_URL", SCRATCH)  # must not raise


def test_the_project_name_is_protected_without_env(monkeypatch):
    monkeypatch.delenv("CI_PROTECTED_DATABASES", raising=False)
    with pytest.raises(GuardError):
        guard_dsn("DATABASE_URL", "postgresql://localhost:5432/wakili", project="wakili")


def test_the_error_redacts_the_password():
    with pytest.raises(GuardError) as exc:
        dsn = "postgresql://user:hunter2@localhost:5432/postgres"  # ci-dsn-ok: redaction input
        guard_dsn("DATABASE_URL", dsn)
    assert "hunter2" not in str(exc.value)
    assert "***" in str(exc.value)
