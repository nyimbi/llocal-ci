# Performance: the 100x plan

Status: implemented in tranches. This document is the specification; the
evidence behind it is the deep-research synthesis in
`docs/research/run-time-100x/SYNTHESIS.md` (claims `F-PERF-*` in
`docs/research/findings.yaml`).

## Goal

Cut the wall-clock time of the common llocal-ci run by up to two orders of
magnitude, without ever presenting a verdict the run did not establish.

Measured substrate (2026-12-13, this repository, 8 gates): 135.4 s wall,
134.8 s of gate time, ~0.6 s of runner overhead. The test gate alone is
116.6 s. A repeat run with no change is served from the cache in about a
second.

The research found that the runner is 0.4% of the run, so the goal is met by
eliminating work, not by executing it faster:

1. Reuse results across runs and checkouts (shared cache, on by default).
2. Run only the tests a change can affect (opt-in selection, with its recall
   reported).
3. Split long gates by recorded duration (shards).
4. Keep repeated analysis warm (incremental type checking).
5. Measure every claim with a stated protocol, and never claim a speedup
   without it.

Non-goals: distributed execution across machines, a language rewrite for
speed (the bound is 1.004x), and any optimization that weakens a verdict to
gain time.

## 1. Shared cache by default (implemented)

**Behaviour.** The run uses a shared, content-addressed cache at
`$XDG_CACHE_HOME/llocal-ci` (default `~/.cache/llocal-ci`) unless
`--cache-dir`, config `cache_dir`, or `--local-cache` says otherwise. Precedence:
`--local-cache` > `--cache-dir` > `cache_dir` > the default. This also gives
cross-checkout reuse (the "pre-warm"): two checkouts of the same project share
entries without any copy step, because the store is already shared.

**Safety.** A shared store is only safe if its key names the project. The key
material for a shared entry includes the project name, so two different
projects can never serve each other a verdict, while two checkouts of the same
project (different paths, same content) can. The default directory is created
owner-only (0700): entries carry gate detail text, which for a failing suite can
hold credentials.

**Acceptance criteria** (tests in `tests/test_cache_scope.py` and
`tests/test_cli_cache.py`):
- nothing configured: the default directory is used and is mode 0700;
- `--cache-dir` beats config beats default; `--local-cache` beats all three;
- the same gate and inputs under two project names produce different keys;
- the same project at two roots produces the same key;
- a local-mode key is unchanged by the project name (backward compatible).

## 2. Test-level selection (implemented as the `test-select` shipped gate)

**Behaviour.** A shipped gate, `uses = "test-select"`, reads a coverage
database with per-test contexts (as `coverage run --context=test` writes),
maps each test to the files it executed, intersects with the changed files,
and runs the selected tests through the configured test command. It reports
selected, skipped and the fraction skipped, and refuses (fails) when no
coverage data exists rather than silently running everything or nothing.

**Acceptance criteria:** a changed file selects exactly the tests that executed
it; an unchanged tree selects all tests (no false skips); a missing database is
a refusal with instructions; the report names the skipped tests.

## 3. Shards (implemented as the `shards` gate field; balancing is the command's)

**Behaviour.** A gate field `shards = N` expands one gate into N gates,
`name[shard=i/N]`, each with `LLOCAL_CI_SHARD_INDEX` and `LLOCAL_CI_SHARD_COUNT`
in its environment, so the command can select its slice. Where history has
durations, the shard boundaries are chosen to balance the recorded durations
(longest first); otherwise the split is even. Shards of one gate share an
implicit lease unless the gate declares one, so they run in parallel only when
the operator asked for `--jobs`.

**Acceptance criteria:** expansion is deterministic and duplicate names are a
config error; the env vars are present; with recorded durations the predicted
makespan is no worse than an even split; a gate without `shards` is unchanged.

## 4. Incremental type checking (implemented as the `types-daemon` shipped gate)

**Behaviour.** `uses = "types-daemon"` talks to a persistent type checker over
its daemon protocol (mypy's `dmypy`), starting it on first use and re-checking
only the files that changed since the recorded run. When the daemon is not
available it falls back to the plain command and says so.

**Acceptance criteria:** a cold start and a warm re-check produce the same
findings; a changed file is re-checked; an unavailable daemon falls back with a
message, never a silent pass.

## 5. Measurement protocol (implemented)

**Behaviour.** `scripts/bench.py` runs a command several times and reports
median, MAD, min and max, and compares two commands with a permutation test on
the difference of medians (no distribution assumption, exact for small
samples). Warm and cold are separate modes: `--prepare` runs before each timed
run (cold), without it the run is warm. A speedup claim in this repository must
quote the mode, the sample size and the p-value.

**Acceptance criteria** (tests in `tests/test_bench.py`): the statistics on
fixed samples are exact; a permutation p-value is 1.0 for identical samples and
small for clearly separated ones; the report names the mode and sample size.

## Review rounds

- Round 1 (completeness, correctness, scope): the first draft defaulted the
  shared cache for *every* mode, which would have changed what `--plan` reports
  as a hit before the run. Narrowed: the default applies wherever the cache is
  consulted, and the plan prints the same store the run will use, so they agree.
  Also added the backward-compatibility criterion for local keys.
- Round 2 (quality, safety): added the 0700 requirement and the project scope
  in the key. Without the scope, a machine-wide cache could serve one project's
  verdict to another; without 0700, a cached failure detail is readable by other
  local accounts.

- Round 3 (after the research, before building): the shard balancing promised in
  round 1 cannot be implemented as stated. The tool sets each shard's index and
  count, but the *split* of tests is done by the command (pytest --splits reads
  its own durations file), so mapping shards by recorded duration does not
  change the makespan, which is the slowest group. The plan records this and
  keeps shards as fan-out plus lease semantics, with the balancing delegated to
  the command's splitter. The type-checker daemon is conditional: the types
  gate measured 5.8 s of a 135 s run (4.3%), below the 20% threshold the spec
  sets for doing that work, so the measured decision is not to build it yet.

- Round 4 (revisit of duration-aware shard assignment, 2026-12-18): with N
  shards each running one group, the makespan is `max_i duration_i`; remapping
  shards cannot lower a maximum. The only duration-aware gain left is
  ordering the shards longest-first when `--jobs < N`, which is bounded by
  `(4/3 - 1/(3m))·OPT` for list scheduling, but it would reorder the manifest
  and break the documented declaration-order guarantee. The tool therefore
  exposes index and count, and balance is delegated to the splitter, which is
  the component that owns the split. Recorded as a measured decision, not a
  gap in the implementation.
