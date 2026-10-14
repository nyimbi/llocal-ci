"""Enforcement of what a gate declares it must not reach.

`needs` decides whether a gate runs; it never bounded what the gate could
reach. `denies` is that bound, and the polarity is the opposite on purpose:
confining a gate that *requires* the network would guarantee it fails.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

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
        'denies_network = true\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown key" in str(exc.value)
    assert "denies_network" in str(exc.value)
