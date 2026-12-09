from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from llocal_ci.cli import LIBRARY, _resolve_uses
from llocal_ci.config import Gate, Project


def run_gate(module: str, project_root: Path, config: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            module,
            "--project-root",
            str(project_root),
            "--config",
            str(config),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_resolve_uses_builds_module_command(tmp_path):
    config = tmp_path / "ci.toml"
    config.write_text('project="demo"\n[[gates]]\nname="demo"\nrun="true"\n', encoding="utf-8")
    project = Project("demo", (Gate("ratchet-gate", "", "fast", uses="ratchet"),), source=config)
    resolved = _resolve_uses(project, config)
    gate = resolved.gates[0]
    assert gate.uses == "ratchet"
    assert " -m llocal_ci.gates.ratchet " in gate.run
    assert '--project-root "$PWD"' in gate.run
    assert f"--config {config}" in gate.run
    assert "ratchet" in LIBRARY


def test_gate_module_harness_reports_config_error(tmp_path):
    # shipped ratchet gate: missing [ratchet] table => usage/config error exit 2
    config = tmp_path / "ci.toml"
    config.write_text('project="demo"\nschema_version=13\n', encoding="utf-8")
    proc = run_gate("llocal_ci.gates.ratchet", tmp_path, config)
    assert proc.returncode == 2
    assert "ratchet" in (proc.stdout + proc.stderr).lower()
