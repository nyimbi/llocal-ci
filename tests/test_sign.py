"""Signing: a signature attests provenance, not truth.

The rule this module exists to keep is the boundary between the three verdicts.
`UNSIGNED` and `INVALID` are different findings with different next moves — an
unconfigured machine and an edited file — and a boolean would collapse them into
"not verified", which is the reading that gets acted on wrongly.

The second rule is what a signature does *not* say. It proves the document is
the one the key signed. It does not prove the gates ran, that they ran on the
tree the manifest names, or that the tree is the one you meant, and the output
says so every time rather than in a docstring once.
"""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from llocal_ci import sign
from llocal_ci.cli import main

pytestmark = pytest.mark.skipif(
    not sign.available(), reason="signing needs the `cryptography` extra"
)


@pytest.fixture
def keys(tmp_path, monkeypatch):
    """A keypair in a temp dir, wired in as the local key for the test."""
    directory = tmp_path / "keys"
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(directory))
    sign.generate()
    return directory


def _document() -> dict:
    return {
        "run_id": "20260101T000000-abc1234",
        "project": "d",
        "tree": "deadbeef",
        "gates": [{"name": "a", "status": "PASS", "seconds": 1.0}],
    }


def test_a_document_that_is_not_an_object_is_a_signing_error(keys):
    """`[1, 2, 3]` parses, and `manifest.get` on it raised `AttributeError`.

    The CLI reports an escaping exception as exit **1** — "a gate failed, the
    tree is broken" — so a stray file sent a wrapper looking for tampering.
    This is not a failed verification: nothing was verified, because there was
    nothing to verify. `SignError` is what both callers already treat as "cannot
    check", and the CLI maps it to `2`.

    Canary: drop the `isinstance(manifest, dict)` guard and this raises
    `AttributeError` instead of `SignError`.
    """
    for document in ([1, 2, 3], "a string", None, 42):
        with pytest.raises(sign.SignError) as exc:
            sign.verify(document, None)
        assert "not an object" in str(exc.value)


def test_signing_a_document_that_is_not_an_object_is_a_signing_error(keys, tmp_path):
    """`sign_file` reads the file itself, so `verify`'s guard did not cover it.

    A manifest that parses as a list reached `canonical`, whose first act is
    `document.items()`, and `AttributeError` escaped `--sign` — exit **1**, the
    code for a broken tree, for a file that is merely malformed. It is worse
    here than on the read path: `--sign` writes in place, so a document of the
    wrong shape is a document about to be overwritten with a signature block
    attached to nothing.

    Canary: drop the `isinstance(document, dict)` guard in `sign_file` and this
    raises `AttributeError` instead of `SignError`.
    """
    for index, body in enumerate(("[1, 2, 3]", "null", '"a string"', "42")):
        path = tmp_path / f"{index}.json"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(sign.SignError) as exc:
            sign.sign_file(path)
        assert "not an object" in str(exc.value)
        # Refused before the write, so the file still holds what it held.
        assert path.read_text(encoding="utf-8") == body


# ── the three verdicts are three ────────────────────────────────────────────


def test_a_signed_manifest_verifies(keys):
    public = sign.public_text()
    verdict, detail = sign.verify(sign.sign(_document()), public)
    assert verdict == sign.SIGNED
    assert "key" in detail


def test_an_unsigned_manifest_is_unsigned_not_invalid(keys):
    """The whole reason the verdict is not a boolean. An unsigned manifest is an
    absent verification; calling it invalid sends the operator looking for
    tampering that did not happen."""
    verdict, detail = sign.verify(_document(), sign.public_text())
    assert verdict == sign.UNSIGNED
    assert "no signature" in detail


def test_an_edited_manifest_is_invalid(keys):
    signed = sign.sign(_document())
    signed["gates"][0]["status"] = "PASS"
    signed["tree"] = "cafebabe"
    verdict, detail = sign.verify(signed, sign.public_text())
    assert verdict == sign.INVALID
    assert "does not match" in detail


def test_a_field_appended_after_signing_is_caught(keys):
    """The attack a signature exists for: add a gate that passed, or flip a
    verdict, and the document still parses and still looks signed."""
    signed = sign.sign(_document())
    signed["gates"].append({"name": "b", "status": "PASS", "seconds": 0.1})
    assert sign.verify(signed, sign.public_text())[0] == sign.INVALID


