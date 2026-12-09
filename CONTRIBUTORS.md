# Contributors

llocal-ci is built by the people listed here. Contributions of any size are
welcome: a defect report with a failing test, a doc fix, a new shipped gate, a
better refusal message.

## Maintainers

- Nyimbi Odero ([@nyimbi](https://github.com/nyimbi)) - maintainer

## How to contribute

1. Read `AGENTS.md` (commands, style, architecture map) and `docs/plugins.md`
   if you are adding a gate.
2. Keep the invariants in `AGENTS.md` intact: honest evidence (never fold
   `SKIP`/`CACHED`/`FLAKY`/`UNSTABLE`/quarantined into `PASS`), fail-closed
   config, trust covering what executes, no hidden execution in inspection
   modes, additive JSON compatibility, stdlib-first.
3. Add a test that fails if the behaviour you fixed comes back, and one that
   fails if the finding stops being reported.
4. Run the full loop before opening a PR:

   ```bash
   uv run pytest -q
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   uv run llocal-ci --tier fast
   ```

5. If you added tests, recount the register figures in
   `docs/improvements/STATUS.md` (`uv run python -m scripts.ci_register`).

## Licensing

By contributing you agree that your contribution is licensed under the GNU
General Public License, version 3 or (at your option) any later version
(GPL-3.0-or-later). See `LICENSE`.
