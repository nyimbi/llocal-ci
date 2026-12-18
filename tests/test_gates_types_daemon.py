"""The `types-daemon` gate: a warm checker when available, the plain one always.

The rules under test: the daemon runs only when it is actually present, a
missing daemon is a slower answer (the plain command) and says so, and the
gate's verdict is the exit status of whichever check ran - never a pass it did
not observe.
"""

from __future__ import annotations

import sys
from pathlib import Path

from llocal_ci.gates.types_daemon import Settings, main, run


def _bin(tmp_path: Path, name: str, script: str) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    path.chmod(0o755)
    return directory


def _settings(**kw) -> Settings:
    return Settings(**{"command": "true", **kw})


def test_a_present_daemon_is_run_with_its_arguments(tmp_path, monkeypatch, capsys):
    marker = tmp_path / "daemon-ran"
    directory = _bin(
        tmp_path,
        "dmypy",
        f'printf "%s" "$*" > {marker}\nexit 0\n',
    )
    monkeypatch.setenv("PATH", f"{directory}:/usr/bin:/bin")
    assert run(tmp_path, _settings(daemon_args="src tests")) == 0
    assert marker.read_text() == "run -- src tests"
    assert "persistent dmypy" in capsys.readouterr().out


def test_a_present_daemon_that_fails_fails_the_gate(tmp_path, monkeypatch, capsys):
    directory = _bin(tmp_path, "dmypy", "exit 1\n")
    monkeypatch.setenv("PATH", f"{directory}:/usr/bin:/bin")
    assert run(tmp_path, _settings()) == 1
    assert "exited 1" in capsys.readouterr().err


def test_a_missing_daemon_falls_back_to_the_plain_command(tmp_path, monkeypatch, capsys):
    marker = tmp_path / "plain-ran"
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    settings = _settings(command=f"printf ran > {marker}")
    assert run(tmp_path, settings) == 0
    assert marker.read_text() == "ran"
    assert "not found" in capsys.readouterr().out


def test_a_failing_plain_command_fails_the_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert run(tmp_path, _settings(command="exit 1")) == 1


def test_the_gate_main_reports_a_missing_table_as_config_error(tmp_path, capsys):
    config = tmp_path / "ci.toml"
    config.write_text('project = "d"\n', encoding="utf-8")
    assert main(["--project-root", str(tmp_path), "--config", str(config)]) == 2
    assert "config error" in capsys.readouterr().out


def test_the_gate_main_runs_with_the_loaded_config(tmp_path, monkeypatch, capsys):
    config = tmp_path / "ci.toml"
    config.write_text('[types_daemon]\ncommand = "true"\n', encoding="utf-8")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert main(["--project-root", str(tmp_path), "--config", str(config)]) == 0
    assert "not found" in capsys.readouterr().out


def test_the_gate_is_discovered_by_the_cli_registry():
    from llocal_ci import schema

    assert "types-daemon" in schema.SHIPPED_GATES


def test_the_module_is_runnable_as_the_cli_invokes_it(tmp_path):
    import subprocess

    config = tmp_path / "ci.toml"
    config.write_text('[types_daemon]\ncommand = "true"\n', encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "llocal_ci.gates.types_daemon",
            "--project-root",
            str(tmp_path),
            "--config",
            str(config),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
