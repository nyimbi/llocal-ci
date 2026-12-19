# llocal-ci

Run a project's CI locally, from a declarative `ci.toml`. No hosted runner, no
billing, no green badge that means nothing.

## Why this exists

Somewhere along the way, CI became something you *check on* rather than
something you *watch*. A pull request waits for a yellow dot, the dot turns
green or red, and everyone involved agrees to believe it. The trouble is that a
hosted runner can stop enforcing anything without saying so. An expired
account, a runner that never starts, a workflow file living in a directory
nobody reads, and the badge is still there, still green, still meaning nothing.
A check you cannot watch run is not a check; it is a rumour with a colour.

This tool was built for a workspace of eighty-odd repositories that depend on
each other and are emphatically *not* a monorepo. The only cross-repo
mechanism was running both by hand and remembering, and remembering is not a
mechanism. So the gates moved to the machine the code is written on, where they
can be watched, timed, killed, and asked awkward questions. It runs the same
gates locally, reports each one honestly, and exits non-zero when one fails.

Why local rather than just GitHub Actions, and how it compares with act, Dagger,
Earthly, just, tox, pre-commit, Bazel and Nx: `docs/why-local.md` (published at
<https://nyimbi.github.io/llocal-ci/why-local/>).

The design has one stubborn belief underneath it: **a result is evidence only
if it says what actually happened.** A cache hit is not a pass. A skip is not a
pass. A gate that passed after failing once is not a pass. A timeout is not a
failure of the code, and a cancelled gate verified nothing at all. The exit
codes, the manifests, and the summaries are all built to keep those apart,
because the opposite, folding everything reassuring into green, is how a suite
ends up passing for years without checking anything.

## For agents, in a hurry

```bash
# install once, editable, shared by every project on the machine
uv tool install --editable ~/src/pjs/llocal-ci

# run the inner loop in a project that has a ci.toml
cd your-project && llocal-ci --tier fast

# ask questions without running anything
llocal-ci --doctor --json    # will this run work at all (preflight)
llocal-ci --plan --json      # what a run would do, before it does it
llocal-ci --json             # the run itself, as one document
```

Exit codes are the contract: `0` verified, `1` a gate failed, `2` the
invocation or config is wrong, `3` nothing failed and nothing was verified.
Never read `SKIP`, `CACHED`, `FLAKY`, `UNSTABLE` or `QUARANTINED` as `PASS`.
`llms.txt` is the condensed guide; `--capabilities --json` is the build's own
machine-readable contract.

## Install

From PyPI, once published:

```bash
uv tool install llocal-ci        # or: pipx install llocal-ci
```

From a checkout:

```bash
uv tool install --editable ~/src/pjs/llocal-ci
```

One copy of the tool, shared by every project on the machine. A project that
vendored its own copy would drift from the others the moment one is fixed.

## Use

```bash
cd ~/src/pjs/wakili
llocal-ci                 # the default tier: fast + full, no browser
llocal-ci --tier fast     # the inner loop
llocal-ci --only ruff-check
llocal-ci --list
```

`--jobs N` runs up to N independent gates concurrently; `--fail-fast` stops
starting later gates after the first failure, letting the wave already in flight
finish. Both are off by default, because sequential is deterministic, its output
is readable, and the resource leases make concurrency *safe* rather than making
it correct by luck. `--no-cache` re-runs every gate, ignoring results cached for
identical inputs. Results are reused across runs and checkouts by default: a
shared content-addressed store at `$XDG_CACHE_HOME/llocal-ci` (or
`~/.cache/llocal-ci`), keyed by the project plus everything verdict-bearing, so
two projects never share a verdict and two checkouts of one project do.
`--cache-dir PATH` (or config `cache_dir`, schema 16) points it elsewhere, and
`--local-cache` keeps the cache inside this run directory instead. Shared hits
report `cache_source="shared"`. The measured reasoning behind these choices,
and what 100x would actually take, is in `docs/performance.md`.

Once gates overlap, the summary adds the critical path, the longest chain by
wall-clock, which is the floor a perfect scheduler could reach, and the
unattributed time, the wall clock minus the union of the gate intervals. Tuning
by "slowest gate" optimises the wrong thing whenever the answer is the schedule
rather than the gate, and three 10s gates are 30s serially and 10s in parallel
with identical per-gate durations. The path is computed over the *observed*
intervals, so a gate that was slow because it queued behind a resource lease is
on it for a reason a duration-only analysis would miss.

`--repeat N` runs each gate N times and reports the fraction that passed.
Anything below 1.0 is `UNSTABLE`, neither a pass nor a failure, and it fails the
run, because a gate whose verdict is a coin flip is not evidence either way.
`--allow-flaky` is the narrower escape: it exits `0` when the only non-passes
are gates that passed on a retry. It does not reach `UNSTABLE`.

`--only <name>` replaces the tier selection entirely, so it runs a gate of any
tier, `--tier fast --only an-a11y-gate` runs the a11y gate. That is the useful
reading for the inner loop, and it is a replacement rather than a filter: the
two flags do not compose, and the gate named is the only gate considered.

Or through a Makefile target, so the project has one entry point:

```make
ci:
	llocal-ci --tier default
```

## Configure

A project declares its gates in `ci.toml` at the repo root. The tool knows
nothing about any project; the declaration is the only place a gate is named.

```toml
project        = "wakili"             # names the protected database
schema_version = 21                   # the keys this config relies on

[env]                                 # exported to every gate
DATABASE_URL = "postgresql+asyncpg://wakili:wakili@localhost:5432/wakili_test"

[[gates]]
name   = "ruff-check"
run    = "uv run ruff check ."
tier   = "fast"
proves = "lint"

[[gates]]
name   = "migration-chain"
run    = "uv run python scripts/ci_migration_chain.py"
tier   = "default"
needs  = ["db"]
proves = "the chain builds from 001 on an empty database"
```

Top-level keys: `project`, `schema_version`, `env`, `gates`, `notify`, `cost`,
`scan_dsns`, `require_falsification`, `copy_excludes`, `cache_dir`, `include`
(config includes, schema 18), plus shipped-gate tables (`ratchet`, `secrets`,
`test-select`'s `tests_select`, `types-daemon`'s `types_daemon`).

Fields: `name` (unique, used by `--only`), `run` **or** `uses`, `tier`, `proves`
(one line, printed in the summary), `needs` (any of `db`, `redis`, `docker`,
`network`, `spicedb`), `denies` (`network`; enforced by a sandbox profile where
the platform has one, and reporting the backend or the reason otherwise, never
a silent no-op), `env`, `timeout`, `depends_on`, `touches`, `resource`,
`retries`, `quarantine_until`, `falsify`, `exits`, `expects`,
`cache_on_observed`, `requires` (`max_age_days` stale => FAIL), `matrix`
(schema 17; deterministic expansion), `shards` (schema 20; fan out into
`name[shard=i/N]` with `LLOCAL_CI_SHARD_INDEX`/`COUNT`).

`env` merges in three layers, weakest first: the allowlisted part of the
operator's environment, then the project's `[env]`, then the gate's own `env`. A
gate's `env` is a *requirement*, "this suite needs this database", so it wins
over ambient state, and a developer with a dev `DATABASE_URL` exported cannot
have a `drop_all`-ing suite run against it. Everything outside the allowlist is
withheld: a gate is an arbitrary shell command from a repository file, and
inheriting the whole environment hands it every credential the operator has
exported.

An unknown key is refused by name, at both levels, rather than silently dropped.
That is the same failure the schema check exists for: a misspelled `scan_dsns`
is a scan that reads as enabled and is not.

`--config <path>` reads a config somewhere other than the repo root, and
`--run-dir <path>` writes logs and manifests somewhere other than `.ci-runs`.
`--schema` prints the schema this build implements and the gates it ships, and
answers before the config is read, the question "what does this build support"
must be answerable on a tree whose config this build refuses.

Matrix gates (`matrix`, schema 17) expand deterministically to concrete gates
(`name[k=v,...]`), so selection, caching, trust, and manifests see the resolved
gates. `shards = N` (schema 20) fans a gate out into `name[shard=i/N]` gates
with `LLOCAL_CI_SHARD_INDEX`/`LLOCAL_CI_SHARD_COUNT` in the environment, for a
long suite that can split itself. Top-level `include` (schema 18) merges config files in order (local wins;
duplicate gate names/cycles fail closed) before validation.

A config states the schema it needs (`schema_version`), and a key introduced
after that version is refused by name rather than silently dropped, the tool is
installed editable and shared, so an old build reading a new config would
otherwise run a `denies` as though the gate were not confined.

`require_falsification = true` (schema 12) turns the `UNPROVEN` report into a
refusal: a run in which any gate has no current proof exits `2`, naming the
gates, rather than printing a line the operator has learned to skip. Off by
default, because a project that has just adopted the tool has no proofs at all
and a check that fails every gate on day one is one that gets turned off on day
one. `--falsify` is the remedy, and it records where the next run reads.

Two bounds on that refusal, both of which cost a defect to find. A gate that
actually **failed** still exits `1`: the tree is broken, `1` sends the operator
to a log that exists, and relabelling it `2` would tell a wrapper reading `2` as
"not a tree failure" to ignore a real one. And the refusal governs the *run*
only, `--falsify` is the remedy, `--canary-guard` tests the guard rather than
the gates, and `--replay`, `--mutate` and `--attribute` each answer a different
question with their own exit code, so demanding a proof inside them would
conflate two findings in exactly the way the first bound avoids.

Tiers, in execution order: `fast`, `default`, `e2e`, `a11y`, `live`,
`security`, `docker`. `default` includes everything in `fast`.

`--tier` takes an expression: comma-separated names compose, so
`--tier fast,security` runs both. `default` expands to `fast,default` wherever
it appears in the expression.

## What a run leaves behind

Everything a run observes is written under `.ci-runs/` (or `--run-dir`), because
the modes above are answers to questions about *recorded* runs rather than about
the tree in front of you. One directory per run, named `<utc-timestamp>-<tree>`,
holding the manifest, the per-gate logs, and the cache.

```
.ci-runs/
  trust.json                     the config hash this operator acknowledged
  falsify.jsonl                  proofs, appended by --falsify
  20261014T180920-583e6db5/
    manifest.json                the gates, the tree hash, the verdicts
    <gate>.log                   each gate's own output, unredacted on disk
    cache/                       results keyed by the inputs a gate declared
```

The modes take a run id, `--run-id latest` is the default, and `latest` means
the newest *readable* run rather than the newest directory. A run directory
whose manifest is damaged is named rather than skipped, because the count in
`--history` is a count of the readable runs and the number alone does not say so.

`.ci-runs/` belongs in `.gitignore`. It is evidence about a machine, not source.

## Every mode

The default invocation runs the selected gates. Every other flag answers a
question, and each has its own section below.

| Flag | Question it answers |
|------|--------------------|
| `--list [--verbose]` | What will run, and in what environment |
| `--doctor [--strict]` | Will the run work at all: config, touches, proofs, guards, sandbox, without running a gate |
| `--capabilities [--json]` | What this build can do, as one machine-readable contract for agents |
| `--explain [--json]` | Why each gate has the status it has (recorded), or what a run would do (planned) |
| `--plan [--json]` | The run computed before it runs: waves, probes, timeouts, cache status |
| `--changed` / `--staged` | Select gates by the worktree or index change set, through the `touches` matcher |
| `--health` | Which gates are worth their runtime |
| `--history` | The raw counts behind a gate's score |
| `--trend [--since VALUE]` | Did pass/fail/flake/duration regress since the last green (or N runs / a run id) |
| `--timeouts` | What bound each gate runs under, and where the number came from |
| `--cost` | What each gate costs, weighted by the lease it holds |
| `--metrics [PATH]` | The same history as a Prometheus time series |
| `--touches BASE` | Which gates this diff can affect, and which are about to fail |
| `--blame` | Who last touched the lines the failing log names |
| `--clusters` | Whether a failure is the fortieth of one defect or the first of another |
| `--coverage` | Which pairs of gates claim one thing and watch different inputs |
| `--order` | Which gates should depend on which, from co-failure |
| `--attribute BASE` | Which changed file this gate is reacting to |
| `--observe` | What the gate actually reads, against what it declared |
| `--replay` | Whether a recorded run reproduces |
| `--mutate` | Which classes of defect a gate cannot detect |
| `--falsify` | Whether each gate can fail at all |
| `--recheck` | Whether a declared negative fact still holds |
| `--report [PATH]` | A recorded run as one self-contained HTML document |
| `--bundle DIR` | A recorded run as a directory of evidence with a README and SHA256SUMS |
| `--expires-after-days N` | Record in the manifest the date after which its claims must not be reused |
| `--attest [PATH]` | The same run as an in-toto/DSSE attestation |
| `--junit [PATH]` / `--sarif [PATH]` | A recorded run as JUnit XML / SARIF 2.1.0 for CI and code-scanning consumers |
| `--graph json\|dot` | The dependency structure of the selection, as JSON or DOT |
| `--watch [--interval S]` | Run now, then re-run the selection on every settled tree change |
| `--keygen`, `--sign`, `--verify` | Whether the evidence is yours and unchanged |
| `--notify` | Tell somebody the long tiers finished |
| `--canary`, `--canary-guard` | Whether the dispatcher and the guard can fail |
| `--ui` | Watch a run that has not ended |
| `--ui-interactive` | …and drive it: pause, read a gate's log, cancel the run |
| `--serve [PORT]` | Browse the recorded runs in a browser (read-only, loopback) |
| `--serve-live [PORT]` | Watch the gates run in a browser, then exit with the run's code |
| `--json`, `--events` | The run as a document rather than a scrollback. Refused (exit 2) by a mode that answers a question and exits, since there is no run to emit |
| `--search TERM`, `--help-all` | Which option does this, and the longer note for it |

The question-answering modes answer in JSON too: `--list`, `--history`,
`--health`, `--coverage`, `--timeouts`, `--cost`, `--clusters`, `--order`,
`--doctor`, `--explain`, `--plan`, and `--capabilities` each accept `--json`
and emit one document carrying `kind` and an `exit_code` that matches the
process exit. `--events` stays a run-stream flag and is refused by all of
them. `docs/schema/output-schemas.md` documents every shape; the config
schema itself is generated from the code constants
(`scripts/gen_config_schema.py` → `docs/schema/ci-config.schema.json`).

Options are grouped in `--help` by what they are for, run, inspect, diagnose,
prove, replay, output, evidence, safety, rather than by declaration order, which
says nothing about what any of them does. `--search` matches the option name,
its one-line help *and* its longer note, so a term you remember from the
reasoning finds the flag even when the flag is spelled differently; it exits `2`
on no match, because a typo reading as "no such option" is the failure the search
exists to prevent. `--help-all` adds the note for each option: the reason it
exists, the rule it enforces, and the failure it was written after.

## Preflight: doctor and capabilities

Two questions come before "run the gates": *will this run work at all*, and
*what can this build do*. `--doctor` answers the first and `--capabilities`
answers the second, and neither executes a gate command.

`--doctor` validates the config, the selection, the touches globs (a glob that
matches nothing means the selector skips the gate for every change), the
falsify proofs (a mutation whose target is missing, whose find-string is not
unique, or whose replace equals its find cannot prove anything), the commands'
path references, the guard's verdict on every DSN, the machine's capabilities
(a gate whose `needs` are down will SKIP), and the sandbox plan. Errors exit
`2`; warnings exit `0` unless `--strict` makes them exit `2` too. `--json`
emits a findings document (`kind`, `exit_code`, `counts`, and one entry per
finding with a stable `code`) for agents and wrappers that branch on findings
rather than reading prose.

```console
$ llocal-ci --doctor --json | jq -r '.findings[].code'
```

`--capabilities` prints the build's own contract: version, config schema,
exit-code vocabulary, result states (with the quarantine caveat), tiers, needs,
denies, shipped gates, feature versions, and the recommended agent loop. It
works before the config is read (a fact about the build, not the project), so
`--capabilities --json` answers on a tree whose config this build refuses.
Every value comes from the constants that own it, so the document cannot drift
from the code.

```console
$ llocal-ci --tier fast --fail-fast --json   # the agent loop's inner step
$ llocal-ci --capabilities --json | jq .agent_commands
```

`--explain` answers the question behind a status. Given a recorded run
(`--run-id`, default latest) it renders one row per gate whose `why` is
derived from the status and reason fields alone (`cached: identical declared
inputs; original run <id>`, `skipped, not passed: <reason>`, with the
quarantine/contract-breach/cancel notes appended), so a wrapper can branch on
`why` instead of re-deriving a mapping from prose. With no recorded runs it
falls back to a *planned* explanation (selection, wave, skip verdict, cache
key, guard, sandbox, trust) and says so on stderr; a named `--run-id` that
does not exist is exit 2.

`--plan` is the same question one step earlier: the run computed before it
runs. Selection with its reason, dependency waves, resolved commands, per-need
probe status, guard and sandbox verdicts, timeout bounds and their sources, and
cache hit/miss against the run directory the run will use, all from the logic
the run itself will call, so the plan cannot drift from the outcome. It
executes nothing, needs no trust acknowledgement, and exits 3 on an empty
selection.

`--changed` and `--staged` select by change set without a base ref: the
worktree (`git diff HEAD` plus untracked files) or the index
(`git diff --cached`), fed through the same `touches` matcher `--touches`
uses. They are mutually exclusive with each other and with `--touches`, and a
tree git cannot answer is exit 2, because an unknown change set is not an empty
one.

`--affected direct|deps` sets how far that change set propagates: `direct`
(the default) runs the gates the diff touches; `deps` adds every gate that
depends on them, transitively, because a gate whose prerequisite moved can
break even when its own inputs did not. Prerequisites of the result are always
included. It applies only to a diff-based selection; `--affected deps` without
`--touches`/`--changed`/`--staged` is exit 2.

`--graph json|dot` exports the selection's dependency structure: nodes carry
tier, resource, `depends_on`, and the scheduler's own wave; edges run
prerequisite → dependent. The critical path is marked only where a recorded
run matches the selection exactly; otherwise every node says so. Read-only.

`--watch` runs the selection now and again on every settled tree change, with
`--interval` setting the poll and debounce window (minimum 0.2s). Each cycle
is an ordinary invocation with your own flags, so trust, guards, selection,
and the manifest are the tool's existing ones. Ctrl-C stops cleanly; a config
change stops the watch at exit 2 for review.

Timeouts record their provenance: every gate result carries `timeout_source`
and `timeout_seconds` (declared, default, or derived from history), and
`--doctor` warns when a gate's own p99 over enough samples implies a bound
above the default with no adaptive policy enabled.

`--doctor` also checks input truth at per-pattern granularity: a touches glob
that matches nothing is named (`touches.glob_empty`), and a path the command
demonstrably runs that no glob covers is reported as `touches.command_ref`, and
the selector would skip the gate for a change to it. An observed-cache gate
carries `cache.observed_hazard`: the opt-in is safe only when the read set is
stable across outcomes, and a trace recorded before a command change may be
stale.

## Gates the tool ships

Declare one with `uses` instead of `run`:

```toml
[[gates]]
name  = "quality-ratchet"
uses  = "ratchet"
tier  = "fast"
proves = "no lint/type regression over the baseline"

[[gates]]
name  = "secrets"
uses  = "secrets"
tier  = "default"
proves = "the secrets scanner flags a planted secret and passes a fixture"
```

- **`ratchet`**, counts may not increase over a baseline JSON file. Checks are
  declared under `[ratchet]`; each runs a command and counts its output
  (`json-array`, `pyright`, `stdout-int`, or `regex:<pattern>`). It only ever
  reads the baseline, so it cannot silently loosen.
- **`secrets`**, runs gitleaks in both directions: a planted secret must be
  flagged, a legitimate fixture must not, and the tree is then scanned for real.
  A scanner that fails everything is as broken as one that fails nothing.
- **`types-daemon`**, keeps the type checker warm between runs: it runs
  `dmypy` when it is on `PATH`, and otherwise runs the plain command and says
  so. A missing daemon is a slower answer, never a skipped check. Configured
  under `[types_daemon]`.
- **`test-select`**, runs only the tests a change can affect, from a coverage
  database with per-test contexts (`pytest --cov --cov-context=test`). It is
  conservative: a changed test file, a changed file no test executed, or a new
  test the database predates runs everything, and a selection that would run
  nothing is a failure. Configured under `[tests_select]`; see
  `docs/gates.md`.

## Is a gate worth its runtime?

`--health` scores each gate on its own history and names the reason for the
number. The finding it exists for: a gate that has passed every one of forty
runs and has never been watched failing is equally consistent with a gate that
checks nothing.

```bash
llocal-ci --health
# gate                      score  verdict      why
# migration-chain              45  suspect      passed all 40 runs it executed and has
#                                                no falsification proof - passing is
#                                                equally consistent with checking nothing
```

`--list --verbose` prints what each gate *will* run, the resolved command, the
declared environment, the guard's verdict, and whether a declared `denies` is
actually enforced on this platform. Four separate defects were only visible in
the resolved form, and finding them by running costs the whole wall clock.

`--order` proposes `depends_on` edges from the history: a gate that has never
failed except in runs where another gate also failed is a gate that may need to
run after it. It prints the counts the proposal rests on, because correlation
over a handful of runs is not causation and a shared third cause reads exactly
the same way. On a run directory with no runs in it, it says so and exits `3`:
"no gate has failed in enough runs" is a claim about a stable project, and it is
not one the history supports.

`--timeouts` shows the bound each gate would run under and where the number came
from. A fixed default is wrong in both directions at once: a gate that takes two
seconds hangs for half an hour before anyone hears about it, and a suite that
legitimately takes forty minutes is killed every run, the state in which a
timeout gets raised to infinity, or the gate deleted, and the bound is lost
entirely. The derived bound is the gate's own **p99 plus headroom**, not its
mean: a timeout exists for the tail, and a bound set on the average fires the
first time the machine is busy.

```bash
llocal-ci --timeouts
# gate                       timeout  source
# integration                  55.5s  derived: p99 37.0s over 14 runs × 1.5 headroom
# lint                         45.0s  declared
# migration-chain              10.0s  derived: p99 3.0s over 14 runs × 1.5 headroom
```

Three sources, and the order is the design. A declared `timeout` wins outright,
it is a statement about the gate that no history overrides. Then a derived bound,
and only where the history supports one: below ten observed runs the p99 *is* the
max, so the bound would be set by whichever run happened to be slowest and would
fire on the next one. Then the default. A derived bound above the default is
never used, because that would loosen the bound the tool already applies from a
history that may simply be a record of past hangs. `--adaptive-timeouts` turns it
on for a run; it is off by default, so two runs of an unchanged tree do the same
thing.

`--touches BASE` selects the gates a diff can affect, and with it the tool
predicts the ones likely to fail before running anything. The rule is a
conditional frequency over the recorded diffs: which gates failed in the runs
where *these* globs moved.

```bash
llocal-ci --touches HEAD
#   LIKELY TO FAIL (1) - from the diff and 7 run(s) of history:
#     - unit: src/** moved in 7 recorded run(s) and this gate failed in 7 of them (100%)
```

A frequency rather than a correlation coefficient, because the sample is a
handful of runs and a coefficient on eight points is a number with a decimal
point pretending to be a measurement. Three conditions keep it from crying
wolf: the glob must have moved in at least five *failed* runs, the failure rate
must exceed half, and a gate declaring no `touches` has no rule at all, its
inputs are unknown, not empty. The denominator counts only runs where the gate
**executed**: a cached result verified an earlier tree, and counting it as a run
where the inputs turned out fine dilutes the rate until no rule survives.

`--history` shows the raw counts the score is computed from. Cached results are
excluded from every rate: a gate cached 400 times and run twice has two samples,
and a "has not failed in 402 runs" suspicion built on cache hits is built on
nothing.

`--blame` maps the lines a failing gate's log names to the commits that last
touched them. A failing gate hands you a path, a line number and a diff; the
question that decides what you do next, who changed this, when, and what did
they say they were doing, takes a `git blame` per line, which nobody runs for
four lines on a gate they did not write.

```bash
llocal-ci --blame
# unit: 1 location(s) named in the log
#   last touched by 1 commit(s), newest first:
#     af941ae5c658  2026-10-14  Demo  add calc
#       tests/test_calc.py:5
```

A line that is **uncommitted** gets its own row rather than a hash, because it
is usually the answer:

```bash
llocal-ci --blame
# unit: 1 location(s) named in the log
#   1 line(s) are UNCOMMITTED - the failure is in work that is not in any commit:
#     tests/test_calc.py:5
```

Only the paths the *log* names are blamed, never the gate's `touches` set: the
log is what the gate reacted to, and a gate declaring twenty files while failing
on one would otherwise produce nineteen blames of noise. A path that does not
resolve at the root is matched against the tracked files by suffix, a gate that
`cd`s into a subdirectory prints paths relative to it, but only when exactly
one file matches; two matches is a `cd` to be fixed, not a coin flip to be
guessed, and it is reported as ambiguous. Paths that match nothing are named
too, because a gate failing in a file that does not exist is a config problem,
which is a different finding from a gate failing in one that does.

`--clusters` groups failures across the history by normalised cause. The per-run
view can say "this gate failed"; it cannot say whether that is the fortieth time
the same defect came back or the first time a new one arrived, and those call for
different responses. Signatures survive what differs between two runs of one
defect, a timestamp, an absolute temp path, a pid, a duration, so a defect that
returns is one row and not forty. It distinguishes an empty history from a clean
one and exits `3` on the first: "no failures in the history" reads as a fact
about the tree, and on a fresh clone there is no history to be a fact about.

```bash
llocal-ci --clusters
# gate                 count  runs  first seen           cause
# integration              4     4  2026-09-02T09:14:11Z FAILED tests/test_orders<n> at <n> (<n>)
# e2e                      1     1  2026-09-23T09:11:22Z ConnectionRefusedError: [Errno 111] Connection refused to p…
#
# 1 cause(s) failed in every run they appeared in. Re-running will not clear
# them: they are chronic, not intermittent.
```

Two numbers, not one. `count` is how many times the cause appeared and `runs` is
how many runs it appeared in, 4 failures across 4 runs is a defect no re-run
clears, and 4 across 20 is one that comes and goes. Only the first is called
chronic, and a cause seen once is never called chronic: 1 failure in 1 run
satisfies "failed in every run it appeared in" vacuously, and the honest reading
of that is "this gate is failing right now". `--only <gate>` scopes the walk.

`--coverage` finds the holes two gates both appear to cover. Every result records
a digest of the content of the files its gate declared it `touches`, so two gates
that claim the same `proves` and whose inputs *never moved together* are two
gates wearing one claim, a defect in the intersection is caught by neither. It
reports the claim it contradicts and the run count the finding rests on, and says
"not enough shared history" rather than "clean" when there is nothing to compare.

```bash
llocal-ci --coverage
# a + b
#   both claim 'frontend types', and their declared inputs moved together in
#   0 of 6 runs - one is watching changes the other never sees
```

Divergent inputs are not a defect: a frontend and a backend gate legitimately
never move together. Read each pair against what its `proves` line claims, and
fix the claim or the `touches` globs.

`--attribute <base>` answers the question the tail does not: *which* of the
changed files this gate is reacting to. It applies subsets of the diff to a
scratch tree checked out at `base`, runs the gate, and halves the set until one
file is left, every probe a real run, and the logs kept.

```bash
llocal-ci --attribute HEAD~1
# unit: failing since 396e9290b376b9f731552f71f663d2375a8641d8
#   fails iff services/billing.py carries the change
#   3 other changed file(s) made no difference:
#     README.md
#     ci.toml
#     services/auth.py
#   6 probe(s), each a real run of the gate
```

Both endpoints are confirmed before anything is narrowed. The empty subset must
pass, which also proves the scratch tree can run the gate at all, so a missing
interpreter is reported as a broken mechanism rather than as a cause, and the
full change must fail. If either does not, the tool refuses and says which,
rather than narrowing a failure that was never in the diff. Exit `2` when
nothing could be attributed: the search ran and established nothing, which a
wrapper reading `$?` needs to tell apart from a successful attribution.

`--probes N` sets the budget (default 8). Every probe is a real run of the gate,
so the budget is a wall-clock decision, and a file past it is reported as *not
searched* rather than as "made no difference", the two are different findings
and only one of them clears the file.

The halving assumes the failure survives every superset of its cause, which is
usually true and not always. When neither half reproduces alone the cause spans
files in both, and the result says so instead of picking one.

### What did the gate actually read?

Every `touches` above is a guess written by hand before anyone watched the gate
run. `--observe` watches it, and reports where the declaration and the
observation disagree.

```bash
llocal-ci --observe
# gate                     method     reads  writes  note
# migration-chain          snapshot       0       1  dtruss wrote no trace to
#                                                    .ci-runs/trace.out: no such file. It
#                                                    failed before running the command, so
#                                                    nothing was observed about it. - fell
#                                                    back to a snapshot
#
# 1 gate(s) were observed by snapshot, which sees writes and cannot see reads. Their
# `reads` column is zero because nothing was measured, not because nothing was read -
# do not read it as an empty input set.
#
# DISCREPANCIES AGAINST `touches`:
#   undeclared-write     migration-chain          .ci-tmp/alembic.ini - written but not
#                                                 declared: two runs of the same tree are
#                                                 not the same run
```

**Two methods, and the report says which.** A syscall trace (`strace` on Linux,
`dtruss` on macOS) sees every `open` the gate and its children make, so it can
answer "what did this read". Where no tracer can attach, macOS `dtruss` needs
privileges `fs_usage` will not grant an ordinary user, the fallback is a
before/after directory snapshot, which sees writes and **cannot see reads at
all**. Those are kept in separate columns because reporting a snapshot's empty
read set as "this gate reads nothing" is a confident wrong answer about a gate
nobody watched.

**The unprivileged half is still worth having.** A gate that writes outside its
declared inputs is a defect regardless of what it reads: it means two runs of the
same tree are not the same run, and the second is contaminated by the first.
That check runs everywhere, today, without a tracer.

**An empty selection exits `3`, and leaves the recorded traces alone.** `--observe`
with `--tier e2e` on a project that has no e2e gates observes nothing, which is
`3`, the same code `--mutate` and `--falsify` return for the same empty
selection, and the same meaning: nothing failed, and nothing was verified. It also
does not rewrite the trace file. `record()` replaces rather than appends, so
writing an empty list would delete the traces a previous `--observe` recorded,
and those are the only thing that lets a `cache_on_observed` gate be cached. The
next ordinary run would then tell you to "Run `--observe` first" when you had.

**The declaration stays the key.** A gate that opens a fixture only on the branch
where a test fails will not have read it on a green run, and a cache keyed on the
observed set would then serve a green result for the tree that fails. So the
observation is *reported* and the declaration keeps keying the cache, unless a
gate opts in:

```toml
[[gates]]
name = "unit"
run = "pytest -q tests/unit"
touches = ["src/**", "docs/**"]
cache_on_observed = true
```

Now that gate's cache key covers the files it was *observed* to read, so a change
to `docs/**`, declared, never opened, is served from the cache instead of
re-running a gate it cannot affect. Opt in per gate, because you are asserting
that this gate's read set is stable across the outcomes it can produce, and only
you can know that. An opted-in gate with no recorded trace is not cached and says
so on stderr; `cache_on_observed` without `touches` is refused at load, since the
declaration is what bounds the observed set and without one the gate would be
cached on whatever it happened to open first.

`--cost` prices each gate on its recorded history. Duration alone is the wrong
number: a two-minute gate holding the `db` lease blocks every other database
gate for those two minutes, while a five-minute gate that holds nothing blocks
nobody. Cost is duration *times* what the gate monopolises while it runs, and
the weight comes from the config rather than from a guess here:

```toml
[cost]
weights = { db = 4.0, docker = 3.0, network = 1.0 }
```

```bash
llocal-ci --cost
# gate                          total  runs   per run   share  resource
# migration-chain             6m40.0s     4   1m40.0s   90.9%  db:wakili_svc
# frontend-types                40.0s     4     10.0s    9.1%  -
#
# 7m20.0s of weighted gate time over 4 recorded run(s); 2m20.0s of it was gate duration.
```

Four rules, each a way a cost report lies:

- **A cached or skipped gate costs nothing.** It did not run, so it consumed no
  time and no lease. Counting its recorded duration makes a gate look expensive
  in proportion to how often it was *avoided*, which inverts the question.
- **Wall-clock, not CPU.** What a local run contends for is the machine, and a
  suite waiting on a database holds the lease as much as one burning CPU.
- **Per-commit as well as per-run.** "What does this gate cost us" is asked about
  a period. A gate costing 30s on every commit and one costing 4 minutes nightly
  are different propositions, and only the frequency distinguishes them.
- **The total is printed beside the shares.** A gate at 12% sounds cheap until
  the number it is 12% *of* is next to it.

A class with no declared weight is 1.0 and is marked `(unweighted)` in the
output, because a report that quietly assumes a database lease is free is a
report that recommends removing the wrong gate. `--cost` runs nothing, it reads
the manifests, so pricing the suite does not cost the suite.

## Can a gate detect this class of defect?

`--falsify` proves a gate responds to *one* mutation a human wrote. That is a
statement about a specific patch, and a gate can be written to fail on exactly
that patch and nothing else. `--mutate` asks the broader question: mutate the
files the gate declares it `touches`, run the gate against each mutant, and
count what it killed.

```bash
llocal-ci --mutate
#    38%  classify: 3/8 mutant(s) killed
#         SURVIVED  a.py:10:12 bool: 'and' -> 'or'
#         SURVIVED  a.py:14:12 compare: '==' -> '!='
```

The operators are `compare`, `bool`, and `return`, classes of defect rather
than arbitrary edits, so the report can say which kind a gate is blind to. A
gate that kills none of them is a gate that checks nothing, whatever its
`proves` line claims. The incident this answers: 24 unreachable endpoints behind
a green suite whose only test asserted the routes were *registered*. "The suite
passes" and "the suite can detect this" are different claims.

Four rules keep the measurement honest, and each is a way the naive version
lies. A mutant that does not parse is killed by the interpreter, not the gate,
so it is discarded and never counted as a kill, counting those is how a score
reaches 100% on a gate that runs `true`. A rewrite that changes nothing is not a
mutation. The jurisdiction is the gate's own `touches`: mutating the whole tree
reports survivors that were never the gate's business, and the operator learns
to read the report as noise. And a campaign that generated no mutant exits `3`,
because "nothing ran" and "everything was killed" must not share an exit code.

A survivor is a question, not a verdict. Mutation testing has always had
*equivalent mutants*, a rewrite that changes the text and not the meaning, and
a survivor is either one of those or a hole in the gate. The file, the line, and
the rewrite are printed so four lines of reading settles which. That is also why
a survivor exits `0`: it is a finding for a human, not a machine.

The budget (`--mutants`, default 12) is chosen to separate "kills everything"
from "kills nothing" rather than to rank two working gates. Selection is
deterministic, files sorted by path, sites by position, so the same tree
scores the same on every machine, and a moving score is not a measurement.

## Facts that rot

Some of the most useful evidence a gate carries is *negative*: a vendor page
that returns 404, an endpoint that is not reachable. Those findings are true
when written and then rot in a particular way, not by becoming false, but by
their status line changing while their substance holds. A 404 that becomes a
redirect to a branded 404 page answers 302, and `curl -L` reports 200, so a
re-checker running the command in the finding concludes the opposite of what
the finding says.

A gate states the fact in a form a machine can re-derive:

```toml
[[gates]]
name    = "vendor-pricing-404"
run     = "curl -fsS -o /dev/null https://vendor.example/pricing/"
expects = { kind = "status", url = "https://vendor.example/pricing/",
            code = 404, on = "2026-10-14" }
```

```bash
llocal-ci --recheck
# HOLDS       vendor-pricing-404: https://vendor.example/pricing/ still answers 404, as recorded on 2026-10-14
# MOVED       vendor-pricing-404: recorded 404 on 2026-10-14; ... answers 302 today (2026-11-02)
# UNREACHABLE vendor-pricing-404: could not reach ... - this is a fact about the machine, not about the finding
```

`--recheck` re-derives the fact from the URL and the code with the standard
library, so it works without `curl` and cannot be talked into a different
answer by whatever the gate's shell does. It does not follow redirects, which
is the behaviour that causes the rot in the first place.

Three verdicts, and the boundaries between them are the point. `HOLDS` is a
fact re-derived. `MOVED` is a fact that no longer holds, reported with both
dates and both codes because the question is which side rotted. `UNREACHABLE`
is a fact about the machine, folding it into `MOVED` makes a laptop without
network look like a rotted register, and folding it into `HOLDS` is the same
lie one level down. The exit codes follow: `1` for a moved fact, `3` when
nothing was re-checked or nothing could be reached.

## Telling somebody the run finished

The long tiers, `e2e`, `live`, `security`, are the ones worth having and the
ones nobody sits through. `--notify` posts the outcome to every declared target
whose events cover it, which is what makes them usable unattended.

```toml
[[notify]]
name      = "team-chat"
kind      = "slack"                 # slack | ntfy | webhook
token_env = "SLACK_WEBHOOK"         # the NAME of the variable, never the URL
events    = "failure"               # failure | always | recovery
gates     = ["migration-chain"]     # optional: whose output to include
include   = ["run_dir", "report"]   # optional: artifact refs (run_dir/report/attest/web)
```

```bash
SLACK_WEBHOOK=https://hooks.slack.com/... llocal-ci --notify
```

Four rules. **A target is a credential**, a webhook URL *is* the credential,
so `url` is refused by name at load and the config names the environment
variable instead; a URL in `ci.toml` is a secret committed to the repository.
**The payload is redacted** through the same `redact_log` the terminal and the
report use, because a chat channel is a shared destination and the widest
audience this tool ever writes to. **A failed notification is not a failed
run**: a webhook that is down never changes the exit code, because an operator
who learns otherwise learns to remove the notifications. And **nothing is sent
unless asked**, `[[notify]]` declares where, `--notify` is the decision to
send.

`failure` is the default event, and the filter on `gates` is checked at load: a
filter naming a gate that does not exist matches nothing, so the notification
would silently never fire. `include` (schema 15) adds artifact refs to the
payload (`run_dir`, plus `report`/`attest`/`web` when those modes are active);
it carries paths/URLs only, never secrets.

## Evidence you can attach to a PR

A terminal summary is for the person who watched the run. `--report` renders a
recorded run as one self-contained HTML document, per-gate results, timings,
and the failing gate's output, with the tree hash and the changed files.

```bash
llocal-ci --report run.html
llocal-ci --run-id 20261014T180920-583e6db5 --report run.html
```

Four rules, each a way a report like this goes wrong. It is **self-contained**:
one file, no stylesheet link, no font, no CDN, no script, a CI artifact is read
years after it was written, which is exactly when a CDN link is dead. It is
**escaped**: a log is arbitrary bytes, and a test that prints `<script>` is a
test that prints a script that would then run in the browser of whoever was
sent the link. It is **redacted**, through the same `redact_log` the terminal
path uses, because a report is the artifact most likely to be pasted into a bug
report. And it is **honest about being a tail**, it says how many lines it is
not showing and where the full log is.

`CACHED`, `FLAKY`, `UNSTABLE` and `QUARANTINED` render as themselves in a third
colour. Folding them into pass or fail would be the summary that stops meaning
anything, in a document that outlives the terminal that printed it.

## A gate that depends on another repository

The workspace this was built for is eighty-odd repositories that depend on each
other and are not a monorepo. The only cross-repo mechanism is running both by
hand and remembering, and remembering is not a mechanism: the other repository's
gate is either run again or assumed, and an assumption reads exactly like a pass.

A gate can require another repository's gate at a pinned commit:

```toml
[[gates]]
name = "integration"
run  = "uv run pytest tests/integration"
requires = [{ repo = "../situ-cloudevents", gate = "types", sha = "a1b2c3d" }]
```

```bash
llocal-ci --list --verbose
```
```
integration  [fast]
  run      uv run pytest tests/integration
  requires
    ok   ../situ-cloudevents:types@a1b2c3d - types passed at a1b2c3d8bd0, unsigned
```

`max_age_days` (optional) makes stale evidence fail closed (`evidence is stale ...`),
even when the pinned gate passed.

The proof is the other repository's recorded run, and **the commit is
required**. "Gate X passed at some point" is satisfied by any manifest at all,
so an unpinned requirement would report cross-repo verification while
performing none. Pinning means the config moves when the other repository does,
which is the honest cost of a contract with an artifact rather than with a name.

**An unmet requirement is a FAIL, not a skip.** `needs` skips because the
machine cannot ask the question; this is the question answered *no*. The gate
could run here, and its verdict would describe a tree whose premise is
unverified, evidence that looks like more than it is. A skip would also be
folded into "verified nothing" and could be excused; a FAIL cannot.

```
  FAIL  integration: unmet requirement - no run of ../situ-cloudevents at
        commit a1b2c3d; it has runs at 6174259b8bd0
```

The check runs **before the cache**, for the same reason the DSN guard does: a
cached PASS is a claim about a previous run, and a requirement that has since
become false must not be answered with a green from when it held.

An unsigned manifest satisfies a requirement and **says so**, refusing
unsigned evidence would make the feature unusable in the case it exists for,
two repositories on one machine where neither operator has minted a key. Name a
`signer` and it becomes a hard requirement: the manifest must carry a signature
from that key fingerprint.

## Evidence somebody else can check

A manifest is a claim: these gates, this tree, these verdicts. Nothing about a
JSON file makes the claim true, and nothing makes it yours, copy it to another
machine and it is a text file someone could have written by hand.

```bash
llocal-ci --keygen                     # once per machine, not per repo
llocal-ci --sign                       # sign this run's manifest
llocal-ci --verify                     # check the newest run
llocal-ci --verify run/manifest.json --public-key alice.pub
```

Ed25519, via the optional `cryptography` extra (`uv tool install --editable
'~/src/pjs/llocal-ci[sign]'`). Not hand-rolled: an implementation written here
would be unaudited arithmetic standing between a manifest and the claim it
makes, and a signature scheme whose correctness rests on the author's
arithmetic is one that verifies whatever it feels like.

Three verdicts, because they are three findings with three next moves:

| Verdict | Exit | What it means |
|---------|------|---------------|
| `SIGNED` | `0` | The document has not changed since that key signed it |
| `INVALID` | `1` | It changed after signing, or a different key signed it |
| `UNSIGNED` | `3` | There is no signature to check |

`UNSIGNED` exits `3`, not `1`, an unconfigured machine is not a tampered one,
and a wrapper that cannot tell them apart will page someone at the wrong time.

**What a signature does not say.** It does not attest that the gates ran, that
they ran on the tree the manifest names, or that the tree is the one you meant.
A tool that signs its own output cannot make its own output true, and the
verifier prints that limit every time rather than documenting it once, a reader
who sees `SIGNED` and stops reading has concluded the gates ran. Without
`--public-key` the check is against the key carried in the manifest, which
answers only whether the file is intact; anyone can generate a key and sign a
lie, and the output says so.

`--attest` exports the same run as an in-toto Statement in a DSSE envelope, for
tooling that already consumes provenance:

```bash
llocal-ci --attest provenance.intoto.jsonl
llocal-ci --run-id 20261014T180920-583e6db5 --attest
```

Two things it deliberately does not do.

**It does not emit a SLSA provenance predicate.** The SLSA predicate is a claim
about how an artifact was *built*, builder identity, build definition,
resolved dependencies, artifact digest. A test suite run is none of those, and a
consumer's SLSA policy would accept a statement whose fields mean something
other than the policy assumes. The predicate type is
`https://llocal-ci.dev/gates/v1`; `slsa-verifier` rejects it on that type, and
that rejection is the correct behaviour rather than a bug to file.

**It does not claim the subject digest is reproducible from a commit.** A gate
run produces no artifact to hash. The subject carries the working-tree digest
`tree_hash` computes, `sha256(HEAD + git status --porcelain)`, truncated, and
the predicate says so, including `reproducibleFromCommit: false`. A consumer
that tried to recompute it from a commit would find a mismatch and conclude
tampering.

Gates that are not evidence, `CACHED`, `SKIP`, `QUARANTINED`, `FLAKY`, are
listed under `notVerified` rather than dropped, so a predicate cannot be read as
"twelve gates verified" for a run where forty did nothing. The envelope is
signed when a key exists and carries an `_unsigned` reason when one does not, so
a consumer's signature policy refuses it for the right reason instead of the
operator having nothing to hand over.

## CI health as a time series

`--history` answers "is this gate healthy" for the moment it is printed. The
failure that matters is the one nobody is looking at, a suite four times slower
over three months, a flake rate that climbed from zero, and both are invisible
in any single run and obvious in a series.

```bash
llocal-ci --metrics                 # Prometheus text format, to stdout
llocal-ci --metrics /var/lib/prom/metrics/llocal-ci.prom
```

The format is Prometheus' text exposition: a plain text contract, no client
library, diffable in a repository, `curl` is enough to check it.

Three rules decide the content. **A cached result is not a run**, a gate cached
four hundred times and run twice has two samples, and
`llocal_ci_gate_runs_total` counts executions. **An absent series is not a
zero**: a gate with no observations emits no `gate_pass_rate` sample rather than
a `0`, because a zero rate and an unmeasured gate are the same number and
opposite findings. That boundary is between a *count* and a *rate*, zero flakes
is the truth about a gate that never flaked and is exported, while a zero rate
is not. And **a gate name is escaped**: a name with a quote in it would
otherwise make Prometheus reject the whole scrape, taking down every other
metric on the host.

Nothing is exported as a pass rate computed here; the counts go out and the rate
is the query's business. A rate computed twice is a rate that drifts.

## Did it really pass, or did it just pass once?

A manifest says what a run observed. It cannot say whether the observation
repeats, and "it passed when I ran it" is the sentence every flaky gate is
built on. `--replay` re-runs a recorded run's gates against the same tree and
compares the verdicts, so non-determinism becomes a measurement.

```bash
llocal-ci --replay latest
# SAME     ruff-check               PASS -> PASS
# DIFFERED migration-chain          PASS -> FAIL - same tree, different verdict
# EXCUSED  db-tests                 CACHED - a claim about an earlier run
```

Three rules, each a way the naive version lies. **The cache is off**, because a
served cache hit would report `SAME` for a gate that never executed, this
tool's own defect class, inside the mode written to detect it. **The tree is
checked first**: replaying against a different tree is a comparison of two runs,
not a replay of one, and reporting "the results differ" there is a finding about
your editing rather than about the gate. `--replay-force` is the
acknowledgement that you want the comparison anyway.

**Nothing comparable is not success.** A record whose gates were all cached or
skipped compared nothing and exits `3`. Each exclusion prints its own reason,
because a gate dropped from a comparison without a line saying why is a gate the
reader will assume was compared. A gate the config no longer declares is `GONE`
and one the record never ran is `ADDED`, the comparison is partial and says so.

Replay executes the recorded commands, so it passes through the trust check like
any other run.

## Watching a run that has not ended

The plain output is transition-driven: a line per gate as it starts and
finishes. That is exactly wrong for the failure it should catch, a gate that
hangs emits `start` and then nothing, so "RUN integration" for eleven minutes
looks identical to "RUN integration" for eleven seconds.

```bash
llocal-ci --ui
```
```
llocal-ci - demo - tier default
  PASS        0.4s  lint
  NEARLY     16.3s  integration               sleep 30
  PENDING     0.0s  types
  1/3 done · 1 pass
```

The view is driven by a **clock**, not only by events: every running gate shows
its elapsed time counting up. A gate that has used most of its own `timeout` is
marked `NEARLY`, *before* the bound, not at it:

```
  NEARLY     16.3s  integration               sleep 30
  ...
  FAIL       20.0s  integration
```

A failed gate carries the last line of its log, so the row says what went wrong
rather than only that something did, and it is the *last* line, which for a
test run is the assertion rather than the banner:

```
  FAIL        0.0s  lint                      FAILED tests/test_x.py::test_y - AssertionError: 1 !=…
  RUNNING     0.0s  types                     sleep 1.0; echo ok
  1/2 done · 1 fail
```

The tail is redacted in the runner before it is emitted, so a view that never
sees a credential cannot put one on the screen.

The mark has to arrive with room left, because the runner kills the process
group the instant the bound elapses. A mark that only appeared at 100% would
share its frame with the kill and warn of nothing; the runner's own post-run
summary makes the same claim about the same gate, at the same fraction, so the
live view and the summary cannot disagree.

Three rules. It **refuses a stream that is not a terminal**: its control codes
are not output, and a run redirected to a file would get a log of cursor
movements instead of a record, which is worse than the plain output and silent
about it. It draws on **stderr**, so `--json` and `--events` on stdout stay
parseable. And the last frame is **erased** before the summary prints, because
the summary is authoritative and per-gate, leaving the transient frame above it
prints every result twice, with a stale elapsed time on the first copy.

### Driving it

```bash
llocal-ci --ui-interactive
```

`q` quits the view, `space` freezes the redraw, `j`/`k` move the selection,
`enter` expands the selected gate's log tail, and `c` cancels the run. Cancel
kills the gate's whole process group, a gate is a shell command, so killing the
shell and leaving the suite it started running would report a cancellation that
did not happen.

The flag is separate from `--ui` because it changes what a gate *sees*. Gates
run in their own session, and a gate that reads the terminal would block there
until something killed it, a live view that can be hung by the gate it is
watching is worse than no view. So interactive mode hands the gates
`/dev/null` on stdin, and a plain `--ui` does not: the run's behaviour must not
depend on how it was displayed. A run stopped this way exits `1` and the summary
says `CANCELLED - stopped from the live view, so nothing was verified`, for the
same reason an empty selection exits `3`: nothing failed, and nothing was
checked.

## The web view

```bash
llocal-ci --serve-live          # run the gates, watch them in a browser
llocal-ci --serve               # browse what was recorded, read-only
```

`--serve-live` prints a URL before the first gate starts and exits with the
run's own code when the last one finishes, a wrapper reading `$?` gets the
verdict, not the server's. `--serve` serves the recorded runs and blocks until
Ctrl-C, which is a clean stop and exits `0`. Both take an optional port;
with none, an ephemeral one is used and printed, because a flag that serves
without saying where is not a flag anyone can use.

The page is one self-contained document, no CDN, no font, no external fetch,
and it polls `/api/state` once a second rather than holding a stream open.
Routes: `/` (the newest run, live if one is in flight), `/runs`, `/runs/<id>`,
`/runs/<id>/log/<gate>`, and `/history`.

There is **no authentication**. The server binds loopback and that is the whole
boundary, so `--serve-host` refuses anything but a loopback address rather than
quietly publishing every gate's log to a network. Three controls sit behind
that, each with a test that shows it can fail: a log path that escapes the run
directory is refused, a `Host` header naming another origin is refused, without
it any page the operator visits can reach a loopback server through their
browser, and every log byte goes through the same redactor the terminal view
uses.

## The guard

Every DSN the runner exports is checked before any command runs. A gate pointed
at a protected database, a production restore on a laptop, a shared staging
box, fails with no DDL issued. The maintenance database `postgres` is refused
unconditionally.

```bash
CI_PROTECTED_DATABASES="wakili,staging" llocal-ci
```

An **empty** DSN is a refusal, not a skip: a gate handed no database measures
nothing, and a check that measures nothing must fail rather than report success.

The guard sees every DSN the runner *exports*. It cannot see one written into
the source, which is the recorded incident: ten test modules hardcoding the
production DSN, two of them seeding it. So before any gate runs, the tree is
scanned for connection strings and the run is refused if one is found. Turn it
off per project with `scan_dsns = false`, but a guard covers the paths that
read the variable, and a hardcoded one is exactly the path that does not.

## Running someone else's commands

A gate's `run` is an arbitrary shell command read from a file in the repository.
Checking out a branch someone else wrote and running `llocal-ci` executes their
commands with your environment, your SSH agent, your credentials, and the
config is the last thing anyone reads, because it looks like configuration.

The environment allowlist, the DSN guard and the log redaction all bound what a
gate can *reach*. None of them covers *which commands you agreed to run*, so the
config is hashed and compared against the hash this operator last acknowledged:

```bash
llocal-ci --trust          # acknowledge the current ci.toml's commands
```

The hash covers what executes: every resolved gate's execution fields (`name`,
`run`, `uses`, `env`, `timeout`, `depends_on`, `touches`, `resource`, `needs`,
`denies`, `retries`, `quarantine_until`, `exits`, `expects`, `cache_on_observed`,
`requires`, `falsify`, `tier`) plus the project-level fields that change a run
(`project`, `scan_dsns`, `require_falsification`, `copy_excludes`,
`cache_dir`) - not the whole file, and computed after matrix expansion and
include merging. A comment edit is not a change to what runs, and
a gate that stops the run for a comment is a gate that gets acknowledged without
being read, which is worse than none because it trains the reflex the gate
exists to interrupt. An unacknowledged change stops the run and prints the gates
that were added, removed or rewritten: "something changed" is not actionable and
"these three commands are new" is.

