"""The schema files stay in sync with the code constants that own them.

`docs/schema/ci-config.schema.json` is generated, so the sync test is not
"the enums match" but "the generator reproduces the file on disk" — a drift
in either direction fails. Plus a shape check on a minimal config, without a
jsonschema dependency: the stdlib `json` reads the schema, and the loader
reads the config.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "docs" / "schema" / "ci-config.schema.json"
GENERATOR = ROOT / "scripts" / "gen_config_schema.py"


def _load() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_the_schema_file_is_what_the_generator_produces():
    """The file on disk is the generator's output, not a copy that drifted:
    run the generator, then rebuild the document from the constants and
    compare. A hand edit, or constants that moved, fail here."""
    import importlib.util

    result = subprocess.run(
        [sys.executable, str(GENERATOR)], capture_output=True, text=True, cwd=ROOT
    )
    assert result.returncode == 0, result.stderr
    spec = importlib.util.spec_from_file_location("gen_config_schema", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert _load() == module.build()


def test_schema_enums_equal_the_code_constants():
    from llocal_ci import config as config_mod
    from llocal_ci import notify as notify_mod
    from llocal_ci import requires as requires_mod
    from llocal_ci import schema as schema_mod

    doc = _load()
    props = doc["properties"]
    gate = props["gates"]["items"]["properties"]

    assert set(props) >= set(config_mod.TOP_KEYS)
    assert set(gate) == set(config_mod.GATE_KEYS)
    assert gate["tier"]["enum"] == list(config_mod.TIERS)
    assert gate["needs"]["items"]["enum"] == list(config_mod.NEEDS)
    assert gate["denies"]["items"]["enum"] == list(config_mod.DENIES)
    assert gate["expects"]["properties"]["kind"]["enum"] == list(config_mod.EXPECTS_KINDS)

    notify = props["notify"]["items"]["properties"]
    assert set(notify) == set(config_mod.NOTIFY_KEYS)
    assert notify["kind"]["enum"] == list(notify_mod.KINDS)
    assert notify["events"]["enum"] == list(notify_mod.EVENTS)

    req = gate["requires"]["items"]
    assert set(req["properties"]) == set(requires_mod.REQUIRED_KEYS)
    assert req["properties"]["sha"]["minLength"] == requires_mod.MIN_SHA

    assert props["schema_version"]["maximum"] == schema_mod.SCHEMA
    assert doc["x-features"] == dict(
        sorted(schema_mod.FEATURES.items(), key=lambda kv: (kv[1], kv[0]))
    )


def test_the_schema_rejects_an_unknown_key_shape(tmp_path):
    """A minimal stdlib check: the schema declares `additionalProperties:
    false` at the top and on gates, so the shape of a config the loader
    refuses is visible to a consumer before it loads anything."""
    doc = _load()
    assert doc["additionalProperties"] is False
    assert doc["properties"]["gates"]["items"]["additionalProperties"] is False
    assert doc["properties"]["gates"]["minItems"] == 1
    assert set(doc["required"]) == {"project", "gates"}


def test_a_valid_config_shape_is_accepted(tmp_path):
    """The repo's own ci.toml, converted to the shape the schema describes:
    a real config validates against the generated schema's structure."""
    import tomllib

    raw = tomllib.loads((ROOT / "ci.toml").read_text(encoding="utf-8"))
    doc = _load()
    top = set(raw)
    allowed = set(doc["properties"])
    assert top <= allowed, f"unknown top keys: {top - allowed}"
    for gate in raw.get("gates", []):
        gkeys = set(gate)
        gallowed = set(doc["properties"]["gates"]["items"]["properties"])
        assert gkeys <= gallowed, f"unknown gate keys: {gkeys - gallowed}"
