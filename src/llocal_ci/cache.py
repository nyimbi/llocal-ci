"""Reuse a gate's result when nothing it depends on changed.

The design constraint is the whole module: **a cache hit is reported `CACHED`,
never `PASS`.** A cached result is a claim about a previous run, and a
verification that just happened is a different and stronger claim. Collapsing
them is how a cache becomes a lie — the summary says "12 passed" and one of them
passed on a tree that no longer exists.

That distinction decides the rest:

* The key covers everything the gate's verdict depends on — the command, the
  gate's own env, and the **content** of the files it declares it `touches`.
  Content, not mtime: a touched-but-identical file is the same input, and a
  checkout that rewrites every mtime would otherwise miss the cache every time.
* A gate declaring no `touches` is never cached. An undeclared input is one the
  tool must not assume unchanged, and the safe default for "I do not know what
  this reads" is to run it.
* A cache entry records the *status* it stands for. A cached FAIL is served as
  a FAIL, because a known-broken gate is exactly as broken on an unchanged tree.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .config import Gate

CACHE_DIR = "cache"


@dataclass(frozen=True)
class Entry:
    """What a previous run found, and enough to decide whether it still holds."""

    key: str
    gate: str
    status: str  # PASS | FAIL — a cached result is never CACHED
    detail: str = ""
    seconds: float = 0.0
    when: str = ""


def _digest(parts: list[str]) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8", "replace"))
        digest.update(b"\x00")
    return digest.hexdigest()[:16]


def _inputs(root: Path, gate: Gate) -> list[str] | None:
    """The declared inputs' contents, or None when the gate declares none.

    None rather than an empty list: "declares nothing" and "declares something
    that matched nothing" must not produce the same key, or a glob typo would
    make every gate look unchanged.
    """
    if not gate.touches:
        return None
    files: list[str] = []
    for pattern in gate.touches:
        for path in sorted(root.glob(pattern)):
            if not path.is_file():
                continue
            try:
                content = path.read_bytes()
            except OSError:
                return None  # unreadable input: do not guess, run the gate
            files.append(f"{path.relative_to(root)}:{hashlib.sha256(content).hexdigest()}")
    return files


def fingerprint(root: Path, gate: Gate) -> str:
    """A digest of the *content* of this gate's declared inputs, or `""`.

    Empty when the gate declares no `touches`, or when its globs matched
    nothing. The empty value is not "no inputs" — it is "this gate's inputs are
    unknown", and every consumer must treat it as such. Collapsing it into a
    value that compares equal across gates is how a coverage claim gets built
    on a gate that declared nothing.

    Exposed because the cache is not the only consumer. `coverage.py` mines
    history for two gates whose inputs never move together: a pair that claims
    the same jurisdiction and has never once been exercised by the same change
    is a coverage hole that both gates' `proves` lines hide.
    """
    inputs = _inputs(root, gate)
    if not inputs:
        return ""
    return _digest(inputs)


def observed_key(root: Path, gate: Gate, reads: tuple[str, ...]) -> str | None:
    """The gate's cache key over the paths it was *observed* to read.

    The declaration is a statement of intent written before anyone watched the
    gate run; the observation is what it did. Where the two disagree, the
    observation is smaller — a gate that reads a fixture only on the branch
    where a test fails has not read it on a green run — and a key over a smaller
    set serves a green result for a tree that fails. That is why this is opt-in
    per gate (`cache_on_observed = true`) rather than the default: the operator
    is asserting that this gate's read set is stable across the outcomes it can
    produce, and only they can know that.

    A gate opted in with no observation recorded is **not cached**. The safe
    direction for "I do not know what this reads" is to run it, and an
    unobserved gate is precisely that case.
    """
    if not reads:
        return None
    parts: list[str] = []
    for name in sorted(set(reads)):
        path = root / name
        try:
            content = path.read_bytes()
        except OSError:
            return None  # an input that vanished is not an input that is unchanged
        parts.append(f"{name}:{hashlib.sha256(content).hexdigest()}")
    return _digest(
        [
            gate.name,
            gate.run,
            gate.uses,
            json.dumps(sorted(gate.env.items())),
            "observed",
            *parts,
        ]
    )


def key(root: Path, gate: Gate, reads: tuple[str, ...] | None = None) -> str | None:
    """The gate's cache key, or None when it cannot be cached.

    `None` for a gate with no declared inputs, a gate whose globs matched
    nothing, or a gate carrying a mutation — a `falsify` gate is asking whether
    the gate *can* fail, which is not a question a previous run answers.

    `reads` is the observed read set, and it is consulted only for a gate that
    opted in with `cache_on_observed`. For every other gate the declaration
    stays the key, because the declaration is a superset by intent and a
    superset is the safe direction for a cache.
    """
    if gate.falsify:
        return None
    if gate.cache_on_observed:
        return observed_key(root, gate, reads or ())
    inputs = _inputs(root, gate)
    if not inputs:
        return None
    return _digest(
        [
            gate.name,
            gate.run,
            gate.uses,
            json.dumps(sorted(gate.env.items())),
            *inputs,
        ]
    )


def _path(cache_dir: Path, gate: str) -> Path:
    # The gate name is not a safe filename and is not injective under
    # sanitising, so the file is addressed by a digest of the name.
    return cache_dir / f"{_digest([gate])}.json"


def lookup(cache_dir: Path, root: Path, gate: Gate, reads: tuple[str, ...] | None = None) -> Entry | None:
    """The cached entry for this gate's current inputs, or None."""
    wanted = key(root, gate, reads)
    if wanted is None:
        return None
    path = _path(cache_dir, gate.name)
    if not path.is_file():
        return None
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None  # an unreadable entry is no entry; it must not fail the run
    if row.get("key") != wanted:
        return None
    return Entry(
        key=wanted,
        gate=row.get("gate", gate.name),
        status=row.get("status", ""),
        detail=row.get("detail", ""),
        seconds=float(row.get("seconds", 0.0)),
        when=row.get("when", ""),
    )


def store(cache_dir: Path, root: Path, gate: Gate, entry: Entry, reads: tuple[str, ...] | None = None) -> None:
    """Record a result under the key for the inputs it was produced from."""
    if entry.status not in ("PASS", "FAIL"):
        return  # a skip is a fact about this machine, not about the tree
    current = key(root, gate, reads)
    if current is None:
        return
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _path(cache_dir, gate.name)
    path.write_text(
        json.dumps(
            {
                "key": current,
                "gate": gate.name,
                "status": entry.status,
                "detail": entry.detail,
                "seconds": entry.seconds,
                "when": entry.when,
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