**A run with no acknowledgement yet is not refused.** Refusing the first run on
a fresh clone would make the tool unusable in the one case where the operator is
obviously reading the file, they just wrote it. The record is written on that
run, so the *next* change is the one that stops.

The check runs before the cache and before any gate. The modes that execute the
project's gates as declared, `--observe`, `--replay`, `--falsify`, pass
through it, because a mode that runs a repository's commands while exempting
itself from the acknowledgement governing them is the trust check's own blind
spot. `--mutate` and `--attribute` are exempt: neither runs the declared gate
set, both mutate or bisect a scratch copy instead. The modes that only read the
run directory are exempt for the plainer reason that they execute nothing.

## What it will not do

- Report a **skip** as a pass. A gate whose `needs` is absent is printed as
  `SKIP:<reason>` and excluded from the pass tally.
- Read a gate's status through a pipe. Each command's output goes to a log file
  and the exit status is read directly, `pytest | tail -5` returns tail's
  status and a red suite reads green.
- Exit 0 having run nothing. A run asked to verify something that verified
  nothing fails.
- Fold a **cache hit** or a **retry** into green. A gate served from the cache is
  `CACHED` and a gate that passed only on a retry is `FLAKY`; neither is a pass.
- Average an **unstable** gate into green. `--repeat N` runs each gate N times
  and reports the fraction that passed; anything below 1.0 is `UNSTABLE`, which
  is neither a pass nor a failure and fails the run. A gate whose verdict is a
  coin flip is not evidence either way, and `--allow-flaky` does not reach it.
