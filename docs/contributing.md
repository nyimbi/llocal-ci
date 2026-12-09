# Contributing

`llocal-ci` is developed in the open at
[github.com/nyimbi/llocal-ci](https://github.com/nyimbi/llocal-ci). Bug reports
with a failing test, doc fixes, new shipped gates and better refusal messages
are all welcome.

## Set up

```bash
git clone https://github.com/nyimbi/llocal-ci
cd llocal-ci
uv tool install --editable .
```

Python 3.11 or newer. The tool is stdlib-first: the only runtime extra is the
optional `cryptography` for signing, and new runtime dependencies need a
justification.

## The loop

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run llocal-ci --tier fast
```

The repo dogfoods itself: `ci.toml` declares the tool's own gates, including
the register check and the canaries, so a full `uv run llocal-ci` is the same
verification the project ships with.

## Invariants

Read `AGENTS.md` in the repository for the full list. The short version:

1. Never fold `SKIP`, `CACHED`, `FLAKY`, `UNSTABLE` or a quarantined result into
   `PASS`, and never exit `0` when nothing was verified.
2. Config is fail-closed: unknown keys and keys newer than the declared schema
   are errors that name the key.
3. The trust hash covers what executes, not comments.
4. The guard runs before the cache or the command.
5. The sandbox says `confined` only when it actually confined.
6. Manifest and result JSON changes are additive.
7. Inspection modes execute no gate commands.

## Adding a config key

Bump `SCHEMA` and add the key to `FEATURES` in `src/llocal_ci/schema.py`, add
validation in `src/llocal_ci/config.py`, add a refusal test under an older
declaration and a load test under the new one, regenerate the schema
(`python scripts/gen_config_schema.py`), and update the docs.

## Adding tests

Tests are real fixtures and real subprocesses; the only things patched are the
environment and the network probes. A finding the tool reports must have a test
that fails if it stops being reported. After adding tests, recount the register
figures in `docs/improvements/STATUS.md`:

```bash
uv run python -m scripts.ci_register
```

## Shipping a gate

See [Gate plugins](plugins.md). A gate is an entry point in the
`llocal_ci.gates` group plus a module that reads the config path it is given.

## Licensing

Contributions are licensed under GPL-3.0-or-later. Contributors are listed in
`CONTRIBUTORS.md`.
