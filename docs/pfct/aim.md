# Aim: how this run will be judged

## Positioning, north star and assumptions

**Positioning:** for developers and coding agents who must decide whether a change may proceed,
against hosted CI and local task runners, `llocal-ci` is the runner whose every verdict is
recorded, individually named, and analyzable later - because a check you cannot watch run is
not a check.

**North star:** jobs per week whose verdict was *used* to make a decision and later held
(`decisions made on recorded evidence that did not have to be re-litigated`). Input metrics:
(a) runs whose manifest was read by a later mode (history/health/trend/requires),
(b) verdicts that were not re-run because the evidence answered,
(c) checks that were observed failing before being trusted (falsification coverage).
Every feature's success metric should move one of these inputs.

**Assumptions, each with how it is tested:**
1. Users value verdict honesty more than extra features. Test: compare adoption of the honesty
   modes against the convenience modes in the run history; if the honesty modes go unused,
   the assumption is wrong and the product should lead with speed.
2. Agents are a real user segment. Test: `--json` usage in manifests and the agent prompts'
   adoption; if no agent ever reads the documents, drop the agent-specific surface.
3. Cross-repo evidence matters in this workspace. Test: count `requires` declarations across
   `~/src/pjs`. Measured 2026-12-13: 14 `ci.toml` at depth 4, zero real `requires` declarations
   (the two grep hits are comments), while 5+ repositories have `.ci-runs`. The feature works
   and nobody uses it: J-EV-07/08 are kept as `improve` until a real user appears, and the
   evidence domain's floor is met from capabilities with actual use.
4. A local run can be trusted as much as a hosted one. Test: the falsification and canary
   coverage of a project's own gates; if nobody requires proofs, honesty is not being bought.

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
candidate is `cli.py` (`main` is 1767 lines), and the plan carries it.

## What `new` means here

`new` is **market-relative**, not history-relative: it means no surveyed product
offers the capability, not that this product lacked it before. A capability this
tool already ships can be `new` if the landscape shows nobody else offers it.
That claim rests on the archived documentation sample, which is 33 documents, every one a vendor or standards document (T1) and none an independent source or a user corpus; where absence could not be established it
is marked unresolved (F-10, F-11) and the job's evidence is provisional. A
reviewer who finds a competitor offering a capability should relabel the job
`improve` (we do it, do it better) rather than delete it.

## Why the domains are cut this way

The domains are the areas a user experiences, not code directories:
**execution** is what happens while gates run, **evidence** is what a run leaves
behind and hands over, **answers** is what the recorded history can tell you
afterwards. Two placements need their reason stated:

- **Trust lives in evidence, not execution.** `trust.json` is not a control that
  runs; it is a record - of which command set the operator acknowledged - and
  the question it answers ("has this config been reviewed?") is asked of the
  record, like a signature. Its enforcement happens in execution, but its
  artifact and its jobs (acknowledge, diff, refuse) are evidence jobs.
- **Pre-run modes (`--doctor`, `--plan`, `--capabilities`) live in answers.**
  They are answers to questions about a run that has not happened yet, produced
  without executing anything. Putting them in execution would make the domain
  "anything before gates run", which is a phase, not an area a user experiences.

## Domains and the floor

Three domains: **execution** (running gates honestly), **evidence** (what a
run records and hands over), **answers** (what the history answers). The
owner's floor is 20 new capabilities per domain. Evidence and answers meet it
(20 each). Execution stands at 15 after five jobs were honestly relabelled
`improve` (lefthook/Nx/Bazel/tox do those jobs too); the plan backfills it by
building capabilities, and until it does the catalog reports 15, not 20.

## What is deliberately not aimed at

- Workflow emulation (act's job) and container orchestration (Dagger's).
- A hosted service, a GUI editor, or accounts.
- Statistical causal inference from a handful of runs: the analysis modes
  report counts and windows, and say what sample they rest on.
