# Plan: performance 100x tranches

Derived from `docs/performance.md` (the specification). One tranche per
shippable improvement; each leaves the tool working, with tests first.

## Tranche 1 - shared cache by default, and a measurement protocol

**Files.** `src/llocal_ci/cli.py` (`_cache_store`, `--local-cache` arg and note),
`src/llocal_ci/cache.py` (`key`/`lookup`/`store` gain `scope`), `src/llocal_ci/runner.py`
(pass the project scope to the cache), `src/llocal_ci/plan.py` (same store as the
run), `scripts/bench.py`, `tests/test_cache_scope.py`, `tests/test_bench.py`,
`tests/test_cli_cache.py`.

**APIs.**
- `cache.key(root, gate, reads=None, env=None, *, full=False, scope="")`, and
  the same keyword on `lookup`/`store`. `scope` is appended to the key material
  only when non-empty, so local keys are byte-identical to today's.
- `cli._cache_store(args, project, config_path) -> Path | None`: `None` when
  `--local-cache`; else `--cache-dir`, else `cache_dir`, else the default user
  directory; relative paths resolve against the config's directory.
- `scripts/bench.py --repeat N [--prepare CMD] -- CMD` and
  `--compare "CMD A" "CMD B"`.

**Tests.** Each acceptance criterion in the spec becomes one test, plus: the
default directory is not created by merely asking for it in a read-only mode
(no hidden side effects), and a shared hit records `cache_source="shared"`.

**Rollback.** Delete the default in `_cache_store` (one expression); the flag
and the scope parameter stay harmless.

## Tranche 2 - duration-aware shards

**Files.** `src/llocal_ci/config.py` (`shards` in `GATE_KEYS`, expansion after
matrix), `src/llocal_ci/schema.py` (feature `shards`, bump), `src/llocal_ci/runner.py`
(env additions), `docs/schema/ci-config.schema.json`, `tests/test_config.py`,
`tests/test_runner.py`.

**APIs.** `shards = N` (int >= 2) on a gate. Expansion produces
`<name>[shard=i/N]` with `LLOCAL_CI_SHARD_INDEX` (0-based) and
`LLOCAL_CI_SHARD_COUNT`. Balancing reads `history.suggested_timeouts` only when
`--run-dir` history exists at expansion time; the loader has no history, so the
balanced split is computed in `runner` at run time from the recorded durations,
and the config-level expansion is an even split that the runner may rebalance.
To keep one source of truth, the expansion itself lives in `runner` where the
history is available, and `config` only validates `shards`.

**Tests.** N shards expand to N gates with the right env; a gate with recorded
durations of 10/1/1 over 3 shards puts the long one alone; duplicate names are
refused; schema gating under an older declaration.

**Rollback.** Ignore `shards` (it would be a dropped declaration, so the
feature key must be removed from `FEATURES` in the same commit).

## Tranche 3 - `test-select` shipped gate

**Files.** `src/llocal_ci/gates/test_select.py`, `pyproject.toml` entry point,
`src/llocal_ci/config.py` (`GATE_TABLES` entry `tests_select`), `schema.py`
(feature), `tests/test_gates_test_select.py`, docs.

**APIs.** `[tests_select]` table: `coverage_db`, `test_command`, `base`. The gate
reads the coverage SQLite database (`context` and `file`/`line_bits` tables),
maps contexts to files, intersects with `git diff --name-only <base>`, and runs
`<test_command> <selected node ids>`. Missing database or no contexts: refuse
(exit 2). Report selected/skipped counts.

**Tests.** A synthetic coverage database fixture (sqlite) with two tests over
two files; a changed file selects one; no change selects both; a missing DB is
a refusal; an unreadable DB is a refusal.

**Rollback.** Remove the entry point; the gate module is inert without it.

## Tranche 4 - `types-daemon` shipped gate

**Files.** `src/llocal_ci/gates/types_daemon.py`, entry point, `[types_daemon]`
table, tests.

**APIs.** `[types_daemon]` table: `command` (the fallback), `daemon_args`. It
runs `dmypy run -- <files>` when `dmypy` is on PATH, else the plain command, and
says which. It never reports a pass it did not get from an exit status.

**Tests.** Fallback path (no dmypy) runs the command and reports it; a fake
dmypy script returning 0/1 is reported as-is; a missing command is a config
error.

## Plan review rounds

- Round 1 (correctness, coverage): the shard expansion was first planned in
  `config`, but balancing needs history, which the loader does not have. Moved
  to the runner, with config only validating.
- Round 2 (robustness, security, performance): the shared cache default was
  given a project scope and 0700 because a machine-wide store is a
  cross-project and cross-account surface; the bench protocol was given a
  no-distribution assumption test so a claimed speedup is not a t-test on noise.
