# How it works

The tool is deliberately small: one config, one scheduler, one manifest per
run, and a rule that a result must say what actually happened.

## The shape of a run

1. **Load and validate `ci.toml`.** Unknown keys are refused by name. A key
   newer than the declared `schema_version` is refused by name too, because the
   tool is installed editable and shared, and an older build reading a newer
   config would otherwise silently drop a declaration. Matrix gates are
   expanded and includes merged before validation, so everything downstream
   sees the fully resolved config.
2. **Select gates.** By tier expression, by `--only`, or by change set
   (`--touches`, `--changed`, `--staged`) through each gate's `touches` globs.
   `--affected deps` then adds every gate that transitively depends on the
   selected ones.
3. **Preflight the environment.** `needs` probes decide whether a gate can run
   here; an unmet need is `SKIP`, never a pass. The DSN guard checks every
   exported DSN. Cross-repo `requires` are resolved against recorded manifests.
4. **Check trust.** The config hash covers what executes. An unacknowledged
   change stops the run and names the gates that were added, removed or
   rewritten.
5. **Schedule.** Gates run in declaration order unless `--jobs N` overlaps
   independent ones. `depends_on` orders gates, resource leases serialize the
   ones that cannot share a machine resource, and the scheduler reports waves
   and the critical path.
6. **Execute.** Each gate runs as a shell command from the project root, with
   an allowlisted environment plus declared env. Output goes to a log file and
   the exit status is read directly, never through a pipe.
7. **Record.** One manifest per run under `.ci-runs/<utc>-<tree>/`, with the
   tree hash, per-gate verdicts, timings, reasons and the cache.

## Result states, and why they are kept apart

| State | Meaning |
|---|---|
| `PASS` | ran this time and passed |
| `CACHED` | identical inputs were verified earlier; nothing ran now |
| `FLAKY` | failed, then passed on a retry |
| `UNSTABLE` | disagreed across `--repeat N`; fails the run |
| `SKIP:<reason>` | an unmet `needs` or unavailable capability; never a pass |
| `QUARANTINED` | failing but excused until `quarantine_until`; still reported |

A cancelled gate fails the run. A timeout is reported with its bound and where
the bound came from (declared, default, or derived from history). A gate that
returns a code outside its declared `exits` is a contract breach, which is a
different finding from a gate that inspected the tree and failed.

The rule behind the table: folding any of these into `PASS` is how a suite goes
green for years without checking anything.

## The cache

The cache is content-addressed by what a gate declared: its command, its
environment, and the content of the files its `touches` globs cover. A hit is
reported as `CACHED` and never as `PASS`. `--no-cache` forces fresh runs.

A gate may opt into `cache_on_observed = true`, which keys on the files an
`--observe` trace actually saw it read. That is an assertion about the gate:
it is only safe when the read set is stable across the outcomes the gate can
produce. Without a recorded trace the gate is not cached, and it says so.

`--cache-dir PATH` (or config `cache_dir`) uses a shared content-addressed
store instead of the per-run-directory cache, so several checkouts can reuse
one another's results. Shared hits record `cache_source = "shared"`.

## Trust, the guard and the sandbox

Three separate controls, often confused:

- **Trust** is about *which commands you agreed to run*. `llocal-ci --trust`
  acknowledges the resolved config.
- **The guard** is about *what data a command can reach*. It refuses DSNs that
  point at protected databases, the maintenance database, or nothing at all,
  and it scans tracked source for hardcoded connection strings.
- **The sandbox** is about *what a command can reach at all*. `denies =
  ["network"]` is enforced by a kernel mechanism where one exists (`sandbox-exec`
  on macOS, `bwrap` on Linux), and the tool reports the backend or the reason it
  is unconfined. It never claims confinement it did not apply.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | every selected gate passed, was cached, or was quarantined |
| `1` | a gate failed; the tree is broken |
| `2` | the invocation or config is wrong, or `require_falsification` refused an unproven gate |
| `3` | nothing failed, and nothing was verified |

`3` is not a shade of `1`. It means the machine or the selection could not
measure anything: an all-skipped run, an empty selection, or a mode whose
history has nothing to say.

## Evidence

Everything a run observes is written down. That is what makes the analysis
modes possible: `--health`, `--clusters`, `--coverage`, `--trend`, `--cost`,
`--metrics`, `--blame`, `--replay`. They read recorded runs rather than trusting
the terminal scrollback.

Manifests can be exported as HTML (`--report`), JUnit XML and SARIF
(`--junit`, `--sarif`), or in-toto/DSSE attestations (`--attest`), and signed
with Ed25519 (`--sign`, `--verify`). A signature says the file is intact and
came from that key. It does not say the gates ran or that the tree was the one
you meant, and the verifier prints that limit every time.
