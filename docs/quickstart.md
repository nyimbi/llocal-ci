# Quick start

Five minutes from nothing to a real gate.

## 1. Install

```bash
uv tool install --editable ~/src/pjs/llocal-ci
```

Full options (signing, pip, other platforms) are in [Installation](installation.md).

## 2. Write a minimal `ci.toml`

At the root of a project:

```toml
project = "myproj"
schema_version = 18

[[gates]]
name = "lint"
run  = "uv run ruff check ."
tier = "fast"
proves = "the tree lints"
touches = ["src/**/*.py", "tests/**/*.py"]

[[gates]]
name = "tests"
run  = "uv run pytest -q"
tier = "fast"
proves = "the suite passes"
touches = ["src/**/*.py", "tests/**/*.py"]
timeout = 600
```

`touches` is the gate's jurisdiction: the files whose change should re-run it,
and what the cache keys on. `timeout` is a bound in seconds; without one the tool
uses its default or a bound derived from history.

## 3. Preflight

```bash
llocal-ci --doctor
```

This runs nothing. It checks config keys, globs that match nothing, falsify
proofs, command path references, guard verdicts, capability probes and the
sandbox plan. Errors exit `2`; warnings exit `0` unless `--strict`.

## 4. Run

```bash
llocal-ci --tier fast
```

```
  PASS  lint (0.4s)
  PASS  tests (12.1s)

============================================================
  2 passed, 0 failed, 0 skipped
============================================================
```

Run it again with nothing changed and the gates are `CACHED` rather than
`PASS`, because they did not run this time. That distinction is the point.

## 5. Read the exit code

| Code | Meaning | Your next move |
|---|---|---|
| `0` | something was verified | continue |
| `1` | a gate failed | read the failing log |
| `2` | the invocation or config is wrong | fix the command or `ci.toml` |
| `3` | nothing failed, nothing was verified | fix the machine or the selection |

Never treat `3` as success: an all-skipped run and an empty selection both land
there, and neither verified anything.

## 6. Iterate

```bash
llocal-ci --only lint          # one gate, whatever its tier
llocal-ci --changed            # only gates affected by the worktree diff
llocal-ci --plan --json        # what a run would do, without running it
llocal-ci --watch              # re-run on every settled change
```

Next: [How it works](how-it-works.md) for the design, or
[Using llocal-ci](usage.md) for every mode.
