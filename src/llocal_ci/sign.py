"""Sign a run's manifest, so the evidence travels with its provenance.

A manifest is a claim: these gates, this tree, these verdicts. Nothing about a
JSON file makes the claim true, and nothing makes it *yours*. Copy it to another
machine and it is a text file someone could have written by hand. Signing is what
turns "here is what my run said" into "here is what my run said, and this is the
key that said it" — which is the difference between evidence you can send and
evidence you can only describe.

**What a signature proves, and what it does not.** It proves the manifest has
not changed since the key signed it, and that whoever holds the private key
produced it. It does *not* prove the gates ran, that they ran on the tree the
manifest names, or that the tree is the one you think it is. A tool that signs
its own output cannot make its own output true, and a signed manifest that looks
like more evidence than an unsigned one while proving less than it appears to is
exactly the failure this project exists to catch, one level up. The verifier
prints the limit rather than letting the padlock imply the rest.

Three rules:

**An unsigned manifest is not a failed verification, it is an absent one.**
`UNSIGNED` and `INVALID` are different findings with different next moves — the
first is a run made without a key, the second is a file that was edited after it
was signed. Reporting them as one code makes an unconfigured machine look like
tampering.

**The key is generated only when asked.** A tool that mints a private key on
first run leaves the operator with a secret they never chose and do not know
exists. `--keygen` is that decision, made once and visibly.

**A missing key is a refusal, not an empty key.** Signing with no key present
would either produce an unsigned manifest labelled signed or silently skip; both
are the same defect as a skipped gate reported as a pass.

`cryptography` is an optional dependency. It is absent, signing refuses by name
and says how to install it, because a build that quietly stops signing is a build
whose manifests start verifying as `UNSIGNED` with nobody told.
"""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

#: The field the signature block is written under. Named in the document so a
#: reader of the raw JSON can see the manifest is signed without being told.
SIG_FIELD = "signature"
ALGORITHM = "ed25519"

KEY_NAME = "signing.key"
PUB_NAME = "signing.pub"


class SignError(Exception):
    """Signing or verification cannot proceed, with the reason named."""


def _crypto():
    """The Ed25519 primitives, or a refusal naming the missing extra.

    Not hand-rolled. An Ed25519 implementation written here would be unaudited,
    and a signature scheme whose correctness rests on the author's arithmetic is
    a signature scheme that verifies whatever it feels like.
    """
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError as exc:  # pragma: no cover - exercised by the refusal test
        raise SignError(
            "signing needs the `cryptography` package, which is not installed. "
            "Install it with `uv pip install cryptography`, or "
            "`uv tool install --editable '~/src/pjs/llocal-ci[sign]'`."
        ) from exc
    return ed25519, serialization, InvalidSignature


def available() -> bool:
    """Whether this build can sign at all. Asked before promising to."""
    try:
        _crypto()
    except SignError:
        return False
    return True


