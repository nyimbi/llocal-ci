# AGENTS.md: working in this repository

Guidance for agents (Claude/Codex/OpenCode/Pi/custom) and contributors. The
canonical agent loop lives in `llms.txt`; this file is the contributor side of
the same contract: how to build, test, and change this tool without breaking
the properties it exists for.

## Commands

```bash
uv run pytest -q                      # the whole suite
uv run pytest -vxs tests              # one failure, fully explained
uv run ruff check .                   # lint
uv run ruff format --check .          # formatting (line length 100, spaces)
uv run pyright                        # types
uv run llocal-ci --tier fast          # this repo's own gates, inner loop
uv run llocal-ci                      # everything, including the slow tiers
```

The repo dogfoods: `ci.toml` declares this tool's own gates, and several tests
(`test_coverage.py`, `test_register.py`) assert against the real tree: when
you add tests or change counts, the register (`docs/improvements/STATUS.md`)
must be recounted, not incremented.

## Style

- Spaces (ruff-managed), line length 100, Python >= 3.11.
- Stdlib-first: **no new runtime dependencies.** `cryptography` stays optional
  (`sign` extra). A dependency needs a justification in the commit message.
- Dataclasses/frozen models for records; typed errors (`ConfigError`,
  `GuardError`, …) over bare exceptions.
- Error messages name the key, the path, and the fix. A message that cannot
  be acted on is a message that gets ignored.

## Architecture map

| Module | Role |
|--------|------|
| `cli.py` | argparse groups, dispatch order, JSON/`--events` refusal rules, trust boundary |
| `config.py` / `schema.py` | fail-closed config validation; schema-version negotiation |
| `runner.py` | gate execution, `Result`/`Run`, manifest, exit-code contract, redaction |
| `registry.py` | `needs` decisions: probe the machine, skip honestly |
| `cache.py` / `history.py` / `report.py` | input-keyed caching; recorded history; run reports |
| `select.py` / `schedule.py` | diff/tier selection; waves, dependencies, resources |
| `guard.py` / `sandbox.py` | DSN guard; confinement with honest `confined`/unconfined |
| `doctor.py` / `capabilities.py` | preflight findings; the machine-readable build contract |
| `falsify.py` / `mutate.py` / `recheck.py` / `coverage.py` | proofs: can the gate fail, what does it read |

## Invariants (do not break)

1. **Honest evidence.** Never fold `SKIP/CACHED/FLAKY/UNSTABLE/quarantined`
   into `PASS`. Never exit `0` when nothing was verified. `$?` and JSON
   `exit_code` must agree.
2. **Fail-closed config.** Unknown keys and keys newer than the declared
   `schema_version` are errors naming the key. A new `ci.toml` key bumps
   `schema.SCHEMA` and is added to `schema.FEATURES` **in the same commit**,
   with validation in `config.py`.
3. **Trust boundary.** The trust hash covers what executes
   `(name, run, uses, sorted(env), timeout)`. Comment-only changes must not
   force re-ack; command changes must. Read-only modes never need trust.
4. **Guard before cache/execute.** Missing evidence is not clean evidence.
5. **Sandbox honesty.** `confined` only when actually enforced.
6. **Additive compatibility.** Manifest/result JSON fields are additive with
   defaults; old manifests stay readable.
7. **No hidden execution.** Inspection modes (`--list`, `--doctor`,
   `--capabilities`, …) execute no gate commands.

## Schema bump checklist

When adding a `ci.toml` key:

1. `schema.py`: bump `SCHEMA`; add the key to `FEATURES` with the new version.
2. `config.py`: add the key to the right key set (`TOP_KEYS`, `GATE_KEYS`,
   `NOTIFY_KEYS`, …) and validate its shape and value domain.
3. `config.py`: the unknown-key error names the key; a future-key error names
   the key, the required version, the declared version, and what the build
   supports.
4. Tests: a refusal under an older declaration, and a load under the new one.
5. Docs: `README.md`, `llms.txt`.

## Tests

- `tests/test_*.py`, pytest, no mocks where a real fixture will do; the repo's
  own `ci.toml` and `docs/improvements/` are fixtures too.
- A finding the tool reports must have a test that fails if the finding stops
  being reported (and vice versa).
- After adding tests, recount the register figures in
  `docs/improvements/STATUS.md` (`scripts/ci_register.py` checks them).

## The agent loop

```bash
llocal-ci --doctor --json              # preflight: is the config sane?
llocal-ci --tier fast --fail-fast --json   # iterate
llocal-ci --only <gate> --json         # one gate while debugging
```

Branch on the exit code: `0` proceed; `1` fix code (read the failing log);
`2` fix config/proof/invocation; `3` fix environment/selection. Never treat
`SKIP`/`CACHED`/`FLAKY`/`UNSTABLE`/`QUARANTINED` as `PASS`. Use `--no-cache`
only when fresh evidence is required. Do not auto-`--trust` without reviewing
the command changes the trust report names.