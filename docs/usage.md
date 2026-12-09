# Using llocal-ci

The default invocation runs the selected gates. Every other flag answers a
question, and this page is the map. The [full README](https://github.com/nyimbi/llocal-ci#readme)
carries the longer reasoning for each mode.

## Running and selecting

```bash
llocal-ci                      # the default tier: fast + default
llocal-ci --tier fast          # the inner loop
llocal-ci --tier fast,security # comma-separated tiers compose
llocal-ci --only lint --only types   # replaces tier selection entirely
llocal-ci --changed            # gates affected by the worktree diff
llocal-ci --staged             # gates affected by the index diff
llocal-ci --touches HEAD~3     # gates affected by BASE..HEAD
llocal-ci --affected deps      # ...and every gate that depends on them
```

Useful run controls:

| Flag | Effect |
|---|---|
| `--jobs N` | run up to N independent gates concurrently |
| `--fail-fast` | stop starting new gates after the first failure |
| `--no-cache` | ignore cached results |
| `--cache-dir PATH` | shared content-addressed cache (or config `cache_dir`) |
| `--repeat N` | run each gate N times; below 1.0 is `UNSTABLE` |
| `--allow-flaky` | exit 0 when the only non-passes are retry-passed flakies |
| `--watch [--interval S]` | re-run the selection on every settled change |
| `--config PATH`, `--run-dir PATH` | read/write somewhere other than the defaults |

## Inspecting

These execute no gate commands (except `--observe`, `--replay`, `--falsify`
and the prove modes, which say so in their own rows).

| Flag | Question |
|---|---|
| `--list [--verbose]` | what will run, with resolved command, env, guard and confinement |
| `--doctor [--strict]` | will the run work at all: config, globs, proofs, guards, sandbox |
| `--capabilities [--json]` | what this build can do, as one machine-readable contract |
| `--plan [--json]` | the run computed before it runs: waves, probes, timeouts, cache |
| `--explain [--json]` | why each gate has the status it has (recorded), or what a run would do (planned) |
| `--graph json\|dot` | the dependency structure of the selection |
| `--history` | raw counts behind a gate's health score |
| `--health` | which gates are worth their runtime |
| `--trend [--since V]` | regressions since the last green run, N runs, or a run id |
| `--timeouts` | what bound each gate runs under, and where it came from |
| `--cost` | weighted cost per gate, by the lease it holds |
| `--metrics [PATH]` | the same history as Prometheus text |
| `--clusters` | whether a failure is the fortieth of one defect or the first of another |
| `--coverage` | pairs of gates that claim one thing and watch different inputs |
| `--order` | which gates should depend on which, from co-failure |

Question-answering modes accept `--json` and emit one document with `kind` and
an `exit_code` matching the process exit. `--events` is a run-stream flag and is
refused by them.

## Debugging a failure

```bash
llocal-ci --blame               # who last touched the lines the log names
llocal-ci --attribute HEAD~1   # which changed file the gate reacts to
llocal-ci --replay latest      # does the recorded run reproduce
llocal-ci --clusters           # is this a new defect or a returning one
```

## Proving a gate can fail

```bash
llocal-ci --falsify        # run each gate's declared mutation; prove it fails
llocal-ci --mutate         # which defect classes a gate cannot detect
llocal-ci --coverage       # two gates, one claim, divergent inputs
llocal-ci --recheck        # do declared negative facts still hold
llocal-ci --canary         # every command becomes false; every gate must FAIL
llocal-ci --canary-guard   # a protected DSN is planted; the guard must refuse
```

## Output and evidence

```bash
llocal-ci --json                     # the run as one document
llocal-ci --events                   # one JSON object per line, streamed
llocal-ci --report run.html          # self-contained HTML report
llocal-ci --junit junit.xml          # JUnit XML
llocal-ci --sarif results.sarif      # SARIF 2.1.0
llocal-ci --attest provenance.jsonl  # in-toto/DSSE attestation
llocal-ci --sign                    # sign this run's manifest
llocal-ci --verify                  # verify the newest run
llocal-ci --keygen                  # once per machine
llocal-ci --notify                  # post the outcome to declared targets
```

`--json` and `--events` go to stdout, which is why `--ui` draws on stderr.

## Watching

```bash
llocal-ci --ui                 # live view of a running selection
llocal-ci --ui-interactive     # ...and drive it: pause, read a log, cancel
llocal-ci --serve              # browse recorded runs (read-only, loopback)
llocal-ci --serve-live         # watch the gates in a browser, exit with their code
llocal-ci --watch              # rerun on change, in the terminal
```

## Discovering options

```bash
llocal-ci --help
llocal-ci --help-all
llocal-ci --search timeout
```

`--search` matches option names, one-line help and the longer notes, and exits
`2` on no match so a typo does not read as "no such option".