- Quarantine a gate silently. `quarantine_until` defers a failing gate to a date,
  and the gate still runs and still reports `QUARANTINED`, a deferral that
  lapses, not a deletion.
- Read a non-zero exit as one event. A gate may declare `exits = [0, 1]`, the
  alphabet it is allowed to return, and a code outside it is reported
  `[CONTRACT]`, a different finding from a gate that looked at the tree and
  found something. `ruff` exits `2` for a file it cannot parse and `pytest`
  exits `2` for a config error; neither is a defect in the code, and without the
  declaration both read as one.
- Print a `proves` line that contradicts its command. `proves` is the contract
  with the reader, so a claim naming types on a command that runs a formatter is
  reported by `--list --verbose` and counted in `--health`. The checker reads
  only what is mechanical, a restated command, a category claimed on one side
  and absent from the other, and stays quiet on a command it does not recognise.

## Exit codes

`$?` is the contract, because a wrapper script reads it and nothing else:

| Code | Meaning | What the operator does |
|------|---------|------------------------|
| `0` | Every selected gate passed, was cached, or was quarantined | Nothing |
| `1` | A gate failed. The tree is broken | Fix the code |
| `2` | The invocation or the config is wrong | Fix the command or `ci.toml` |
| `3` | Nothing failed, and nothing was verified | Fix the machine |

