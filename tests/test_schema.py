"""Version skew between a config and the installed build.

The tool is installed editable and shared by every project, so a config that
outruns the installed build runs and silently ignores the declaration. A
`denies` that confines nothing and a `falsify` that proves nothing are both that
failure, and both look identical to success.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from llocal_ci import schema
from llocal_ci.config import ConfigError, load


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(body, encoding="utf-8")
    return path


BASE = 'project = "d"\n[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'


# ── the skew ────────────────────────────────────────────────────────────────


def test_a_schema_3_key_under_a_schema_1_declaration_is_refused(tmp_path):
    """The declaration would be dropped without saying so."""
    path = _write(tmp_path, 'project = "d"\nschema_version = 1\n'
                            '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
                            'denies = ["network"]\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "denies" in str(exc.value)
    assert "needs schema_version 3" in str(exc.value)


def test_the_refusal_names_the_key_not_just_a_number(tmp_path):
    """A version mismatch says only that the two disagree.

    The operator needs to know *which* declaration was dropped, or the fix is a
    guess between bumping a number and deleting the thing they wrote.
    """
    path = _write(tmp_path, 'project = "d"\nschema_version = 2\n'
                            '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
                            'falsify = { file = "f.py" }\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    message = str(exc.value)
    assert "falsify" in message and "schema_version 3" in message


def test_a_config_declaring_a_future_schema_is_refused(tmp_path):
    path = _write(tmp_path, f'project = "d"\nschema_version = {schema.SCHEMA + 1}\n'
                            '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "Update llocal-ci" in str(exc.value)


def test_a_schema_1_config_still_loads(tmp_path):
    """The check must not break the configs that already exist."""
    project = load(_write(tmp_path, 'project = "d"\nschema_version = 1\n'
                                    '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'))
    assert project.gates[0].name == "g"


def test_no_declaration_means_the_oldest_schema(tmp_path):
    """A config written before `schema_version` existed declares schema 1 by
    omission, and must keep working."""
    assert load(_write(tmp_path, BASE)).project == "d"


def test_a_bad_declaration_is_refused(tmp_path):
    path = _write(tmp_path, 'project = "d"\nschema_version = "three"\n'
                            '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "positive integer" in str(exc.value)


def test_an_unknown_top_level_key_is_refused(tmp_path):
    """Same rule as gate keys: a misspelled `scan_dsns` is a scan that reads as
    enabled and is not."""
    path = _write(tmp_path, BASE + "scan_dsn = false\n")
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "scan_dsn" in str(exc.value)


# ── the registry the check reads ────────────────────────────────────────────


def test_every_key_the_loader_accepts_is_in_the_feature_table():
    """The rule at the top of `schema.py`, enforced rather than documented.

    A key added without a `FEATURES` entry is a key the check cannot see, which
    puts the skew back exactly where it was with extra ceremony.
    """
    from llocal_ci import config

    assert config.GATE_KEYS <= set(schema.FEATURES), (
        "gate keys missing from schema.FEATURES: "
        f"{sorted(config.GATE_KEYS - set(schema.FEATURES))}"
    )
    assert config.TOP_KEYS <= set(schema.FEATURES), (
        "top-level keys missing from schema.FEATURES: "
        f"{sorted(config.TOP_KEYS - set(schema.FEATURES))}"
    )


def test_no_feature_claims_a_version_above_the_schema():
    """A feature introduced at 4 in a build that implements 3 is unreachable:
    its own check would refuse every config that uses it."""
    assert max(schema.FEATURES.values()) <= schema.SCHEMA


def test_the_shipped_gates_come_from_the_entry_point_group():
    """Not a hardcoded dict: a second copy of the registry goes stale the first
    time a gate is added to one and not the other."""
    assert schema.SHIPPED_GATES, "no gates discovered — the entry-point group is unread"
    assert "ratchet" in schema.SHIPPED_GATES
    assert schema.SHIPPED_GATES["ratchet"] == "llocal_ci.gates.ratchet"


def test_the_cli_resolves_uses_against_the_discovered_registry(tmp_path):
    from llocal_ci.cli import LIBRARY

    assert LIBRARY == schema.SHIPPED_GATES


def test_an_unknown_uses_names_what_is_available(tmp_path):
    """`uses` is resolved in the CLI, and the error lists what this build ships.

    The listing comes from the entry-point group, so it names a third-party
    gate's package as readily as a shipped one.
    """
    from llocal_ci.cli import _resolve_uses

    path = _write(tmp_path, 'project = "d"\n[[gates]]\nname = "g"\n'
                            'uses = "nope"\ntier = "fast"\n')
    with pytest.raises(ConfigError) as exc:
        _resolve_uses(load(path), path)
    assert "nope" in str(exc.value)
    assert "ratchet" in str(exc.value)
