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

import dataclasses
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from .config import Gate
from .history import seconds_of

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


def _digest(parts: list[str], *, full: bool = False) -> str:
    """The key digest: 16 hex for the local run-dir cache, full SHA-256 for the
    shared store.

    The truncation is fine for a directory that lives beside one project's runs
    and is garbage-collected with them; it is not fine for a long-lived shared
    store, where 64 bits of key space is a collision that eventually happens
    and serves one project's verdict to another. The material is identical in
    both modes, so the two can never disagree about *what* keyed a result —
    only about how many characters of it are in the filename.
    """
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8", "replace"))
        digest.update(b"\x00")
    return digest.hexdigest() if full else digest.hexdigest()[:16]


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


#: Gate fields that cannot change what a run of this gate *does*, and so cannot
#: change the verdict a cache entry stands for. Enumerated as exclusions rather
#: than as inclusions, and that direction is the whole point: a field added to
#: `Gate` later is part of the key by default, and the cost of being wrong is a
#: cache miss rather than a cached PASS for a gate that would now fail.
#:
#:   * `tier` — selects whether the gate runs, not what it does.
#:   * `proves` — a label for the summary.
#:   * `depends_on` — ordering, not behaviour.
#:   * `resource` — a scheduling lease.
#:   * `expects` — read by `--recheck`, never by a run.
#:   * `cache_on_observed` — the switch that chose this key function.
#:   * `env` — excluded here because the *effective* env is added separately;
#:     `gate.env` alone is not the environment the gate ran in.
_VERDICT_NEUTRAL = frozenset(
    {"tier", "proves", "depends_on", "resource", "expects", "cache_on_observed", "env"}
)


def _env_part(env: dict[str, str] | None) -> str:
    """The environment the gate actually ran in, as key material.

    `gate.env` is the gate's own declaration; the *effective* env also carries
    the project's `[env]` defaults, which is where a `DATABASE_URL` usually
    lives. Keying on the declaration alone means a project that repoints its
    database does not invalidate the cache, and the run reports CACHED for a
    PASS produced against a different database.
    """
    return json.dumps(sorted((env or {}).items()))