`3` is not a shade of `1`. A gate whose `needs` is unsatisfied under `--only`
reports `SKIP:no postgres`; no gate failed, but none measured anything either,
and the operator's next move is to start a database rather than to edit code.
Collapsing those into one code makes a wrapper treat an unconfigured machine as
a broken branch. An **empty selection** is the same code for the same reason:
`--tier e2e` on a project with no `e2e` gates, or `--touches` on a diff no gate
declares, runs nothing, so nothing failed and nothing was verified. That case
exited `1`, which told a wrapper the tree was broken and sent it looking for a
failure that does not exist.

The document agrees with `$?` in every case. `--json` carries an `exit_code`
field, and it is the code the process actually exits with, including the `2`
that `require_falsification` escalates to, which happens before the document is
written. A wrapper reads `$?` to decide and the document to report; a
disagreement between them is a script taking one action and logging another.

`2` carries one case that is not a typo: with `require_falsification` set, an
unproven gate exits `2`. The tree is fine and no log exists to read, so `1` would
send the operator looking for a failure that is not there; the declaration is the
finding, and `--falsify` is the fix.

The mode commands answer questions about runs and findings rather than about the
tree, so they carry their own version of `3`: nothing could be put to the
question. The rule is a category, **every mode whose answer is a claim about
history**, and `--recheck`, `--mutate`, `--coverage`, `--clusters` and
`--order` are the ones it was first applied to. `--coverage` on a fresh clone
has no history to compare and says so in prose; it exits `3` rather than `0`,
because a wrapper reading `0` would take "no coverage hole" from a run that
never looked. The same reasoning applies to the rest: "no failures in the
history" and "no gate has failed in enough runs" are claims about a healthy
project, and an empty run directory supports neither.

