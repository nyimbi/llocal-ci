"""Record which gates have been shown to fail, and when.

`--falsify` proves a gate can fail. It is expensive — a tree copy and a gate run
per gate — so it runs deliberately, not on every run. That creates the gap this
module closes: between falsifications, a gate's *declaration* changes while its
proof ages. A gate that was proven to fail in March and whose command was
rewritten in June is unproven again, and nothing said so.

The ledger is append-only JSONL under the run directory. An ordinary run reads
it in O(1) — compare the recorded proof against the gate's current declaration
— and reports `UNPROVEN` for a gate whose proof is older than its declaration.

This is the same discipline as the ratchet: the record is only ever read by the
thing that checks it, so it cannot loosen itself.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .config import Gate

LEDGER_NAME = "falsify.jsonl"


def declaration_hash(gate: Gate) -> str:
    """A digest of everything about a gate that its proof depends on.

    The command, the mutation, and the environment it runs in. Not the tier or
    `proves` — those change what the gate is *for*, not what it *does*, and
    folding them in would invalidate proofs for a documentation edit.
    """
    material = json.dumps(
        {
            "run": gate.run,
            "falsify": dict(sorted(gate.falsify.items())),
            "env": dict(sorted(gate.env.items())),
            "uses": gate.uses,
        },
        sort_keys=True,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Proof:
    gate: str
    declaration: str
    proven: bool
    when: str
    detail: str


def record(run_dir: Path, proofs: list[Proof]) -> Path:
    path = run_dir / LEDGER_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for proof in proofs:
            handle.write(
                json.dumps(
                    {
                        "gate": proof.gate,
                        "declaration": proof.declaration,
                        "proven": proof.proven,
                        "when": proof.when,
                        "detail": proof.detail,
                    },
                    sort_keys=True,
                )
                + "\n"
            )
    return path


def latest(run_dir: Path) -> dict[str, Proof]:
    """The most recent proof per gate, or `{}` when the ledger is absent."""
    path = run_dir / LEDGER_NAME
    if not path.is_file():
        return {}
    out: dict[str, Proof] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # a truncated write must not take the reader down
        # A line that parses is not a line that is a proof. `row["gate"]` was
        # subscripted unguarded, so a well-formed JSON object of the wrong
        # *shape* — an array, a string, `{}`, an older format, a hand-edit —
        # raised `KeyError` out of `unproven`, which `runner._report_unproven`
        # calls on the ordinary run path with nothing catching it. A ledger a
        # reader cannot read is worse than one it can partially read, and the
        # parse guard above already took this stance for the other way a line
        # can be bad; this is the second way, and it was the one left open.
        # A row with no `gate` is not a claim about any gate, so it is no
        # evidence — the same reading as the corrupt-manifest `continue`.
        name = row.get("gate") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name:
            continue
        # `bool("false")` is `True`, so a `proven` written as a *string* — which
        # `record` never does, but a hand-edit or a foreign producer can — read
        # as a proof. The ledger's whole job is to say whether a gate was shown
        # to fail, and this answered "yes" to the spelling that means "no".
        # Accept a real boolean only; anything else is a row this reader does
        # not understand, and an unreadable proof is an absent one.
        proven = row.get("proven")
        if not isinstance(proven, bool):
            continue
        out[name] = Proof(
            gate=name,
            declaration=row.get("declaration", ""),
            proven=proven,
            when=row.get("when", ""),
            detail=row.get("detail", ""),
        )
    return out


def unproven(gates: tuple[Gate, ...], run_dir: Path) -> list[str]:
    """Gates with no passing proof for their *current* declaration.

    A gate with no `falsify` is unproven by construction: there is nothing to
    check it against. Reported rather than skipped, because "we did not check
    whether this gate can fail" is a fact the operator should see.
    """
    proofs = latest(run_dir)
    stale = []
    for gate in gates:
        proof = proofs.get(gate.name)
        if proof is None or not proof.proven:
            stale.append(gate.name)
            continue
        if proof.declaration != declaration_hash(gate):
            stale.append(gate.name)
    return stale
