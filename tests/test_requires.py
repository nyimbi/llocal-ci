"""Cross-repository gate contracts: a premise about a tree this run cannot see.

The design rules under test, each of which is a way the feature could read as
verification while performing none:

* an unmet requirement is a **FAIL**, not a SKIP — the machine can ask the
  question, and the answer is no;
* the commit is **required**, because "passed at some point" is satisfied by any
  manifest at all;
* the requirement is checked **before the cache**, so a green from when the
  premise held cannot answer a run where it does not;
* an unsigned manifest satisfies a requirement and **says so**, and a `signer`
  turns that into a hard requirement.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llocal_ci import requires, sign
from llocal_ci.config import ConfigError, Gate, Project, load
from llocal_ci.registry import decide
from llocal_ci.requires import MIN_SHA, Requirement
from llocal_ci.runner import commit_hash, run_gates


def _repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=root, check=True)
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)
    return root


def _head(root: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _manifest(
    repo: Path,
    *,
    gates: list[dict],
    commit: str | None = None,
    run_id: str = "20260101-000000-deadbeef",
    signature: dict | None = None,
) -> Path:
    """Write a manifest the way a run of `repo` would have."""
    run_dir = repo / ".ci-runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    document = {
        "run_id": run_id,
        "project": repo.name,
        "tree": "abcd1234",
        "commit": _head(repo) if commit is None else commit,
        "config_sha256": "0" * 16,
        "started": "2026-01-01T00:00:00Z",
        "finished": "2026-01-01T00:00:01Z",
        "exit_code": 0,
        "counts": {},
        "gates": gates,
    }
    if signature is not None:
        document[sign.SIG_FIELD] = signature
    (run_dir / "manifest.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    return run_dir / "manifest.json"


def _gate(**kw) -> Gate:
    base = {"name": "g", "run": "true", "tier": "fast"}
    return Gate(**{**base, **kw})


def _project(root: Path, gates: tuple[Gate, ...], **kw) -> Project:
    (root / "ci.toml").write_text("", encoding="utf-8")
    return Project(project="here", gates=gates, source=root / "ci.toml", **kw)


# ── config parsing ──────────────────────────────────────────────────────────


def test_a_requires_entry_parses(tmp_path):
    (tmp_path / "ci.toml").write_text(
        'project = "x"\nschema_version = 11\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'requires = [{ repo = "../lib", gate = "types", sha = "a1b2c3d" }]\n',
        encoding="utf-8",
    )
    project = load(tmp_path / "ci.toml")
    assert project.gates[0].requires == (Requirement(repo="../lib", gate="types", sha="a1b2c3d"),)


def test_requires_needs_schema_11(tmp_path):
    """A tool that cannot honour `requires` must refuse the config, not run it
    with the premise dropped — a gate that reads as cross-checked and is not."""
    (tmp_path / "ci.toml").write_text(
        'project = "x"\nschema_version = 10\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'requires = [{ repo = "../lib", gate = "types", sha = "a1b2c3d" }]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="requires"):
        load(tmp_path / "ci.toml")


@pytest.mark.parametrize(
    "entry, message",
    [
        ('{ repo = "", gate = "t", sha = "a1b2c3d" }', "repo"),
        ('{ repo = "../l", gate = "", sha = "a1b2c3d" }', "gate"),
        ('{ repo = "../l", gate = "t", sha = "" }', "sha"),
        ('{ repo = "../l", gate = "t", sha = "a1b2" }', "sha"),
        ('{ repo = "../l", gate = "t", sha = "zzzzzzzz" }', "sha"),
        ('{ repo = "../l", gate = "t", sha = "a1b2c3d", typo = "x" }', "unknown"),
    ],
)
def test_a_malformed_requirement_is_refused(tmp_path, entry, message):
    (tmp_path / "ci.toml").write_text(
        'project = "x"\nschema_version = 11\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        f"requires = [{entry}]\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=message):
        load(tmp_path / "ci.toml")


def test_the_short_sha_floor_is_seven():
    assert MIN_SHA == 7


# ── resolution ──────────────────────────────────────────────────────────────


def test_a_pass_at_the_pinned_commit_satisfies(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert found[0].ok
    assert "unsigned" in found[0].detail


def test_a_fail_does_not_satisfy(tmp_path):
    """The subset rule: a requirement reads as proof, so a FAIL must not match
    the predicate the way a PASS does."""
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "FAIL"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert not found[0].ok
    assert "not PASS" in found[0].detail


def test_a_cached_status_does_not_satisfy(tmp_path):
    """CACHED is a claim about a previous run; a requirement needs a pass."""
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "CACHED"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert not found[0].ok


def test_the_wrong_commit_does_not_satisfy(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    (other / "a.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "move"], cwd=other, check=True)
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    stale = _head(other)
    # Pin a commit that is not the one the manifest records.
    found = requires.check((Requirement(repo="lib", gate="types", sha="0" * 40),), root=tmp_path)
    assert not found[0].ok
    assert stale[:12] in found[0].detail  # names what it does have


def test_a_gate_the_other_repo_does_not_declare_is_named(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "lint", "status": "PASS"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert not found[0].ok
    assert "does not declare" in found[0].detail


def test_a_missing_repository_is_named(tmp_path):
    found = requires.check(
        (Requirement(repo="../nowhere", gate="types", sha="a1b2c3d"),), root=tmp_path
    )
    assert not found[0].ok
    assert "no recorded runs" in found[0].detail


def test_a_run_recording_no_commit_says_so(tmp_path):
    """Manifests written before commit recording existed have no `commit`."""
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}], commit="")
    found = requires.check((Requirement(repo="lib", gate="types", sha="a1b2c3d"),), root=tmp_path)
    assert not found[0].ok
    assert "no commit at all" in found[0].detail


# ── signatures ──────────────────────────────────────────────────────────────


def test_an_unsigned_manifest_satisfies_and_says_unsigned(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert found[0].ok
    assert not found[0].signed
    assert "unsigned" in found[0].detail


def test_a_named_signer_refuses_an_unsigned_manifest(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8], signer="deadbeef"),),
        root=tmp_path,
    )
    assert not found[0].ok
    assert "carries no signature" in found[0].detail


def test_a_signature_block_with_no_value_is_unsigned_in_the_provenance_line(tmp_path):
    """`signed` and the "signed by …" line come from the verified signature.

    A block carrying a `fingerprint` and an empty `value` is what `sign.verify`
    calls `UNSIGNED` — there is no signature to check. The provenance line was
    built from the raw row instead, so this manifest was reported
    `signed: True, "signed by deadbeefdeadbeef"` while the same record's
    requirement check had just called it unsigned. Both readings were of one
    file, in one `Evidence`, and the optimistic one was the one an operator
    would quote.
    """
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(
        other,
        gates=[{"name": "types", "status": "PASS"}],
        signature={"alg": "ed25519", "value": "", "fingerprint": "deadbeefdeadbeef"},
    )
    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8]),), root=tmp_path
    )
    assert found[0].ok, found[0].detail
    assert not found[0].signed
    assert "unsigned" in found[0].detail
    assert "deadbeefdeadbeef" not in found[0].detail


def test_a_signed_manifest_satisfies_a_named_signer(tmp_path, monkeypatch):
    if not sign.available():
        pytest.skip("the `cryptography` extra is not installed")
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    sign.generate()
    fingerprint = sign.fingerprint(sign.public_text())

    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    path = _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    document = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(sign.sign(document), indent=2), encoding="utf-8")

    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8], signer=fingerprint),),
        root=tmp_path,
    )
    assert found[0].ok, found[0].detail
    assert found[0].signed
    assert fingerprint in found[0].detail


def test_a_signed_manifest_edited_after_signing_does_not_satisfy(tmp_path, monkeypatch):
    """The whole point of the signature: an edited manifest is not evidence."""
    if not sign.available():
        pytest.skip("the `cryptography` extra is not installed")
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    sign.generate()

    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    path = _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    document = json.loads(path.read_text(encoding="utf-8"))
    signed = sign.sign(document)
    signed["project"] = "tampered"  # a value change, after signing
    path.write_text(json.dumps(signed, indent=2), encoding="utf-8")

    found = requires.check(
        (Requirement(repo="lib", gate="types", sha=_head(other)[:8], signer=""),),
        root=tmp_path,
    )
    assert not found[0].ok
    assert "does not verify" in found[0].detail


# ── the runner: a FAIL, before the cache ────────────────────────────────────


def test_an_unmet_requirement_fails_the_gate_and_runs_nothing(tmp_path):
    marker = tmp_path / "ran"
    gate = _gate(
        name="integration",
        run=f"touch {marker}",
        requires=(Requirement(repo="../nowhere", gate="types", sha="a1b2c3d"),),
    )
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 1
    assert [r.status for r in run.results] == ["FAIL"]
    assert not marker.exists(), "the command ran despite an unmet requirement"


def test_a_met_requirement_lets_the_gate_run(tmp_path):
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    marker = tmp_path / "ran"
    gate = _gate(
        name="integration",
        run=f"touch {marker}",
        requires=(Requirement(repo="lib", gate="types", sha=_head(other)[:8]),),
    )
    project = _project(tmp_path, (gate,))
    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=tmp_path / "runs")
    assert run.exit_code() == 0, [r.detail for r in run.results]
    assert marker.exists()
    # The evidence is recorded on the result, so a manifest says which commit of
    # the other repository this verdict rested on.
    assert run.results[0].requirements[0]["ok"] is True
    assert run.results[0].requirements[0]["commit"]


def test_the_requirement_is_checked_before_the_cache(tmp_path):
    """A cached PASS must not answer a run whose premise has since become false.

    The reproduction: a gate with a met requirement caches a PASS; the other
    repository is then moved so the requirement no longer holds. The next run
    must FAIL, not report CACHED.
    """
    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    pinned = _head(other)[:8]
    _manifest(other, gates=[{"name": "types", "status": "PASS"}], commit=pinned)

    marker = tmp_path / "ran"
    gate = _gate(
        name="integration",
        run=f"echo x >> {marker}",
        touches=("here/**",),
        requires=(Requirement(repo="lib", gate="types", sha=pinned),),
    )
    (tmp_path / "here").mkdir()
    (tmp_path / "here" / "a.py").write_text("y = 1\n", encoding="utf-8")
    project = _project(tmp_path, (gate,))
    runs = tmp_path / "runs"

    first = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=runs)
    assert [r.status for r in first.results] == ["PASS"]

    # The other repository moves: the manifest at the pinned commit is replaced
    # by one at a commit the requirement does not name.
    for path in (other / ".ci-runs").glob("*/manifest.json"):
        path.unlink()
    (other / "a.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "move"], cwd=other, check=True)
    _manifest(other, gates=[{"name": "types", "status": "PASS"}], run_id="20260102-000000-feedface")

    second = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=runs)
    assert [r.status for r in second.results] == ["FAIL"], (
        "a cached PASS answered a run whose requirement no longer holds"
    )
    assert marker.read_text().count("x") == 1, "the gate ran a second time"


def test_the_requirement_is_in_the_cache_key(tmp_path):
    """Changing the pinned commit is a different premise, so a different key."""
    from llocal_ci.cache import key

    other = _repo(tmp_path / "lib", {"a.py": "x = 1\n"})
    _manifest(other, gates=[{"name": "types", "status": "PASS"}])
    (tmp_path / "here").mkdir()
    (tmp_path / "here" / "a.py").write_text("y = 1\n", encoding="utf-8")
    one = _gate(
        name="integration",
        run="true",
        touches=("here/**",),
        requires=(Requirement(repo="lib", gate="types", sha=_head(other)[:8]),),
    )
    two = _gate(
        name="integration",
        run="true",
        touches=("here/**",),
        requires=(Requirement(repo="lib", gate="types", sha="f" * 40),),
    )
    assert key(tmp_path, one) != key(tmp_path, two)


# ── the commit is recorded ──────────────────────────────────────────────────


def test_commit_hash_reads_head(tmp_path):
    repo = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert commit_hash(repo) == _head(repo)


def test_commit_hash_is_empty_outside_a_repo(tmp_path):
    assert commit_hash(tmp_path) == ""
    assert commit_hash(None) == ""


def test_a_run_records_the_commit_in_its_manifest(tmp_path):
    repo = _repo(tmp_path, {"a.py": "x = 1\n"})
    gate = _gate(name="g", run="true")
    project = Project(project="here", gates=(gate,), source=repo / "ci.toml")
    (repo / "ci.toml").write_text("", encoding="utf-8")
    from llocal_ci.runner import write_manifest

    run = run_gates(project, decide((gate,), probe=lambda _: True), run_dir=repo / ".ci-runs")
    manifest = write_manifest(run, project, repo / "ci.toml")
    assert manifest is not None
    assert json.loads(manifest.read_text(encoding="utf-8"))["commit"] == _head(repo)


def test_requires_max_age_days_parses_and_validates(tmp_path):
    (tmp_path / "ci.toml").write_text(
        'project = "x"\nschema_version = 11\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'requires = [{ repo = "../lib", gate = "types", sha = "a1b2c3d", max_age_days = 7 }]\n',
        encoding="utf-8",
    )
    project = load(tmp_path / "ci.toml")
    assert project.gates[0].requires[0].max_age_days == 7

    (tmp_path / "ci.toml").write_text(
        'project = "x"\nschema_version = 11\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'requires = [{ repo = "../lib", gate = "types", sha = "a1b2c3d", max_age_days = -1 }]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="max_age_days"):
        load(tmp_path / "ci.toml")


def test_stale_requires_evidence_fails(tmp_path):
    root = tmp_path / "here"
    lib = _repo(tmp_path / "lib", {"x.txt": "1"})
    sha = _head(lib)
    _manifest(
        lib,
        gates=[{"name": "types", "status": "PASS"}],
        commit=sha,
        run_id="20200101-000000-deadbeef",
    )
    # force old timestamp
    mf = lib / ".ci-runs" / "20200101-000000-deadbeef" / "manifest.json"
    doc = json.loads(mf.read_text())
    doc["started"] = "2020-01-01T00:00:00Z"
    doc["finished"] = "2020-01-01T00:00:01Z"
    mf.write_text(json.dumps(doc), encoding="utf-8")

    root.mkdir()
    gate = _gate(
        name="integration",
        requires=(Requirement(repo="../lib", gate="types", sha=sha[:7], max_age_days=30),),
    )
    _project(root, (gate,))
    evidence = requires.check(gate.requires, root=root)
    assert not evidence[0].ok
    assert "stale" in evidence[0].detail


# ── freshness: fresh passes, unprovable fails ─────────────────────────────


def _pinned(tmp_path, stamp: str | None) -> Requirement:
    lib = _repo(tmp_path / "lib", {"x.txt": "1"})
    sha = _head(lib)
    _manifest(
        lib,
        gates=[{"name": "types", "status": "PASS"}],
        commit=sha,
        run_id="20260101-000000-aabbccdd",
    )
    mf = lib / ".ci-runs" / "20260101-000000-aabbccdd" / "manifest.json"
    doc = json.loads(mf.read_text())
    if stamp is None:
        doc.pop("started", None)
        doc.pop("finished", None)
    else:
        doc["started"] = stamp
        doc["finished"] = stamp
    mf.write_text(json.dumps(doc), encoding="utf-8")
    root = tmp_path / "here"
    root.mkdir()
    return Requirement(repo="../lib", gate="types", sha=sha[:7], max_age_days=30)


def test_fresh_evidence_passes(tmp_path):
    from datetime import UTC, datetime

    requirement = _pinned(tmp_path, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert evidence[0].ok, evidence[0].detail


def test_a_naive_stamp_is_read_as_utc(tmp_path):
    """A stamp with no offset is UTC (what manifests write), not local time."""
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    requirement = _pinned(tmp_path, stamp)
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert evidence[0].ok, evidence[0].detail


def test_evidence_with_no_timestamp_cannot_prove_freshness(tmp_path):
    requirement = _pinned(tmp_path, None)
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "no recorded timestamp" in evidence[0].detail


def test_an_unreadable_timestamp_cannot_prove_freshness(tmp_path):
    requirement = _pinned(tmp_path, "yesterday-ish")
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "unreadable" in evidence[0].detail


# ── reports and documents ─────────────────────────────────────────────────


def test_evidence_lines_and_documents():
    ok = requires.Evidence(Requirement("r", "g", "abc1234"), ok=True, detail="passed")
    miss = requires.Evidence(Requirement("r", "g", "abc1234"), ok=False, detail="missing")
    assert ok.line().startswith("  ok  ")
    assert miss.line().startswith("  MISS")
    assert requires.report([]) == ""
    assert "requires" in requires.report([ok])
    assert requires.unmet([ok, miss]) == [miss]
    doc = requires.as_dict([ok])[0]
    assert doc["repo"] == "r" and doc["ok"] is True


def test_short_elides_past_three_commits():
    from llocal_ci.requires import _short

    assert _short([]) == "none"
    assert _short(["a", "b", "c"]) == "a, b, c"
    assert _short(["a", "b", "c", "d", "e"]) == "a, b, c, and 2 more"


# ── signed evidence ───────────────────────────────────────────────────────


def _signed_pin(tmp_path) -> tuple[Requirement, str]:
    """A repo whose pinned run is signed; returns the requirement and its key."""
    lib = _repo(tmp_path / "lib", {"x.txt": "1"})
    sha = _head(lib)
    _manifest(
        lib,
        gates=[{"name": "types", "status": "PASS"}],
        commit=sha,
        run_id="20260101-000000-aabbccdd",
    )
    mf = lib / ".ci-runs" / "20260101-000000-aabbccdd" / "manifest.json"
    doc = json.loads(mf.read_text())
    signed = sign.sign(doc)
    mf.write_text(json.dumps(signed), encoding="utf-8")
    fingerprint = signed[sign.SIG_FIELD]["fingerprint"]
    (tmp_path / "here").mkdir()
    return Requirement(repo="../lib", gate="types", sha=sha[:7], signer=fingerprint), fingerprint


def test_signed_evidence_from_the_named_signer_passes(tmp_path, monkeypatch):
    if not sign.available():
        pytest.skip("signing needs the cryptography extra")
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    sign.generate()
    requirement, _fingerprint = _signed_pin(tmp_path)
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert evidence[0].ok, evidence[0].detail
    assert evidence[0].signed is True


def test_a_different_signer_fails(tmp_path, monkeypatch):
    if not sign.available():
        pytest.skip("signing needs the cryptography extra")
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    sign.generate()
    requirement, _fingerprint = _signed_pin(tmp_path)
    other = Requirement(
        repo=requirement.repo, gate=requirement.gate, sha=requirement.sha, signer="deadbeefdeadbeef"
    )
    evidence = requires.check((other,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "signed by" in evidence[0].detail


def test_tampered_signed_evidence_fails(tmp_path, monkeypatch):
    if not sign.available():
        pytest.skip("signing needs the cryptography extra")
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    sign.generate()
    requirement, _fingerprint = _signed_pin(tmp_path)
    mf = next((tmp_path / "lib" / ".ci-runs").rglob("manifest.json"))
    doc = json.loads(mf.read_text())
    doc["project"] = "edited after signing"
    mf.write_text(json.dumps(doc), encoding="utf-8")
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "does not verify" in evidence[0].detail


def test_expired_evidence_fails_even_when_the_gate_passed(tmp_path):
    lib = _repo(tmp_path / "lib", {"x.txt": "1"})
    sha = _head(lib)
    _manifest(
        lib,
        gates=[{"name": "types", "status": "PASS"}],
        commit=sha,
        run_id="20260101-000000-aabbccdd",
    )
    mf = lib / ".ci-runs" / "20260101-000000-aabbccdd" / "manifest.json"
    doc = json.loads(mf.read_text())
    doc["expires"] = "2020-01-01"
    mf.write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "here").mkdir()
    requirement = Requirement(repo="../lib", gate="types", sha=sha[:7])
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "expired" in evidence[0].detail


def test_an_unreadable_expiry_cannot_prove_the_evidence_is_usable(tmp_path):
    lib = _repo(tmp_path / "lib", {"x.txt": "1"})
    sha = _head(lib)
    _manifest(
        lib,
        gates=[{"name": "types", "status": "PASS"}],
        commit=sha,
        run_id="20260101-000000-aabbccdd",
    )
    mf = lib / ".ci-runs" / "20260101-000000-aabbccdd" / "manifest.json"
    doc = json.loads(mf.read_text())
    doc["expires"] = "soon"
    mf.write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "here").mkdir()
    requirement = Requirement(repo="../lib", gate="types", sha=sha[:7])
    evidence = requires.check((requirement,), root=tmp_path / "here")
    assert not evidence[0].ok
    assert "unreadable expiry" in evidence[0].detail