`--history` with a run directory whose manifests are all damaged is the same
case from the other side, and returns `3`: an empty directory genuinely has no
runs, while a directory of unreadable ones has runs nobody can read. The modes
that print a count derived from those manifests, `--history`, `--health`,
`--metrics`, `--cost`, name the ones they could not read, because the count is
a count of the *readable* runs and the number alone does not say so.

A finding still exits `0`, a hole, a survivor, a chronic cause. Those are for a
person to read, like a linter's report, not failures of the tree.

## Canary

A dispatcher you have never watched fail is not evidence it can fail:

```bash
llocal-ci --canary         # every command becomes `false`; every gate must FAIL
llocal-ci --canary-guard   # a protected DSN is planted; the guard must refuse
```

Both are needed and they prove different things. `--canary` runs the guard first
and reports its refusal directly, so it proves the subprocess dispatcher reports
failure and proves nothing about the guard. `--canary-guard` plants a DSN naming
the maintenance database in every gate's *effective* environment, including a
gate that overrides `DATABASE_URL`, which is the path the guard exists for, and
requires the refusal.

## The tool's own gates

`ci.toml` at the repo root is the tool applied to itself, and it is the reason
to trust any of the above: until it existed, nothing in this repo ran the tool,
and three defects in it were invisible, both shipped gates were unreachable
through the loader, `--falsify` proved gates that had detected nothing, and the
tree had never satisfied the lint gates it declared.

