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


def _with_top_level(body: str, line: str, *, schema: int | None = None) -> str:
    """Insert a top-level key above the first table header.

    Concatenating onto `GOOD` puts the key *inside* the last `[ratchet.checks]`
    table, where it is silently a member of that table and not of the project —
    which is exactly how the first version of these tests "failed to raise":
    the value never reached `_copy_excludes` at all.

    `schema` rewrites the declared version, for a key introduced later than the
    one `GOOD` declares. Passing it here rather than bumping `GOOD` keeps the
    schema-13 tests testing schema 13 — the negotiation is what refuses a key
    the declared version does not cover, and a fixture that always declared the
    newest version would never exercise that branch.
    """
    head, sep, tail = body.partition("\n[")
    assert sep, "GOOD has no table to anchor against"
    if schema is not None:
        assert "schema_version = 13" in head, "GOOD no longer declares 13"
        head = head.replace("schema_version = 13", f"schema_version = {schema}")
    return f"{head}\n{line}{sep}{tail}"


def test_copy_excludes_defaults_to_empty(tmp_path):
    """Absent, the project adds nothing — the built-in list still applies."""
    assert load(_write(tmp_path, GOOD)).copy_excludes == ()


def test_copy_excludes_are_read(tmp_path):
    project = load(
        _write(tmp_path, _with_top_level(GOOD, 'copy_excludes = ["data", ".uv-cache"]', schema=14))
    )
    assert project.copy_excludes == ("data", ".uv-cache")


def test_copy_excludes_rejects_a_path_separator(tmp_path):
    """A path matches no basename, so the exclusion would copy everything anyway.

    The silent version of this is the "a filter that excludes nothing reports
    clean forever" shape: the option reads as declared and skips nothing.
    """
    with pytest.raises(ConfigError, match="path separator"):
        load(_write(tmp_path, _with_top_level(GOOD, 'copy_excludes = ["cache/data"]', schema=14)))


def test_copy_excludes_rejects_an_empty_name(tmp_path):
    with pytest.raises(ConfigError, match="empty entry"):
        load(_write(tmp_path, _with_top_level(GOOD, 'copy_excludes = [""]', schema=14)))


def test_copy_excludes_rejects_a_non_string(tmp_path):
    with pytest.raises(ConfigError, match="not a string"):
        load(_write(tmp_path, _with_top_level(GOOD, "copy_excludes = [3]", schema=14)))


def test_copy_ignore_applies_the_project_names(tmp_path):
    """The function the copiers call, not the field they read.

    Asserting the parsed tuple leaves the join unproven; this plants a
    directory name and asks the callable `copytree` would receive whether it
    excludes it.
    """
    from llocal_ci.sandbox import SCRATCH_EXCLUDES, copy_ignore

    project = Project(project="p", gates=(), copy_excludes=("data",))
    ignore = copy_ignore(project)
    assert ignore(str(tmp_path), ["data"]) == {"data"}
    assert ignore(str(tmp_path), ["src"]) == set()
    # And the built-in list still applies, so a project's names are additive.
    builtin = SCRATCH_EXCLUDES[0]
    assert ignore(str(tmp_path), [builtin]) == {builtin}


def test_copy_ignore_without_a_project_keeps_the_builtin_list(tmp_path):
    from llocal_ci.sandbox import SCRATCH_EXCLUDES, copy_ignore

    ignore = copy_ignore(None)
    assert ignore(str(tmp_path), [SCRATCH_EXCLUDES[0]]) == {SCRATCH_EXCLUDES[0]}
    assert ignore(str(tmp_path), ["data"]) == set()


def test_copy_ignore_keeps_a_callers_extra_names(tmp_path):
    """`attribute.py` carries `venv` (no dot); folding it onto this function
    without a way to pass it would have silently stopped excluding it."""
    from llocal_ci.sandbox import copy_ignore

    ignore = copy_ignore(None, "venv")
    assert ignore(str(tmp_path), ["venv"]) == {"venv"}


def test_copy_excludes_needs_the_schema_that_introduced_it(tmp_path):
    """A config declaring 13 must be refused, not silently dropped.

    The negotiation exists because the tool is installed editable and shared:
    a `ci.toml` using a key the *installed* build does not implement would run
    and quietly ignore the declaration. Found by accident — the first version
    of these tests appended the key to a schema-13 fixture and the loader
    refused it, which is the branch working. Pinned here so it stays working.
    """
    with pytest.raises(ConfigError, match="needs schema_version >= 14"):
        load(_write(tmp_path, _with_top_level(GOOD, 'copy_excludes = ["data"]')))


def test_an_unknown_top_level_key_suggests_the_close_one(tmp_path):
    """`tmeout`-shaped typos are the failure mode `difflib` was born for: the
    error names every known key, and the suggestion connects the typo to the
    key it was reaching for. Still a refusal — a suggestion is not an accept."""
    from llocal_ci.config import ConfigError, load

    body = _with_top_level(GOOD, 'project_name = "typo"')
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    message = str(exc.value)
    assert "unknown key(s) 'project_name'" in message
    assert "did you mean 'project'?" in message


