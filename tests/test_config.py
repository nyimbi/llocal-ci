"""The ci.toml contract, and the refusals that keep a gate from failing open."""

from __future__ import annotations

from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, Project, load

GOOD = """
project = "demo"
schema_version = 13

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

[ratchet]
baseline = "ci/quality_baseline.json"

[[ratchet.checks]]
name = "ruff_errors"
run = "ruff check --output-format json ."
count = "json-array"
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


# ── D13: tier expressions ───────────────────────────────────────────────────


def _proj(*tiers: str) -> Project:
    return Project(
        project="d",
        gates=tuple(Gate(name=f"g{i}", run="true", tier=t) for i, t in enumerate(tiers)),
    )


def test_default_includes_fast():
    assert [g.tier for g in _proj("fast", "default", "e2e").tier("default")] == [
        "fast",
        "default",
    ]


def test_a_single_tier_selects_only_itself():
    assert [g.tier for g in _proj("fast", "default", "e2e").tier("fast")] == ["fast"]


def test_tiers_compose_with_a_comma():
    """`--tier fast,security` is the expression the closed enumeration had no way
    to write, so a project wanting both ran two invocations and remembered
    both."""
    assert [g.tier for g in _proj("fast", "default", "security", "e2e").tier("fast,security")] == [
        "fast",
        "security",
    ]


def test_whitespace_around_a_comma_is_tolerated():
    assert len(_proj("fast", "security").tier(" fast , security ")) == 2


def test_a_composed_default_still_expands():
    assert [g.tier for g in _proj("fast", "default", "security").tier("default,security")] == [
        "fast",
        "default",
        "security",
    ]


def test_an_unknown_tier_is_a_config_error_naming_the_known_ones():
    """The `choices=` list used to refuse these at argparse; without it the
    refusal has to happen here and has to name what is valid."""
    with pytest.raises(ConfigError) as exc:
        _proj("fast").tier("fastt")
    assert "fastt" in str(exc.value) and "security" in str(exc.value)


def test_an_empty_expression_is_refused():
    """`--tier ,` selects nothing, and a run that selects nothing must say so
    rather than silently exit 0 having verified nothing."""
    with pytest.raises(ConfigError):
        _proj("fast").tier(",")


def test_a_tier_with_no_gates_is_an_empty_selection_not_an_error():
    """A project with no a11y gates is not misconfigured."""
    assert _proj("fast").tier("a11y") == ()


# ── The shipped gates, and the tables they read ─────────────────────────────


def test_a_shipped_gate_may_declare_its_own_config_table(tmp_path):
    """`uses = "ratchet"` reads `[ratchet]` out of the same file, and the loader
    used to refuse that key. Both shipped gates were unreachable through the
    tool: the only way to run one was `python -m llocal_ci.gates.ratchet`, which
    skips the runner, the cache, the manifest and the trust check."""
    project = load(_write(tmp_path, GOOD))
    assert [g.name for g in project.gates] == ["lint", "tests", "ratchet"]


def test_a_shipped_gate_without_its_table_is_refused_at_load(tmp_path):
    """The gate cannot start without the table. Refused here rather than in the
    subprocess, where the error would arrive after the run had begun."""
    body = 'project = "x"\nschema_version = 13\n[[gates]]\nname = "a"\nuses = "ratchet"\n'
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "[ratchet]" in str(exc.value)


def test_every_shipped_gate_table_is_a_top_level_key():
    """The defect was these two sets disagreeing. A gate whose table the loader
    refuses is a gate nobody can declare, and nothing else in the tree says so."""
    from llocal_ci import config

    missing = sorted(set(config.GATE_TABLES.values()) - config.TOP_KEYS)
    assert missing == [], f"gate tables the loader refuses: {missing}"


def test_every_shipped_gate_table_has_a_schema_version():
    """A key absent from `FEATURES` is a key the schema check cannot see, so a
    config declaring an older version is accepted and the table silently read."""
    from llocal_ci import config, schema

    unseen = sorted(set(config.GATE_TABLES.values()) - set(schema.FEATURES))
    assert unseen == [], f"keys no schema version names: {unseen}"


def test_replace_preserves_every_project_field():
    """D14 was left open as a maintenance hazard: `_resolve_uses` rebuilds the
    whole `Project` to substitute one gate's `run`, and a rebuild that silently
    dropped a field would take `source`, `env` or `scan_dsns` with it.

    The hazard is not one `dataclasses.replace` can have. It copies every field,
    runs `__post_init__`, and *raises* on a field it cannot reconstruct — so the
    failure mode is a loud error, not a quiet loss. Asserted rather than assumed,
    because "replace is safe" is the premise the whole deferral rests on.
    """
    import dataclasses

    project = Project(
        project="demo",
        gates=(Gate(name="g", run="true", tier="fast"),),
        env={"DATABASE_URL": "postgresql:///scratch"},
        source=Path("/tmp/ci.toml"),
        scan_dsns=False,
        require_falsification=True,
    )
    rebuilt = dataclasses.replace(
        project, gates=(dataclasses.replace(project.gates[0], run="cmd"),)
    )
    # Every field but the one deliberately changed survives, compared as the
    # whole dataclass so a field added later cannot escape the assertion.
    assert rebuilt.gates[0].run == "cmd"
    assert dataclasses.replace(rebuilt, gates=project.gates) == project
    assert rebuilt.source == project.source
    assert rebuilt.scan_dsns is False
    assert rebuilt.require_falsification is True


def test_replace_loses_an_init_false_field_quietly():
    """The hazard D14 names, measured — and it is the *quiet* direction.

    `replace` copies only the `init` fields, so an `init=False` field that
    `__post_init__` does not set is simply absent from the rebuilt object. It
    does not raise. Three probes reported an `AttributeError` here and all three
    were raising it themselves — one in an f-string's `repr`, two in a
    `getattr` — which is why the assertion is `hasattr` on a value that was
    never formatted.

    So the deferral of D14 cannot rest on "the failure is loud". It rests on
    `Project` having no `init=False` field for the path to lose anything from,
    which the first test pins from the other side.
    """
    import dataclasses

    @dataclasses.dataclass(frozen=True)
    class Derived:
        name: str
        derived: str = dataclasses.field(init=False)

    rebuilt = dataclasses.replace(Derived(name="a"), name="b")
    assert rebuilt.name == "b"
    assert not hasattr(rebuilt, "derived"), "replace raised after all — recheck the deferral"

    @dataclasses.dataclass(frozen=True)
    class WithDefault:
        name: str
        derived: str = dataclasses.field(init=False, default="d")

    assert dataclasses.replace(WithDefault(name="a"), name="b").derived == "d"
