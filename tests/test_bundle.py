"""`--bundle`: one recorded run as a directory a reviewer can open offline.

The design rule under test: a bundle is the claim and its supporting output, not
the machine state that produced it (the cache is excluded), it refuses to mix
two runs in one directory, and its SHA256SUMS is what lets a recipient tell that
what they received is what was sent.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path

import pytest

from llocal_ci import bundle
from llocal_ci.cli import main
from llocal_ci.export import ExportError


def _run_dir(tmp_path: Path, run_id: str = "20260101T000000-abc1234") -> Path:
    run_dir = tmp_path / ".ci-runs"
    d = run_dir / run_id
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(
        json.dumps({"run_id": run_id, "project": "demo", "exit_code": 0, "gates": []}),
        encoding="utf-8",
    )
    (d / "unit.log").write_text("output\n", encoding="utf-8")
    (d / "trace.json").write_text("{}", encoding="utf-8")
    cache = d / "cache"
    cache.mkdir()
    (cache / "entry.json").write_text("{}", encoding="utf-8")
    return run_dir


def test_a_bundle_has_the_evidence_but_not_the_cache(tmp_path):
    run_dir = _run_dir(tmp_path)
    dest = tmp_path / "bundle"
    doc = bundle.build(run_dir, "latest", dest)
    assert doc["kind"] == "bundle"
    assert doc["exit_code"] == 0
    assert doc["run_id"] == "20260101T000000-abc1234"
    assert (dest / "manifest.json").is_file()
    assert (dest / "unit.log").is_file()
    assert (dest / "trace.json").is_file()
    assert not (dest / "cache").exists(), "the cache is machine state, not evidence"
    assert (dest / "README.md").is_file()
    assert (dest / "SHA256SUMS").is_file()
    assert doc["files"] == ["manifest.json", "trace.json", "unit.log"]


def test_every_digest_in_the_bundle_verifies(tmp_path):
    run_dir = _run_dir(tmp_path)
    dest = tmp_path / "bundle"
    bundle.build(run_dir, "latest", dest)
    for line in (dest / "SHA256SUMS").read_text().splitlines():
        digest, rel = line.split("  ", 1)
        got = hashlib.sha256((dest / rel).read_bytes()).hexdigest()
        assert got == digest, rel


def test_a_bundle_refuses_a_non_empty_destination(tmp_path):
    run_dir = _run_dir(tmp_path)
    dest = tmp_path / "bundle"
    dest.mkdir()
    (dest / "someone-elses-file").write_text("x", encoding="utf-8")
    with pytest.raises(bundle.BundleError, match="not empty"):
        bundle.build(run_dir, "latest", dest)


def test_a_bundle_of_a_missing_run_is_refused(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    with pytest.raises(ExportError, match="no recorded run"):
        bundle.build(run_dir, "latest", tmp_path / "bundle")


# ── through the CLI ────────────────────────────────────────────────────────


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "demo"\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    return path


def _cli(tmp_path: Path, *flags: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(
            ["--config", str(_config(tmp_path)), "--run-dir", str(tmp_path / ".ci-runs"), *flags]
        )
    return code, out.getvalue(), err.getvalue()


def test_the_cli_bundles_a_recorded_run_as_a_json_document(tmp_path):
    _run_dir(tmp_path)
    code, out, _err = _cli(tmp_path, "--bundle", str(tmp_path / "bundle"), "--json")
    assert code == 0
    doc = json.loads(out)
    assert doc["kind"] == "bundle"
    assert doc["exit_code"] == code
    assert (tmp_path / "bundle" / "manifest.json").is_file()


def test_the_cli_reports_a_missing_run_as_exit_two(tmp_path):
    code, _out, err = _cli(tmp_path, "--bundle", str(tmp_path / "bundle"))
    assert code == 2
    assert "bundle error" in err


def test_events_are_refused_for_a_bundle(tmp_path):
    _run_dir(tmp_path)
    code, _out, err = _cli(tmp_path, "--bundle", str(tmp_path / "bundle"), "--events")
    assert code == 2
    assert "--events" in err
