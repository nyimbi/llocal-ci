# Catalog: what llocal-ci does, job by job

For people, not agents. Generated from `target.yaml` and `invariants.yaml` in the same commit
as the target (2026-12-13), so it cannot list a job the run does not have. 60 jobs,
72 checks. Every check is a real test of this repository, has been observed failing
once, and passes now (probe ledger: 77 invariants, all passing).


The owner's floor is **20 new capabilities per domain**; this target has 20 in each of
execution, evidence and diagnosis. `new` is market-relative (see `aim.md`): no surveyed
product offers it, checked against the archived documentation sample, and marked provisional
where absence could not be established.


## Jobs table

| id | domain | actor | job | trigger | done | status today | screens and affordances | check | priority |
|---|---|---|---|---|---|---|---|---|---|

| J-EX-01 | execution | developer | never be lied to by the cache: a hit is CACHED, keyed on everything verdict-bearing | an unchanged gate is selected again | a hit is reported CACHED (not PASS), a gate with unknown inputs is never cached, the key covers effective env, confinement, exits and observed reads, and the DSN guard runs before any lookup | works | CLI modes of `execution`; `--json` document | C-EX-01, C-EX-02, C-EX-15, C-EX-16, C-EX-17 | P0, P1, P2 |

| J-EX-03 | execution | developer | stop a hung gate without leaving its grandchildren running | a gate exceeds its timeout | the whole process group is killed and the result reports a timeout with its bound | works | CLI modes of `execution`; `--json` document | C-EX-03 | P0 |

| J-EX-04 | execution | developer | stop a run from the live view and know that nothing was verified | the operator cancels from --ui-interactive | the gate's process group is killed and the result is CANCELLED, which fails the run | works | CLI modes of `execution`; `--json` document | C-EX-04 | P1 |

| J-EX-05 | execution | developer | know which timeout bound applied and where it came from | a gate has a declared timeout, a history, or neither | each result records timeout_source and timeout_seconds (declared, default or derived) | works | CLI modes of `execution`; `--json` document | C-EX-05 | P2 |

| J-EX-06 | execution | developer running --jobs | schedule gates around shared machine resources without over-serialising | two gates declare the same resource | gates sharing a lease never overlap, gates with distinct leases may run together, deterministically | works | CLI modes of `execution`; `--json` document | C-EX-06, C-EX-18 | P1, P2 |

| J-EX-07 | execution | developer | see a gate that disagrees with itself instead of a coin-flip green | --repeat N runs each gate N times | the stability fraction is reported, and below 1.0 the gate is UNSTABLE and the run fails | works | CLI modes of `execution`; `--json` document | C-EX-07 | P1 |

| J-EX-08 | execution | developer | defer a known-failing gate with an expiry instead of deleting it | a gate fails while quarantine_until is in the future | it still runs and still reports QUARANTINED, and stops being excused after the date | works | CLI modes of `execution`; `--json` document | C-EX-08 | P2 |

| J-EX-09 | execution | developer | tell a gate that failed from a gate that returned a code it said it never would | a gate declares exits = [0, 1] and exits 2 | the result is a CONTRACT breach, a different finding from a tree failure | works | CLI modes of `execution`; `--json` document | C-EX-09 | P1 |

| J-EX-10 | execution | developer | watch a tree and re-run the selection only once a change settles | files change while --watch is running | two consecutive scans agree, then the run repeats; a config change stops the watch at exit 2 | works | CLI modes of `execution`; `--json` document | C-EX-10 | P2 |

| J-EX-11 | execution | developer | refuse to run a gate against a database that is not a scratch one | any DSN is exported to a gate's environment | protected names, the maintenance database, an empty DSN and a DSN naming no database are refused before any command runs | works | CLI modes of `execution`; `--json` document | C-EX-11 | P0 |

| J-EX-12 | execution | developer | know when a declared confinement was actually applied | a gate declares denies = ["network"] | the run reports the sandbox backend that confined it, or why it did not | works | CLI modes of `execution`; `--json` document | C-EX-12 | P1 |

| J-EV-01 | evidence | developer handing a run to a reviewer | hand over a run record that says what was verified, what was not, and where a reused verdict came from | a run finishes | a manifest records the tree the run verified, every gate's status, and where a reused verdict came from | works | CLI modes of `evidence`; `--json` document | C-EV-01, C-EV-19 | P1, P2 |

| J-EV-02 | evidence | consumer of a run record | read a manifest written by an older build without breaking | the tool is upgraded and reads an old run directory | older manifests stay readable, because new fields are additive with defaults | works | CLI modes of `evidence`; `--json` document | C-EV-02 | P2 |

| J-EV-03 | evidence | code-scanning consumer | get a failing run in a format my tooling already understands | --junit or --sarif is asked for | JUnit maps CACHED/FLAKY through properties and SARIF is 2.1.0 with rule ids and no invented locations | works | CLI modes of `evidence`; `--json` document | C-EV-03 | P1 |

| J-EV-04 | evidence | developer attaching evidence to a PR | read a recorded run as one self-contained page | --report is asked for | one HTML file with no external fetch, escaped and redacted, honest about being a tail | works | CLI modes of `evidence`; `--json` document | C-EV-04 | P1 |

| J-EV-05 | evidence | supply-chain consumer | export a run as a typed attestation that cannot be mistaken for a build provenance | --attest is asked for | a DSSE envelope carries a Statement whose subject is the tree digest and whose predicate lists verified and notVerified gates | works | CLI modes of `evidence`; `--json` document | C-EV-05, C-EV-14 | P1, P2 |

| J-EV-06 | evidence | developer | know whether a manifest is mine and unchanged, independent of its formatting | --sign or --verify | SIGNED (0), INVALID (1) or UNSIGNED (3), each with its own meaning | works | CLI modes of `evidence`; `--json` document | C-EV-06, C-EV-16 | P1, P2 |

| J-EV-07 | evidence | developer in an interdependent workspace | make a gate depend on another repository's gate at a commit, with provenance labelled | a gate declares requires | the requirement resolves against that repository's recorded manifests, pinned by commit prefix, or fails the run | works | CLI modes of `evidence`; `--json` document | C-EV-07, C-EV-17 | P1, P2 |

| J-EV-08 | evidence | developer | refuse stale cross-repository evidence | a requirement sets max_age_days | evidence older than the bound, or with no readable timestamp, fails with the age and the bound | works | CLI modes of `evidence`; `--json` document | C-EV-08 | P1 |

| J-EV-09 | evidence | developer | know exactly which commands a config will execute before I agree to them | a config changed since it was acknowledged | the run stops and names the gates added, removed or rewritten | works | CLI modes of `evidence`; `--json` document | C-EV-09 | P0 |

| J-EV-10 | evidence | developer | not have a corrupt trust record silently excuse an unreviewed command | trust.json exists but cannot be parsed | the run refuses, because "no record" and "record destroyed" must not share an answer | works | CLI modes of `evidence`; `--json` document | C-EV-10 | P0 |

| J-EV-11 | evidence | developer on a chat channel | be told a long run finished, with links, and have a broken webhook never fail the run | --notify after a run | the declared targets receive a redacted payload with paths/URLs only, never secrets | works | CLI modes of `evidence`; `--json` document | C-EV-11, C-EV-18 | P2 |

