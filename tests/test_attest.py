"""Attestation export: the artifact must not claim more than was measured.

Two claims are load-bearing, and both are about refusing to overstate. The
predicate type is `llocal-ci/gates/v1` rather than a SLSA provenance type,
because a test run is not a build and a consumer's SLSA policy would accept a
statement whose fields mean something else. And the subject digests the working
tree, in a form that is *not* reproducible from a commit — so the predicate says
that, rather than letting a consumer find out.

The PAE is the third: a signer that gets the pre-authentication encoding wrong
produces signatures that verify against nothing, and nothing in this repository
would notice. It is checked against the spec's own vector and against an
independent implementation.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from llocal_ci import attest, sign
from llocal_ci.attest import AttestError, RunFacts
from llocal_ci.cli import main


def _manifest(run_dir: Path, run_id: str, **overrides) -> Path:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    document = {
        "run_id": run_id,
        "project": "demo",
        "started": "2026-01-01T00:00:00Z",
        "finished": "2026-01-01T00:01:00Z",
        "exit_code": 0,
        "tree": "deadbeef",
        "config_sha256": "c0ffee",
        "gates": [
            {"name": "ruff", "status": "PASS", "seconds": 1.0},
            {"name": "types", "status": "FAIL", "seconds": 2.0},
            {"name": "e2e", "status": "SKIP", "seconds": 0.0},
            {"name": "slow", "status": "CACHED", "seconds": 30.0},
            {"name": "flake", "status": "QUARANTINED", "seconds": 4.0},
        ],
        **overrides,
    }
    path = directory / "manifest.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _facts(**overrides) -> RunFacts:
    return RunFacts(
        run_id="r1",
        project="demo",
        tree="deadbeef",
        config_sha256="c0ffee",
        started="2026-01-01T00:00:00Z",
        finished="2026-01-01T00:01:00Z",
        exit_code=overrides.get("exit_code", 0),
        gates=[
            {"name": "ruff", "status": "PASS", "seconds": 1.0},
            {"name": "types", "status": "FAIL", "seconds": 2.0},
            {"name": "e2e", "status": "SKIP", "seconds": 0.0},
            {"name": "slow", "status": "CACHED", "seconds": 30.0},
        ],
    )


# ── the predicate is this tool's, not SLSA's ────────────────────────────────


def test_the_predicate_is_not_a_slsa_type():
    """A test run is not a build. A SLSA predicate here would make a consumer's
    existing policy accept a statement whose fields mean something else — and
    the consumer cannot tell, because a field it trusts is empty or repurposed.
    `slsa-verifier` rejecting this on the predicate type is the correct
    outcome, not a bug to fix."""
    stmt = attest.statement(_facts(), tool_version="0.1.0")
    # The literal, not `attest.PREDICATE_TYPE`: comparing against the module's
    # own constant makes the assertion true by construction, and the canary that
    # pointed the constant at SLSA's URL passed.
    assert stmt["predicateType"] == "https://llocal-ci.dev/gates/v1"
    assert "slsa.dev" not in stmt["predicateType"]
    assert "in-toto.io" not in stmt["predicateType"]
    assert stmt["_type"] == attest.STATEMENT_TYPE


def test_the_subject_names_the_tree_and_says_the_digest_is_not_from_a_commit():
    """A gate run produces no built artifact to hash. What it observed is a
    tree, and the digest is `tree_hash`'s truncated working-tree form — a
    consumer who tries to reproduce it from a commit will not, and the predicate
    says so rather than letting them find out."""
    stmt = attest.statement(_facts(), tool_version="0.1.0")
    subject = stmt["subject"][0]
    assert subject["digest"] == {"sha256": "deadbeef"}
    assert subject["name"] == "demo"
    kind = stmt["predicate"]["subjectDigest"]
    assert kind["kind"] == attest.TREE_DIGEST_KIND
    assert kind["reproducibleFromCommit"] is False
    assert kind["truncatedToBytes"] == 4


# ── what counts as evidence ─────────────────────────────────────────────────


def test_only_pass_and_fail_are_listed_as_gates():
    """A cached, skipped or quarantined result is not a claim about the tree.
    Listing them as gates would export this tool's own defect class — a check
    reported green that verified nothing — to somebody else's policy engine."""
    stmt = attest.statement(_facts(), tool_version="0.1.0")
    assert [g["name"] for g in stmt["predicate"]["gates"]] == ["ruff", "types"]


