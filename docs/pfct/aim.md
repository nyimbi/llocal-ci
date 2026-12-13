# Aim: how this run will be judged

## What the product is

`llocal-ci` runs a project's CI locally from a declarative `ci.toml` and reports
every gate honestly. Its users are developers making a decision several times an
hour ("may I proceed?") and coding agents reading the same evidence as JSON.
The differentiator is not running commands locally - act, Dagger, just, tox and
pre-commit all do that - but that a verdict is recorded, individually named,
and analyzable later.

## How a reviewer starts it and signs in as each user

There is no login and no server-side account. Every actor is a process on the
machine, so "signing in" is choosing an invocation:

- **Developer (interactive):** from a checkout with `ci.toml`:
  `uv run llocal-ci --tier fast`. The terminal is the screen; `--ui` adds a live
  view, `--ui-interactive` lets the reviewer drive it (pause, read a log, cancel).
- **Developer (preflight):** `uv run llocal-ci --doctor`, `--plan`, `--explain`,
  `--list --verbose`. These execute no gate command.
- **Agent / wrapper:** `uv run llocal-ci --json` (one document) or `--events`
  (one JSON object per line), with `--capabilities --json` as the contract.
- **Reviewer of evidence:** open `--report run.html` in a browser, or read the
  JUnit/SARIF/attestation exports (`--junit`, `--sarif`, `--attest`) and
  `--verify` a signed manifest.
- **Browser user:** `--serve` (recorded runs, read-only) or `--serve-live`
  (watch a run), on loopback only.
- **Operator on a shared machine:** the same as a developer, plus
  `CI_PROTECTED_DATABASES` to widen the guard's denylist.

The repository's own gates are the demo data: `uv run llocal-ci` in this
checkout produces a real run with real history.

## Screens and the page census

The product is a CLI with a web view. Pages (each censused for states):
1. Terminal run view (`--ui`, `--ui-interactive`): states running, nearly
   timed out, pass, fail, skip, cached, cancelled; plus the summary.
2. Web run page `/` and `/runs/<id>`: live or recorded; empty, partial, done.
3. Web runs index `/runs`: empty and populated.
4. Web history page `/history`: empty and populated.
5. Web log page `/runs/<id>/log/<gate>`: present, missing, refused.
6. CLI question modes (a "page" per mode in text and JSON): empty history (exit
   3), populated, damaged manifests.
7. Documentation site: static pages, no state.
There are no forms and no authentication: the web view is read-only, which is
the design (loopback is the boundary), so a forms census has nothing to census
and the affordance list below is navigation and view controls only.

## Affordances adopted or rejected (web view and live view)

Adopted (each guarded by a test): follow a run link, open a gate log, switch to
the history page, poll `/api/state`, expand a gate's tail in the interactive
view, cancel a run from the interactive view, pause redraw.
Rejected, with the reason: search/filter in the web view (the page shows one
run; the CLI has `--search` for options), an auth form (no accounts exist),
a "rerun" button (executing from a browser would cross the trust boundary with
no acknowledgement step), a dark-mode toggle (the page follows
`prefers-color-scheme`).

## Architecture

Current state: one CLI process, a file-based evidence store, no database, no
services. The model, the diagrams and the dispositions are in
`architecture-inventory.yaml` and `architecture.html`; the one decomposition
candidate is `cli.py` (`main` is 1746 lines), and the plan carries it.

## What `new` means here

`new` is **market-relative**, not history-relative: it means no surveyed product
offers the capability, not that this product lacked it before. A capability this
tool already ships can be `new` if the landscape shows nobody else offers it.
That claim rests on the archived documentation sample, which is twelve vendor
documents and no independent source; where absence could not be established it
is marked unresolved (F-10, F-11) and the job's evidence is provisional. A
reviewer who finds a competitor offering a capability should relabel the job
`improve` (we do it, do it better) rather than delete it.

## Domains and the floor

Three domains: **execution** (running gates honestly), **evidence** (what a
run records and hands over), **diagnosis** (what the history answers). The
owner's floor is 20 new capabilities per domain; this run's target meets it
(20/20/20), each with a check that has been observed to fail once and pass now.

## What is deliberately not aimed at

- Workflow emulation (act's job) and container orchestration (Dagger's).
- A hosted service, a GUI editor, or accounts.
- Statistical causal inference from a handful of runs: the analysis modes
  report counts and windows, and say what sample they rest on.