def test_a_signature_from_another_key_does_not_verify(keys, tmp_path, monkeypatch):
    signed = sign.sign(_document())
    other = tmp_path / "other"
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(other))
    sign.generate()
    verdict, _ = sign.verify(signed, sign.public_text())
    assert verdict == sign.INVALID


def test_the_key_that_signed_is_named(keys):
    signed = sign.sign(_document())
    block = signed[sign.SIG_FIELD]
    assert block["fingerprint"] == sign.fingerprint(sign.public_text())
    assert block["key"] == sign.public_text()


def test_a_manifest_can_be_checked_without_the_signer_s_key(keys):
    """The key travels with the manifest, so a file handed to someone with no
    key of yours still verifies as *intact* — and the output says that is all it
    verified."""
    signed = sign.sign(_document())
    verdict, detail = sign.verify(signed, None)
    assert verdict == sign.SIGNED
    assert "intact" in detail


def test_verifying_without_a_key_still_catches_an_edit(keys):
    """The cheap check must not be a no-op. If it were, handing someone a
    manifest would be handing them an unverified file that prints SIGNED."""
    signed = sign.sign(_document())
    signed["tree"] = "0" * 8
    assert sign.verify(signed, None)[0] == sign.INVALID


def test_an_embedded_key_swapped_for_another_valid_key_is_invalid(keys, tmp_path, monkeypatch):
    """Swapping the key block for a different, perfectly valid key must not
    launder the signature into verifying — which is the attack that makes an
    embedded key dangerous if the verifier trusts it blindly."""
    signed = sign.sign(_document())
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "other"))
    sign.generate()
    signed[sign.SIG_FIELD]["key"] = sign.public_text()
    assert sign.verify(signed, None)[0] == sign.INVALID


def test_a_public_key_is_recovered_when_its_sidecar_is_missing(keys):
    """A key copied to a second machine, or restored from a backup, arrives
    without its `.pub`. A private key whose public half cannot be recovered is
    one that can sign and nobody can check."""
    expected = sign.public_text()
    (keys / sign.PUB_NAME).unlink()
    assert sign.public_text() == expected
    assert sign.derive_public() == expected


# ── what the signature covers ───────────────────────────────────────────────


def test_reindenting_the_file_does_not_invalidate_it(keys):
    """The signature covers the claim, not the bytes. An editor that reflows
    the JSON changed the file and not what it says."""
    signed = sign.sign(_document())
    reindented = json.loads(json.dumps(signed, indent=8, sort_keys=False))
    assert sign.verify(reindented, sign.public_text())[0] == sign.SIGNED


def test_a_reordered_document_does_not_invalidate_it(keys):
    signed = sign.sign(_document())
    shuffled = {k: signed[k] for k in reversed(list(signed))}
    assert sign.verify(shuffled, sign.public_text())[0] == sign.SIGNED


def test_a_nested_value_change_invalidates_it(keys):
    """Canonicalising the top level only would let a gate's verdict be edited
    inside the list, which is exactly the field worth editing."""
    signed = sign.sign(_document())
    signed["gates"][0]["seconds"] = 99.0
    assert sign.verify(signed, sign.public_text())[0] == sign.INVALID


def test_the_signature_is_not_itself_signed(keys):
    """Otherwise no document could ever be signed: the block would have to
    contain its own digest."""
    signed = sign.sign(_document())
    assert sign.SIG_FIELD not in json.loads(sign.canonical(signed).decode())


def test_signing_does_not_mutate_the_caller_s_document(keys):
    document = _document()
    sign.sign(document)
    assert sign.SIG_FIELD not in document


# ── the key ─────────────────────────────────────────────────────────────────


def test_a_missing_key_is_a_refusal_not_an_empty_key(keys, tmp_path):
    """Signing with no key would either produce an unsigned manifest labelled
    signed or skip silently. Both are a gate reported as a pass."""
    (keys / sign.KEY_NAME).unlink()
    with pytest.raises(sign.SignError) as exc:
        sign.sign(_document())
    assert "--keygen" in str(exc.value)


def test_an_empty_key_file_is_refused(keys):
    (keys / sign.KEY_NAME).write_bytes(b"")
    with pytest.raises(sign.SignError) as exc:
        sign.sign(_document())
    assert "empty" in str(exc.value)


