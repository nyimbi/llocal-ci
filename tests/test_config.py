"""The ci.toml contract, and the refusals that keep a gate from failing open."""

from __future__ import annotations

from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, load

GOOD = """
project = "demo"

[env]
DATABASE_URL = "postgresql+asyncpg://u:p@localhost:5432/demo_test"

[[gates]]
name = "lint"
run = "ruff check ."
tier = "fast"
proves = "lint"

[[gates]]
name = "tests"
run = "pytest"
tier = "default"
needs = ["db"]

[[gates]]
name = "ratchet"
uses = "ratchet"
tier = "fast"
"""


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(body)
    return path


def test_loads_and_orders_gates(tmp_path):
    project = load(_write(tmp_path, GOOD))
    assert project.project == "demo"
    assert [g.name for g in project.gates] == ["lint", "tests", "ratchet"]


def test_default_tier_includes_fast(tmp_path):
    project = load(_write(tmp_path, GOOD))
    assert {g.name for g in project.tier("default")} == {"lint", "tests", "ratchet"}
    assert {g.name for g in project.tier("fast")} == {"lint", "ratchet"}


def test_refuses_a_gate_with_no_command(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, 'project = "x"\n[[gates]]\nname = "a"\n'))
    assert "neither `run` nor `uses`" in str(exc.value)


def test_refuses_an_empty_command(tmp_path):
    with pytest.raises(ConfigError):
        load(_write(tmp_path, 'project = "x"\n[[gates]]\nname = "a"\nrun = "  "\n'))


def test_refuses_run_and_uses_together(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load(
            _write(
                tmp_path, 'project = "x"\n[[gates]]\nname = "a"\nrun = "true"\nuses = "ratchet"\n'
            )
        )
    assert "not both" in str(exc.value)


def test_refuses_an_unknown_tier(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load(
            _write(tmp_path, 'project = "x"\n[[gates]]\nname = "a"\nrun = "true"\ntier = "nope"\n')
        )
    assert "not one of" in str(exc.value)


def test_refuses_an_unknown_need(tmp_path):
    """An unrecognised need would silently disable a capability check."""
    with pytest.raises(ConfigError) as exc:
        load(
            _write(
                tmp_path,
                'project = "x"\n[[gates]]\nname = "a"\nrun = "true"\nneeds = ["kubernetes"]\n',
            )
        )
    assert "unknown needs" in str(exc.value)


def test_refuses_duplicate_gate_names(tmp_path):
    body = (
        'project = "x"\n[[gates]]\nname = "a"\nrun = "true"\n[[gates]]\nname = "a"\nrun = "true"\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "used twice" in str(exc.value)


def test_refuses_a_config_with_no_gates(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, 'project = "x"\n'))
    assert "no [[gates]]" in str(exc.value)


def test_missing_file_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError):
        load(tmp_path / "absent.toml")