| J-EV-12 | evidence | operator | keep gate logs from being committed or read by another local account | a run directory is created | it carries its own ignore rule, and a tracked run dir is warned about | works | CLI modes of `evidence`; `--json` document | C-EV-12 | P2 |

| J-DX-01 | diagnosis | developer | know which gate is worth its runtime | --health | each gate has a score and the reason for it, including "passes but was never shown to fail" | works | CLI modes of `diagnosis`; `--json` document | C-DX-01 | P1 |

| J-DX-02 | diagnosis | developer | tell whether a failure is one returning defect or forty different ones | --clusters over history | failures are grouped by normalized signature, with count and run count per cause | works | CLI modes of `diagnosis`; `--json` document | C-DX-02 | P2 |

| J-DX-03 | diagnosis | developer | find two gates that claim the same thing but watch different inputs | --coverage | pairs with one `proves` and never-co-moving inputs are reported with the run count | works | CLI modes of `diagnosis`; `--json` document | C-DX-03 | P2 |

| J-DX-04 | diagnosis | developer | know whether the suite got worse since it was last green, and never mistake no history for a clean trend | --trend | two windows (since last green, N runs, or a run id) compared for new failures, flake rises and p95 slowdowns | works | CLI modes of `diagnosis`; `--json` document | C-DX-04, C-DX-13 | P1 |

| J-DX-05 | diagnosis | developer | know who last touched the lines a failure names | --blame | each path:line in the failing log maps to commits, newest first, and uncommitted lines get their own row | works | CLI modes of `diagnosis`; `--json` document | C-DX-05 | P2 |

| J-DX-06 | diagnosis | developer | know which changed file a failure is actually reacting to | --attribute BASE | a bisection over subsets of the diff, every probe a real run, names the file or refuses | works | CLI modes of `diagnosis`; `--json` document | C-DX-06 | P2 |

| J-DX-07 | diagnosis | developer | know what a gate costs, not just how long it takes | --cost | each gate is priced by duration times the lease it holds, cached and skipped runs priced at zero | works | CLI modes of `diagnosis`; `--json` document | C-DX-07 | P2 |

| J-DX-08 | diagnosis | operator with a dashboard | scrape the history as metrics | --metrics | Prometheus text with escaped names and no absent series exported as zero | works | CLI modes of `diagnosis`; `--json` document | C-DX-08 | P2 |

| J-DX-09 | diagnosis | developer | know whether a recorded run reproduces | --replay | the same tree's gates re-run with the cache off, verdicts compared, exclusions named | works | CLI modes of `diagnosis`; `--json` document | C-DX-09 | P1 |

| J-DX-10 | diagnosis | developer before a run | know whether a run will work before paying for it, with warnings I can choose to make fatal | --doctor | findings with stable codes for config, touches, proofs, guards, capabilities and sandbox, executing no gate | works | CLI modes of `diagnosis`; `--json` document | C-DX-10, C-DX-19 | P1, P2 |

| J-DX-11 | diagnosis | developer | see what a run would do before it does it | --plan | selection, waves, resolved commands, probes, guard/sandbox verdicts, timeout sources and cache status, executing nothing | works | CLI modes of `diagnosis`; `--json` document | C-DX-11 | P1 |

| J-DX-12 | diagnosis | developer or agent | understand why a gate has the status it has | --explain | a deterministic why per gate from recorded fields (or a planned explanation when nothing is recorded) | works | CLI modes of `diagnosis`; `--json` document | C-DX-12 | P2 |

| J-EX-13 | execution | developer | not waste wall clock starting gates after a failure | --fail-fast and a gate fails | later waves are not started, and the summary names what did not run | works | CLI modes of `execution`; `--json` document | C-EX-13 | P1 |

| J-EX-14 | execution | developer or wrapper | tell a run where nothing verified from one where the tree is broken | a selection runs no gate, or every gate skips | the exit is 3 in both the shell and the JSON document | works | CLI modes of `execution`; `--json` document | C-EX-14 | P1 |

| J-EX-19 | execution | developer | have gate env be a requirement while ambient env is allowlisted | a gate runs with the operator's environment around it | only allowlisted variables are inherited, and the gate's own env wins | works | CLI modes of `execution`; `--json` document | C-EX-19 | P1 |

| J-EX-20 | execution | developer | have two gates with colliding log names keep distinct logs | gate names sanitise to the same filename | each log is disambiguated with a digest | works | CLI modes of `execution`; `--json` document | C-EX-20 | P2 |

| J-EV-13 | evidence | supply-chain consumer | know what the attested subject digest means | --attest | the subject names the tree digest and the predicate says it is not reproducible from a commit | works | CLI modes of `evidence`; `--json` document | C-EV-13 | P2 |

| J-EV-15 | evidence | supply-chain consumer | have the DSSE envelope be byte-exact | --attest | PAE counts bytes, not characters, and matches the spec | works | CLI modes of `evidence`; `--json` document | C-EV-15 | P2 |

| J-EV-20 | evidence | auditor | see an excused failure and its expiry in the record | a quarantined gate fails | the manifest records the quarantine date beside the failure | works | CLI modes of `evidence`; `--json` document | C-EV-20 | P2 |

| J-DX-14 | diagnosis | developer | have graph output be diffable | --graph dot twice over the same config | byte-identical output, with quotes escaped | works | CLI modes of `diagnosis`; `--json` document | C-DX-14 | P2 |

| J-DX-15 | diagnosis | agent | ask what the build can do with no config at all | --capabilities on a tree whose config is refused | the document answers, because it is a fact about the build | works | CLI modes of `diagnosis`; `--json` document | C-DX-15 | P1 |

| J-DX-16 | diagnosis | developer | not be told a mutant was killed by the interpreter | --mutate on a gate | a mutant that does not parse is discarded, never counted as a kill | works | CLI modes of `diagnosis`; `--json` document | C-DX-16 | P2 |

| J-DX-17 | diagnosis | developer | know whether a negative fact still holds | --recheck | HOLDS, MOVED and UNREACHABLE are reported apart, with exit codes for each | works | CLI modes of `diagnosis`; `--json` document | C-DX-17 | P2 |

| J-DX-18 | diagnosis | developer | see the counts a dependency proposal rests on | --order | the co-failure counts are printed beside each proposed edge | works | CLI modes of `diagnosis`; `--json` document | C-DX-18 | P2 |

| J-DX-20 | diagnosis | wrapper | never get prose where I asked for a document | --json with a question mode | one document with kind and exit_code, and --events is refused | works | CLI modes of `diagnosis`; `--json` document | C-DX-20 | P1 |

| J-EX-21 | execution | developer | select gates by the worktree or index change set without a base ref | --changed or --staged | the worktree change set selects exactly the gates it touches, through the same matcher as --touches | works | CLI modes of `execution`; `--json` document | C-EX-21 | P1 |

| J-EX-22 | execution | developer | propagate a change to every gate that depends on what it touched | --affected deps with a diff-based selection | the transitive dependents run too, and prerequisites are always included | works | CLI modes of `execution`; `--json` document | C-EX-22 | P1 |

| J-EX-23 | execution | developer | force a fresh run when I doubt the inputs | --no-cache | every selected gate executes; nothing is served from the cache | works | CLI modes of `execution`; `--json` document | C-EX-23 | P2 |

| J-EX-24 | execution | developer | run exactly one gate whatever its tier | --only NAME | the named gate runs and the tier selection is replaced, not filtered | works | CLI modes of `execution`; `--json` document | C-EX-24 | P2 |