def test_a_garbage_key_file_is_refused(keys):
    (keys / sign.KEY_NAME).write_bytes(b"not a key at all")
    with pytest.raises(sign.SignError) as exc:
        sign.sign(_document())
    assert "exactly 32" in str(exc.value)


def test_a_seed_beginning_with_whitespace_bytes_still_signs(keys):
    """A binary seed may start or end with a byte that `bytes.strip()` removes —
    `0x09`, `0x0a`, `0x0b`, `0x0c`, `0x0d`, `0x20`. Stripping the file eats it,
    and the key then fails about one time in twenty-five, looking like a corrupt
    key rather than a bug in the reader."""
    seed = bytes([0x0A]) + bytes(range(31))
    assert len(seed) == 32
    (keys / sign.KEY_NAME).write_bytes(seed)
    (keys / sign.PUB_NAME).unlink()  # so the public half is derived from this seed
    signed = sign.sign(_document())
    assert sign.verify(signed, sign.public_text())[0] == sign.SIGNED


def test_keygen_refuses_to_overwrite(keys):
    """Overwriting invalidates every manifest the old key signed, silently —
    and those manifests still say `signed` until somebody checks."""
    before = (keys / sign.KEY_NAME).read_bytes()
    with pytest.raises(sign.SignError) as exc:
        sign.generate(keys)
    assert "already exists" in str(exc.value)
    assert (keys / sign.KEY_NAME).read_bytes() == before


def test_the_private_key_is_not_world_readable(keys):
    mode = stat.S_IMODE((keys / sign.KEY_NAME).stat().st_mode)
    assert mode == 0o600, f"private key is {oct(mode)}"
    assert not mode & (stat.S_IRGRP | stat.S_IROTH)


def test_a_public_key_is_written_beside_it(keys):
    text = sign.public_text()
    assert base64.b64decode(text, validate=True)
    assert len(base64.b64decode(text, validate=True)) == 32


def test_the_key_dir_can_be_pointed_somewhere_else(tmp_path, monkeypatch):
    """Tests and CI need a key that is not the operator's; so does anyone
    signing on a machine whose home they do not own."""
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "custom"))
    assert sign.key_dir() == tmp_path / "custom"


# ── the file on disk ────────────────────────────────────────────────────────


def test_signing_a_file_leaves_valid_json_with_a_signature(tmp_path, keys):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(_document()), encoding="utf-8")
    sign.sign_file(path)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert sign.verify(written, sign.public_text())[0] == sign.SIGNED


def test_signing_an_unreadable_manifest_refuses(tmp_path, keys):
    with pytest.raises(sign.SignError) as exc:
        sign.sign_file(tmp_path / "absent.json")
    assert "cannot read" in str(exc.value)


def test_a_truncated_manifest_is_refused_rather_than_half_signed(tmp_path, keys):
    path = tmp_path / "manifest.json"
    path.write_text('{"run_id": "x", "gates": [', encoding="utf-8")
    with pytest.raises(sign.SignError):
        sign.sign_file(path)
    assert path.read_text(encoding="utf-8").startswith('{"run_id"')


def test_a_signed_manifest_is_readable_by_others(tmp_path, keys):
    """It is evidence meant to be handed over; a mode that only the signer can
    read defeats the point of signing it."""
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(_document()), encoding="utf-8")
    os.chmod(path, 0o600)
    sign.sign_file(path)
    assert stat.S_IMODE(path.stat().st_mode) & stat.S_IROTH


# ── the description states the limit ────────────────────────────────────────


def test_the_signed_description_says_what_it_does_not_prove(keys):
    """A reader who sees SIGNED and stops reading has concluded the gates ran.
    The limit is printed every time, not documented once."""
    text = sign.describe(sign.SIGNED, "key abc", trusted_key=True)
    assert "does not attest that the gates ran" in text


def test_the_unsigned_description_says_nothing_vouches(keys):
    text = sign.describe(sign.UNSIGNED, "no signature", trusted_key=True)
    assert "UNSIGNED" in text and "nothing vouches" in text


def test_the_invalid_description_names_both_causes(keys):
    text = sign.describe(sign.INVALID, "mismatch", trusted_key=True)
    assert "changed since it was signed" in text and "different key" in text


