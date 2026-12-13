"""Enforcement of what a gate declares it must not reach.

`needs` decides whether a gate runs; it never bounded what the gate could
reach. `denies` is that bound, and the polarity is the opposite on purpose:
confining a gate that *requires* the network would guarantee it fails.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from llocal_ci.config import ConfigError, Gate, load
from llocal_ci.sandbox import ENFORCEABLE, plan


def _gate(run: str = "true", **kw) -> Gate:
    return Gate(name="g", run=run, tier="fast", **kw)


def test_a_gate_that_declares_nothing_is_unconfined():
    result = plan(_gate(), None)
    assert result.confined is False
    assert result.command == "true"


def test_a_declared_denial_wraps_the_command():
    result = plan(_gate(denies=("network",)), None)
    if sys.platform == "darwin" and not _has("sandbox-exec"):
        pytest.skip("sandbox-exec absent")
    assert result.confined is True
    assert result.command != "true"


def test_the_sandbox_list_is_the_config_list():
    """Two lists that agree today are not one source of truth.

    `gate.py` existed twice in one tree and the deployed copy was not the one
    the checker read, so every check validated a file production did not run.
    """
    from llocal_ci import config

    assert ENFORCEABLE == frozenset(config.DENIES)


def _has(tool: str) -> bool:
    from shutil import which

    return which(tool) is not None


# ── the boundary, end to end ────────────────────────────────────────────────


@pytest.mark.skipif(
    not (sys.platform == "darwin" and _has("sandbox-exec")),
    reason="needs a kernel sandbox; the plan is still unit-tested above",
)
def test_a_denied_network_is_actually_unreachable(tmp_path):
    """The claim is about reachability, so the only evidence is a real connect.

    A probe that reads the plan is a probe of the plan. This runs a command that
    opens a socket and reads what happened.
    """
    probe = "exec 3<>/dev/tcp/1.1.1.1/53 && echo REACHED || echo BLOCKED"
    for denies, expected in ((("network",), "BLOCKED"), ((), "REACHED")):
        planned = plan(_gate(run=probe, denies=denies), tmp_path)
        proc = subprocess.run(
            planned.command, shell=True, cwd=tmp_path, capture_output=True, text=True
        )
        assert expected in proc.stdout, f"denies={denies}: {proc.stdout} {proc.stderr}"


# ── the config boundary ─────────────────────────────────────────────────────


def test_a_denial_the_runner_cannot_enforce_is_refused(tmp_path):
    """Better refused than reported: an unenforceable denial reads as a
    boundary that is not there."""
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 3\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'denies = ["docker"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown denies" in str(exc.value)


def test_a_misspelled_key_is_refused(tmp_path):
    """A key the runner does not read is a declaration it does not honour.

    `denies` typed as `denies_network` gives a gate that looks confined and is
    not — the same failure as a misspelled `needs`, and the whole defect class
    this tool exists to catch.
    """
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\n[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        "denies_network = true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown key" in str(exc.value)
    assert "denies_network" in str(exc.value)


# ── backend reporting, per platform (simulated: the branches are the contract) ─


def _platform(monkeypatch, name: str, tools: dict[str, str | None]) -> None:
    from llocal_ci import sandbox as sandbox_mod

    monkeypatch.setattr(sandbox_mod, "_platform", lambda: name)
    monkeypatch.setattr(sandbox_mod.shutil, "which", lambda tool: tools.get(tool))


def test_macos_reports_the_sandbox_exec_backend(monkeypatch):
    _platform(monkeypatch, "darwin", {"sandbox-exec": "/usr/bin/sandbox-exec"})
    result = plan(_gate(denies=("network",)), None)
    assert result.confined is True
    assert result.reason == "confined: sandbox-exec profile"


def test_macos_without_sandbox_exec_is_honestly_unconfined(monkeypatch):
    _platform(monkeypatch, "darwin", {})
    result = plan(_gate(denies=("network",)), None)
    assert result.confined is False
    assert "sandbox-exec not found" in result.reason


def test_linux_bwrap_reports_the_backend_and_quotes_the_cwd(monkeypatch, tmp_path):
    _platform(monkeypatch, "linux", {"bwrap": "/usr/bin/bwrap"})
    spaced = tmp_path / "with space"
    spaced.mkdir()
    result = plan(_gate(denies=("network",)), spaced)
    assert result.confined is True
    assert result.reason == "confined: bwrap --unshare-net"
    assert "--unshare-net" in result.command
    assert "'" in result.command  # the cwd is quoted, not interpolated raw


def test_linux_without_bwrap_names_what_is_available(monkeypatch):
    _platform(monkeypatch, "linux", {"unshare": "/usr/bin/unshare"})
    result = plan(_gate(denies=("network",)), None)
    assert result.confined is False
    assert "bwrap not found" in result.reason
    assert "available but not used: unshare" in result.reason


def test_an_unknown_platform_is_unconfined_with_a_reason(monkeypatch):
    _platform(monkeypatch, "win32", {})
    result = plan(_gate(denies=("network",)), None)
    assert result.confined is False
    assert "win32" in result.reason


def test_an_unenforceable_denial_is_reported_not_applied(monkeypatch):
    _platform(monkeypatch, "darwin", {"sandbox-exec": "/usr/bin/sandbox-exec"})
    gate = _gate(denies=("network",))
    object.__setattr__(gate, "denies", ("network", "docker"))
    result = plan(gate, None)
    assert result.confined is False
    assert "UNENFORCED" in result.reason
    assert "docker" in result.reason


def test_copy_ignore_covers_builtin_project_and_extra_names(tmp_path):
    from llocal_ci.config import Project
    from llocal_ci.sandbox import copy_ignore

    project = Project("d", (), source=tmp_path / "ci.toml", copy_excludes=("data",))
    ignore = copy_ignore(project, "venv")
    names = ["data", "venv", "node_modules", "keep.py"]
    assert set(ignore(str(tmp_path), names)) == {"data", "venv", "node_modules"}
    # No project and no extra: only the built-in list applies.
    assert set(copy_ignore()(str(tmp_path), names)) == {"node_modules"}
