"""What this build can do, as one machine-readable document.

Agentic coding tools (Claude/Codex/OpenCode/Pi/custom agents) need a stable
contract — version, schema, exit codes, result states, tiers, needs, denies,
shipped gates, recommended commands — without scraping help text or parsing
prose that is not a contract. `--capabilities --json` answers all of it in one
call, before any config is read, on a tree whose config this build refuses.

Every value comes from the code constants that own it (`schema.SCHEMA`,
`schema.FEATURES`, `config.TIERS/NEEDS/DENIES`, `runner.Run` exit constants).
A literal duplicated here would be a copy that drifts, and a capabilities
document that lies is worse than none.
"""

from __future__ import annotations

from typing import Any

from . import config as config_mod
from . import schema
from .runner import Run

#: The exit-code vocabulary, as the agent-facing branch table. `1` and `3` are
#: the runner's own constants; `0` and `2` are the boundaries the CLI owns.
EXIT_VERIFIED = 0
EXIT_GATE_FAILED = Run.EXIT_FAILED  # 1
EXIT_CONFIG_ERROR = 2
EXIT_NOTHING_VERIFIED = Run.EXIT_NOTHING_VERIFIED  # 3

#: The result states an agent may see. QUARANTINED is deliberately not in the
#: runner's status vocabulary: it is a field combination (`quarantined_until`
#: non-empty on an existing status), reported here because an agent reading a
#: manifest must not mistake a quarantined gate for a plain pass.
RESULT_STATES = ("PASS", "FAIL", "SKIP", "CACHED", "FLAKY", "UNSTABLE")

#: The recommended agent loop, one entry per intent.
AGENT_COMMANDS = {
    "inspect": "llocal-ci --list --verbose",
    "fast": "llocal-ci --tier fast --fail-fast --json",
    "select": "llocal-ci --touches <base> --json",
    "explain": "llocal-ci --explain --json",
}


def document() -> dict[str, Any]:
    """The capabilities document. No config is read; this works anywhere."""
    return {
        "kind": "capabilities",
        "exit_code": EXIT_VERIFIED,
        "tool": {
            "name": "llocal-ci",
            "version": schema.tool_version(),
            "schema": schema.SCHEMA,
        },
        "exit_codes": {
            str(EXIT_VERIFIED): "verified (pass/cached/quarantined)",
            str(EXIT_GATE_FAILED): "gate failed",
            str(EXIT_CONFIG_ERROR): "config/invocation/proof error",
            str(EXIT_NOTHING_VERIFIED): "nothing verified",
        },
        "result_states": [*RESULT_STATES, "QUARANTINED"],
        "result_states_note": (
            "QUARANTINED is a field combination (quarantined_until non-empty on "
            "an existing status), not a Result.status constant."
        ),
        "tiers": list(config_mod.TIERS),
        "needs": list(config_mod.NEEDS),
        "denies": list(config_mod.DENIES),
        "shipped_gates": dict(schema.SHIPPED_GATES),
        "features": dict(schema.FEATURES),
        "agent_commands": dict(AGENT_COMMANDS),
    }


def render(doc: dict[str, Any]) -> str:
    """The same facts as human text, for a terminal without `--json`."""
    lines = [
        f"llocal-ci {doc['tool']['version']} — capabilities (config schema "
        f"{doc['tool']['schema']})",
        "",
        "exit codes:",
    ]
    lines += [f"  {code}: {meaning}" for code, meaning in doc["exit_codes"].items()]
    lines += [
        "",
        f"result states: {', '.join(doc['result_states'])}",
        f"  ({doc['result_states_note']})",
        f"tiers: {', '.join(doc['tiers'])}",
        f"needs: {', '.join(doc['needs'])}",
        f"denies: {', '.join(doc['denies'])}",
        f"shipped gates: {', '.join(sorted(doc['shipped_gates'])) or '(none)'}",
        "",
        "recommended commands:",
    ]
    lines += [f"  {name}: {command}" for name, command in doc["agent_commands"].items()]
    return "\n".join(lines)