def test_the_gates_that_are_not_evidence_are_named_not_dropped():
    """A predicate listing only the gates that ran lets a consumer read "two
    gates verified" for a run where two of four did nothing, and the two is the
    true part."""
    stmt = attest.statement(_facts(), tool_version="0.1.0")
    excluded = {g["name"]: g["status"] for g in stmt["predicate"]["notVerified"]}
    assert excluded == {"e2e": "SKIP", "slow": "CACHED"}


def test_a_quarantined_failure_is_not_evidence():
    """It failed and the failure was excused. Exporting it as a verified gate
    would tell a consumer a property held when the run says it did not."""
    facts = _facts()
    facts.gates.append({"name": "q", "status": "QUARANTINED", "seconds": 1.0})
    stmt = attest.statement(facts, tool_version="0.1.0")
    assert "q" not in [g["name"] for g in stmt["predicate"]["gates"]]


def test_declarations_are_omitted_when_there_is_no_config():
    """`proves` and `resource` live in the config, not the manifest. An
    always-empty `proves` reads as "this gate claims nothing", which is a
    different and false statement about a gate that claims something."""
    stmt = attest.statement(_facts(), tool_version="0.1.0")
    assert stmt["predicate"]["declarationsIncluded"] is False
    assert "proves" not in stmt["predicate"]["gates"][0]
    assert "resource" not in stmt["predicate"]["gates"][0]


def test_declarations_are_included_when_a_config_is_given():
    class G:
        proves = "the code parses"
        resource = "cpu"

    stmt = attest.statement(_facts(), tool_version="0.1.0", declared={"ruff": G(), "types": G()})
    assert stmt["predicate"]["declarationsIncluded"] is True
    assert stmt["predicate"]["gates"][0]["proves"] == "the code parses"
    assert stmt["predicate"]["gates"][0]["resource"] == "cpu"


def test_a_gate_absent_from_the_config_gets_no_declaration():
    """A gate removed from `ci.toml` after the run has no live declaration.
    Inventing an empty one would attribute a claim to a gate that made none."""

    class G:
        proves = "x"
        resource = ""

    stmt = attest.statement(_facts(), tool_version="0.1.0", declared={"ruff": G()})
    types = next(g for g in stmt["predicate"]["gates"] if g["name"] == "types")
    ruff = next(g for g in stmt["predicate"]["gates"] if g["name"] == "ruff")
    assert "proves" not in types, "a gate with no live declaration must not be given an empty one"
    assert ruff["proves"] == "x", "the gate that does have one must still carry it"


# ── the PAE, checked against something that is not this code ────────────────


def test_pae_matches_the_dsse_specification():
    """The spec is `"DSSEv1" SP LEN(type) SP type SP LEN(payload) SP payload`,
    with LEN in ASCII decimal. Checked as a literal string rather than against
    this module's own helper, because a PAE that agrees with itself is exactly
    the failure mode: the signature verifies here and nowhere else."""
    assert attest.pae("application/vnd.in-toto+json", b"hello") == (
        b"DSSEv1 28 application/vnd.in-toto+json 5 hello"
    )


def test_pae_counts_bytes_not_characters():
    """A payload with multi-byte characters. Counting characters produces a
    signature that verifies against this code and against nothing else."""
    payload = "é".encode()
    assert len(payload) == 2
    assert attest.pae("t", payload) == b"DSSEv1 1 t 2 " + payload


def test_pae_of_an_empty_payload_is_still_unambiguous():
    """The encoding must be injective: `("ab", "c")` and `("a", "bc")` must not
    encode the same. The length prefix is what prevents it, and dropping it for
    the empty case reintroduces the ambiguity."""
    assert attest.pae("ab", b"c") != attest.pae("a", b"bc")
    assert attest.pae("t", b"") == b"DSSEv1 1 t 0 "