```bash
cd ~/src/pjs/llocal-ci
uv run llocal-ci              # all seven gates
uv run llocal-ci --tier fast  # ruff, ruff-format, types
uv run llocal-ci --falsify    # prove each gate can fail (slow: one run per gate)
```

The seven are `ruff`, `ruff-format`, `types`, `tests`, `register`, `secrets` and
`canary`. The last three are worth naming because each checks a claim that
otherwise has no machine behind it:

- **`register`** runs `scripts/ci_register.py`, which extracts every
  `` `module.py` `symbol` `` and every `` `test_file.py::test_name` `` from
  `docs/improvements/STATUS.md`'s table rows, asserts each resolves, and then
  *runs* the cited tests, resolving is not passing, and the register's sentence
  claims the second. It resolves the audit documents' `file.py:line` citations,
  and recomputes every figure in the register's "Is the backlog empty" table
  from the tree, so a count that goes stale fails the gate rather than reading
  as fact. It exits non-zero when it extracts nothing, too.
- **`secrets`** runs the shipped gate, which canaries the scanner in both
  directions before scanning the tracked tree: a planted production-password
  shape must be flagged and a planted test fixture must not be.
- **`canary`** runs `scripts/ci_canary.py`, which proves through the CLI that
  `--canary` exits 1 reporting 2 failures, that `--canary-guard` exits 0 with 2
  refusals, and that `--canary-guard` over an *empty selection* exits 3 rather
  than reporting a clean pass.