def key_dir() -> Path:
    """Where the local key lives: user-level, not per-repo.

    One key per machine rather than one per project, because the claim a
    signature makes is about the *operator* — "I ran this" — and a key that
    changed per repository would make the same person a different signer in
    every directory.
    """
    override = os.environ.get("LLOCAL_CI_KEY_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "llocal-ci"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def fingerprint(public_b64: str) -> str:
    """A short, readable name for a key, so two keys can be told apart.

    Not a security boundary: it is the label a human compares. Collision
    resistance here is cosmetic, and treating a fingerprint as the verification
    is how a shortened hash becomes a trust anchor.
    """
    import hashlib

    return hashlib.sha256(public_b64.strip().encode("ascii")).hexdigest()[:16]


def generate(directory: Path | None = None) -> tuple[Path, Path]:
    """Mint a keypair. Refuses to overwrite one that exists.

    Overwriting would invalidate every manifest the old key signed, silently,
    and the manifests would still say `signed` until someone checked.
    """
    ed25519, serialization, _ = _crypto()
    target = directory or key_dir()
    key_path = target / KEY_NAME
    pub_path = target / PUB_NAME
    if key_path.exists():
        raise SignError(
            f"a key already exists at {key_path}. Overwriting it would leave "
            "every manifest it signed unverifiable. Move it aside first if that "
            "is what you mean."
        )
    target.mkdir(parents=True, exist_ok=True)
    private = ed25519.Ed25519PrivateKey.generate()
    seed = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    # Written 0600 before the bytes land, not chmod-ed after: a key that exists
    # readable for even an instant has been readable.
    handle = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(seed)
    pub_path.write_text(_b64(public) + "\n", encoding="utf-8")
    return key_path, pub_path


def _load_private(path: Path):
    ed25519, _, _ = _crypto()
    if not path.is_file():
        raise SignError(
            f"no signing key at {path}. Create one with `llocal-ci --keygen`."
        )
    try:
        # Read raw. A `.strip()` here would eat a leading or trailing `0x20`,
        # `0x09`, `0x0a`, `0x0b`, `0x0c` or `0x0d` out of a *binary* seed — about
        # one key in twenty-five, failing intermittently and looking like a
        # corrupt key rather than a bug in the reader.
        seed = path.read_bytes()
    except OSError as exc:
        raise SignError(f"cannot read the signing key at {path}: {exc}") from exc
    if not seed:
        raise SignError(
            f"the signing key at {path} is empty. An empty key is not a key, and "
            "signing with one would produce a manifest that verifies against "
            "nothing. Run `llocal-ci --keygen` after moving the file aside."
        )
    if len(seed) != 32:
        raise SignError(
            f"the signing key at {path} is {len(seed)} bytes; an Ed25519 seed is "
            "exactly 32. Truncated or padded, and signing with either would "
            "produce a key nobody else can verify against."
        )
    try:
        return ed25519.Ed25519PrivateKey.from_private_bytes(seed)
    except Exception as exc:
        raise SignError(f"the signing key at {path} is not a valid Ed25519 seed: {exc}") from exc


def _load_public(text: str):
    ed25519, _, _ = _crypto()
    raw = text.strip()
    try:
        blob = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise SignError(f"the public key is not valid base64: {exc}") from exc
    try:
        return ed25519.Ed25519PublicKey.from_public_bytes(blob)
    except Exception as exc:
        raise SignError(f"the public key is not a valid Ed25519 key: {exc}") from exc


def derive_public(key_path: Path | None = None) -> str:
    """The public key for a private one, base64.

    Separate from `--keygen` because a key restored from a backup, or copied to
    a second machine, arrives without its `.pub` — and a private key whose
    public half cannot be recovered is a key that can sign and nobody can check.
    """
    _, serialization, _ = _crypto()
    private = _load_private(key_path or key_dir() / KEY_NAME)
    return _b64(
        private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    )


def sign_bytes(payload: bytes, key_path: Path | None = None) -> tuple[str, str]:
    """Sign raw bytes. Returns `(base64 signature, key fingerprint)`.

    For the DSSE envelope (`attest.py`), whose payload is not a manifest and
    whose pre-authentication encoding is its own thing. Kept here so there is
    one place that touches the private key.
    """
    _, serialization, _ = _crypto()
    private = _load_private(key_path or key_dir() / KEY_NAME)
    public = _b64(
        private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    )
    return _b64(private.sign(payload)), fingerprint(public)


def canonical(document: dict) -> bytes:
    """The bytes a signature covers: the document, minus its own signature.

    Canonicalised from the *parsed* document rather than hashed from the file,
    so a re-indent or a key reorder by an editor does not invalidate a signature
    — those change the file, not the claim. The reverse is what matters: any
    change to a *value* changes these bytes, including a field added by a later
    version, so a manifest with something appended to it fails to verify.
    """
    body = {k: v for k, v in document.items() if k != SIG_FIELD}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sign(manifest: dict, key_path: Path | None = None) -> dict:
    """Return `manifest` with a `signature` block added.

    The original is not mutated: the caller keeps the unsigned document, so a
    failure to sign cannot leave a half-signed manifest behind.
    """
    _, serialization, _ = _crypto()
    path = key_path or key_dir() / KEY_NAME
    private = _load_private(path)
    value = private.sign(canonical(manifest))
    public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    out = dict(manifest)
    out[SIG_FIELD] = {
        "alg": ALGORITHM,
        # The key travels in the manifest. A verifier who has only the file can
        # then check it *reproduces*: same content, same signature, same key.
        # That is not trust — anyone can generate a key and sign a lie — which
        # is why `describe` says so and why `verify` takes the key separately.
        "key": _b64(public),
        "fingerprint": fingerprint(_b64(public)),
        "value": _b64(value),
    }
    return out


SIGNED = "SIGNED"
UNSIGNED = "UNSIGNED"
INVALID = "INVALID"


def verify(manifest: object, public_b64: str | None) -> tuple[str, str]:
    """Verify a manifest against a public key. Returns `(verdict, detail)`.

    The verdict is one of `SIGNED`, `UNSIGNED`, `INVALID` — three states, not a
    boolean, because "there is no signature to check" and "the signature does
    not check out" are the two findings this exists to keep apart.

    `public_b64` of `None` means "no key was supplied", and the key embedded in
    the manifest is used. That check is *reproduction*, not trust: it answers
    whether the document is intact, not whether its author is anyone. The
    returned detail says which of the two was done.
    """
    _, _, InvalidSignature = _crypto()
    # A document that parses is not a document that is an object. `[1,2,3]` is
    # valid JSON and `manifest.get` on it raised `AttributeError`, which `main`
    # reports as exit **1** — "a gate failed, the tree is broken". This is not a
    # failed verification: nothing was verified, because there was nothing to
    # verify. `SignError` is the module's own answer for a document it cannot
    # read, and both callers already treat it as "cannot check", not "tampered".
    if not isinstance(manifest, dict):
        raise SignError(
            f"the document is not a manifest: it parses as "
            f"{type(manifest).__name__}, not an object"
        )
    block = manifest.get(SIG_FIELD)
    if not isinstance(block, dict) or not block.get("value"):
        return UNSIGNED, "the manifest carries no signature"
    if block.get("alg") != ALGORITHM:
        return INVALID, f"unknown algorithm {block.get('alg')!r}"
    embedded = block.get("key")
    if public_b64 is None:
        if not embedded:
            return INVALID, "the signature names no key and none was supplied to check it against"
        public_b64 = str(embedded)
        provenance = "the key carried in the manifest, which shows only that the document is intact"
    else:
        provenance = "the key you supplied"
    public = _load_public(public_b64)
    try:
        value = base64.b64decode(str(block["value"]), validate=True)
    except Exception as exc:
        return INVALID, f"the signature is not valid base64: {exc}"
    try:
        public.verify(value, canonical(manifest))
    except InvalidSignature:
        return INVALID, "the signature does not match the manifest's contents"
    return SIGNED, f"{provenance} ({fingerprint(str(public_b64))})"


def public_text(path: Path | None = None) -> str:
    """The local public key, or a refusal if there is none to read.

    Falls back to deriving it from the private key when the `.pub` is missing,
    rather than reporting "no key" for a machine that can plainly sign: a key
    restored from a backup or copied without its sidecar would otherwise be
    unusable for the one thing it is for.
    """
    target = path or key_dir() / PUB_NAME
    if target.is_file():
        return target.read_text(encoding="utf-8").strip()
    if path is None and (key_dir() / KEY_NAME).is_file():
        return derive_public()
    raise SignError(f"no public key at {target}. Create one with `llocal-ci --keygen`.")


def sign_file(path: Path, key_path: Path | None = None) -> dict:
    """Sign the manifest at `path` in place, returning the signed document.

    Written through a temporary file and renamed, so a crash mid-write leaves
    the original manifest rather than a truncated one. A manifest that is half
    written and unsigned is worse than one that was never signed: it still
    parses.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SignError(f"cannot read the manifest at {path}: {exc}") from exc
    # A document that parses is not a document that is an object, and `verify`'s
    # guard does not cover this path: `sign_file` reads the file itself. `[1,2,3]`
    # reached `canonical`, whose first act is `document.items()`, and the
    # `AttributeError` escaped `--sign` as exit **1** — the code for a broken
    # tree, for a file that is merely malformed. It matters more here than on a
    # read path, because this one writes: refused before the write, so the file
    # is left as it was rather than overwritten with a signature over nothing.
    if not isinstance(document, dict):
        raise SignError(
            f"{path} is not a manifest: it parses as {type(document).__name__}, "
            "not an object"
        )
    signed = sign(document, key_path)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(signed, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)
    # A manifest is not secret; the mode is set so a reader other than the
    # writer can verify it, which is the whole point of signing it.
    path.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
    return signed


def describe(verdict: str, detail: str, *, trusted_key: bool) -> str:
    """What the verdict means, including what it does not mean.

    The limit is printed every time rather than documented once. A reader who
    sees `SIGNED` and stops reading has concluded that the gates ran, which the
    signature does not say.
    """
    if verdict == UNSIGNED:
        return (
            f"UNSIGNED — {detail}. The manifest is readable but nothing vouches "
            "for it: any field could have been edited after the run."
        )
    if verdict == INVALID:
        return (
            f"INVALID — {detail}. The file has changed since it was signed, or it "
            "was signed by a different key than the one given."
        )
    if not trusted_key:
        return (
            f"SIGNED — checked against {detail}. Anyone can generate a key and "
            "sign a document, so this says the file is intact and says nothing "
            "about who wrote it. Supply the signer's public key with "
            "`--public-key` to check it is theirs."
        )
    return (
        f"SIGNED — checked against {detail}. The manifest has not changed since "
        "it was signed. This does not attest that the gates ran, that they ran "
        "on the tree the manifest names, or that the tree is the one you meant: "
        "it attests only that this document is the one that key signed."
    )