def test_openssl_verifies_the_signature_this_module_produces(tmp_path):
    """A second implementation. `cryptography` signing bytes it also chose is a
    closed loop; `openssl` is a separate implementation of Ed25519 and the PAE
    it is handed is the one a foreign verifier would reconstruct."""
    if not sign.available():
        pytest.skip("signing needs the `cryptography` extra")
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    keys = tmp_path / "keys"
    keys.mkdir()
    sign.generate(keys)
    payload = b'{"_type":"test"}'
    signature_b64, _ = sign.sign_bytes(
        attest.pae(attest.PAYLOAD_TYPE, payload), keys / sign.KEY_NAME
    )
    (tmp_path / "pae.bin").write_bytes(attest.pae(attest.PAYLOAD_TYPE, payload))
    (tmp_path / "sig.bin").write_bytes(base64.b64decode(signature_b64))
    (tmp_path / "pub.pem").write_bytes(_pem(keys))
    result = subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-verify",
            "-rawin",
            "-pubin",
            "-inkey",
            str(tmp_path / "pub.pem"),
            "-sigfile",
            str(tmp_path / "sig.bin"),
            "-in",
            str(tmp_path / "pae.bin"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "Success" in (result.stdout + result.stderr)


def test_openssl_rejects_a_tampered_payload(tmp_path):
    """The canary for the check above. `openssl` exiting 0 for everything would
    make the verification above no evidence at all."""
    if not sign.available() or shutil.which("openssl") is None:
        pytest.skip("needs the `cryptography` extra and openssl")
    keys = tmp_path / "keys"
    keys.mkdir()
    sign.generate(keys)
    payload = b'{"_type":"test"}'
    signature_b64, _ = sign.sign_bytes(
        attest.pae(attest.PAYLOAD_TYPE, payload), keys / sign.KEY_NAME
    )
    tampered = attest.pae(attest.PAYLOAD_TYPE, b'{"_type":"evil"}')
    (tmp_path / "pae.bin").write_bytes(tampered)
    (tmp_path / "sig.bin").write_bytes(base64.b64decode(signature_b64))
    (tmp_path / "pub.pem").write_bytes(_pem(keys))
    result = subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-verify",
            "-rawin",
            "-pubin",
            "-inkey",
            str(tmp_path / "pub.pem"),
            "-sigfile",
            str(tmp_path / "sig.bin"),
            "-in",
            str(tmp_path / "pae.bin"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0


def _pem(keys: Path) -> bytes:
    from cryptography.hazmat.primitives import serialization

    public = sign._load_public(sign.public_text(keys / sign.PUB_NAME))
    return public.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


# ── the envelope ────────────────────────────────────────────────────────────


def test_the_envelope_verifies_against_its_own_pae(tmp_path):
    if not sign.available():
        pytest.skip("signing needs the `cryptography` extra")
    keys = tmp_path / "keys"
    keys.mkdir()
    sign.generate(keys)
    document = attest.envelope(
        attest.statement(_facts(), tool_version="0.1.0"), key_path=keys / sign.KEY_NAME
    )
    assert document["payloadType"] == attest.PAYLOAD_TYPE
    payload = base64.b64decode(document["payload"])
    assert json.loads(payload)["predicateType"] == attest.PREDICATE_TYPE
    signature = base64.b64decode(document["signatures"][0]["sig"])
    public = sign._load_public(sign.public_text(keys / sign.PUB_NAME))
    public.verify(signature, attest.pae(document["payloadType"], payload))


def test_an_envelope_with_no_key_says_it_is_unsigned(tmp_path, monkeypatch):
    """The artifact exists on a machine that cannot sign, and a consumer's
    signature policy refuses it for the right reason — rather than the operator
    having nothing to hand over and no idea why."""
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "none"))
    document = attest.envelope(attest.statement(_facts(), tool_version="0.1.0"))
    assert document["signatures"] == []
    assert "unsigned" in document["_unsigned"]


def test_an_envelope_with_no_key_is_still_valid_dsse(tmp_path, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "none"))
    document = attest.envelope(attest.statement(_facts(), tool_version="0.1.0"))
    assert set(document) >= {"payloadType", "payload", "signatures"}
    assert isinstance(json.loads(base64.b64decode(document["payload"])), dict)


# ── the run being exported ──────────────────────────────────────────────────


def test_a_tree_less_run_is_refused(tmp_path):
    """An attestation whose subject has no digest attests nothing. Emitting one
    would give a consumer a statement to accept that names no artifact."""
    run_dir = tmp_path / ".ci-runs"
    _manifest(run_dir, "r1", tree="nogit")
    with pytest.raises(AttestError) as exc:
        attest.load(run_dir, "r1")
    assert "no tree digest" in str(exc.value)