| J-EX-25 | execution | developer | compose tiers in one expression | --tier fast,security | both tiers run, once each, and default expands to fast+default | works | CLI modes of `execution`; `--json` document | C-EX-25 | P2 |

| J-EV-21 | evidence | developer before committing | prove the secrets scanner works in both directions before trusting it | the shipped `secrets` gate runs | a planted secret is flagged, a legitimate fixture is not, and only then is the tree scanned | works | CLI modes of `evidence`; `--json` document | C-EV-21 | P1 |

| J-EV-22 | evidence | developer | hold a count from rising over a recorded baseline | the shipped `ratchet` gate runs | a count above the baseline fails, equal or lower passes, and an unmeasured check never reads as zero | works | CLI modes of `evidence`; `--json` document | C-EV-22 | P2 |

| J-EV-23 | evidence | developer | browse recorded runs in a browser without letting it execute anything | --serve | the recorded runs are served on loopback, read-only, and the gates are not run | works | CLI modes of `evidence`; `--json` document | C-EV-23 | P1 |

| J-EV-24 | evidence | gate author | ship a gate as a plugin without forking the tool | a package declares the llocal_ci.gates entry point | uses = "name" resolves to a module command carrying the config path the CLI loaded | works | CLI modes of `evidence`; `--json` document | C-EV-24 | P2 |

| J-EV-25 | evidence | developer | not over-trust a signature checked against the key inside the same file | --verify without --public-key | the output says it proves only that the file is intact, because anyone can sign a lie | works | CLI modes of `evidence`; `--json` document | C-EV-25 | P2 |

| J-DX-21 | diagnosis | developer | know that a gate has actually been shown able to fail before trusting its green | --falsify, or a run with require_falsification = true | each gate runs its declared mutation and is PROVEN or UNPROVEN, and an unproven gate exits 2 when required | works | CLI modes of `diagnosis`; `--json` document | C-DX-21 | P1 |

| J-DX-22 | diagnosis | developer | know the dispatcher and the guard can actually report failure | --canary or --canary-guard | every command becomes false and every gate must FAIL; a planted protected DSN must be refused | works | CLI modes of `diagnosis`; `--json` document | C-DX-22 | P1 |


## Features, by domain


### execution: running gates honestly on this machine

Non-goals of this domain: does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.


#### J-EX-01 - never be lied to by the cache: a hit is CACHED, keyed on everything verdict-bearing

- **What it lets you do:** never be lied to by the cache: a hit is CACHED, keyed on everything verdict-bearing.

- **Trigger and done:** an unchanged gate is selected again; done when a hit is reported CACHED (not PASS), a gate with unknown inputs is never cached, the key covers effective env, confinement, exits and observed reads, and the DSN guard runs before any lookup.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** Dagger - content-addressed incremental execution; a changed input re-runs the affected operations (archived: `docs/research/sources/S06-dagger.md`).

- **Edge over it:** the key covers the effective environment and input contents, not the gate's declaration.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_cache`; the commands are:
  - `C-EX-01` (P1, coverage): a gate served from the cache is reported CACHED and does not run again
    `uv run pytest -q tests/test_cache.py::test_a_cached_gate_does_not_run_again`
  - `C-EX-02` (P1, coverage): a gate that declares no touches is never cached, because its inputs are unknown
    `uv run pytest -q tests/test_cache.py::test_a_gate_with_no_declared_inputs_is_never_cached`
  - `C-EX-15` (P2, coverage): an opted-in gate's cache key follows an observed read
    `uv run pytest -q tests/test_cache.py::test_an_observed_key_follows_a_read_file`
  - `C-EX-16` (P1, coverage): a change to the declared confinement invalidates a stored verdict
    `uv run pytest -q tests/test_cache.py::test_a_denies_change_invalidates_the_cache`
  - `C-EX-17` (P0, coverage): the DSN guard runs before the cache is consulted
    `uv run pytest -q tests/test_cache.py::test_the_guard_runs_before_the_cache_is_consulted`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P0, P1, P2.


#### J-EX-03 - stop a hung gate without leaving its grandchildren running

- **What it lets you do:** stop a hung gate without leaving its grandchildren running.