def test_an_embedded_key_is_not_described_as_trust(keys):
    """Verifying against a key that travelled with the document says the file is
    intact and nothing about who wrote it. Flattening that into the same
    sentence as a key you supplied is how a padlock implies provenance."""
    text = sign.describe(sign.SIGNED, "the key carried in the manifest", trusted_key=False)
    assert "Anyone can generate a key" in text
    assert "does not attest" not in text


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    return config


def test_the_cli_signs_a_run_and_verifies_it(tmp_path, capsys, keys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    assert "signed" in capsys.readouterr().out
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--verify"]) == 0
    out = capsys.readouterr().out
    assert "SIGNED" in out


def test_verify_exits_three_on_an_unsigned_run(tmp_path, capsys, keys):
    """Nothing was verified and nothing was disproved. A wrapper must be able to
    tell an unconfigured machine from a tampered one."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--verify"]) == 3
    assert "UNSIGNED" in capsys.readouterr().out


def test_verify_exits_one_on_a_doctored_manifest(tmp_path, capsys, keys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    capsys.readouterr()
    manifest = next(run_dir.glob("*/manifest.json"))
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["tree"] = "0" * 8
    manifest.write_text(json.dumps(document), encoding="utf-8")
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--verify"]) == 1
    assert "INVALID" in capsys.readouterr().out


def test_verify_takes_a_path(tmp_path, capsys, keys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    capsys.readouterr()
    manifest = next(run_dir.glob("*/manifest.json"))
    assert main(["--config", str(config), "--verify", str(manifest)]) == 0
    assert "SIGNED" in capsys.readouterr().out


def test_verify_takes_a_run_directory(tmp_path, capsys, keys):
    """`--run-dir` prints a directory, so the next thing typed is a directory."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    capsys.readouterr()
    run = next(p for p in run_dir.iterdir() if p.is_dir())
    assert main(["--config", str(config), "--verify", str(run)]) == 0
    assert "SIGNED" in capsys.readouterr().out


def test_a_directory_that_is_not_a_run_is_refused(tmp_path, capsys, keys):
    """`.ci-runs` holds `trust.json` and `falsify.jsonl` too. Reading whichever
    entry a glob returns first would have the verifier report on the wrong file
    and print a verdict about it."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--verify", str(run_dir)]) == 2
    assert "no manifest" in capsys.readouterr().err


def test_verify_of_nothing_is_a_config_error(tmp_path, capsys, keys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--verify"]) == 2
    assert "no manifest" in capsys.readouterr().err


def test_verify_against_a_named_key_file(tmp_path, capsys, keys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 0
    capsys.readouterr()
    named = tmp_path / "someone.pub"
    named.write_text(sign.public_text(), encoding="utf-8")
    assert main(["--config", str(config), "--verify", "latest", "--public-key", str(named)]) == 0
    assert "does not attest" in capsys.readouterr().out


def test_keygen_does_not_need_a_config(tmp_path, capsys, monkeypatch):
    """Minting a key is a fact about the machine, not about a project."""
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "fresh"))
    monkeypatch.chdir(tmp_path)
    assert main(["--keygen"]) == 0
    assert "public key:" in capsys.readouterr().out


def test_keygen_twice_refuses(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "fresh"))
    assert main(["--keygen"]) == 0
    capsys.readouterr()
    assert main(["--keygen"]) == 2
    assert "already exists" in capsys.readouterr().err


def test_asking_to_sign_without_a_key_fails_loudly(tmp_path, capsys, monkeypatch):
    """A run that asked to be signed and was not produces an unsigned manifest
    the operator will later describe as signed."""
    monkeypatch.setenv("LLOCAL_CI_KEY_DIR", str(tmp_path / "none"))
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"]) == 2
    assert "signing error" in capsys.readouterr().err


def test_signing_does_not_change_the_exit_code_of_a_failing_run(tmp_path, capsys, keys):
    """The tree is what the exit code reports. A signed failure is a failure."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 9\n'
        '[[gates]]\nname = "a"\nrun = "false"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    code = main(["--config", str(config), "--trust", "--run-dir", str(run_dir), "--sign"])
    capsys.readouterr()
    assert code == 1
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--verify"]) == 0