def _keyable(value: object) -> object:
    """A JSON-serialisable form of a gate field's value.

    Tuples serialise natively; a nested frozen dataclass (`requires.Requirement`)
    does not, and `default=list` on it raises `TypeError: not iterable` — which
    is how this was found. `dataclasses.asdict` is the general case, and it
    recurses, so a future nested structure is covered without another edit.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return list(value) if isinstance(value, tuple | set | frozenset) else str(value)


def _gate_part(gate: Gate, env: dict[str, str] | None, scope: str = "") -> list[str]:
    """Everything about the gate that a cached verdict depends on.

    Derived from the dataclass rather than listed by hand. Three separate
    defects came from listing by hand: the effective env was missing, so a
    database move was served a cached PASS; `denies` was missing, so removing a
    confinement was served the verdict from when it was confined; and `exits`
    was missing, so a gate that started exiting 2 was served a PASS from when
    `[0, 1]` was declared. Each was found by asking "what else is not in the
    key", which is not a question a hand-written list ever stops asking.
    """
    fields = {
        f.name: getattr(gate, f.name)
        for f in dataclasses.fields(gate)
        if f.name not in _VERDICT_NEUTRAL
    }
    parts = [
        json.dumps(fields, sort_keys=True, default=_keyable),
        _env_part(env if env is not None else gate.env),
    ]
    if scope:
        # Only a shared store needs this. Two checkouts of one project share
        # entries; two different projects must never, because the key would
        # otherwise match on identical gate text and inputs and serve one
        # project's verdict to the other. Empty for the local run-dir cache,
        # so its keys are unchanged from before this parameter existed.
        parts.append(f"scope:{scope}")
    return parts


def observed_key(
    root: Path,
    gate: Gate,
    reads: tuple[str, ...],
    env: dict[str, str] | None = None,
    *,
    full: bool = False,
    scope: str = "",
) -> str | None:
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
    return _digest([*_gate_part(gate, env, scope if full else ""), "observed", *parts], full=full)


def key(
    root: Path,
    gate: Gate,
    reads: tuple[str, ...] | None = None,
    env: dict[str, str] | None = None,
    *,
    full: bool = False,
    scope: str = "",
) -> str | None:
    """The gate's cache key, or None when it cannot be cached.

    `None` for a gate with no declared inputs, a gate whose globs matched
    nothing, or a gate carrying a mutation — a `falsify` gate is asking whether
    the gate *can* fail, which is not a question a previous run answers.

    `reads` is the observed read set, and it is consulted only for a gate that
    opted in with `cache_on_observed`. For every other gate the declaration
    stays the key, because the declaration is a superset by intent and a
    superset is the safe direction for a cache.

    `env` is the *effective* environment the gate will run in — the project's
    `[env]` defaults under the gate's own. Omitted, it falls back to the gate's
    declaration, which is what a caller with no project to hand would have.
    """
    if gate.falsify:
        return None
    if gate.cache_on_observed:
        return observed_key(root, gate, reads or (), env, full=full, scope=scope)
    inputs = _inputs(root, gate)
    if not inputs:
        return None
    return _digest([*_gate_part(gate, env, scope if full else ""), *inputs], full=full)


def _observed_digest(reads: tuple[str, ...]) -> str:
    """sha256 of the sorted observed read paths, or `""` when there are none.

    Mirrors `runner._observed_digest`; the two must agree, because the value
    written at store time is compared at lookup time. Same sorted-set spelling
    so a path listed twice keys once.
    """
    if not reads:
        return ""
    joined = "\n".join(sorted(set(reads)))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


#: The shared store's layout: entries are content-addressed by the full key,
#: one JSON file per key, under `entries/`. The name *is* the key, so a reader
#: needs no index and a writer needs no lock beyond atomic replace.
ENTRIES_DIR = "entries"


def shared_path(cache_dir: Path, key: str) -> Path:
    return cache_dir / ENTRIES_DIR / f"{key}.json"


def ensure_store(cache_dir: Path) -> None:
    """Create the shared store owner-only.

    An entry carries the gate's detail text, which for a failing suite can hold
    a DSN or a credential. `.gitignore` keeps that out of a commit in the local
    case; for a per-user store the mode is what keeps it from another account,
    so it is set when the store is created. An operator who deliberately shares
    a store across accounts can widen it afterwards; this is the safe default.
    """
    for path in (cache_dir, cache_dir / ENTRIES_DIR):
        path.mkdir(parents=True, exist_ok=True)
        try:
            path.chmod(0o700)
        except OSError:
            pass  # a filesystem without modes is not a failure


def atomic_write_json(path: Path, obj: dict) -> None:
    """Write a JSON document so that a crash never leaves a partial file.

    The algorithm the plan fixes: mkdir, temp file beside the target with a
    unique suffix, flush + fsync, `os.replace` (atomic on POSIX), best-effort
    temp cleanup. A reader sees either the old file or the new one, never a
    truncated middle — which is the difference between a cache miss and a
    corrupted cache.
    """
    import uuid

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(obj, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _path(cache_dir: Path, gate: str) -> Path:
    # The gate name is not a safe filename and is not injective under
    # sanitising, so the file is addressed by a digest of the name.
    return cache_dir / f"{_digest([gate])}.json"


def lookup(
    cache_dir: Path,
    root: Path,
    gate: Gate,
    reads: tuple[str, ...] | None = None,
    env: dict[str, str] | None = None,
    *,
    full: bool = False,
    scope: str = "",
) -> Entry | None:
    """The cached entry for this gate's current inputs, or None.

    `full` selects the shared store's addressing: the entry file is named by
    the full SHA-256 key under `entries/`, so one store serves every project
    whose key material agrees, and the name itself is the collision check.
    The default (local, run-dir) keeps the existing digest-of-gate-name path.
    """
    wanted = key(root, gate, reads, env, full=full, scope=scope)
    if wanted is None:
        return None
    path = shared_path(cache_dir, wanted) if full else _path(cache_dir, gate.name)
    if not path.is_file():
        return None
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None  # an unreadable entry is no entry; it must not fail the run
    # An entry that parses is not an entry that is an object. `[1,2,3]` and
    # `null` are valid JSON, and `row.get` on either raised `AttributeError` out
    # of the runner's ordinary path — where `main` reports an escaping exception
    # as exit **1**, "a gate failed, the tree is broken", for a corrupt cache
    # file. An unreadable entry is no entry, which is the stance the parse guard
    # one line up already takes and the one the whole cache is built on.
    if not isinstance(row, dict):
        return None
    if row.get("key") != wanted:
        return None
    if gate.cache_on_observed:
        # Defense in depth: the key already covers the read *contents*; this
        # also pins which paths keyed the entry, so an entry written against a
        # different read set can never be served under a key that happens to
        # agree. Missing field on an old entry reads as "" and misses, which
        # is the safe direction: an entry whose provenance predates the field
        # is re-run, not trusted.
        if row.get("observed_paths_digest", "") != _observed_digest(reads or ()):
            return None
    return Entry(
        key=wanted,
        gate=row.get("gate", gate.name),
        status=row.get("status", ""),
        detail=row.get("detail", ""),
        seconds=seconds_of(row) or 0.0,
        when=row.get("when", ""),
    )


def store(
    cache_dir: Path,
    root: Path,
    gate: Gate,
    entry: Entry,
    reads: tuple[str, ...] | None = None,
    env: dict[str, str] | None = None,
    *,
    full: bool = False,
    scope: str = "",
) -> None:
    """Record a result under the key for the inputs it was produced from.

    `full` selects the shared store: the entry is written under
    `entries/<full-key>.json` with an atomic replace, so concurrent writers
    are safe and a reader never sees a partial file. The local mode keeps its
    digest-of-gate-name path, now also written atomically — the algorithm is
    the same, and a crash mid-write is a cache miss in both modes.
    """
    if entry.status not in ("PASS", "FAIL"):
        # A skip is a fact about this machine, not about the tree. So is a
        # FLAKY result: the gate disagreed with itself on one tree, and serving
        # that as a cached PASS on the next run reports a green for a run this
        # one counted as a failure.
        return
    current = key(root, gate, reads, env, full=full, scope=scope)
    if current is None:
        return
    if full:
        ensure_store(cache_dir)
    path = shared_path(cache_dir, current) if full else _path(cache_dir, gate.name)
    atomic_write_json(
        path,
        {
            "key": current,
            "gate": gate.name,
            "status": entry.status,
            "detail": entry.detail,
            "seconds": entry.seconds,
            "when": entry.when,
            # Which observed paths keyed this entry, for the observed-cache
            # lookup to pin against. "" for every declaration-keyed entry,
            # which is what an old entry carries anyway.
            "observed_paths_digest": _observed_digest(reads or ()),
        },
    )