def test_a_run_with_no_exit_code_is_refused(tmp_path):
    """`int(data.get("exit_code") or 0)` read an absent field as success.

    A manifest with a FAIL gate and no `exit_code` key — a foreign producer, a
    hand-write, an older format — emitted `"exitCode": 0` beside the FAIL row,
    and a policy engine reading `exitCode` accepts a run that failed. Same shape
    as the tree-less run above, one field over: the record did not make the
    claim and the attestation must not invent it.
    """
    run_dir = tmp_path / ".ci-runs"
    path = _manifest(run_dir, "r1")
    body = json.loads(path.read_text())
    del body["exit_code"]
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(AttestError) as exc:
        attest.load(run_dir, "r1")
    assert "no exit code" in str(exc.value)


def test_a_run_with_no_gate_list_is_refused(tmp_path):
    """`"gates": []` beside `"exitCode": 0` is the shape of a clean run that
    verified nothing, and `gate_rows` manufactured it from an absent key.

    A manifest with no `gates` key — a foreign producer, a hand-write, an older
    format — was attested with an empty gate list and an empty `notVerified`,
    so a consumer reading `exitCode`, or reading the absence of a failure row,
    accepted a statement whose own record never named a gate. The third field
    of the same kind as the absent tree and the absent exit code, refused the
    same way.
    """
    run_dir = tmp_path / ".ci-runs"
    path = _manifest(run_dir, "r1")
    body = json.loads(path.read_text())
    del body["gates"]
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(AttestError) as exc:
        attest.load(run_dir, "r1")
    assert "no gates" in str(exc.value)


def test_a_missing_run_is_refused_by_name(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    with pytest.raises(AttestError) as exc:
        attest.load(run_dir, "nope")
    assert "no manifest" in str(exc.value)


def test_latest_resolves(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    _manifest(run_dir, "older", finished="2026-01-01T00:00:00Z")
    _manifest(run_dir, "newer", finished="2026-02-01T00:00:00Z")
    assert attest.load(run_dir, "latest").run_id == "newer"


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    """A repository with a commit, so `tree_hash` produces a digest.

    A repo with no HEAD hashes to `nogit`, and an attestation of it is refused
    — correctly, but that refusal would make every CLI test here a test of the
    refusal rather than of the export.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "demo"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\nproves = "nothing much"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "ci.toml"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return config


def test_the_cli_writes_an_attestation(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    destination = tmp_path / "att.json"
    assert (
        main(["--config", str(config), "--run-dir", str(run_dir), "--attest", str(destination)])
        == 0
    )
    assert "1 verified gate(s)" in capsys.readouterr().out
    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["payloadType"] == attest.PAYLOAD_TYPE
    assert document["signatures"] == []
    assert "unsigned" in document["_unsigned"]


def test_the_cli_attests_to_stdout(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--attest"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["payloadType"] == attest.PAYLOAD_TYPE


def test_the_cli_signs_the_attestation_when_a_key_exists(tmp_path, capsys, monkeypatch):
    keys = tmp_path / "keys"
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(keys))
    sign.generate()
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    destination = tmp_path / "att.json"
    assert (
        main(["--config", str(config), "--run-dir", str(run_dir), "--attest", str(destination)])
        == 0
    )
    assert "UNSIGNED" not in capsys.readouterr().out
    document = json.loads(destination.read_text(encoding="utf-8"))
    assert len(document["signatures"]) == 1


def test_the_cli_carries_the_live_declarations(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--attest"]) == 0
    document = json.loads(capsys.readouterr().out)
    statement = json.loads(base64.b64decode(document["payload"]))
    assert statement["predicate"]["declarationsIncluded"] is True
    assert statement["predicate"]["gates"][0]["proves"] == "nothing much"


def test_the_cli_refuses_a_run_with_no_tree(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    manifest = next(run_dir.glob("*/manifest.json"))
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["tree"] = "nogit"
    manifest.write_text(json.dumps(document), encoding="utf-8")
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--attest"]) == 2
    assert "no tree digest" in capsys.readouterr().err


def test_attesting_runs_nothing(tmp_path, capsys, monkeypatch):
    """It reads a record. Re-running the suite to describe the suite would make
    the export cost the thing it exports."""
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "keys"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--attest"]) == 2
    assert "no recorded run" in capsys.readouterr().err