- **Trigger and done:** a gate exceeds its timeout; done when the whole process group is killed and the result reports a timeout with its bound.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** plain shell + timeout(1) - kills the direct child; a suite started by the shell keeps running (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** the gate runs in its own session, so the kill covers what the shell started.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_phase0`; the commands are:
  - `C-EX-03` (P0, coverage): a timeout kills the whole process group, not just the shell
    `uv run pytest -q tests/test_phase0.py::test_a_timeout_kills_the_whole_process_group`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P0.


#### J-EX-04 - stop a run from the live view and know that nothing was verified

- **What it lets you do:** stop a run from the live view and know that nothing was verified.

- **Trigger and done:** the operator cancels from --ui-interactive; done when the gate's process group is killed and the result is CANCELLED, which fails the run.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** Ctrl-C in a terminal - leaves the gate running against the database while the next run starts (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** cancel and timeout are reported apart, because the next move differs.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_interactive`; the commands are:
  - `C-EX-04` (P1, coverage): a cancel from the live view kills the gate and reports it as cancelled
    `uv run pytest -q tests/test_interactive.py::test_a_cancel_kills_the_gate_and_says_so`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-05 - know which timeout bound applied and where it came from

- **What it lets you do:** know which timeout bound applied and where it came from.

- **Trigger and done:** a gate has a declared timeout, a history, or neither; done when each result records timeout_source and timeout_seconds (declared, default or derived).

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - a fixed per-job timeout-minutes (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a derived bound is never used below ten samples, where the p99 is the max.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_runner`; the commands are:
  - `C-EX-05` (P2, coverage): every result and manifest records the timeout bound and its source
    `uv run pytest -q tests/test_runner.py::test_manifest_records_timeout_source`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-06 - schedule gates around shared machine resources without over-serialising

- **What it lets you do:** schedule gates around shared machine resources without over-serialising.

- **Trigger and done:** two gates declare the same resource; done when gates sharing a lease never overlap, gates with distinct leases may run together, deterministically.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - separate runners per job; nothing models a shared local database (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** gates with different leases share a sub-wave; only the same lease serializes.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_schedule`; the commands are:
  - `C-EX-06` (P1, coverage): two gates sharing a lease never run in the same sub-wave
    `uv run pytest -q tests/test_schedule.py::test_two_gates_sharing_a_lease_never_overlap`
  - `C-EX-18` (P2, coverage): gates with distinct leases are allowed to run together
    `uv run pytest -q tests/test_schedule.py::test_gates_with_distinct_leases_run_together`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1, P2.


#### J-EX-07 - see a gate that disagrees with itself instead of a coin-flip green

- **What it lets you do:** see a gate that disagrees with itself instead of a coin-flip green.

- **Trigger and done:** --repeat N runs each gate N times; done when the stability fraction is reported, and below 1.0 the gate is UNSTABLE and the run fails.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** pytest-repeat - repeats tests; a mixed result is just a failure count (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** --allow-flaky excuses retry-passed flakies but never UNSTABLE.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_repeat`; the commands are:
  - `C-EX-07` (P1, coverage): a gate that disagrees across repeats is UNSTABLE and fails the run
    `uv run pytest -q tests/test_repeat.py::test_a_gate_that_sometimes_passes_is_unstable`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-08 - defer a known-failing gate with an expiry instead of deleting it

- **What it lets you do:** defer a known-failing gate with an expiry instead of deleting it.

- **Trigger and done:** a gate fails while quarantine_until is in the future; done when it still runs and still reports QUARANTINED, and stops being excused after the date.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** pytest.mark.xfail - excuses a test unconditionally until someone removes the mark (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** the quarantine is reported, never silent, and the run's exit accounts for it.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_quarantine`; the commands are:
  - `C-EX-08` (P2, coverage): a quarantined failure still runs and is reported with its expiry
    `uv run pytest -q tests/test_quarantine.py::test_a_future_date_quarantines`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-09 - tell a gate that failed from a gate that returned a code it said it never would

- **What it lets you do:** tell a gate that failed from a gate that returned a code it said it never would.

- **Trigger and done:** a gate declares exits = [0, 1] and exits 2; done when the result is a CONTRACT breach, a different finding from a tree failure.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - any non-zero step exit is one failure (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a code outside the declared alphabet is reported as a breach, not as a pass.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_exits`; the commands are:
  - `C-EX-09` (P1, coverage): an exit code outside the declared alphabet is a contract breach, not a pass
    `uv run pytest -q tests/test_exits.py::test_a_code_outside_the_alphabet_is_a_breach`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-10 - watch a tree and re-run the selection only once a change settles

- **What it lets you do:** watch a tree and re-run the selection only once a change settles.

- **Trigger and done:** files change while --watch is running; done when two consecutive scans agree, then the run repeats; a config change stops the watch at exit 2.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** watchexec / nodemon - re-runs on every filesystem event, often mid-write (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** a change seen in flight and settled next scan is still run (the debounce remembers it moved).

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_watch`; the commands are:
  - `C-EX-10` (P2, coverage): a change seen in flight and settled on the next scan still triggers a run
    `uv run pytest -q tests/test_watch.py::test_the_debounce_waits_while_the_tree_is_still_moving`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-11 - refuse to run a gate against a database that is not a scratch one

- **What it lets you do:** refuse to run a gate against a database that is not a scratch one.

- **Trigger and done:** any DSN is exported to a gate's environment; done when protected names, the maintenance database, an empty DSN and a DSN naming no database are refused before any command runs.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** a shell script + hope - connects to whatever DATABASE_URL says, including production (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** the database name is percent-decoded the way the driver resolves it.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_guard`; the commands are:
  - `C-EX-11` (P0, coverage): a DSN naming a protected database is refused before any command runs
    `uv run pytest -q tests/test_guard.py::test_refuses_the_protected_production_database`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P0.


#### J-EX-12 - know when a declared confinement was actually applied

- **What it lets you do:** know when a declared confinement was actually applied.

- **Trigger and done:** a gate declares denies = ["network"]; done when the run reports the sandbox backend that confined it, or why it did not.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - no per-step network confinement; the runner is the boundary (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** an unenforceable denial is refused at config load rather than reported as applied.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_sandbox`; the commands are:
  - `C-EX-12` (P1, coverage): the sandbox reports the backend that confined a gate, or why it did not
    `uv run pytest -q tests/test_sandbox.py::test_macos_reports_the_sandbox_exec_backend`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-13 - not waste wall clock starting gates after a failure

- **What it lets you do:** not waste wall clock starting gates after a failure.

- **Trigger and done:** --fail-fast and a gate fails; done when later waves are not started, and the summary names what did not run.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - cancel-in-progress stops running jobs but reports nothing per skipped job (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** the wave already in flight finishes, which is the honest boundary of the promise.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_cache`; the commands are:
  - `C-EX-13` (P1, coverage): fail-fast stops starting later waves and the summary names what did not run
    `uv run pytest -q tests/test_cache.py::test_fail_fast_reports_what_it_did_not_run`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-14 - tell a run where nothing verified from one where the tree is broken

- **What it lets you do:** tell a run where nothing verified from one where the tree is broken.

- **Trigger and done:** a selection runs no gate, or every gate skips; done when the exit is 3 in both the shell and the JSON document.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - a workflow with all jobs skipped is green (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** the document and $? agree on the code.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_exits`; the commands are:
  - `C-EX-14` (P1, coverage): a run that verified nothing is exit 3 in the shell and in the document
    `uv run pytest -q tests/test_exits.py::test_an_empty_selection_is_three_in_the_document_and_the_shell`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-19 - have gate env be a requirement while ambient env is allowlisted

- **What it lets you do:** have gate env be a requirement while ambient env is allowlisted.

- **Trigger and done:** a gate runs with the operator's environment around it; done when only allowlisted variables are inherited, and the gate's own env wins.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** tox - creates isolated environments so ambient state cannot leak in (archived: `docs/research/sources/S07-tox.md`).

- **Edge over it:** a developer's exported dev DSN cannot be used by a drop-all suite.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_phase0`; the commands are:
  - `C-EX-19` (P1, coverage): the environment allowlist keeps what a gate needs and withholds the rest
    `uv run pytest -q tests/test_phase0.py::test_the_allowlist_keeps_what_a_gate_needs`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-20 - have two gates with colliding log names keep distinct logs

- **What it lets you do:** have two gates with colliding log names keep distinct logs.

- **Trigger and done:** gate names sanitise to the same filename; done when each log is disambiguated with a digest.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** just - recipe names are identifiers, so collisions cannot happen (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** sanitising is not injective, so the digest is appended only on collision.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_phase0`; the commands are:
  - `C-EX-20` (P2, coverage): two gate names that sanitise alike still get distinct log files
    `uv run pytest -q tests/test_phase0.py::test_two_gate_names_that_sanitise_alike_get_distinct_logs`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-21 - select gates by the worktree or index change set without a base ref

- **What it lets you do:** select gates by the worktree or index change set without a base ref.

- **Trigger and done:** --changed or --staged; done when the worktree change set selects exactly the gates it touches, through the same matcher as --touches.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - path filters on push/pull_request triggers, evaluated server-side (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** an unanswerable tree is exit 2, because an unknown change set is not an empty one.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_changed_staged`; the commands are:
  - `C-EX-21` (P1, coverage): the worktree change set selects the gates it touches, through the one matcher
    `uv run pytest -q tests/test_changed_staged.py::test_changed_selects_only_the_affected_gates`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-22 - propagate a change to every gate that depends on what it touched

- **What it lets you do:** propagate a change to every gate that depends on what it touched.

- **Trigger and done:** --affected deps with a diff-based selection; done when the transitive dependents run too, and prerequisites are always included.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** GitHub Actions - needs edges only order jobs; a change does not propagate (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** deps without a diff-based selection is exit 2.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_affected`; the commands are:
  - `C-EX-22` (P1, coverage): affected propagation adds the transitive dependents of a change set
    `uv run pytest -q tests/test_affected.py::test_deps_adds_the_transitive_dependents`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P1.


#### J-EX-23 - force a fresh run when I doubt the inputs

- **What it lets you do:** force a fresh run when I doubt the inputs.

- **Trigger and done:** --no-cache; done when every selected gate executes; nothing is served from the cache.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** Dagger - cache invalidation by changing the inputs, not by a flag (archived: `docs/research/sources/S06-dagger.md`).

- **Edge over it:** a cached result is a claim about an earlier run, and this is the flag for doubting it.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_cache`; the commands are:
  - `C-EX-23` (P2, coverage): --no-cache forces every gate to execute
    `uv run pytest -q tests/test_cache.py::test_no_cache_forces_the_rerun`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-24 - run exactly one gate whatever its tier

- **What it lets you do:** run exactly one gate whatever its tier.

- **Trigger and done:** --only NAME; done when the named gate runs and the tier selection is replaced, not filtered.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** tox - selects environments by name from the declared list (archived: `docs/research/sources/S07-tox.md`).

- **Edge over it:** it replaces the tier selection entirely, which is what makes it useful in the inner loop.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_only`; the commands are:
  - `C-EX-24` (P2, coverage): --only replaces the tier selection
    `uv run pytest -q tests/test_only.py::test_only_still_overrides_the_tier`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


#### J-EX-25 - compose tiers in one expression

- **What it lets you do:** compose tiers in one expression.

- **Trigger and done:** --tier fast,security; done when both tiers run, once each, and default expands to fast+default.

- **Kind and domain:** new in `execution`. **Status today:** works.

- **Benchmark:** tox - one environment list per invocation, no composition (archived: `docs/research/sources/S07-tox.md`).

- **Edge over it:** default expands wherever it appears, so it is never run twice.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_config`; the commands are:
  - `C-EX-25` (P2, coverage): tiers compose in one comma expression and default expands once
    `uv run pytest -q tests/test_config.py::test_a_composed_default_still_expands`

- **Non-goals:** does not emulate GitHub Actions workflows; does not orchestrate containers or services; does not manage accounts or a hosted runner.

- **Priority:** P2.


### evidence: what a run records and hands to someone else

Non-goals of this domain: does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.


#### J-EV-01 - hand over a run record that says what was verified, what was not, and where a reused verdict came from

- **What it lets you do:** hand over a run record that says what was verified, what was not, and where a reused verdict came from.

- **Trigger and done:** a run finishes; done when a manifest records the tree the run verified, every gate's status, and where a reused verdict came from.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** GitHub Actions - a log and a check run status; the detail is the scrollback (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** tree hash and commit are recorded apart, because a dirty tree verifies something no commit describes.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_cache, test_phase0`; the commands are:
  - `C-EV-01` (P1, coverage): a run writes a manifest naming the tree and the commit it ran on
    `uv run pytest -q tests/test_phase0.py::test_a_run_writes_a_manifest_naming_the_tree`
  - `C-EV-19` (P2, coverage): a hit from the shared store records cache_source shared
    `uv run pytest -q tests/test_cache.py::test_run_uses_shared_cache_dir_and_records_source`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1, P2.


#### J-EV-02 - read a manifest written by an older build without breaking

- **What it lets you do:** read a manifest written by an older build without breaking.

- **Trigger and done:** the tool is upgraded and reads an old run directory; done when older manifests stay readable, because new fields are additive with defaults.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** ad-hoc CI logs - no stable document at all (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** the JSON document and $? agree, including an escalated code.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_history`; the commands are:
  - `C-EV-02` (P2, coverage): an old manifest without newer fields stays readable
    `uv run pytest -q tests/test_history.py -k "missing or old or readable"`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-03 - get a failing run in a format my tooling already understands

- **What it lets you do:** get a failing run in a format my tooling already understands.

- **Trigger and done:** --junit or --sarif is asked for; done when JUnit maps CACHED/FLAKY through properties and SARIF is 2.1.0 with rule ids and no invented locations.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** pytest --junitxml - JUnit for tests only, with no notion of cached or flaky as distinct states (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** CACHED and FLAKY are never represented as plain PASS without a property.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_export`; the commands are:
  - `C-EV-03` (P1, coverage): exported JUnit never represents a cached or flaky gate as a plain pass
    `uv run pytest -q tests/test_export.py -k "junit or cached or flaky or propert"`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1.


#### J-EV-04 - read a recorded run as one self-contained page

- **What it lets you do:** read a recorded run as one self-contained page.

- **Trigger and done:** --report is asked for; done when one HTML file with no external fetch, escaped and redacted, honest about being a tail.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** CI web UI - a hosted page that dies with the service (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** CACHED, FLAKY, UNSTABLE and QUARANTINED render as themselves.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_report`; the commands are:
  - `C-EV-04` (P1, coverage): the HTML report is self-contained, escaped and redacted
    `uv run pytest -q tests/test_report.py -k "self or escape or redact"`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1.


#### J-EV-05 - export a run as a typed attestation that cannot be mistaken for a build provenance

- **What it lets you do:** export a run as a typed attestation that cannot be mistaken for a build provenance.

- **Trigger and done:** --attest is asked for; done when a DSSE envelope carries a Statement whose subject is the tree digest and whose predicate lists verified and notVerified gates.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** SLSA provenance tooling - provenance for builds; a test-suite run has no predicate (archived: `docs/research/sources/S09-slsa-provenance.md`).

- **Edge over it:** gates that are not evidence are listed under notVerified, never dropped.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_attest`; the commands are:
  - `C-EV-05` (P2, coverage): the attestation lists gates that are not evidence under notVerified
    `uv run pytest -q tests/test_attest.py::test_the_gates_that_are_not_evidence_are_named_not_dropped`
  - `C-EV-14` (P1, coverage): the attestation predicate cannot be mistaken for SLSA
    `uv run pytest -q tests/test_attest.py::test_the_predicate_is_not_a_slsa_type`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1, P2.


#### J-EV-06 - know whether a manifest is mine and unchanged, independent of its formatting

- **What it lets you do:** know whether a manifest is mine and unchanged, independent of its formatting.

- **Trigger and done:** --sign or --verify; done when SIGNED (0), INVALID (1) or UNSIGNED (3), each with its own meaning.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** sha256sum in a README - a digest nobody checks against a key (archived: `docs/research/sources/S09-slsa-provenance.md`).

- **Edge over it:** UNSIGNED is exit 3, because an unconfigured machine is not a tampered one.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_sign`; the commands are:
  - `C-EV-06` (P1, coverage): a signed manifest verifies and an edited one is INVALID
    `uv run pytest -q tests/test_sign.py::test_an_edited_manifest_is_invalid`
  - `C-EV-16` (P2, coverage): a signature survives reindentation, because it covers canonical JSON
    `uv run pytest -q tests/test_sign.py::test_reindenting_the_file_does_not_invalidate_it`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1, P2.


#### J-EV-07 - make a gate depend on another repository's gate at a commit, with provenance labelled

- **What it lets you do:** make a gate depend on another repository's gate at a commit, with provenance labelled.

- **Trigger and done:** a gate declares requires; done when the requirement resolves against that repository's recorded manifests, pinned by commit prefix, or fails the run.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** running both repositories by hand - remember that the other one passed (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** an unmet requirement is a FAIL, not a skip, and it is checked before the cache.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_requires`; the commands are:
  - `C-EV-07` (P1, coverage): a cross-repo requirement is satisfied only by a run at the pinned commit
    `uv run pytest -q tests/test_requires.py -k "pinned or commit"`
  - `C-EV-17` (P2, coverage): unsigned cross-repo evidence satisfies a requirement and is labelled unsigned
    `uv run pytest -q tests/test_requires.py::test_an_unsigned_manifest_satisfies_and_says_unsigned`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1, P2.


#### J-EV-08 - refuse stale cross-repository evidence

- **What it lets you do:** refuse stale cross-repository evidence.

- **Trigger and done:** a requirement sets max_age_days; done when evidence older than the bound, or with no readable timestamp, fails with the age and the bound.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** no product does this - a passing record is accepted forever (archived: `docs/research/sources/S09-slsa-provenance.md`).

- **Edge over it:** a timestamp with no offset is read as UTC, not local time.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_requires`; the commands are:
  - `C-EV-08` (P1, coverage): stale cross-repo evidence fails even when the pinned gate passed
    `uv run pytest -q tests/test_requires.py::test_stale_requires_evidence_fails`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1.


#### J-EV-09 - know exactly which commands a config will execute before I agree to them

- **What it lets you do:** know exactly which commands a config will execute before I agree to them.

- **Trigger and done:** a config changed since it was acknowledged; done when the run stops and names the gates added, removed or rewritten.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** pre-commit autoupdate - hooks run from a config nobody re-reads (archived: `docs/research/sources/S05-precommit.md`).

- **Edge over it:** the hash covers what executes, after matrix expansion and include merging, and not comments.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_trust`; the commands are:
  - `C-EV-09` (P0, coverage): a rewritten gate command is reported as a trust change
    `uv run pytest -q tests/test_trust.py::test_a_rewritten_command_is_reported_with_both_sides`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P0.


#### J-EV-10 - not have a corrupt trust record silently excuse an unreviewed command

- **What it lets you do:** not have a corrupt trust record silently excuse an unreviewed command.

- **Trigger and done:** trust.json exists but cannot be parsed; done when the run refuses, because "no record" and "record destroyed" must not share an answer.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** ad-hoc scripts - treat a missing or unreadable state file as "first run" (archived: `docs/research/sources/S05-precommit.md`).

- **Edge over it:** an absent file is a question not yet asked; an unreadable one was answered and lost.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_trust`; the commands are:
  - `C-EV-10` (P0, coverage): a corrupt trust record is a refusal, not "first run"
    `uv run pytest -q tests/test_trust.py -k "corrupt or unreadable"`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P0.


#### J-EV-11 - be told a long run finished, with links, and have a broken webhook never fail the run

- **What it lets you do:** be told a long run finished, with links, and have a broken webhook never fail the run.

- **Trigger and done:** --notify after a run; done when the declared targets receive a redacted payload with paths/URLs only, never secrets.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** curl in a post step - whatever the URL holds, including credentials (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** a failed notification never changes the run's exit code.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_notify`; the commands are:
  - `C-EV-11` (P2, coverage): a notification payload carries artifact paths, never secrets
    `uv run pytest -q tests/test_notify.py -k "include or artifact or secret"`
  - `C-EV-18` (P2, coverage): an unreachable notification target is reported and does not raise
    `uv run pytest -q tests/test_notify.py::test_an_unreachable_host_is_reported_not_raised`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-12 - keep gate logs from being committed or read by another local account

- **What it lets you do:** keep gate logs from being committed or read by another local account.

- **Trigger and done:** a run directory is created; done when it carries its own ignore rule, and a tracked run dir is warned about.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** CI logs in a hosted service - shipped off the machine, with no local hygiene question (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a filesystem without modes is not a failure.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_phase0`; the commands are:
  - `C-EV-12` (P2, coverage): the run directory gets its own ignore rule
    `uv run pytest -q tests/test_phase0.py::test_the_run_dir_gets_its_own_gitignore`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-13 - know what the attested subject digest means

- **What it lets you do:** know what the attested subject digest means.

- **Trigger and done:** --attest; done when the subject names the tree digest and the predicate says it is not reproducible from a commit.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** SLSA provenance tooling - a subject digest from a build that is reproducible from its inputs (archived: `docs/research/sources/S09-slsa-provenance.md`).

- **Edge over it:** a consumer recomputing from a commit would see a mismatch and call it tampering, so the document says so.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_attest`; the commands are:
  - `C-EV-13` (P2, coverage): the attestation subject is the tree digest and says it is not reproducible from a commit
    `uv run pytest -q tests/test_attest.py::test_the_subject_names_the_tree_and_says_the_digest_is_not_from_a_commit`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-15 - have the DSSE envelope be byte-exact

- **What it lets you do:** have the DSSE envelope be byte-exact.

- **Trigger and done:** --attest; done when PAE counts bytes, not characters, and matches the spec.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** in-toto tooling - requires a correct pre-authentication encoding to verify (archived: `docs/research/sources/S10-intoto-statement.md`).

- **Edge over it:** a multi-byte character would break a character-counted PAE.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_attest`; the commands are:
  - `C-EV-15` (P2, coverage): the DSSE pre-authentication encoding matches the specification
    `uv run pytest -q tests/test_attest.py::test_pae_matches_the_dsse_specification`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-20 - see an excused failure and its expiry in the record

- **What it lets you do:** see an excused failure and its expiry in the record.

- **Trigger and done:** a quarantined gate fails; done when the manifest records the quarantine date beside the failure.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** pytest.mark.xfail - no expiry: the excuse lives until someone edits the file (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** the expiry is a date, and the result is reported, not silent.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_quarantine`; the commands are:
  - `C-EV-20` (P2, coverage): the manifest records a quarantine's expiry beside the failure
    `uv run pytest -q tests/test_quarantine.py::test_the_manifest_records_the_expiry`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-21 - prove the secrets scanner works in both directions before trusting it

- **What it lets you do:** prove the secrets scanner works in both directions before trusting it.

- **Trigger and done:** the shipped `secrets` gate runs; done when a planted secret is flagged, a legitimate fixture is not, and only then is the tree scanned.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** gitleaks alone - scans and reports; a misconfigured ruleset passes everything (archived: `docs/research/sources/S03-gitleaks.md`).

- **Edge over it:** a scanner that fails everything is as broken as one that fails nothing.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_gates_secrets`; the commands are:
  - `C-EV-21` (P1, coverage): the secrets gate canaries the scanner in both directions before scanning
    `uv run pytest -q tests/test_gates_secrets.py::test_run_passes_when_both_canary_directions_hold`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1.


#### J-EV-22 - hold a count from rising over a recorded baseline

- **What it lets you do:** hold a count from rising over a recorded baseline.

- **Trigger and done:** the shipped `ratchet` gate runs; done when a count above the baseline fails, equal or lower passes, and an unmeasured check never reads as zero.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** a spreadsheet of counts - compares by eye and loosens when it is edited (archived: `docs/research/sources/S05-precommit.md`).

- **Edge over it:** it only reads the baseline, so it cannot silently loosen.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_gates_ratchet`; the commands are:
  - `C-EV-22` (P2, coverage): the ratchet gate fails a count that rises over its baseline
    `uv run pytest -q tests/test_gates_ratchet.py::test_an_increase_fails`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-23 - browse recorded runs in a browser without letting it execute anything

- **What it lets you do:** browse recorded runs in a browser without letting it execute anything.

- **Trigger and done:** --serve; done when the recorded runs are served on loopback, read-only, and the gates are not run.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** hosted CI web UI - a web view tied to the service and its account (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** no authentication by design, with loopback as the boundary and Host/path checks behind it.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_serve_cli`; the commands are:
  - `C-EV-23` (P1, coverage): browsing recorded runs executes no gate
    `uv run pytest -q tests/test_serve_cli.py::test_serve_does_not_run_the_gates`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P1.


#### J-EV-24 - ship a gate as a plugin without forking the tool

- **What it lets you do:** ship a gate as a plugin without forking the tool.

- **Trigger and done:** a package declares the llocal_ci.gates entry point; done when uses = "name" resolves to a module command carrying the config path the CLI loaded.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** pre-commit hooks ecosystem - hooks are external programs the framework dispatches to (archived: `docs/research/sources/S05-precommit.md`).

- **Edge over it:** discovered from the entry-point group, so there is no second registry to drift.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_plugin_harness`; the commands are:
  - `C-EV-24` (P2, coverage): a uses gate resolves to a module command carrying the loaded config path
    `uv run pytest -q tests/test_plugin_harness.py::test_resolve_uses_builds_module_command`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


#### J-EV-25 - not over-trust a signature checked against the key inside the same file

- **What it lets you do:** not over-trust a signature checked against the key inside the same file.

- **Trigger and done:** --verify without --public-key; done when the output says it proves only that the file is intact, because anyone can sign a lie.

- **Kind and domain:** new in `evidence`. **Status today:** works.

- **Benchmark:** sha256sum - proves integrity, not authorship (archived: `docs/research/sources/S09-slsa-provenance.md`).

- **Edge over it:** with a public key the check is against that key; without one it says what it cannot say.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_sign`; the commands are:
  - `C-EV-25` (P2, coverage): verifying without a public key says what it does and does not prove
    `uv run pytest -q tests/test_sign.py::test_a_manifest_can_be_checked_without_the_signer_s_key`

- **Non-goals:** does not store evidence in a database; does not invent SLSA provenance; does not send a notification unless asked.

- **Priority:** P2.


### diagnosis: what the recorded history answers

Non-goals of this domain: does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.


#### J-DX-01 - know which gate is worth its runtime

- **What it lets you do:** know which gate is worth its runtime.

- **Trigger and done:** --health; done when each gate has a score and the reason for it, including "passes but was never shown to fail".

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** GitHub Actions insights - a success percentage per workflow, with no notion of whether the gate can detect anything (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a gate that passed forty runs and never failed is reported as suspect, not healthy.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_history`; the commands are:
  - `C-DX-01` (P1, coverage): a gate's health score names the reason for the score
    `uv run pytest -q tests/test_history.py -k "health or score"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-02 - tell whether a failure is one returning defect or forty different ones

- **What it lets you do:** tell whether a failure is one returning defect or forty different ones.

- **Trigger and done:** --clusters over history; done when failures are grouped by normalized signature, with count and run count per cause.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** grep over logs - every occurrence looks new; timestamps and pids hide the sameness (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** a cause seen once is never called chronic.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_history`; the commands are:
  - `C-DX-02` (P2, coverage): failure signatures normalise volatile fields so one defect is one cluster
    `uv run pytest -q tests/test_history.py -k "cluster or signature"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-03 - find two gates that claim the same thing but watch different inputs

- **What it lets you do:** find two gates that claim the same thing but watch different inputs.

- **Trigger and done:** --coverage; done when pairs with one `proves` and never-co-moving inputs are reported with the run count.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** nobody - reads the proves lines and assumes the claims are covered (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** divergent inputs alone are not a defect; the claim is what makes it one.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_coverage`; the commands are:
  - `C-DX-03` (P2, coverage): two gates claiming one thing with divergent inputs are reported
    `uv run pytest -q tests/test_coverage.py -k "diverge or claim"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-04 - know whether the suite got worse since it was last green, and never mistake no history for a clean trend

- **What it lets you do:** know whether the suite got worse since it was last green, and never mistake no history for a clean trend.

- **Trigger and done:** --trend; done when two windows (since last green, N runs, or a run id) compared for new failures, flake rises and p95 slowdowns.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** eyeballing a dashboard - a single current number with no window and no baseline (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** no history is exit 3, not a clean trend.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_trend`; the commands are:
  - `C-DX-04` (P1, coverage): the trend compares two windows and names a regression
    `uv run pytest -q tests/test_trend.py::test_trend_last_green_window_and_regression`
  - `C-DX-13` (P1, coverage): a trend over no history exits 3 instead of reporting a clean trend
    `uv run pytest -q tests/test_trend.py::test_trend_no_history_exits_3`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-05 - know who last touched the lines a failure names

- **What it lets you do:** know who last touched the lines a failure names.

- **Trigger and done:** --blame; done when each path:line in the failing log maps to commits, newest first, and uncommitted lines get their own row.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** git blame by hand, per line - four commands and an interruption for every failure (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** only paths the log names are blamed, never the touches set.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_blame`; the commands are:
  - `C-DX-05` (P2, coverage): blame maps failing log lines to commits and uncommitted lines separately
    `uv run pytest -q tests/test_blame.py -k "uncommitted"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-06 - know which changed file a failure is actually reacting to

- **What it lets you do:** know which changed file a failure is actually reacting to.

- **Trigger and done:** --attribute BASE; done when a bisection over subsets of the diff, every probe a real run, names the file or refuses.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** commenting out changes one by one - hours of manual edits and reruns (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** both endpoints are confirmed first; neither reproducing is reported as a span, not a guess.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_attribute`; the commands are:
  - `C-DX-06` (P2, coverage): attribute bisects the diff to the file that carries the failure
    `uv run pytest -q tests/test_attribute.py::test_a_single_culprit_is_implicated_and_the_rest_cleared`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-07 - know what a gate costs, not just how long it takes

- **What it lets you do:** know what a gate costs, not just how long it takes.

- **Trigger and done:** --cost; done when each gate is priced by duration times the lease it holds, cached and skipped runs priced at zero.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** CI billing minutes - one price per minute, whatever the gate holds (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a class with no declared weight is marked unweighted, not silently priced 1.0.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_cost`; the commands are:
  - `C-DX-07` (P2, coverage): cost is weighted by the lease a gate holds, and cached gates cost nothing
    `uv run pytest -q tests/test_cost.py -k "weight or cached"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-08 - scrape the history as metrics

- **What it lets you do:** scrape the history as metrics.

- **Trigger and done:** --metrics; done when Prometheus text with escaped names and no absent series exported as zero.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** hosted CI dashboards - a proprietary API per vendor (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a rate is the query's business; only counts are exported.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_metrics`; the commands are:
  - `C-DX-08` (P2, coverage): metrics escape gate names and never export an absent series as zero
    `uv run pytest -q tests/test_metrics.py::test_a_quote_in_a_gate_name_does_not_break_the_scrape tests/test_metrics.py::test_an_unmeasured_gate_emits_no_rate`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-09 - know whether a recorded run reproduces

- **What it lets you do:** know whether a recorded run reproduces.

- **Trigger and done:** --replay; done when the same tree's gates re-run with the cache off, verdicts compared, exclusions named.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** rerunning by hand - no comparison, no cache discipline, no tree check (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** a record whose gates were all cached compared nothing, and that is exit 3.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_replay`; the commands are:
  - `C-DX-09` (P1, coverage): replay checks the tree and runs with the cache off, and a nothing-comparable record is exit 3
    `uv run pytest -q tests/test_replay.py -k "tree or cache or nothing"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-10 - know whether a run will work before paying for it, with warnings I can choose to make fatal

- **What it lets you do:** know whether a run will work before paying for it, with warnings I can choose to make fatal.

- **Trigger and done:** --doctor; done when findings with stable codes for config, touches, proofs, guards, capabilities and sandbox, executing no gate.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** running it and reading the failure - the wall clock is the feedback (archived: `docs/research/sources/S01-act.md`).

- **Edge over it:** errors exit 2, warnings exit 0 unless --strict.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_doctor`; the commands are:
  - `C-DX-10` (P1, coverage): doctor reports findings with stable codes and executes no gate command
    `uv run pytest -q tests/test_doctor.py -k "executes or code"`
  - `C-DX-19` (P2, coverage): --strict makes doctor warnings exit 2
    `uv run pytest -q tests/test_doctor.py::test_strict_makes_warnings_exit_two`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1, P2.


#### J-DX-11 - see what a run would do before it does it

- **What it lets you do:** see what a run would do before it does it.

- **Trigger and done:** --plan; done when selection, waves, resolved commands, probes, guard/sandbox verdicts, timeout sources and cache status, executing nothing.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** make -n - prints commands, knowing nothing about resources, guards or cache (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** an empty selection is exit 3.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_plan`; the commands are:
  - `C-DX-11` (P1, coverage): plan computes the run without executing a gate command
    `uv run pytest -q tests/test_plan.py -k "not_run or executes or no_subprocess"`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-12 - understand why a gate has the status it has

- **What it lets you do:** understand why a gate has the status it has.

- **Trigger and done:** --explain; done when a deterministic why per gate from recorded fields (or a planned explanation when nothing is recorded).

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** reading the log - re-derive the reason from prose, differently every time (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** a named run id that does not exist is exit 2, not a fallback.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_explain`; the commands are:
  - `C-DX-12` (P2, coverage): explain derives one deterministic why per recorded gate
    `uv run pytest -q tests/test_explain.py::test_explain_reads_a_recorded_run`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-14 - have graph output be diffable

- **What it lets you do:** have graph output be diffable.

- **Trigger and done:** --graph dot twice over the same config; done when byte-identical output, with quotes escaped.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** Dagger - its own trace viewer, not a diffable document (archived: `docs/research/sources/S06-dagger.md`).

- **Edge over it:** a quote in a gate name must not break the document.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_graph`; the commands are:
  - `C-DX-14` (P2, coverage): graph output is byte-identical across runs and escapes a quote in a name
    `uv run pytest -q tests/test_graph.py::test_dot_is_deterministic_and_escaped`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-15 - ask what the build can do with no config at all

- **What it lets you do:** ask what the build can do with no config at all.

- **Trigger and done:** --capabilities on a tree whose config is refused; done when the document answers, because it is a fact about the build.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** GitHub Actions - needs a repository and a workflow to say anything (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** the values come from the code constants, so they cannot drift.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_capabilities`; the commands are:
  - `C-DX-15` (P1, coverage): the capabilities document answers with no config to read
    `uv run pytest -q tests/test_capabilities.py::test_capabilities_json_answers_without_a_config`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-16 - not be told a mutant was killed by the interpreter

- **What it lets you do:** not be told a mutant was killed by the interpreter.

- **Trigger and done:** --mutate on a gate; done when a mutant that does not parse is discarded, never counted as a kill.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** Stryker/mutmut - mutation scores that can count parse failures as kills (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** a score of 100% on a gate that runs true is the failure this prevents.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_mutate`; the commands are:
  - `C-DX-16` (P2, coverage): a mutant the interpreter cannot parse is never counted as a kill
    `uv run pytest -q tests/test_mutate.py::test_a_mutant_the_interpreter_cannot_parse_is_not_a_kill`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-17 - know whether a negative fact still holds

- **What it lets you do:** know whether a negative fact still holds.

- **Trigger and done:** --recheck; done when HOLDS, MOVED and UNREACHABLE are reported apart, with exit codes for each.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** curl -L in the finding - follows redirects and reports 200 for a branded 404 (archived: `docs/research/sources/S02-just.md`).

- **Edge over it:** unreachable is a fact about the machine, not the finding.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_recheck`; the commands are:
  - `C-DX-17` (P2, coverage): an unreachable negative fact is neither held nor moved
    `uv run pytest -q tests/test_recheck.py::test_an_unreachable_fact_is_not_a_failure`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-18 - see the counts a dependency proposal rests on

- **What it lets you do:** see the counts a dependency proposal rests on.

- **Trigger and done:** --order; done when the co-failure counts are printed beside each proposed edge.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** GitHub Actions - a needs graph written by hand (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** correlation over a handful of runs is not causation.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_history`; the commands are:
  - `C-DX-18` (P2, coverage): a dependency edge is proposed only from co-failure evidence
    `uv run pytest -q tests/test_history.py::test_an_edge_is_proposed_when_one_failure_implies_the_other`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P2.


#### J-DX-20 - never get prose where I asked for a document

- **What it lets you do:** never get prose where I asked for a document.

- **Trigger and done:** --json with a question mode; done when one document with kind and exit_code, and --events is refused.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** GitHub Actions - the API returns JSON, the CLI log does not (archived: `docs/research/sources/S08-gh-actions.md`).

- **Edge over it:** a wrapper parsing prose as JSON reports success for a table.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_inspect_json`; the commands are:
  - `C-DX-20` (P1, coverage): a question mode's JSON document carries kind and an exit_code equal to the process exit
    `uv run pytest -q tests/test_inspect_json.py::test_list_json`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-21 - know that a gate has actually been shown able to fail before trusting its green

- **What it lets you do:** know that a gate has actually been shown able to fail before trusting its green.

- **Trigger and done:** --falsify, or a run with require_falsification = true; done when each gate runs its declared mutation and is PROVEN or UNPROVEN, and an unproven gate exits 2 when required.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** pytest - a passing test is a passing test; nothing asks whether it could fail (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** a real gate failure is still exit 1; only the proof refusal is 2.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_falsify`; the commands are:
  - `C-DX-21` (P1, coverage): an unproven gate fails the run when require_falsification is set
    `uv run pytest -q tests/test_falsify.py::test_an_unproven_gate_fails_the_run_when_required`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


#### J-DX-22 - know the dispatcher and the guard can actually report failure

- **What it lets you do:** know the dispatcher and the guard can actually report failure.

- **Trigger and done:** --canary or --canary-guard; done when every command becomes false and every gate must FAIL; a planted protected DSN must be refused.

- **Kind and domain:** new in `diagnosis`. **Status today:** works.

- **Benchmark:** a green suite nobody watched fail - assumes the harness works (archived: `docs/research/sources/S04-pytest-exit.md`).

- **Edge over it:** an empty selection under the guard canary is exit 3, not a clean pass.

- **Success metric:** the outcome above, measured by its check(s), each observed failing once before it passed.

- **Acceptance and technical notes:** the evidence is in `test_canary`; the commands are:
  - `C-DX-22` (P1, coverage): the guard canary proves the guard refuses a planted protected DSN
    `uv run pytest -q tests/test_canary.py::test_canary_guard_exits_zero_when_the_guard_refuses`

- **Non-goals:** does not make LLM-driven decisions; does not infer causes beyond the recorded data; does not execute a gate command in a question mode.

- **Priority:** P1.


## What is not here

Workflow emulation, container orchestration, accounts and a hosted service: see the
non-goals in `aim.md`. The candidate pool that did not make the target is in
`docs/research/innovation/README.md` with why each candidate lost.
