# Writing gates

A gate is one entry in `ci.toml`. It declares what to run, when it can run, and
what evidence it produces.

```toml
[[gates]]
name   = "unit"
run    = "uv run pytest -q tests/unit"
tier   = "fast"
proves = "the unit suite passes"
needs  = ["db"]
touches = ["src/**/*.py", "tests/unit/**/*.py"]
timeout = 600
resource = "db"
retries = 1
exits = [0, 1]
falsify = { file = "tests/test_calc.py", find = "assert add(1, 1) == 3", replace = "assert add(1, 1) == 2" }
```

## Fields

| Field | Meaning |
|---|---|
| `name` | unique; what `--only` addresses |
| `run` or `uses` | a shell command, or a gate this tool (or a plugin) ships |
| `tier` | `fast`, `default`, `e2e`, `a11y`, `live`, `security`, `docker` |
| `proves` | one line, printed in the summary; keep it true |
| `needs` | machine capabilities: `db`, `redis`, `docker`, `network`, `spicedb` (unmet means `SKIP`) |
| `denies` | capabilities to confine: `network`, enforced where the platform has a sandbox |
| `env` | gate environment; a requirement, it overrides ambient values |
| `timeout` | seconds; declared, else derived from history, else the default |
| `depends_on` | prerequisite gate names |
| `touches` | globs of the gate's jurisdiction; drives selection, cache and coverage |
| `resource` | exclusive lease shared with other gates under `--jobs` |
| `retries` | re-runs on failure; a pass after a failure is `FLAKY`, never `PASS` |
| `quarantine_until` | `YYYY-MM-DD`; a bounded deferral that still reports |
| `exits` | allowed exit codes; anything else is a contract breach |
| `expects` | a machine-checkable negative fact that `--recheck` re-derives |
| `cache_on_observed` | key the cache on observed reads (assert the read set is stable) |
| `requires` | cross-repo gate evidence at a pinned commit |
| `matrix` | expand this gate into one gate per combination |
| `falsify` | the mutation that proves this gate can fail |

## Matrix gates

`matrix` is a table of axes. The gate is expanded into one gate per combination,
named `name[k=v,...]` with keys in sorted order and values in declared order.
`{key}` is substituted in `run`, `proves`, `resource`, `touches`, `depends_on`
and `env` values:

```toml
[[gates]]
name   = "tests"
run    = "uv run pytest -q -k {kind}"
tier   = "fast"
touches = ["src/**", "tests/{kind}/**"]
matrix = { kind = ["unit", "integration"] }
```

This declares `tests[kind=unit]` and `tests[kind=integration]`. Expansion is
deterministic, and duplicate generated names are a config error. Trust, cache
and manifests all see the expanded gates.

## Cross-repo requirements

A gate can depend on another repository's recorded gate:

```toml
requires = [{ repo = "../lib", gate = "types", sha = "a1b2c3d", max_age_days = 30 }]
```

`sha` is a commit prefix (at least seven hex characters) and is required:
"passed at some point" is satisfied by any manifest. `signer` requires the
evidence to be signed by that key fingerprint. `max_age_days` makes stale
evidence a `FAIL`, even when the pinned gate passed. An unmet requirement is a
failure, not a skip, and it is checked before the cache.

## Including other configs

Large workspaces split `ci.toml`. A top-level `include` merges files relative to
the including file, recursively, with cycles refused:

```toml
include = ["gates/python.toml", "gates/docs.toml"]
```

Local scalars win over included ones, `env` is deep-merged with local keys
winning, and gates are concatenated (included first, then local). A duplicate
gate name is a config error.

## Practical advice

- **Declare `touches`.** A gate with no jurisdiction is never selected by a
  diff and its inputs are unknown, not empty.
- **Declare `exits` when non-zero is meaningful.** `ruff` exits `2` for a file
  it cannot parse and `pytest` exits `2` for a config error; without the
  declaration both read as ordinary failures.
- **Give each gate a `falsify` mutation.** `require_falsification = true`
  turns an unproven gate into a refusal, and a gate that has never been watched
  failing is equally consistent with one that checks nothing.
- **Use `resource` for anything that cannot share the machine.** Two database
  suites under `--jobs` will otherwise run at once.
- **Keep `proves` honest.** A claim naming types on a formatter is reported by
  `--list --verbose`.

Shipped gates (`uses = "ratchet"`, `uses = "secrets"`, `uses = "test-select"`)
have their own config tables. See [Gate plugins](plugins.md) to ship your own.

## Running only the tests a change can affect

`test-select` reads a coverage database that records which files each test
executed, intersects it with the files changed since a base commit, and runs
only the tests that touched them:

```toml
[[gates]]
name = "tests"
uses = "test-select"
tier = "fast"

[tests_select]
test_command = "uv run pytest -q"
coverage_db  = ".coverage"     # written by: pytest --cov --cov-context=test
base         = "HEAD"         # changed files: git diff --name-only BASE
always       = ["tests/test_cli.py"]  # optional ids that always run
```

It is deliberately conservative. It runs everything when nothing changed,
when a test file changed, when a changed file was executed by no test, or
when a new test may not be in the database. It refuses (exit 2) when there is
no database or no per-test contexts, because selecting from an empty map would
skip every test. A selection that would run nothing is a failure, never a
pass. The recall risk is real: a test can depend on a file it never executed
(a data file read only on one branch), which is why the gate is opt-in and
prints every test it skips.