def test_a_nonsense_key_gets_no_suggestion(tmp_path):
    """A wrong suggestion is worse than none: it reads as a claim the tool
    verified something it did not. Cutoff 0.6 keeps it out."""
    from llocal_ci.config import ConfigError, load

    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, _with_top_level(GOOD, "xyzzy_plugh = 1")))
    assert "did you mean" not in str(exc.value)


def test_an_unknown_gate_key_suggests_the_close_one(tmp_path):
    from llocal_ci.config import ConfigError, load

    body = GOOD.replace('run = "ruff check ."', 'run = "ruff check ."\ntmeout = 5')
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    assert "did you mean 'timeout'?" in str(exc.value)


def test_the_future_key_refusal_names_key_required_declared_and_supported(tmp_path):
    """The four numbers an operator needs to decide between bumping the
    declaration and updating the tool."""
    from llocal_ci.config import ConfigError, load

    body = (
        'project = "d"\nschema_version = 1\n[[gates]]\nname = "g"\nrun = "true"\n'
        'tier = "fast"\ndenies = ["network"]\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(_write(tmp_path, body))
    message = str(exc.value)
    assert "denies" in message
    assert ">= 3" in message
    assert "declares 1" in message
    assert "supports" in message


def test_notify_include_validates_and_defaults(tmp_path):
    body = """project = "demo"
schema_version = 15
[[gates]]
name = "lint"
run = "true"
tier = "fast"

[[notify]]
name = "chat"
kind = "webhook"
token_env = "HOOK"
include = ["run_dir", "report"]
"""
    project = load(_write(tmp_path, body))
    assert project.notify[0].include == ("run_dir", "report")

    body2 = """project = "demo"
schema_version = 15
[[gates]]
name = "lint"
run = "true"
tier = "fast"

[[notify]]
name = "chat"
kind = "webhook"
token_env = "HOOK"
"""
    project2 = load(_write(tmp_path, body2))
    assert project2.notify[0].include == ()


def test_notify_include_rejects_unknown_and_duplicate_values(tmp_path):
    bad = """project = "demo"
schema_version = 15
[[gates]]
name = "lint"
run = "true"
tier = "fast"

[[notify]]
name = "chat"
kind = "webhook"
token_env = "HOOK"
include = ["run_dir", "wat"]
"""
    with pytest.raises(ConfigError, match="unknown include"):
        load(_write(tmp_path, bad))

    dup = """project = "demo"
schema_version = 15
[[gates]]
name = "lint"
run = "true"
tier = "fast"

[[notify]]
name = "chat"
kind = "webhook"
token_env = "HOOK"
include = ["run_dir", "run_dir"]
"""
    with pytest.raises(ConfigError, match="must not repeat"):
        load(_write(tmp_path, dup))


def test_notify_include_requires_schema_15(tmp_path):
    bad = """project = "demo"
schema_version = 14
[[gates]]
name = "lint"
run = "true"
tier = "fast"

[[notify]]
name = "chat"
kind = "webhook"
token_env = "HOOK"
include = ["run_dir"]
"""
    with pytest.raises(ConfigError, match=r"needs schema_version >= 15"):
        load(_write(tmp_path, bad))


def test_cache_dir_requires_schema_16(tmp_path):
    bad = """project = "demo"
schema_version = 15
cache_dir = ".ci-cache"

[[gates]]
name = "lint"
run = "true"
tier = "fast"
"""
    with pytest.raises(ConfigError, match=r"needs schema_version >= 16"):
        load(_write(tmp_path, bad))


def test_cache_dir_loads(tmp_path):
    good = """project = "demo"
schema_version = 16
cache_dir = ".ci-cache"

[[gates]]
name = "lint"
run = "true"
tier = "fast"
"""
    project = load(_write(tmp_path, good))
    assert project.cache_dir == ".ci-cache"


def test_matrix_expands_deterministically_and_substitutes(tmp_path):
    body = """project = "demo"
schema_version = 17

[[gates]]
name = "test"
run = "pytest -k {py}"
tier = "fast"
touches = ["src/{py}.py"]
env = { PY = "{py}" }
matrix = { py = ["a", "b"] }
"""
    project = load(_write(tmp_path, body))
    assert [g.name for g in project.gates] == ["test[py=a]", "test[py=b]"]
    assert project.gates[0].run == "pytest -k a"
    assert project.gates[1].touches == ("src/b.py",)
    assert project.gates[0].env["PY"] == "a"


def test_matrix_duplicate_expanded_name_is_rejected(tmp_path):
    body = """project = "demo"
schema_version = 17

[[gates]]
name = "test[py=a]"
run = "true"
tier = "fast"

[[gates]]
name = "test"
run = "true"
tier = "fast"
matrix = { py = ["a"] }
"""
    with pytest.raises(ConfigError, match="used twice"):
        load(_write(tmp_path, body))


def test_include_merges_deterministically_and_local_wins(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(
        """schema_version = 18
project = "base"
[env]
A = "1"
B = "2"

[[gates]]
name = "base-gate"
run = "true"
tier = "fast"
""",
        encoding="utf-8",
    )
    mainp = _write(
        tmp_path,
        """schema_version = 18
include = ["base.toml"]
project = "demo"
[env]
B = "over"

[[gates]]
name = "local"
run = "true"
tier = "fast"
""",
    )
    project = load(mainp)
    assert project.project == "demo"
    assert project.env["A"] == "1"
    assert project.env["B"] == "over"
    assert [g.name for g in project.gates] == ["base-gate", "local"]


def test_include_cycle_is_rejected(tmp_path):
    a = tmp_path / "a.toml"
    b = tmp_path / "b.toml"
    a.write_text(
        'schema_version=18\ninclude=["b.toml"]\nproject="p"\n[[gates]]\nname="a"\nrun="true"\n',
        encoding="utf-8",
    )
    b.write_text(
        'schema_version=18\ninclude=["a.toml"]\nproject="p"\n[[gates]]\nname="b"\nrun="true"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="include cycle"):
        load(a)


def test_include_duplicate_gate_name_is_rejected(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(
        'schema_version=18\nproject="p"\n[[gates]]\nname="dup"\nrun="true"\n', encoding="utf-8"
    )
    mainp = _write(
        tmp_path,
        """schema_version = 18
include = ["base.toml"]
project = "p"
[[gates]]
name = "dup"
run = "true"
""",
    )
    with pytest.raises(ConfigError, match="used twice"):
        load(mainp)


def test_include_merge_keeps_the_local_schema_declaration():
    """schema_version is local-wins. A merge that raised it to the maximum of
    the files would validate a low-declaring local file against keys it cannot
    honour."""
    from llocal_ci import config as config_mod

    merged = config_mod._merge_raw({"schema_version": 18}, {"schema_version": 12})
    assert merged["schema_version"] == 12
    inherited = config_mod._merge_raw({"schema_version": 18}, {})
    assert inherited["schema_version"] == 18


def test_include_notify_include_needs_15_top_level_include_needs_18(tmp_path):
    notify_ok = _write(
        tmp_path,
        """schema_version = 15
project = "demo"

[[gates]]
name = "g"
run = "true"

[[notify]]
name = "n"
kind = "webhook"
token_env = "HOOK"
include = ["run_dir"]
""",
    )
    assert load(notify_ok).notify

    top_bad = _write(
        tmp_path,
        """schema_version = 15
include = ["other.toml"]
project = "demo"

[[gates]]
name = "g"
run = "true"
""",
    )
    with pytest.raises(ConfigError, match=r"`include`.*needs schema_version >= 18"):
        load(top_bad)


def test_shards_expand_into_named_gates_with_env(tmp_path):
    body = """project = "demo"
schema_version = 20

[[gates]]
name = "tests"
run = "pytest --splits $LLOCAL_CI_SHARD_COUNT --group $LLOCAL_CI_SHARD_INDEX"
tier = "fast"
touches = ["src/**"]
shards = 3
"""
    project = load(_write(tmp_path, body))
    assert [g.name for g in project.gates] == [
        "tests[shard=0/3]",
        "tests[shard=1/3]",
        "tests[shard=2/3]",
    ]
    assert [g.env["LLOCAL_CI_SHARD_INDEX"] for g in project.gates] == ["0", "1", "2"]
    assert all(g.env["LLOCAL_CI_SHARD_COUNT"] == "3" for g in project.gates)
    # The parent name addresses every shard, in order; a full name one.
    assert [g.name for g in project.matching("tests")] == [g.name for g in project.gates]
    assert [g.name for g in project.matching("tests[shard=1/3]")] == ["tests[shard=1/3]"]
    assert project.matching("nope") == ()


@pytest.mark.parametrize("value", ["1", "0", "65", '"2"', "true"])
def test_shards_outside_the_domain_are_refused(tmp_path, value):
    body = f"""project = "demo"
schema_version = 20
[[gates]]
name = "tests"
run = "true"
shards = {value}
"""
    with pytest.raises(ConfigError, match="shards"):
        load(_write(tmp_path, body))


def test_shards_needs_schema_20(tmp_path):
    body = """project = "demo"
schema_version = 19
[[gates]]
name = "tests"
run = "true"
shards = 2
"""
    with pytest.raises(ConfigError, match=r"`shards`.*needs schema_version"):
        load(_write(tmp_path, body))


def test_depending_on_a_sharded_parent_is_refused(tmp_path):
    body = """project = "demo"
schema_version = 20

[[gates]]
name = "tests"
run = "true"
shards = 2

[[gates]]
name = "after"
run = "true"
depends_on = ["tests"]
"""
    with pytest.raises(ConfigError, match="sharded"):
        load(_write(tmp_path, body))
