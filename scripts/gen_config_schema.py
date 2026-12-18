#!/usr/bin/env python3
"""Generate `docs/schema/ci-config.schema.json` from the code constants.

The schema is generated, not hand-written: an enum that lives in two places is
an enum that drifts, and a drift here is a schema that validates a config the
loader refuses (or the reverse). Every constant below is imported from the
module that owns it, and `tests/test_schema_docs.py` re-runs this generator
and compares — so the file on disk is evidence, not the source.

Run: `python3 scripts/gen_config_schema.py` (writes the file; exits 0).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from llocal_ci import config as config_mod  # noqa: E402
from llocal_ci import notify as notify_mod  # noqa: E402
from llocal_ci import requires as requires_mod  # noqa: E402
from llocal_ci import schema as schema_mod  # noqa: E402


def build() -> dict:
    gate_props = {
        "name": {"type": "string", "description": "Unique gate name; --only addresses it."},
        "run": {"type": "string", "description": "Shell command, run from the project root."},
        "uses": {
            "type": "string",
            "description": "A gate this tool (or a third-party package) ships; "
            "resolves to a module command. Mutually meaningful with `run`.",
        },
        "tier": {"enum": list(config_mod.TIERS), "description": "Selection tier."},
        "proves": {"type": "string", "description": "One-line claim shown in the summary."},
        "needs": {
            "type": "array",
            "items": {"enum": list(config_mod.NEEDS)},
            "description": "Machine capabilities the gate requires; skipped if unmet.",
        },
        "denies": {
            "type": "array",
            "items": {"enum": list(config_mod.DENIES)},
            "description": "Capabilities to confine; enforced only where the sandbox supports it.",
        },
        "env": {
            "type": "object",
            "additionalProperties": {"type": "string"},
            "description": "Gate env requirements; overrides project [env].",
        },
        "timeout": {"type": "number", "exclusiveMinimum": 0, "description": "Seconds."},
        "depends_on": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Prerequisite gate names.",
        },
        "touches": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Globs of the gate's jurisdiction.",
        },
        "falsify": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "find": {"type": "string"},
                "replace": {"type": "string"},
            },
            "required": ["file", "find", "replace"],
            "additionalProperties": False,
            "description": "The mutation that proves the gate can fail.",
        },
        "resource": {"type": "string", "description": "Exclusive lease for concurrency."},
        "retries": {"type": "integer", "minimum": 0, "description": "Retries before FAIL."},
        "quarantine_until": {
            "type": "string",
            "pattern": r"^\d{4}-\d{2}-\d{2}$",
            "description": "YYYY-MM-DD; a bounded deferral, not a silent deletion.",
        },
        "exits": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "Allowed exit codes.",
        },
        "expects": {
            "type": "object",
            "properties": {
                "kind": {"enum": list(config_mod.EXPECTS_KINDS)},
                "url": {"type": "string"},
                "code": {"type": "integer"},
                "on": {"type": "string"},
            },
            "required": ["kind", "url", "code"],
            "additionalProperties": False,
            "description": "A machine-checkable negative fact --recheck re-derives.",
        },
        "cache_on_observed": {"type": "boolean", "description": "Key the cache on observed reads."},
        "requires": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "gate": {"type": "string"},
                    "sha": {"type": "string", "minLength": requires_mod.MIN_SHA},
                    "signer": {"type": "string"},
                    "max_age_days": {"type": "integer", "minimum": 0},
                },
                "required": sorted(requires_mod.REQUIRED_KEYS - {"signer", "max_age_days"}),
                "additionalProperties": False,
                "description": "Cross-repo gate evidence at a pinned commit.",
            },
        },
        "shards": {
            "type": "integer",
            "minimum": 2,
            "maximum": 64,
            "description": "Fan this gate out into N shards with LLOCAL_CI_SHARD_INDEX/COUNT.",
        },
        "matrix": {
            "type": "object",
            "additionalProperties": {
                "type": "array",
                "items": {"type": ["string", "number", "boolean"]},
                "minItems": 1,
            },
            "description": "Deterministic gate expansion matrix; values substituted as {key}.",
        },
    }
    notify_props = {
        "name": {"type": "string"},
        "kind": {"enum": list(notify_mod.KINDS)},
        "token_env": {
            "type": "string",
            "description": "Name of the env var holding the URL; never the URL.",
        },
        "events": {"enum": list(notify_mod.EVENTS)},
        "gates": {"type": "array", "items": {"type": "string"}},
        "include": {
            "type": "array",
            "items": {"type": "string", "enum": ["run_dir", "report", "attest", "web"]},
            "description": "Artifact refs to include in the payload (paths/URLs only).",
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/opencode-ai/llocal-ci/ci-config.schema.json",
        "title": "llocal-ci ci.toml",
        "description": (
            "The config schema this llocal-ci build implements. Generated from the "
            "code constants by scripts/gen_config_schema.py; do not edit by hand."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": ["project", "gates"],
        "properties": {
            "project": {"type": "string", "description": "Project name; the guard protects it."},
            "schema_version": {
                "type": "integer",
                "minimum": 1,
                "maximum": schema_mod.SCHEMA,
                "description": f"Must be <= {schema_mod.SCHEMA} (this build's schema).",
            },
            "env": {
                "type": "object",
                "additionalProperties": {"type": "string"},
                "description": "Project-wide env; allowlisted operator env sits below it.",
            },
            "gates": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name"],
                    "properties": gate_props,
                },
            },
            "scan_dsns": {
                "type": "boolean",
                "description": "Scan tracked source for hardcoded DSNs.",
            },
            "notify": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "kind", "token_env"],
                    "properties": notify_props,
                },
            },
            "cost": {
                "type": "object",
                "properties": {
                    "weights": {"type": "object", "additionalProperties": {"type": "number"}}
                },
                "additionalProperties": False,
            },
            "require_falsification": {
                "type": "boolean",
                "description": "Unproven gates fail the run.",
            },
            "copy_excludes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Extra scratch-copy excludes.",
            },
            "cache_dir": {
                "type": "string",
                "description": "Shared content-addressed cache directory (entries/<sha256>.json).",
            },
            "include": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Config files to include (resolved relative to this file).",
            },
            "ratchet": {
                "type": "object",
                "description": "Config table for the shipped `ratchet` gate.",
            },
            "secrets": {
                "type": "object",
                "description": "Config table for the shipped `secrets` gate.",
            },
            "types_daemon": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "daemon": {"type": "string"},
                    "daemon_args": {"type": "string"},
                },
                "required": ["command"],
                "additionalProperties": False,
                "description": "Config table for the shipped `types-daemon` gate.",
            },
            "tests_select": {
                "type": "object",
                "properties": {
                    "test_command": {"type": "string"},
                    "coverage_db": {"type": "string"},
                    "base": {"type": "string"},
                    "always": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["test_command"],
                "additionalProperties": False,
                "description": "Config table for the shipped `test-select` gate.",
            },
        },
        "x-features": dict(sorted(schema_mod.FEATURES.items(), key=lambda kv: (kv[1], kv[0]))),
    }


def main() -> int:
    out = ROOT / "docs" / "schema" / "ci-config.schema.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
