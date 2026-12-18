"""What this build of the tool can honour, and what a config requires of it.

The tool is installed editable and shared by every project in the workspace
(README). That is the design's whole convenience and its one structural defect:
the moment a `ci.toml` uses a key the *installed* build does not implement, the
run succeeds and silently ignores the declaration. A `denies` on an older tool
is a gate that looks confined and is not; a `falsify` is a gate that looks
proven and was never watched failing.

So a config may state the schema it needs, and this module answers whether this
build provides it — at load, before any gate runs, naming the key and the
version. The check is on *keys*, not on a single number, because a number only
says the two disagree and a key says which declaration was dropped.

**The rule for adding a key: bump `SCHEMA`, and add it to `FEATURES` in the same
commit.** A key added without either is a key this check cannot see, which puts
us back where we started with extra ceremony.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, entry_points, version

#: The config schema this build implements. Bumped whenever a key is added to a
#: `[[gates]]` entry or to the top level. A config declaring a higher number
#: than this is refused rather than run.
SCHEMA = 21

#: Config keys, and the schema version that introduced them. A config using a
#: key introduced after the version it declares is refused by name.
FEATURES: dict[str, int] = {
    # schema 1 — the original surface
    "project": 1,
    "gates": 1,
    # The declaration itself is schema 1: a config written before it existed
    # omits it and is read as 1.
    "schema_version": 1,
    "env": 1,
    "name": 1,
    "run": 1,
    "uses": 1,
    "tier": 1,
    "proves": 1,
    "needs": 1,
    # schema 2 — evidence and scheduling
    "timeout": 2,
    "depends_on": 2,
    "touches": 2,
    "resource": 2,
    "scan_dsns": 2,
    # schema 3 — proof and confinement
    "falsify": 3,
    "denies": 3,
    # schema 4 — retry accounting
    "retries": 4,
    # schema 5 — quarantine and cost
    "quarantine_until": 5,
    # schema 6 — the exit-code contract
    "exits": 6,
    # schema 7 — negative-result re-verification
    "expects": 7,
    # schema 8 — announcing a finished run
    "notify": 8,
    "kind": 8,
    "token_env": 8,
    "events": 8,
    # schema 9 — cost accounting
    "cost": 9,
    "weights": 9,
    # schema 10 — the cache keyed on observed inputs
    "cache_on_observed": 10,
    # schema 11 — a gate that requires another repository's gate at a commit
    "requires": 11,
    # schema 12 — an unproven gate fails the run rather than being reported
    "require_falsification": 12,
    # schema 13 — the config tables of the two gates the tool ships. Both were
    # readable by their own gate and refused by this loader, which made
    # `uses = "ratchet"` and `uses = "secrets"` impossible to declare: the gate
    # read a table the config would not accept, so the only way to run either
    # was to invoke the module directly and skip the tool.
    "ratchet": 13,
    "secrets": 13,
    # schema 14 — directories a project's own caches live in, skipped by every
    # scratch copy. Without it a repo that keeps a multi-gigabyte model or data
    # directory at its root copies it once per gate: `--falsify` on this
    # workspace's main project would have copied 18 GB seventeen times, of
    # which 16 GB is caches no gate reads.
    "copy_excludes": 14,
    # schema 15 — notify artifact links (notify.include); schema 18 — top-level
    # config includes. Same key name, different scope; config validation is
    # context-aware (notify allows 15, top-level requires 18).
    "include": 18,
    # schema 16 — an explicit shared cache store.
    "cache_dir": 16,
    # schema 17 — matrix-expanded gates.
    "matrix": 17,
    # schema 19 - the [tests_select] table the test-select gate reads.
    "tests_select": 19,
    # schema 20 - a gate that fans out into shards.
    "shards": 20,
    # schema 21 - the [types_daemon] table the types-daemon gate reads.
    "types_daemon": 21,
    # Signing adds no config key: `--sign` is a flag, and a config at version 9
    # is honoured identically by a build that can sign and one that cannot. A
    # phantom entry here would make this table a list of things rather than a
    # list of *keys*, and the check exists to name a dropped declaration.
}


def tool_version() -> str:
    """The installed distribution's version, or `unknown` outside an install."""
    try:
        return version("llocal-ci")
    except PackageNotFoundError:
        return "unknown"


def _shipped_gates() -> dict[str, str]:
    """Gate names this build ships, from the entry-point group.

    Discovered rather than listed: a hardcoded dict means a third-party package
    cannot ship a gate, and the two copies that would exist the moment one is
    added by hand are the drift this whole module is about.
    """
    out: dict[str, str] = {}
    for point in entry_points(group="llocal_ci.gates"):
        if point.value:
            out[point.name] = point.value
    return out


#: The gates this build can resolve `uses = "<name>"` against.
SHIPPED_GATES = _shipped_gates()