The config sets `require_falsification = true`, so a gate whose declared
mutation has not been run fails the run with exit 2 instead of being reported
and forgotten. Every gate declares a `falsify` mutation disjoint from what it
asserts, breaking import order for `ruff`, which asserts line length; retyping
a return annotation for `types`; planting a real-looking credential for
`secrets`, and `--falsify` reports all seven `PROVEN`.

## Tests

```bash
cd ~/src/pjs/llocal-ci && uv run pytest -q     # the whole suite
uv run pyright                                  # types
```

The suite is in `tests/`, one file per module. Gates are real subprocesses
against a `tmp_path` repo, the only things patched are the environment
(`monkeypatch.setenv`) and the two probes that would otherwise need the network,
`registry._tcp` and `shutil.which`. That is deliberate: every defect this tool
has had was a control that reported clean, and a test that stubs the control
cannot see one.

`--json` and `--events` are the machine-readable pair: the first is one document
for the run, the second one JSON object per line as gates start and finish, so a
wrapper can stream it. Both go to stdout, which is why `--ui` draws on stderr.
Both are refused with exit `2` by any mode that answers a question and returns
before a run exists, `--health`, `--list`, `--history`, `--cost`, `--report`,
`--verify` and the rest. Those modes accepted the flag and printed the same text
with and without it, so a wrapper parsing stdout as JSON got a table and
reported success.

The tool canary-tests itself, `scripts/ci_canary.py`, run by `ci.toml`'s
`canary` gate, does exactly the two invocations above and asserts their exit
codes. Anything built on this tool should do the same: exit `0` from a check you
have never watched fail is not evidence the check runs.

## Docs

`docs/improvements/` carries the defect register, the feature register, and
`STATUS.md`, every entry with the test and commit that discharges it. Every
"where" cell names a construct rather than a line number, because a line number
in a register rots silently the first time the file is edited.
`docs/plugins.md` is the contract for shipping a gate of your own, and
`docs/schema/` holds the generated config schema and the output document shapes.

## License

GNU General Public License, version 3 or later (GPL-3.0-or-later). See
`LICENSE`. The people who have contributed are listed in `CONTRIBUTORS.md`.
