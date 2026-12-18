"""The `ci.toml` contract — what a project declares, and how it is validated.

The tool knows nothing about any project. A project's gates live in the
project, and this file is the one place that says which they are. Keeping the
declaration in the project rather than in the runner is the point: a gate
named by path in a shared tool drifts the moment the file is duplicated, and
a check that reads the wrong copy validates something nobody runs.

Shape:

    project = "wakili"                 # names the protected database
    [env]                              # defaults for every gate; the operator's
    DATABASE_URL = "postgresql+asyncpg://...@localhost:5432/wakili_test"
                                       # environment overrides these

    [[gates]]
    name  = "ruff-check"               # unique; `--only ruff-check`
    run   = "uv run ruff check ."      # a shell command, run from the root
    tier  = "fast"                     # fast | default | e2e | a11y | live | security | docker
    needs = ["db"]                     # db | redis | docker | network
    proves = "lint"                    # one line, printed in the summary

Gates run in file order within a tier. `needs` gates the run: a gate needing
docker on a machine without it is reported `SKIP:<reason>`, never silently
dropped and never counted as a pass.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

#: The tiers, in the order a full run executes them. A gate's tier decides
#: which `--tier` invocations include it.
TIERS = ("fast", "default", "e2e", "a11y", "live", "security", "docker")

#: Capabilities a gate may declare. Anything else is a typo, and a typo that
#: silently disables a capability check is the bug this validation exists for.
NEEDS = ("db", "redis", "docker", "network", "spicedb")

#: Every key a `[[gates]]` entry may carry. Checked against the entry's own
#: keys, so a typo fails at load rather than silently dropping the declaration.
GATE_KEYS = frozenset(
    {
        "name",
        "run",
        "uses",
        "tier",
        "proves",
        "needs",
        "denies",
        "env",
        "timeout",
        "depends_on",
        "touches",
        "falsify",
        "resource",
        "retries",
        "quarantine_until",
        "exits",
        "expects",
        "cache_on_observed",
        "requires",
        "matrix",
        "shards",
    }
)

#: The shapes an `expects` table may take. One kind so far, and named rather
#: than implied: an unrecognised shape is one `--recheck` cannot re-derive, and
#: a recheck that cannot re-derive an expectation reports it as still holding.
EXPECTS_KINDS = ("status",)

#: The keys each kind takes. Checked against the entry's own keys, so a
#: misspelled `ur1` fails at load rather than leaving a fact nobody re-checks.
_EXPECTS_KEYS: dict[str, frozenset[str]] = {
    "status": frozenset({"kind", "url", "code", "on"}),
}

#: Capabilities the runner can *enforce* a gate does not have. Deliberately
#: shorter than `NEEDS`: `needs` is a detection, so it can name anything a probe
#: can answer, while a denial has to be something a sandbox profile can express.
DENIES = ("network",)

CONFIG_NAME = "ci.toml"

#: Top-level keys a `ci.toml` may carry. Checked for the same reason gate keys
#: are: a misspelled `scan_dsns` is a scan that reads as enabled and is not.
#:
#: `ratchet` and `secrets` are the config tables of the two gates this tool
#: ships. They belong here because the gate reads its own table out of the same
#: file — and for a year they did not, which made both shipped gates
#: *unreachable*: declaring `uses = "ratchet"` required a `[ratchet]` table that
#: this set refused, so the only way to run one was to invoke the module by hand,
#: bypassing the tool entirely. A gate the tool ships and the tool refuses to
#: configure is a gate that exists and is never applied, which is the defect
#: class this whole file is about. `GATE_TABLES` below keeps the two in step.
TOP_KEYS = frozenset(
    {
        "project",
        "env",
        "gates",
        "scan_dsns",
        "schema_version",
        "notify",
        "cost",
        "require_falsification",
        "copy_excludes",
        "ratchet",
        "secrets",
        "cache_dir",
        "include",
        "tests_select",
        "types_daemon",
    }
)

#: The config table each shipped gate reads for its own settings, by the `uses`
#: name. Declaring a gate without its table is refused at load: the gate would
#: otherwise fail at run time with its own error, in a mode the operator did not
#: choose, or — worse — run with defaults they never set.
GATE_TABLES: dict[str, str] = {
    "ratchet": "ratchet",
    "secrets": "secrets",
    "test-select": "tests_select",
    "types-daemon": "types_daemon",
}

#: The resource classes a `[cost] weights` table may price. A class with no
#: entry is weighted 1.0 and *reported as unweighted* rather than silently
#: priced — a cost report that assumes a database lease is free recommends
#: removing the wrong gate.
RESOURCE_CLASSES = ("db", "docker", "network", "redis", "spicedb", "port", "cpu")

#: Keys a `[[notify]]` entry may carry. There is deliberately no `url` here: a
#: webhook URL *is* the credential — anyone holding it can post as the
#: integration — and a URL in a repository file is a credential committed to the
#: repository. The entry names the environment variable instead, so the secret
#: lives where secrets live and the config is safe to read.
NOTIFY_KEYS = frozenset({"name", "kind", "token_env", "events", "gates", "include"})


@dataclass(frozen=True)
class Gate:
    name: str
    run: str
    tier: str
    proves: str = ""
    needs: tuple[str, ...] = ()
    #: Name of a gate the tool ships (see `gates/`), when this gate does not
    #: carry its own command. `run` is then resolved by the CLI.
    uses: str = ""
    #: Environment for this gate alone, overriding `[env]` and the operator's
    #: environment. Two suites that each need a *different* database cannot
    #: share one `[env]`: the project's `tests/ci` wants a migrated schema,
    #: while a service conftest that does `drop_all`/`create_all` wants a bare
    #: one, and pointing both at the same database makes one of them fail for a
    #: reason that has nothing to do with the code under test.
    env: dict[str, str] = field(default_factory=dict)
    #: Seconds this gate may run before it is killed. `None` means the runner's
    #: default. A gate with no bound holds the run forever, and a run that never
    #: ends enforces nothing and says nothing.
    timeout: float | None = None
    #: Gates that must complete before this one starts. Without this, ordering
    #: is positional — `db-prepare` runs first only because of where it sits in
    #: the file — and inserting a gate in the wrong place silently reorders the
    #: run.
    depends_on: tuple[str, ...] = ()
    #: Path globs this gate's verdict depends on. A run may then select only
    #: the gates a diff can affect. Empty means "always run", which is the safe
    #: default: an undeclared input is one the tool must not assume unchanged.
    touches: tuple[str, ...] = ()
    #: Key this gate's cache on the paths it was *observed* to read rather than
    #: the ones it declares. Opt-in per gate, because it is the operator
    #: asserting that this gate's read set is stable across the outcomes it can
    #: produce — a gate that opens a fixture only on the branch where a test
    #: fails would otherwise be served a green result for the tree that fails.
    cache_on_observed: bool = False
    #: ISO date after which a quarantined gate fails again. Before it, the gate
    #: runs, reports `QUARANTINED`, and does not fail the run. Bounded on
    #: purpose: the temptation with a flaky gate is to delete it, which loses
    #: the check permanently, and a deferral with an expiry forces resolution
    #: where a silent skip never would.
    quarantine_until: str = ""
    #: Extra attempts after a failure. A gate that passes only on a retry is
    #: reported `FLAKY`, not `PASS`: the retry is what makes a flaky suite
    #: survivable, and the status is what stops it being invisible.
    retries: int = 0
    #: Capabilities this gate must *not* reach, enforced by the runner where the
    #: platform allows it (`sandbox.py`). The opposite polarity from `needs` on
    #: purpose: `needs` says what the gate requires to run, `denies` says what it
    #: must not have while running. A lint gate that denies `network` cannot
    #: exfiltrate the source it just read.
    denies: tuple[str, ...] = ()
    #: A mutation that must make this gate fail, applied in a scratch worktree.
    #: A gate that has never been watched failing is not evidence it can fail.
    falsify: dict[str, str] = field(default_factory=dict)
    #: An exclusive resource this gate needs (`db:wakili_svc`, `port:8000`).
    #: Two gates holding the same lease never run concurrently — the condition
    #: under which a parallel run is correct rather than lucky.
    resource: str = ""
    #: The exit codes this gate's command is *allowed* to return. Empty means
    #: any code but zero is a failure, which is the behaviour every gate had
    #: before the contract existed. Declaring the alphabet is how a gate that
    #: exits 2 on a config problem stops being indistinguishable from a pass:
    #: a non-zero code outside the set is a **failure of the contract**, which
    #: is a different finding from a gate that found something.
    exits: tuple[int, ...] = ()
    #: A machine-checkable restatement of what this gate's evidence asserts,
    #: for a gate whose evidence is a status code. `{kind = "status", url =
    #: "...", code = 404, on = "2026-10-14"}` says: on that date this URL
    #: answered 404.
    #:
    #: The finding this exists for: a *true* negative finding whose status line
    #: rotted to the opposite answer. `curl -L` reports 200 once a 404 becomes a
    #: redirect to a branded 404 page, so a re-checker concludes the opposite of
    #: what the finding says. The substance of a negative finding is usually
    #: stable while its status line is not, which is why the expectation records
    #: the code *and* the date it was observed: `--recheck` re-derives the fact
    #: and reports the two dates side by side rather than a bare mismatch.
    expects: dict[str, object] = field(default_factory=dict)
    #: Gates in *other* repositories that must have passed at a pinned commit
    #: before this gate's verdict means anything. See `requires.py` for why the
    #: commit is required and why an unmet requirement is a FAIL rather than a
    #: skip.
    #:
    #: A `requires` is not a `depends_on`: that orders gates within this run, and
    #: this is a premise about a tree this run cannot see. The two fail
    #: differently on purpose — a broken `depends_on` is a config error at load,
    #: while an unmet `requires` is a FAIL, because the config is well-formed and
    #: the *world* is not what the gate assumed.
    requires: tuple = ()


@dataclass(frozen=True)
class Project:
    project: str
    gates: tuple[Gate, ...]
    env: dict[str, str] = field(default_factory=dict)
    #: Where the config was read from, so messages can name the real file.
    source: Path | None = None
    #: Whether the run refuses when a tracked file holds a connection string
    #: naming a protected database. On by default: the hardcoded DSN is exactly
    #: the path the environment guard cannot cover, and a check that is off by
    #: default is off. A project with a legitimate exception acknowledges the
    #: *line* (`# ci-dsn-ok: <reason>`) rather than turning this off, because a
    #: file-wide or repo-wide exemption silently covers the next DSN added.
    scan_dsns: bool = True
    #: Where to announce a finished run. Empty means announce nothing, which is
    #: the default: a tool that posts to a channel unasked is a tool that gets
    #: muted, and a muted channel is no notification with more configuration.
    notify: tuple = ()
    #: Seconds-per-second weight per resource class. Empty means every lease is
    #: weighted 1.0, which the cost report says out loud.
    cost_weights: dict[str, float] = field(default_factory=dict)
    #: Whether a gate whose falsifiability has not been demonstrated fails the
    #: run. Off by default, and the default is the honest one: a project that
    #: has just adopted this tool has no proofs at all, and a check that fails
    #: every gate on day one is a check that gets turned off on day one.
    #:
    #: On, it closes A1's gap. A `falsify` declaration that is never run is an
    #: assertion, not a measurement, and a gate that has never once been watched
    #: failing is the exact condition the global lessons record five separate
    #: incidents of. Reported as UNPROVEN by an ordinary run either way; this is
    #: what makes it *fail*.
    require_falsification: bool = False
    #: Extra directory names every scratch copy skips, on top of
    #: `sandbox.SCRATCH_EXCLUDES`.
    #:
    #: The built-in list names the directories *this tool's* ecosystems create —
    #: `node_modules`, `.venv`, `.next`. It cannot know a project's own local
    #: caches, and a repo that keeps a multi-gigabyte model or data directory at
    #: its root makes `--falsify` and `--mutate` copy it once per gate. On the
    #: repo that prompted this the tree is 18 GB and 16 GB of it is caches no
    #: gate reads, so proving seventeen gates meant copying 300 GB.
    #:
    #: The cost of getting this wrong is asymmetric and worth stating: too small
    #: a list is slow, while excluding something a gate reads makes that gate
    #: fail on an unmutated copy — which `falsify_gate` reports as a control
    #: failure, not as a proof. A wrong exclude cannot manufacture a pass.
    copy_excludes: tuple[str, ...] = ()
    #: Shared content-addressed cache directory (schema 16 / --cache-dir). Empty
    #: keeps the per-run-dir local cache.
    cache_dir: str = ""

    def tier(self, expression: str) -> tuple[Gate, ...]:
        """The gates in a tier *expression*.

        `default` is the only tier that expands — it means `fast,default`, so a
        project whose fast gates are the only ones it has still runs them under
        the default tier. Every other name selects exactly its own gates, and
        names may be comma-separated to compose: `--tier fast,security` is the
        expression the closed enumeration had no way to write, which meant a
        project wanting the fast gates plus the security ones had to run them
        as two invocations and remember both.
        """
        wanted: set[str] = set()
        for name in (part.strip() for part in expression.split(",")):
            if not name:
                continue
            if name not in TIERS:
                raise ConfigError(
                    f"unknown tier {name!r} in {expression!r}. Known: {', '.join(TIERS)}."
                )
            wanted.add(name)
            if name == "default":
                wanted.add("fast")
        if not wanted:
            raise ConfigError(f"empty tier expression {expression!r}")
        return tuple(g for g in self.gates if g.tier in wanted)

    def matching(self, name: str) -> tuple[Gate, ...]:
        """The gates `name` addresses: the exact one, or every shard of it.

        A sharded gate is named `<name>[shard=i/N]`, so the parent name no
        longer exists as a gate. Selecting the parent selects all its shards,
        in declaration order; a name that matches nothing returns empty.
        """
        exact = tuple(g for g in self.gates if g.name == name)
        if exact:
            return exact
        prefix = f"{name}[shard="
        return tuple(g for g in self.gates if g.name.startswith(prefix))

    def by_name(self, name: str) -> Gate:
        found = self.matching(name)
        if not found:
            raise ConfigError(f"no gate named {name!r} in {self.source}")
        return found[0]


#: Not a frozen dataclass. `@dataclass(frozen=True)` on an exception class
#: makes `exc.__traceback__ = ...` raise `FrozenInstanceError`, and that
#: assignment is what pytest, `contextlib`'s re-raise, and `with_traceback()`
#: all do. The failure is not in the tool — it is in every *harness* that
#: touches the exception, and it masks the real error: a `ConfigError` raised
#: inside `pytest.raises` surfaces as `FrozenInstanceError` instead of the
#: message. Reproduced before changing this, with the same assignment the
#: context manager performs.
@dataclass
class ConfigError(Exception):
    """A `ci.toml` the runner cannot use, with the reason stated."""

    reason: str

    def __str__(self) -> str:  # noqa: D105 — the message is the report
        return self.reason


def _suggest(key: str, allowed: frozenset[str] | set[str]) -> str:
    """A `(did you mean 'x'?)` suffix for an unknown key, or `""`.

    The unknown-key error already names every key this build knows; what it
    does not do is connect the typo to the key it was reaching for. Ratcliff/
    Obershelp via the stdlib `difflib` does that deterministically, and the
    cutoff is set so a nonsense key gets no suggestion rather than a wrong
    one — a wrong suggestion is worse than none, because it reads as a claim
    the tool verified something it did not.
    """
    import difflib

    close = difflib.get_close_matches(key, sorted(allowed), n=3, cutoff=0.6)
    if not close:
        return ""
    named = (
        ", ".join(repr(c) for c in close[:1])
        if len(close) == 1
        else ", ".join(repr(c) for c in close)
    )
    return f" (did you mean {named}?)"


def _validate_schema(raw: dict, path: Path) -> None:
    """Refuse a config that uses a key this build does not implement.

    The tool is installed editable and shared by every project, so the moment a
    config outruns the installed build the run succeeds and silently ignores the
    declaration — a `denies` that confines nothing, a `falsify` that proves
    nothing. Reported by *key* rather than by number: a version mismatch says
    only that the two disagree, and the operator needs to know which declaration
    was dropped.

    A key with no entry in `FEATURES` is not caught here — the unknown-key check
    catches it — so a new key is only covered if `schema.FEATURES` is updated
    with it. That is the rule stated at the top of `schema.py`, and it is why
    both live in one commit.
    """
    from .schema import FEATURES, SCHEMA

    declared = raw.get("schema_version", 1)
    if not isinstance(declared, int) or isinstance(declared, bool) or declared < 1:
        raise ConfigError(f"{path}: `schema_version` must be a positive integer, not {declared!r}.")
    if declared > SCHEMA:
        raise ConfigError(
            f"{path}: declares schema_version {declared}, but this build implements "
            f"{SCHEMA}. Update llocal-ci, or lower the declaration to {SCHEMA}."
        )

    def check(keys, where: str, *, min_version: int | None = None) -> None:
        for key in sorted(keys):
            needed = FEATURES.get(key)
            if min_version is not None and key == "include":
                needed = min_version
            if needed is not None and needed > declared:
                raise ConfigError(
                    f"{path}: {where} uses `{key}`, which needs schema_version "
                    f">= {needed} (the config declares {declared}; this build "
                    f"supports {SCHEMA}). A declaration this build cannot honour "
                    "would be dropped without saying so."
                )

    check(raw.keys(), "the config", min_version=18)
    for index, entry in enumerate(raw.get("gates") or []):
        if isinstance(entry, dict):
            check(entry.keys(), f"gates[{index}]")
    for index, entry in enumerate(raw.get("notify") or []):
        if isinstance(entry, dict):
            check(entry.keys(), f"notify[{index}]", min_version=15)


def _read_raw(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"{path} does not exist. A project declares its gates in {CONFIG_NAME}.")
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc


def _merge_raw(base: dict, over: dict) -> dict:
    """Merge included `base` with local `over` (local wins). Deterministic."""
    out = dict(base)
    # scalars/local-wins when present
    for key in ("project", "schema_version", "require_falsification", "scan_dsns", "cache_dir"):
        if key in over:
            out[key] = over[key]
        elif key in base:
            out[key] = base[key]
    # env deep-merge, local wins
    env: dict = {}
    if isinstance(base.get("env"), dict):
        env.update(base["env"])
    if isinstance(over.get("env"), dict):
        env.update(over["env"])
    if env or "env" in base or "env" in over:
        out["env"] = env
    # gates concatenate included then local
    gates = []
    if isinstance(base.get("gates"), list):
        gates.extend(base["gates"])
    if isinstance(over.get("gates"), list):
        gates.extend(over["gates"])
    if gates or "gates" in base or "gates" in over:
        out["gates"] = gates
    # local wins when present; otherwise inherited
    for key in ("notify", "cost", "ratchet", "secrets", "copy_excludes"):
        if key in over:
            out[key] = over[key]
        elif key in base:
            out[key] = base[key]
    # keep any unknown keys from over so validation can report them; also keep base unknowns
    for k, v in base.items():
        if k not in out:
            out[k] = v
    for k, v in over.items():
        if k not in out:
            out[k] = v
    # never carry include into merged view except not needed
    out.pop("include", None)
    return out


def _validate_unknown_top(raw: dict, path: Path) -> None:
    unknown_top = sorted(set(raw) - TOP_KEYS)
    if unknown_top:
        hints = "".join(_suggest(k, TOP_KEYS) for k in unknown_top)
        raise ConfigError(
            f"{path}: unknown key(s) {', '.join(repr(k) for k in unknown_top)}.{hints} Known: "
            f"{', '.join(sorted(TOP_KEYS))}."
        )


def _load_raw_with_includes(path: Path, stack: tuple[Path, ...] = ()) -> dict:
    real = path.resolve()
    if real in stack:
        chain = " -> ".join(str(p) for p in (*stack, real))
        raise ConfigError(f"{path}: include cycle: {chain}")
    raw = _read_raw(path)
    _validate_schema(raw, path)
    _validate_unknown_top(raw, path)
    includes = raw.get("include", [])
    if includes == [] or includes is None:
        merged_base: dict = {}
    else:
        bad = not isinstance(includes, list) or not all(
            isinstance(x, str) and x.strip() for x in includes
        )
        if bad:
            raise ConfigError(f"{path}: `include` must be a list of non-empty strings.")
        merged_base = {}
        for inc in includes:
            inc_path = (path.parent / inc).resolve() if not Path(inc).is_absolute() else Path(inc)
            inc_raw = _load_raw_with_includes(inc_path, (*stack, real))
            merged_base = _merge_raw(merged_base, inc_raw) if merged_base else inc_raw
    merged = _merge_raw(merged_base, raw) if merged_base else dict(raw)
    merged.pop("include", None)
    # `schema_version` is a scalar: `_merge_raw` already applied local-wins.
    # It must NOT be raised to the maximum of the files: a local file that
    # declares 12 while an include declares 18 would then be validated at 18,
    # and every key the local declaration cannot honour would be accepted.
    return merged


def load(path: Path) -> Project:
    """Read and validate a `ci.toml`, or raise `ConfigError`."""
    raw = _load_raw_with_includes(path)
    _validate_schema(raw, path)
    _validate_unknown_top(raw, path)

    project = raw.get("project")
    if not project or not isinstance(project, str):
        raise ConfigError(f'{path} needs a top-level `project = "<name>"` string.')

    env = raw.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        raise ConfigError(f"{path}: [env] must be a table of string values.")

    raw_gates = raw.get("gates")
    if not isinstance(raw_gates, list) or not raw_gates:
        raise ConfigError(f"{path} declares no [[gates]]. A config with no gates runs nothing.")

    gates: list[Gate] = []
    seen: set[str] = set()
    expanded_entries: list[tuple[int, dict]] = []
    for index, entry in enumerate(raw_gates):
        where = f"{path}: gates[{index}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{where} is not a table.")
        name0 = entry.get("name")
        if not isinstance(name0, str) or not name0:
            # let normal validation report below
            expanded_entries.append((index, entry))
            continue
        for e in _expand_matrix(entry, where, name0):
            expanded_entries.append((index, e))

    # Shards: one declared gate becomes N gates, `<name>[shard=i/N]`, each
    # seeing its index and count in the environment so the command can pick its
    # slice (pytest --splits/--group, a script reading the variables). Expanded
    # before validation so every downstream consumer - selection, trust, cache,
    # manifest - sees concrete, uniquely named gates.
    sharded: dict[str, tuple[str, ...]] = {}
    with_shards: list[tuple[int, dict]] = []
    for index, entry in expanded_entries:
        where = f"{path}: gates[{index}]"
        count = entry.get("shards")
        if count is None:
            with_shards.append((index, entry))
            continue
        name = entry.get("name", "?")
        if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 64:
            raise ConfigError(
                f"{where} ({name}): `shards` must be an integer from 2 to 64. One shard is "
                "not a shard, and more than 64 is a fan-out nobody can schedule."
            )
        names = []
        for shard in range(count):
            copy = dict(entry)
            del copy["shards"]
            copy["name"] = f"{name}[shard={shard}/{count}]"
            env = dict(copy.get("env") or {})
            env["LLOCAL_CI_SHARD_INDEX"] = str(shard)
            env["LLOCAL_CI_SHARD_COUNT"] = str(count)
            copy["env"] = env
            names.append(copy["name"])
            with_shards.append((index, copy))
        sharded[name] = tuple(names)
    expanded_entries = with_shards

    # A dependency on a sharded parent is ambiguous: run after which shard?
    # Refused rather than guessed (after all of them would be a barrier this
    # scheduler does not have; after the first would be wrong). The shard names
    # are addressable directly.
    if sharded:
        for _index, entry in expanded_entries:
            for dep in entry.get("depends_on") or []:
                if dep in sharded:
                    raise ConfigError(
                        f"{path} ({entry.get('name')}): depends_on {dep!r}, which is sharded "
                        f"into {len(sharded[dep])} gates. Depend on the shard names directly "
                        f"(e.g. {sharded[dep][0]!r}) so the ordering is explicit."
                    )

    for index, entry in expanded_entries:
        where = f"{path}: gates[{index}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{where} is not a table.")
        # A misspelled key is the same failure as a misspelled `needs`: the
        # declaration reads as applied and is silently dropped, so `denies`
        # typed as `denies_network` gives a gate that looks confined and is not.
        # Refused rather than warned — the whole defect class is a control that
        # reports itself applied.
        unknown_keys = sorted(set(entry) - GATE_KEYS)
        if unknown_keys:
            hints = "".join(_suggest(k, GATE_KEYS) for k in unknown_keys)
            raise ConfigError(
                f"{where} ({entry.get('name', '?')}): unknown key(s) "
                f"{', '.join(repr(k) for k in unknown_keys)}.{hints} Known: "
                f"{', '.join(sorted(GATE_KEYS))}. "
                "A key the runner does not read is a declaration it does not honour."
            )
        name = entry.get("name")
        run = entry.get("run")
        uses = entry.get("uses")
        tier = entry.get("tier", "default")
        if not name or not isinstance(name, str):
            raise ConfigError(f"{where} needs a `name`.")
        if name in seen:
            raise ConfigError(f"{where}: gate name {name!r} is used twice. Names address gates.")
        seen.add(name)
        # A gate carries its own command, or names one the tool ships. It must
        # carry one of them: an empty command is the "wired but not running"
        # defect — the gate would exit 0 having done nothing.
        if not run and not uses:
            raise ConfigError(
                f"{where} ({name}) has neither `run` nor `uses`. A gate with no command "
                "passes forever."
            )
        if run and uses:
            raise ConfigError(f"{where} ({name}): give `run` or `uses`, not both.")
        if run is not None and (not isinstance(run, str) or not run.strip()):
            raise ConfigError(f"{where} ({name}) has an empty `run`.")
        if uses is not None and (not isinstance(uses, str) or not uses.strip()):
            raise ConfigError(f"{where} ({name}) has an empty `uses`.")
        if tier not in TIERS:
            raise ConfigError(f"{where} ({name}): tier {tier!r} is not one of {', '.join(TIERS)}.")
        needs = entry.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(n, str) for n in needs):
            raise ConfigError(f"{where} ({name}): `needs` must be a list of strings.")
        unknown = [n for n in needs if n not in NEEDS]
        if unknown:
            raise ConfigError(
                f"{where} ({name}): unknown needs {unknown}. Known: {', '.join(NEEDS)}. "
                "An unrecognised need would silently disable a capability check."
            )
        denies = entry.get("denies", [])
        if not isinstance(denies, list) or not all(isinstance(n, str) for n in denies):
            raise ConfigError(f"{where} ({name}): `denies` must be a list of strings.")
        unknown_denies = [n for n in denies if n not in DENIES]
        if unknown_denies:
            raise ConfigError(
                f"{where} ({name}): unknown denies {unknown_denies}. Known: "
                f"{', '.join(DENIES)}. A denial the runner cannot enforce would "
                "read as a boundary that is not there."
            )
        quarantine = entry.get("quarantine_until", "")
        if not isinstance(quarantine, str):
            raise ConfigError(f"{where} ({name}): `quarantine_until` must be an ISO date string.")
        if quarantine:
            import datetime

            try:
                datetime.date.fromisoformat(quarantine)
            except ValueError:
                raise ConfigError(
                    f"{where} ({name}): `quarantine_until` is not an ISO date "
                    f"(YYYY-MM-DD): {quarantine!r}. An unparseable expiry would "
                    "quarantine the gate forever, which is a deletion with extra steps."
                ) from None
        retries = entry.get("retries", 0)
        if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
            raise ConfigError(f"{where} ({name}): `retries` must be a non-negative integer.")
        proves = entry.get("proves", "")
        if not isinstance(proves, str):
            raise ConfigError(f"{where} ({name}): `proves` must be a string.")
        gate_env = entry.get("env", {})
        if not isinstance(gate_env, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in gate_env.items()
        ):
            raise ConfigError(f"{where} ({name}): `env` must be a table of string values.")
        timeout = entry.get("timeout")
        if timeout is not None and (not isinstance(timeout, int | float) or timeout <= 0):
            raise ConfigError(
                f"{where} ({name}): `timeout` must be a positive number of seconds. "
                "A zero or negative bound would kill the gate before it could report."
            )
        depends_on = _string_tuple(entry, "depends_on", where, name)
        touches = _string_tuple(entry, "touches", where, name)
        resource = entry.get("resource", "")
        if not isinstance(resource, str):
            raise ConfigError(f"{where} ({name}): `resource` must be a string.")
        exits = _exit_codes(entry, where, name)
        expects = _expects(entry, where, name)
        falsify = entry.get("falsify", {})
        if not isinstance(falsify, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in falsify.items()
        ):
            raise ConfigError(
                f"{where} ({name}): `falsify` must be a table of string values "
                '(e.g. `{ file = "x.py", find = "...", replace = "..." }`).'
            )
        cache_on_observed = entry.get("cache_on_observed", False)
        if not isinstance(cache_on_observed, bool):
            raise ConfigError(f"{where} ({name}): `cache_on_observed` must be true or false.")
        if cache_on_observed and not touches:
            # A key over an observed read set is still a key over *something*,
            # and a gate declaring no inputs at all has no jurisdiction to be
            # cached on. Refused rather than ignored: a key that silently does
            # nothing reads as a cache that is working.
            raise ConfigError(
                f"{where} ({name}): `cache_on_observed` needs `touches`. The "
                "observed set is the *narrower* of the two, and the declaration "
                "is what bounds it; without one the gate would be cached on "
                "whatever it happened to open on its first run."
            )
        requires = _requires(entry, where, name)
        gates.append(
            Gate(
                name=name,
                run=run.strip() if run else "",
                tier=tier,
                proves=proves,
                needs=tuple(needs),
                denies=tuple(denies),
                retries=retries,
                quarantine_until=quarantine,
                uses=uses.strip() if uses else "",
                env=dict(gate_env),
                timeout=float(timeout) if timeout is not None else None,
                depends_on=depends_on,
                touches=touches,
                cache_on_observed=cache_on_observed,
                falsify=dict(falsify),
                resource=resource,
                exits=exits,
                expects=expects,
                requires=requires,
            )
        )

    scan = raw.get("scan_dsns", True)
    if not isinstance(scan, bool):
        raise ConfigError(f"{path}: `scan_dsns` must be true or false.")

    cache_dir = raw.get("cache_dir", "")
    if not isinstance(cache_dir, str):
        raise ConfigError(f"{path}: `cache_dir` must be a string path.")

    # A shipped gate reads its own table out of this file, so declaring one
    # without that table is a gate that cannot start. Refused here rather than
    # at run time, and rather than being allowed to run with defaults the
    # operator never chose: the gate's own error would arrive in a mode they did
    # not select, from a subprocess, after the run had already begun.
    for gate in gates:
        table = GATE_TABLES.get(gate.uses)
        if table is None:
            continue
        if not isinstance(raw.get(table), dict):
            raise ConfigError(
                f"{path} ({gate.name}): `uses = {gate.uses!r}` reads a "
                f"[{table}] table from this file, and there is none. The gate "
                "cannot start without it, and running it unconfigured would "
                "check whatever its defaults happen to be rather than what you "
                "declared."
            )

    require_falsification = raw.get("require_falsification", False)
    if not isinstance(require_falsification, bool):
        raise ConfigError(f"{path}: `require_falsification` must be true or false.")

    notify = _notify(raw.get("notify", []), path, {g.name for g in gates})
    cost_weights = _cost_weights(raw.get("cost", {}), path)
    copy_excludes = _copy_excludes(raw.get("copy_excludes", []), path)

    _validate_dependencies(gates, path)
    return Project(
        project=project,
        gates=tuple(gates),
        env=dict(env),
        source=path,
        scan_dsns=scan,
        notify=notify,
        cost_weights=cost_weights,
        require_falsification=require_falsification,
        copy_excludes=copy_excludes,
        cache_dir=cache_dir,
    )


def _cost_weights(raw: object, path: Path) -> dict[str, float]:
    """Parse `[cost] weights = { db = 4.0 }`.

    Refused rather than defaulted on a bad value: a weight is the only thing
    standing between a duration and a cost, and a typo that silently becomes 1.0
    reorders the whole report.
    """
    if raw in ({}, None):
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: `cost` must be a table.")
    unknown = sorted(set(raw) - {"weights"})
    if unknown:
        raise ConfigError(f"{path}: cost: unknown key(s) {', '.join(unknown)}. Known: weights.")
    weights = raw.get("weights", {})
    if not isinstance(weights, dict):
        raise ConfigError(f"{path}: [cost] weights must be a table of numbers.")
    out: dict[str, float] = {}
    for klass, value in weights.items():
        if klass not in RESOURCE_CLASSES:
            raise ConfigError(
                f"{path}: [cost] weights names unknown resource class {klass!r}. "
                f"Known: {', '.join(RESOURCE_CLASSES)}."
            )
        # `bool` is an `int`, so `db = true` would otherwise be a weight of 1.
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ConfigError(f"{path}: [cost] weights {klass} must be a number, not {value!r}.")
        if value <= 0:
            raise ConfigError(
                f"{path}: [cost] weights {klass} must be positive. A lease priced "
                "at zero is a gate recommended for removal on no evidence."
            )
        out[klass] = float(value)
    return out


def _copy_excludes(raw: object, path: Path) -> tuple[str, ...]:
    """Parse `copy_excludes = ["data", ".uv-cache"]`.

    Names only, no globs and no paths. `shutil.ignore_patterns` matches a
    *basename*, so a value containing a separator would silently match nothing —
    the exclusion would read as declared and copy everything anyway, which is
    the "a filter that excludes nothing reports clean forever" shape. Refused at
    load instead, where the operator can see it.

    An empty string would make `ignore_patterns("")` match nothing for the same
    silent reason, and a `..` or a leading `/` names something outside the tree
    this option is scoped to.
    """
    if raw in ({}, None):
        return ()
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: `copy_excludes` must be a list of directory names.")
    out: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            raise ConfigError(f"{path}: copy_excludes entry {value!r} is not a string.")
        name = value.strip()
        if not name:
            raise ConfigError(
                f"{path}: copy_excludes has an empty entry. An empty pattern "
                "matches nothing, so the exclusion would read as declared and "
                "skip no directory at all."
            )
        if "/" in name or "\\" in name:
            raise ConfigError(
                f"{path}: copy_excludes entry {name!r} contains a path separator. "
                "Each entry is a directory *name*, matched against basenames at "
                "any depth; a path matches nothing and copies everything."
            )
        out.append(name)
    return tuple(out)


def _notify(entries: object, path: Path, gate_names: set[str]) -> tuple:
    """Parse `[[notify]]` entries into `notify.Target` objects.

    The validator refuses a `url` key by name rather than ignoring it. A webhook
    URL is the credential — anyone holding it can post as the integration — and
    an operator who writes one into `ci.toml` has committed a secret to the
    repository. Saying so at load is the only moment it can be said.
    """
    from .notify import EVENTS, KINDS, Target

    if entries in ([], {}):
        return ()
    if not isinstance(entries, list):
        raise ConfigError(f"{path}: `notify` must be an array of tables ([[notify]]).")
    out: list[Target] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"{path}: notify[{index}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{where} is not a table.")
        unknown = sorted(set(entry) - NOTIFY_KEYS)
        if unknown:
            # `url` gets its own sentence: it is the one wrong key an operator
            # will reach for, and "unknown key" does not explain why.
            if "url" in unknown:
                raise ConfigError(
                    f"{where}: `url` is not accepted. A webhook URL is itself the "
                    "credential, and ci.toml is a file in the repository. Put the "
                    "URL in the environment and name the variable with "
                    '`token_env = "SLACK_WEBHOOK"`.'
                )
            hints = "".join(_suggest(k, NOTIFY_KEYS) for k in unknown)
            raise ConfigError(
                f"{where}: unknown key(s) {', '.join(repr(k) for k in unknown)}.{hints} Known: "
                f"{', '.join(sorted(NOTIFY_KEYS))}."
            )
        name = entry.get("name")
        if not name or not isinstance(name, str):
            raise ConfigError(f"{where} needs a `name` string.")
        if name in seen:
            raise ConfigError(f"{where}: duplicate notify name {name!r}.")
        seen.add(name)
        kind = entry.get("kind", "webhook")
        if kind not in KINDS:
            raise ConfigError(
                f"{where} ({name}): unknown kind {kind!r}. Known: {', '.join(KINDS)}."
            )
        token_env = entry.get("token_env")
        if not token_env or not isinstance(token_env, str):
            raise ConfigError(
                f"{where} ({name}): needs `token_env`, the *name* of the environment "
                "variable holding the URL."
            )
        events = entry.get("events", "failure")
        if events not in EVENTS:
            raise ConfigError(
                f"{where} ({name}): unknown events {events!r}. Known: {', '.join(EVENTS)}."
            )
        only = entry.get("gates", [])
        if not isinstance(only, list) or not all(isinstance(g, str) for g in only):
            raise ConfigError(f"{where} ({name}): `gates` must be an array of gate names.")
        missing = [g for g in only if g not in gate_names]
        if missing:
            raise ConfigError(
                f"{where} ({name}): names gate(s) {', '.join(missing)}, which are not "
                "declared. A filter naming a gate that does not exist matches nothing, "
                "so the notification would silently never fire."
            )
        include = entry.get("include", [])
        if not isinstance(include, list) or not all(isinstance(item, str) for item in include):
            raise ConfigError(f"{where} ({name}): `include` must be an array of strings.")
        allowed_include = ("run_dir", "report", "attest", "web")
        unknown_include = [item for item in include if item not in allowed_include]
        if unknown_include:
            raise ConfigError(
                f"{where} ({name}): unknown include {unknown_include}. Known: "
                f"{', '.join(allowed_include)}."
            )
        if len(set(include)) != len(include):
            raise ConfigError(f"{where} ({name}): `include` must not repeat values.")
        out.append(
            Target(
                name=name,
                kind=kind,
                token_env=token_env,
                events=events,
                gates=tuple(only),
                include=tuple(include),
            )
        )
    return tuple(out)


def _string_tuple(entry: dict, key: str, where: str, name: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where} ({name}): `{key}` must be a list of strings.")
    return tuple(value)


def _sub(value: str, vars: dict[str, str]) -> str:
    out = value
    for k, v in vars.items():
        out = out.replace("{" + k + "}", v)
    return out


def _sub_list(values: tuple[str, ...], vars: dict[str, str]) -> tuple[str, ...]:
    return tuple(_sub(v, vars) for v in values)


def _expand_matrix(entry: dict, where: str, name: str) -> list[dict]:
    matrix = entry.get("matrix")
    if matrix is None:
        return [entry]
    if not isinstance(matrix, dict) or not matrix:
        raise ConfigError(f"{where} ({name}): `matrix` must be a non-empty table of lists.")
    keys = sorted(matrix.keys())
    axes: list[list[str]] = []
    for key in keys:
        values = matrix[key]
        if not isinstance(values, list) or not values:
            raise ConfigError(f"{where} ({name}): matrix `{key}` must be a non-empty list.")
        rendered: list[str] = []
        for v in values:
            if isinstance(v, bool) or not isinstance(v, str | int | float):
                raise ConfigError(
                    f"{where} ({name}): matrix `{key}` values must be strings/numbers."
                )
            rendered.append(str(v))
        axes.append(rendered)
    # cartesian product in deterministic value order
    combos: list[dict[str, str]] = [dict()]
    for key, values in zip(keys, axes, strict=True):
        nxt: list[dict[str, str]] = []
        for combo in combos:
            for v in values:
                c = dict(combo)
                c[key] = v
                nxt.append(c)
        combos = nxt
    expanded: list[dict] = []
    for combo in combos:
        e = dict(entry)
        e.pop("matrix", None)
        suffix = ",".join(f"{k}={combo[k]}" for k in keys)
        e["name"] = f"{name}[{suffix}]"
        if isinstance(e.get("run"), str):
            e["run"] = _sub(e["run"], combo)
        if isinstance(e.get("proves"), str):
            e["proves"] = _sub(e["proves"], combo)
        if isinstance(e.get("resource"), str):
            e["resource"] = _sub(e["resource"], combo)
        if isinstance(e.get("touches"), list):
            e["touches"] = [_sub(str(x), combo) for x in e["touches"]]
        if isinstance(e.get("depends_on"), list):
            e["depends_on"] = [_sub(str(x), combo) for x in e["depends_on"]]
        env = e.get("env")
        if isinstance(env, dict):
            e["env"] = {str(k): _sub(str(v), combo) for k, v in env.items()}
        expanded.append(e)
    return expanded


def _requires(entry: dict, where: str, name: str) -> tuple:
    """Parse `requires = [{ repo = "...", gate = "...", sha = "..." }]`.

    Every part is refused rather than defaulted, because a requirement that
    half-applies is the exact failure the feature exists to prevent: a
    cross-repo dependency that reads as verified and is not. The two refusals
    that matter most are the empty `sha` — "gate X passed at some point" is
    satisfied by any manifest at all — and an unknown key, which would drop a
    `signer` and quietly downgrade a pinned key to "any key".
    """
    from .requires import MIN_SHA, REQUIRED_KEYS, Requirement

    value = entry.get("requires", [])
    if not isinstance(value, list):
        raise ConfigError(
            f"{where} ({name}): `requires` must be a list of tables "
            '(e.g. `[{ repo = "../lib", gate = "types", sha = "a1b2c3d" }]`).'
        )
    out = []
    for index, item in enumerate(value):
        at = f"{where} ({name}): requires[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{at} is not a table.")
        unknown = sorted(set(item) - REQUIRED_KEYS)
        if unknown:
            raise ConfigError(
                f"{at}: unknown key(s) {', '.join(unknown)}. Known: "
                f"{', '.join(sorted(REQUIRED_KEYS))}. A key the resolver does not "
                "read is a constraint the requirement does not carry."
            )
        repo = item.get("repo", "")
        gate = item.get("gate", "")
        sha = item.get("sha", "")
        signer = item.get("signer", "")
        for field_name, field_value in (("repo", repo), ("gate", gate), ("sha", sha)):
            if not isinstance(field_value, str) or not field_value.strip():
                raise ConfigError(
                    f"{at} needs a non-empty `{field_name}`. A requirement that "
                    "names no repository, gate or commit cannot be checked."
                )
        if not isinstance(signer, str):
            raise ConfigError(f"{at}: `signer` must be a key fingerprint string.")
        digest = sha.strip().lower()
        if len(digest) < MIN_SHA or any(c not in "0123456789abcdef" for c in digest):
            raise ConfigError(
                f"{at}: `sha` must be at least {MIN_SHA} hexadecimal characters of "
                f"a commit, not {sha!r}. A shorter prefix matches several commits, "
                "and a requirement must name one."
            )
        max_age = item.get("max_age_days")
        if max_age is not None and (
            isinstance(max_age, bool) or not isinstance(max_age, int) or max_age < 0
        ):
            raise ConfigError(f"{at}: `max_age_days` must be a non-negative integer.")
        out.append(
            Requirement(
                repo=repo.strip(),
                gate=gate.strip(),
                sha=digest,
                signer=signer.strip(),
                max_age_days=max_age,
            )
        )
    return tuple(out)


def _exit_codes(entry: dict, where: str, name: str) -> tuple[int, ...]:
    """The exit codes this gate's command may return.

    Refused rather than accepted with a warning, because a contract the tool
    half-honours is worse than none: the operator writes `exits = [0, 1]`
    believing a `2` will be caught, and a build that drops the key silently
    leaves them with the reading they were trying to replace.

    `0` is not required. A gate may declare that it never passes — a probe
    asserting a service is *down*, say — and requiring `0` would make that
    unwritable rather than unusual. What is refused is an empty list, which
    declares a gate that can never succeed and reads as a declaration.
    """
    value = entry.get("exits")
    if value is None:
        return ()
    if not isinstance(value, list) or not value:
        raise ConfigError(
            f"{where} ({name}): `exits` must be a non-empty list of integers "
            "(e.g. `[0, 1]`). An empty list would declare a gate that can "
            "never succeed."
        )
    for code in value:
        # `bool` is an `int` in Python, and `exits = [true]` would silently mean
        # `[1]`. The same trap `retries` guards against, one line away.
        if not isinstance(code, int) or isinstance(code, bool):
            raise ConfigError(f"{where} ({name}): `exits` must contain integers, not {code!r}.")
    if len(set(value)) != len(value):
        raise ConfigError(
            f"{where} ({name}): `exits` repeats a code. A duplicate is not a "
            "contract, it is a typo that reads as one."
        )
    return tuple(value)


def _expects(entry: dict, where: str, name: str) -> dict[str, object]:
    """A machine-checkable expectation, or an empty dict.

    Refused rather than warned about, for the same reason `exits` is: an
    expectation the tool cannot re-derive is one `--recheck` will report as
    still holding, which is a control that reports itself applied and is not.
    Every field a recheck needs is therefore required here — a `status`
    expectation with no `code` has nothing to compare against.
    """
    value = entry.get("expects")
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(
            f"{where} ({name}): `expects` must be a table, e.g. "
            '`{ kind = "status", url = "https://x/pricing/", code = 404, '
            'on = "2026-10-14" }`.'
        )
    kind = value.get("kind")
    if kind not in EXPECTS_KINDS:
        raise ConfigError(
            f"{where} ({name}): `expects.kind` must be one of "
            f"{', '.join(EXPECTS_KINDS)}, not {kind!r}. An expectation the tool "
            "cannot re-derive is one it will report as still holding."
        )
    unknown = sorted(set(value) - _EXPECTS_KEYS[kind])
    if unknown:
        raise ConfigError(
            f"{where} ({name}): unknown `expects` key(s) {', '.join(unknown)} for "
            f"kind {kind!r}. Known: {', '.join(sorted(_EXPECTS_KEYS[kind]))}. "
            "A misspelled key is a field the recheck silently does not read."
        )
    if kind == "status":
        url = value.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ConfigError(
                f"{where} ({name}): `expects.url` must be an http(s) URL, not {url!r}."
            )
        code = value.get("code")
        # `bool` is an `int`, so `code = true` would silently mean 1.
        if not isinstance(code, int) or isinstance(code, bool) or not 100 <= code <= 599:
            raise ConfigError(
                f"{where} ({name}): `expects.code` must be an HTTP status integer, not {code!r}."
            )
        on = value.get("on")
        if not isinstance(on, str):
            raise ConfigError(
                f"{where} ({name}): `expects.on` must be the ISO date the fact was "
                "observed. Without it a mismatch cannot say which side rotted."
            )
        import datetime

        try:
            datetime.date.fromisoformat(on)
        except ValueError:
            raise ConfigError(
                f"{where} ({name}): `expects.on` is not an ISO date (YYYY-MM-DD): {on!r}."
            ) from None
    return dict(value)


def _validate_dependencies(gates: list[Gate], path: Path) -> None:
    """Every `depends_on` must name a gate that exists, and the graph must be
    acyclic.

    Both are checked at load, before any gate runs. An unknown dependency
    silently dropping an ordering constraint, or a cycle discovered by a
    scheduler mid-run, are the two ways a dependency graph fails — and a cycle
    found at run time is a hang, which is indistinguishable from a slow gate.
    """
    known = {g.name for g in gates}
    for gate in gates:
        unknown = [d for d in gate.depends_on if d not in known]
        if unknown:
            raise ConfigError(
                f"{path}: gate {gate.name!r} depends on {unknown}, which "
                f"{'is' if len(unknown) == 1 else 'are'} not declared."
            )
        if gate.name in gate.depends_on:
            raise ConfigError(f"{path}: gate {gate.name!r} depends on itself.")

    remaining = {g.name: set(g.depends_on) for g in gates}
    while remaining:
        ready = {n for n, deps in remaining.items() if not deps}
        if not ready:
            cycle = " -> ".join(sorted(remaining))
            raise ConfigError(
                f"{path}: `depends_on` contains a cycle among {cycle}. "
                "A cycle cannot be scheduled; a scheduler that met one mid-run "
                "would hang, and a hang is indistinguishable from a slow gate."
            )
        for name in ready:
            del remaining[name]
        for deps in remaining.values():
            deps -= ready
