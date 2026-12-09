"""`--capabilities`: one machine-readable contract for agent consumers.

The values are the code constants themselves — if `config.TIERS` moves, the
document moves with it, because the test below asserts equality against the
constants rather than against frozen literals.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from llocal_ci import capabilities as caps
from llocal_ci import config as config_mod
from llocal_ci import schema
from llocal_ci.cli import main


def _caps_json(tmp_path: Path) -> dict:
    """Run `--capabilities --json` in a directory with no ci.toml at all.

    The no-config case is the contract: capabilities is a fact about the build,
    not about the project, so it must answer before the config is read.
    """
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--capabilities", "--json", "--config", str(tmp_path / "absent.toml")])
    assert code == 0
    return json.loads(out.getvalue())


def test_capabilities_json_answers_without_a_config(tmp_path):
    doc = _caps_json(tmp_path)
    assert doc["kind"] == "capabilities"
    assert doc["exit_code"] == 0
    for key in (
        "tool",
        "exit_codes",
        "result_states",
        "tiers",
        "needs",
        "denies",
        "shipped_gates",
        "features",
        "agent_commands",
    ):
        assert key in doc, key


def test_capabilities_values_are_the_code_constants():
    doc = caps.document()
    assert doc["tool"]["schema"] == schema.SCHEMA
    assert doc["tool"]["version"] == schema.tool_version()
    assert doc["tiers"] == list(config_mod.TIERS)
    assert doc["needs"] == list(config_mod.NEEDS)
    assert doc["denies"] == list(config_mod.DENIES)
    assert doc["shipped_gates"] == dict(schema.SHIPPED_GATES)
    assert doc["features"] == dict(schema.FEATURES)
    assert doc["exit_codes"]["1"]  # the runner's own failed constant
    assert "3" in doc["exit_codes"]


def test_capabilities_documents_the_quarantine_combination():
    """QUARANTINED is reported to agents, with its field-combination caveat —
    never as a status literal a manifest could carry."""
    doc = caps.document()
    assert "QUARANTINED" in doc["result_states"]
    assert "quarantined_until" in doc["result_states_note"]


def test_capabilities_human_text_covers_the_same_facts(capsys):
    code = main(["--capabilities"])
    assert code == 0
    text = capsys.readouterr().out
    assert "llocal-ci" in text
    assert "exit codes:" in text
    assert "tiers:" in text


def test_capabilities_refuses_events(tmp_path):
    err_probe = subprocess.run(
        [sys.executable, "-m", "llocal_ci.cli", "--capabilities", "--events"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert err_probe.returncode == 2
    assert "--events" in err_probe.stderr


def test_capabilities_runs_without_ci_toml_in_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert main(["--capabilities", "--json"]) == 0
    doc = json.loads(out.getvalue())
    assert doc["kind"] == "capabilities"
