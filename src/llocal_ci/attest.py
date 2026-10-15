"""Export a run as an in-toto attestation, so local evidence plugs into supply-chain tooling.

The tool's reason for existing is independence from a hosted runner. The cost of
that independence has been the artifact: a hosted CI produces provenance a
consumer can check, and a local run produces a terminal scroll. This module is
how the scroll becomes the artifact.

The shape is in-toto's Statement wrapped in a DSSE envelope, because that is
what the consumers parse. Two decisions are load-bearing, and both are about
refusing to claim more than was measured:

**The predicate type is `llocal-ci/gates/v1`, not `slsaprovenance/v1`.** The
SLSA provenance predicate is a claim about how an artifact was *built* — a
builder identity, a build definition, resolved dependencies, the artifact
digest. A test suite run is none of those things. Emitting an SLSA predicate
here would make a consumer's existing policy accept a statement whose fields
mean something other than what the policy assumes, which is worse than no
attestation: the consumer cannot tell the difference, and a field it trusts is
empty or repurposed. `slsa-verifier` will reject this on the predicate type, and
that rejection is correct.

**The subject digests the tree, not a built artifact.** A gate run produces no
output file to hash. What it observed is a tree, and the manifest records the
tree hash. So the subject names the project and carries the tree digest, and the
predicate says explicitly that this is a working-tree digest of the form
`tree_hash` produces — `sha256(HEAD + git status --porcelain)`, first 8 bytes —
not a `git tree` object and not a source archive digest. A consumer that tries
to reproduce it from a commit will not, and the predicate says so rather than
letting them find out.

**An unsigned attestation is still emitted, and says it is unsigned.** DSSE
allows an empty signature list, and a consumer that requires a signature will
refuse it — correctly. Refusing to emit at all would leave the operator with no
artifact on a machine with no key, which is the state most machines are in.

The payload type is in-toto's own `application/vnd.in-toto+json`, and the
pre-authentication encoding is DSSE's PAE, implemented here exactly as specified
because a signer that gets PAE wrong produces signatures that verify against
nothing — and a wrong PAE is invisible until someone else's verifier checks it.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path

from . import sign
from .history import _manifests, gate_rows

#: The in-toto statement type. Fixed by the spec; a consumer switches on it.
STATEMENT_TYPE = "https://in-toto.io/Statement/v1"

#: This tool's predicate. Deliberately not a SLSA type — see the module docstring.
PREDICATE_TYPE = "https://llocal-ci.dev/gates/v1"

#: DSSE's payload type for an in-toto statement.
PAYLOAD_TYPE = "application/vnd.in-toto+json"

#: How the subject digest was produced. Named in the predicate so a consumer can
#: tell that it is not reproducible from a commit alone.
TREE_DIGEST_KIND = "llocal-ci.working-tree/v1"

#: Statuses that are evidence about the tree. A cached, skipped or quarantined
#: result is not one, and a predicate that listed them as verified gates would be
#: the tool's own defect class exported to somebody else's policy engine.
EVIDENCE = frozenset({"PASS", "FAIL"})


class AttestError(Exception):
    """The run cannot be exported, with the reason named."""


@dataclass(frozen=True)
class RunFacts:
    """What the manifest says, reduced to what an attestation needs."""

    run_id: str
    project: str
    tree: str
    config_sha256: str
    started: str
    finished: str
    exit_code: int
    gates: list[dict]

    def verified(self) -> list[dict]:
        """Gates whose status is a claim about the tree."""
        return [g for g in self.gates if g.get("status") in EVIDENCE]

    def excluded(self) -> list[dict]:
        return [g for g in self.gates if g.get("status") not in EVIDENCE]


def _digest(value: str) -> dict[str, str]:
    return {"sha256": value}


def load(run_dir: Path, run_id: str) -> RunFacts:
    """Read a recorded run, or refuse naming what is missing."""
    if run_id == "latest":
        # `history._manifests` order, not `report.latest`'s. The two disagree:
        # report sorts on `started` alone, history on `finished or started`, so
        # a run that began earlier and finished later is "latest" to one reader
        # and not the other. History's is the one that was reasoned about, and
        # an attestation of the wrong run is a statement about a tree nobody
        # asked about.
        recorded = _manifests(run_dir)
        if not recorded:
            raise AttestError(f"no recorded run under {run_dir}")
        run_id = str(recorded[-1].get("run_id") or Path(recorded[-1]["_path"]).parent.name)
    path = run_dir / run_id / "manifest.json"
    if not path.is_file():
        raise AttestError(f"no manifest at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AttestError(f"cannot read {path}: {exc}") from exc
    # `[1,2,3]` is valid JSON, and `data.get` on it raised `AttributeError` out
    # of the CLI as a traceback — exit **1**, "a gate failed, the tree is
    # broken", for a malformed file in the run directory. An attestation is a
    # statement about a tree; one built from a non-manifest would name a subject
    # that does not exist, which is the failure this module exists to refuse.
    if not isinstance(data, dict):
        raise AttestError(
            f"{path} is not a manifest: it parses as {type(data).__name__}, not "
            "an object, so there is nothing to attest."
        )
    tree = str(data.get("tree") or "")
    if not tree or tree == "nogit":
        # An attestation whose subject has no digest attests nothing. Emitting
        # one anyway would give a consumer a statement to accept that names no
        # artifact — the "wired but not running" defect, one repository over.
        raise AttestError(
            f"{path} records no tree digest (tree={tree!r}). An attestation about "
            "an unnamed tree is a statement with nothing to check, and a consumer "
            "that accepts it has verified nothing."
        )
    # An absent `exit_code` is refused for the same reason an absent tree is, one
    # field over. `int(data.get("exit_code") or 0)` read a missing field as `0`,
    # and `0` is the predicate's word for success: a manifest with a FAIL gate and
    # no `exit_code` key — a foreign producer, a hand-write, an older format —
    # emitted `"exitCode": 0` beside `"gates": [{"status": "FAIL"}]`, and a policy
    # engine reading `exitCode` accepts a run that failed. Manufacturing a
    # measurement from an absent field is the one thing this module refuses.
    raw_exit = data.get("exit_code")
    if isinstance(raw_exit, bool) or not isinstance(raw_exit, int):
        raise AttestError(
            f"{path} records no exit code (exit_code={raw_exit!r}). The exit code "
            "is the predicate's statement of whether the run passed, and an "
            "attestation that guesses it is a claim the record never made."
        )
    # The third field of the same kind, and the reason is the same one field
    # over again: the predicate's `"gates"` list is its statement of *what was
    # verified*, and `gate_rows` returns `[]` for a manifest with no `gates` key
    # — so a foreign producer, a hand-write or an older format emitted
    # `"gates": [], "notVerified": [], "exitCode": 0`, which is the shape of a
    # clean run that verified nothing. A consumer reading `exitCode`, or reading
    # the absence of a failure row, accepts a statement whose own subject list
    # is empty. "No gates recorded" and "every gate passed" are different facts,
    # and only the record can say which it made.
    entries = data.get("gates")
    if not isinstance(entries, list):
        raise AttestError(
            f"{path} records no gates (gates={entries!r}). The gate list is the "
            "predicate's statement of what was verified; a manifest that never "
            "made it cannot be attested as one that verified nothing."
        )
    return RunFacts(
        run_id=run_id,
        project=str(data.get("project") or ""),
        tree=tree,
        config_sha256=str(data.get("config_sha256") or ""),
        started=str(data.get("started") or ""),
        finished=str(data.get("finished") or ""),
        exit_code=raw_exit,
        gates=gate_rows(data),
    )


def _declared(gates, declared) -> dict:
    """`proves` and `resource` for a gate, or nothing.

    The manifest records what a gate *did*, not what it declared — `proves` and
    `resource` live in the config, which may have changed since. They are added
    from the live config when one was supplied, and **omitted** otherwise: an
    always-empty `proves` field reads as "this gate claims nothing", which is a
    different and false statement about a gate that claims something.
    """
    if declared is None:
        return {}
    gate = declared.get(gates.get("name", ""))
    if gate is None:
        return {}
    out = {}
    if getattr(gate, "proves", ""):
        out["proves"] = gate.proves
    if getattr(gate, "resource", ""):
        out["resource"] = gate.resource
    return out


def statement(
    facts: RunFacts,
    *,
    tool_version: str,
    config_path: str = "",
    declared=None,
) -> dict:
    """The in-toto Statement for a run.

    `declared` is the live config's gates by name, or `None` when the export is
    being built without one — in which case the predicate says the declarations
    are absent rather than reporting them as empty.
    """
    verified = facts.verified()
    return {
        "_type": STATEMENT_TYPE,
        "subject": [
            {
                "name": facts.project or facts.run_id,
                "digest": _digest(facts.tree),
            }
        ],
        "predicateType": PREDICATE_TYPE,
        "predicate": {
            "runId": facts.run_id,
            "started": facts.started,
            "finished": facts.finished,
            "exitCode": facts.exit_code,
            "builder": {"id": f"llocal-ci/{tool_version}"},
            "config": {"sha256": facts.config_sha256, "path": config_path},
            "subjectDigest": {
                "kind": TREE_DIGEST_KIND,
                "algorithm": "sha256",
                # The truncation is stated, not implied. A consumer comparing
                # this against a full-length digest would find a mismatch and
                # conclude tampering.
                "truncatedToBytes": len(facts.tree) // 2,
                "reproducibleFromCommit": False,
            },
            "declarationsIncluded": declared is not None,
            "gates": [
                {
                    "name": g.get("name", ""),
                    "status": g.get("status", ""),
                    "seconds": g.get("seconds", 0.0),
                    **_declared(g, declared),
                }
                for g in verified
            ],
            # Named rather than dropped. A predicate that listed only the gates
            # that ran would let a consumer read "twelve gates verified" for a
            # run where forty were skipped, and the twelve is the true part.
            "notVerified": [
                {"name": g.get("name", ""), "status": g.get("status", "")} for g in facts.excluded()
            ],
        },
    }


def pae(payload_type: str, payload: bytes) -> bytes:
    """DSSE pre-authentication encoding.

    Specified as `"DSSEv1" SP LEN(type) SP type SP LEN(payload) SP payload`,
    where LEN is the ASCII decimal length and SP is a single space. Implemented
    literally: a signer that gets this wrong produces a signature that verifies
    against nothing, and nothing in this repository would notice — the failure
    only appears in somebody else's verifier.
    """
    kind = payload_type.encode("utf-8")
    return (
        b"DSSEv1 "
        + str(len(kind)).encode()
        + b" "
        + kind
        + b" "
        + str(len(payload)).encode()
        + b" "
        + payload
    )


def envelope(stmt: dict, *, key_path: Path | None = None) -> dict:
    """Wrap a statement in a DSSE envelope, signing it when a key is present.

    No key is not an error. The envelope is emitted with an empty signature list
    and a `_unsigned` note, so the artifact exists on a machine that cannot sign
    and a consumer's signature policy refuses it for the right reason — rather
    than the operator having nothing to hand over and no idea why.
    """
    payload = json.dumps(stmt, sort_keys=True, separators=(",", ":")).encode("utf-8")
    out: dict = {
        "payloadType": PAYLOAD_TYPE,
        "payload": base64.b64encode(payload).decode("ascii"),
        "signatures": [],
    }
    if not sign.available():
        out["_unsigned"] = "the `cryptography` extra is not installed, so nothing signed this"
        return out
    try:
        signature, key = sign.sign_bytes(pae(PAYLOAD_TYPE, payload), key_path)
    except sign.SignError as exc:
        # The reason is prefixed, because the two failures are different: an
        # extra that is not installed, and a key that is missing. A consumer
        # reading `_unsigned` needs to know which one it is looking at.
        out["_unsigned"] = f"unsigned: {exc}"
        return out
    out["signatures"] = [{"keyid": key, "sig": signature}]
    return out


def export(
    run_dir: Path,
    run_id: str,
    destination: Path | None,
    *,
    key_path: Path | None = None,
    config_path: str = "",
    declared=None,
) -> int:
    """Write the attestation, or print it. Returns a process exit code."""
    from .schema import tool_version

    facts = load(run_dir, run_id)
    document = envelope(
        statement(
            facts,
            tool_version=tool_version(),
            config_path=config_path,
            declared=declared,
        ),
        key_path=key_path,
    )
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    if destination is None:
        print(text, end="")
    else:
        destination.write_text(text, encoding="utf-8")
        signed = bool(document["signatures"])
        print(
            f"wrote {destination} — {len(facts.verified())} verified gate(s), "
            f"{len(facts.excluded())} not evidence"
            + ("" if signed else ", UNSIGNED (no key on this machine)")
        )
    return 0


def summary(run_dir: Path) -> str:
    """What an attestation of the newest run would claim, without writing one."""
    facts = load(run_dir, "latest")
    verified = facts.verified()
    return (
        f"{facts.run_id}: {len(verified)} gate(s) of evidence, "
        f"{len(facts.excluded())} not evidence, tree {facts.tree}"
    )


def runs(run_dir: Path) -> list[str]:
    """Every recorded run id, oldest first. Used by the CLI's `latest` default."""
    return [str(row.get("run_id") or Path(row["_path"]).parent.name) for row in _manifests(run_dir)]
