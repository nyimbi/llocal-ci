# Catalog: what llocal-ci does, job by job

For people, not agents. Rewritten at the end of the run from the finished product; this
version is from the first cycle (2026-12-13). Every row's check is a real test of this
repository, run by the probe, and every check has been observed failing once and passing now.


The owner's floor is **20 new capabilities per domain**. This run targets 20 / 20 / 20 (execution / evidence / diagnosis) and all of them work. There is deliberately no padding: every entry names a capability that exists and is exercised.


## Jobs table

| id | domain | actor | job | trigger | done | status today | screens and affordances | check | priority |
|---|---|---|---|---|---|---|---|---|---|

| J-EX-01 | execution | developer | reuse a previous result only when it is honestly the same inputs | an unchanged gate is selected again | the gate is reported CACHED (not PASS), or re-run when anything it depends on changed | works | CLI flags for execution; `--json` document | C-EX-01 | P1 |

| J-EX-02 | execution | developer | never be served a cached verdict for a gate that declares no inputs | a gate with no touches is selected twice | it runs both times, because an undeclared input is one that cannot be assumed unchanged | works | CLI flags for execution; `--json` document | C-EX-02 | P1 |

| J-EX-03 | execution | developer | stop a hung gate without leaving its grandchildren running | a gate exceeds its timeout | the whole process group is killed and the result reports a timeout with its bound | works | CLI flags for execution; `--json` document | C-EX-03 | P0 |

| J-EX-04 | execution | developer | stop a run from the live view and know that nothing was verified | the operator cancels from --ui-interactive | the gate's process group is killed and the result is CANCELLED, which fails the run | works | CLI flags for execution; `--json` document | C-EX-04 | P1 |

| J-EX-05 | execution | developer | know which timeout bound applied and where it came from | a gate has a declared timeout, a history, or neither | each result records timeout_source and timeout_seconds (declared, default or derived) | works | CLI flags for execution; `--json` document | C-EX-05 | P2 |

| J-EX-06 | execution | developer running --jobs | never run two gates that share one machine resource at once | two gates declare the same resource | they are placed in different sub-waves, deterministically | works | CLI flags for execution; `--json` document | C-EX-06 | P1 |

| J-EX-07 | execution | developer | see a gate that disagrees with itself instead of a coin-flip green | --repeat N runs each gate N times | the stability fraction is reported, and below 1.0 the gate is UNSTABLE and the run fails | works | CLI flags for execution; `--json` document | C-EX-07 | P1 |

| J-EX-08 | execution | developer | defer a known-failing gate with an expiry instead of deleting it | a gate fails while quarantine_until is in the future | it still runs and still reports QUARANTINED, and stops being excused after the date | works | CLI flags for execution; `--json` document | C-EX-08 | P2 |

| J-EX-09 | execution | developer | tell a gate that failed from a gate that returned a code it said it never would | a gate declares exits = [0, 1] and exits 2 | the result is a CONTRACT breach, a different finding from a tree failure | works | CLI flags for execution; `--json` document | C-EX-09 | P1 |

| J-EX-10 | execution | developer | watch a tree and re-run the selection only once a change settles | files change while --watch is running | two consecutive scans agree, then the run repeats; a config change stops the watch at exit 2 | works | CLI flags for execution; `--json` document | C-EX-10 | P2 |

| J-EX-11 | execution | developer | refuse to run a gate against a database that is not a scratch one | any DSN is exported to a gate's environment | protected names, the maintenance database, an empty DSN and a DSN naming no database are refused before any command runs | works | CLI flags for execution; `--json` document | C-EX-11 | P0 |

| J-EX-12 | execution | developer | know when a declared confinement was actually applied | a gate declares denies = ["network"] | the run reports the sandbox backend that confined it, or why it did not | works | CLI flags for execution; `--json` document | C-EX-12 | P1 |

| J-EV-01 | evidence | developer handing a run to a reviewer | hand over a record that says what was verified and what was not | a run finishes | a manifest names the tree, the commit, every gate's status, and the reason for anything not verified | works | CLI flags for evidence; `--json` document | C-EV-01 | P1 |

| J-EV-02 | evidence | consumer of a run record | read a manifest written by an older build without breaking | the tool is upgraded and reads an old run directory | older manifests stay readable, because new fields are additive with defaults | works | CLI flags for evidence; `--json` document | C-EV-02 | P2 |

| J-EV-03 | evidence | code-scanning consumer | get a failing run in a format my tooling already understands | --junit or --sarif is asked for | JUnit maps CACHED/FLAKY through properties and SARIF is 2.1.0 with rule ids and no invented locations | works | CLI flags for evidence; `--json` document | C-EV-03 | P1 |

| J-EV-04 | evidence | developer attaching evidence to a PR | read a recorded run as one self-contained page | --report is asked for | one HTML file with no external fetch, escaped and redacted, honest about being a tail | works | CLI flags for evidence; `--json` document | C-EV-04 | P1 |

| J-EV-05 | evidence | supply-chain consumer | receive the run as an in-toto Statement with a typed predicate | --attest is asked for | a DSSE envelope carries a Statement whose subject is the tree digest and whose predicate lists verified and notVerified gates | works | CLI flags for evidence; `--json` document | C-EV-05 | P2 |

| J-EV-06 | evidence | developer | know whether a manifest is mine and unchanged | --sign or --verify | SIGNED (0), INVALID (1) or UNSIGNED (3), each with its own meaning | works | CLI flags for evidence; `--json` document | C-EV-06 | P1 |

| J-EV-07 | evidence | developer in an interdependent workspace | make a gate depend on another repository's gate at a commit | a gate declares requires | the requirement resolves against that repository's recorded manifests, pinned by commit prefix, or fails the run | works | CLI flags for evidence; `--json` document | C-EV-07 | P1 |

| J-EV-08 | evidence | developer | refuse stale cross-repository evidence | a requirement sets max_age_days | evidence older than the bound, or with no readable timestamp, fails with the age and the bound | works | CLI flags for evidence; `--json` document | C-EV-08 | P1 |

| J-EV-09 | evidence | developer | know exactly which commands a config will execute before I agree to them | a config changed since it was acknowledged | the run stops and names the gates added, removed or rewritten | works | CLI flags for evidence; `--json` document | C-EV-09 | P0 |

| J-EV-10 | evidence | developer | not have a corrupt trust record silently excuse an unreviewed command | trust.json exists but cannot be parsed | the run refuses, because "no record" and "record destroyed" must not share an answer | works | CLI flags for evidence; `--json` document | C-EV-10 | P0 |

| J-EV-11 | evidence | developer on a chat channel | be told a long run finished, with links to the artifacts | --notify after a run | the declared targets receive a redacted payload with paths/URLs only, never secrets | works | CLI flags for evidence; `--json` document | C-EV-11 | P2 |

| J-EV-12 | evidence | operator | keep gate logs from being committed or read by another local account | a run directory is created | it is mode 0700 with its own ignore rule, and a tracked run dir is warned about | works | CLI flags for evidence; `--json` document | C-EV-12 | P2 |

| J-DX-01 | diagnosis | developer | know which gate is worth its runtime | --health | each gate has a score and the reason for it, including "passes but was never shown to fail" | works | CLI flags for diagnosis; `--json` document | C-DX-01 | P1 |

| J-DX-02 | diagnosis | developer | tell whether a failure is one returning defect or forty different ones | --clusters over history | failures are grouped by normalized signature, with count and run count per cause | works | CLI flags for diagnosis; `--json` document | C-DX-02 | P2 |

| J-DX-03 | diagnosis | developer | find two gates that claim the same thing but watch different inputs | --coverage | pairs with one `proves` and never-co-moving inputs are reported with the run count | works | CLI flags for diagnosis; `--json` document | C-DX-03 | P2 |

| J-DX-04 | diagnosis | developer | know whether the suite got worse since it was last green | --trend | two windows (since last green, N runs, or a run id) compared for new failures, flake rises and p95 slowdowns | works | CLI flags for diagnosis; `--json` document | C-DX-04 | P1 |

| J-DX-05 | diagnosis | developer | know who last touched the lines a failure names | --blame | each path:line in the failing log maps to commits, newest first, and uncommitted lines get their own row | works | CLI flags for diagnosis; `--json` document | C-DX-05 | P2 |

| J-DX-06 | diagnosis | developer | know which changed file a failure is actually reacting to | --attribute BASE | a bisection over subsets of the diff, every probe a real run, names the file or refuses | works | CLI flags for diagnosis; `--json` document | C-DX-06 | P2 |

| J-DX-07 | diagnosis | developer | know what a gate costs, not just how long it takes | --cost | each gate is priced by duration times the lease it holds, cached and skipped runs priced at zero | works | CLI flags for diagnosis; `--json` document | C-DX-07 | P2 |

| J-DX-08 | diagnosis | operator with a dashboard | scrape the history as metrics | --metrics | Prometheus text with escaped names and no absent series exported as zero | works | CLI flags for diagnosis; `--json` document | C-DX-08 | P2 |

| J-DX-09 | diagnosis | developer | know whether a recorded run reproduces | --replay | the same tree's gates re-run with the cache off, verdicts compared, exclusions named | works | CLI flags for diagnosis; `--json` document | C-DX-09 | P1 |

| J-DX-10 | diagnosis | developer before a run | know whether the run will work before paying for it | --doctor | findings with stable codes for config, touches, proofs, guards, capabilities and sandbox, executing no gate | works | CLI flags for diagnosis; `--json` document | C-DX-10 | P1 |

| J-DX-11 | diagnosis | developer | see what a run would do before it does it | --plan | selection, waves, resolved commands, probes, guard/sandbox verdicts, timeout sources and cache status, executing nothing | works | CLI flags for diagnosis; `--json` document | C-DX-11 | P1 |

| J-DX-12 | diagnosis | developer or agent | understand why a gate has the status it has | --explain | a deterministic why per gate from recorded fields (or a planned explanation when nothing is recorded) | works | CLI flags for diagnosis; `--json` document | C-DX-12 | P2 |

| J-EX-13 | execution | developer | not waste wall clock starting gates after a failure | --fail-fast and a gate fails | later waves are not started, and the summary names what did not run | works | CLI flags for execution; `--json` document | C-EX-13 | P1 |

| J-EX-14 | execution | developer or wrapper | tell a run where nothing verified from one where the tree is broken | a selection runs no gate, or every gate skips | the exit is 3 in both the shell and the JSON document | works | CLI flags for execution; `--json` document | C-EX-14 | P1 |

| J-EX-15 | execution | developer | cache on what a gate actually read when I opt in | cache_on_observed = true and a recorded trace | the key covers observed reads, and an unobserved gate is not cached | works | CLI flags for execution; `--json` document | C-EX-15 | P2 |

| J-EX-16 | execution | developer | have a confinement change invalidate cached results | a gate's denies changes | the cache misses, because the verdict was produced under a different boundary | works | CLI flags for execution; `--json` document | C-EX-16 | P1 |

| J-EX-17 | execution | developer | never be served a cache hit for a DSN the guard would refuse | a cache entry exists for a gate whose DSN is now protected | the guard refuses before the cache is consulted | works | CLI flags for execution; `--json` document | C-EX-17 | P0 |

| J-EX-18 | execution | developer running --jobs | let gates with unrelated leases run together | two gates declare different resources | they share a sub-wave instead of being serialized | works | CLI flags for execution; `--json` document | C-EX-18 | P2 |

| J-EX-19 | execution | developer | have gate env be a requirement while ambient env is allowlisted | a gate runs with the operator's environment around it | only allowlisted variables are inherited, and the gate's own env wins | works | CLI flags for execution; `--json` document | C-EX-19 | P1 |

| J-EX-20 | execution | developer | have two gates with colliding log names keep distinct logs | gate names sanitise to the same filename | each log is disambiguated with a digest | works | CLI flags for execution; `--json` document | C-EX-20 | P2 |

| J-EV-13 | evidence | supply-chain consumer | know what the attested subject digest means | --attest | the subject names the tree digest and the predicate says it is not reproducible from a commit | works | CLI flags for evidence; `--json` document | C-EV-13 | P2 |

| J-EV-14 | evidence | supply-chain consumer | not be handed a SLSA lie | --attest | the predicate type is this tool's own, and slsa-verifier rejects it on type | works | CLI flags for evidence; `--json` document | C-EV-14 | P1 |

| J-EV-15 | evidence | supply-chain consumer | have the DSSE envelope be byte-exact | --attest | PAE counts bytes, not characters, and matches the spec | works | CLI flags for evidence; `--json` document | C-EV-15 | P2 |

| J-EV-16 | evidence | developer | have my signature survive a reformatted file | a signed manifest is re-indented or reordered | the signature still verifies, because it covers canonical JSON | works | CLI flags for evidence; `--json` document | C-EV-16 | P2 |

| J-EV-17 | evidence | developer | be told when cross-repo evidence was unsigned | a requirement with no signer resolves unsigned evidence | the evidence is accepted and the provenance line says unsigned | works | CLI flags for evidence; `--json` document | C-EV-17 | P2 |

| J-EV-18 | evidence | developer | have a broken webhook not break the run | --notify and the target is unreachable | the failure is reported and the run's exit code is unchanged | works | CLI flags for evidence; `--json` document | C-EV-18 | P2 |

| J-EV-19 | evidence | developer | know a cached verdict came from the shared store | --cache-dir and a hit | the manifest records cache_source = shared (local otherwise) | works | CLI flags for evidence; `--json` document | C-EV-19 | P2 |

| J-EV-20 | evidence | auditor | see an excused failure and its expiry in the record | a quarantined gate fails | the manifest records the quarantine date beside the failure | works | CLI flags for evidence; `--json` document | C-EV-20 | P2 |

| J-DX-13 | diagnosis | developer | not mistake an empty history for a clean trend | --trend with no recorded runs | exit 3 with a message that there is no history | works | CLI flags for diagnosis; `--json` document | C-DX-13 | P1 |

| J-DX-14 | diagnosis | developer | have graph output be diffable | --graph dot twice over the same config | byte-identical output, with quotes escaped | works | CLI flags for diagnosis; `--json` document | C-DX-14 | P2 |

| J-DX-15 | diagnosis | agent | ask what the build can do with no config at all | --capabilities on a tree whose config is refused | the document answers, because it is a fact about the build | works | CLI flags for diagnosis; `--json` document | C-DX-15 | P1 |

| J-DX-16 | diagnosis | developer | not be told a mutant was killed by the interpreter | --mutate on a gate | a mutant that does not parse is discarded, never counted as a kill | works | CLI flags for diagnosis; `--json` document | C-DX-16 | P2 |

| J-DX-17 | diagnosis | developer | know whether a negative fact still holds | --recheck | HOLDS, MOVED and UNREACHABLE are reported apart, with exit codes for each | works | CLI flags for diagnosis; `--json` document | C-DX-17 | P2 |

| J-DX-18 | diagnosis | developer | see the counts a dependency proposal rests on | --order | the co-failure counts are printed beside each proposed edge | works | CLI flags for diagnosis; `--json` document | C-DX-18 | P2 |

| J-DX-19 | diagnosis | developer | choose whether warnings fail my preflight | --doctor --strict | warnings become exit 2, errors always do | works | CLI flags for diagnosis; `--json` document | C-DX-19 | P2 |

| J-DX-20 | diagnosis | wrapper | never get prose where I asked for a document | --json with a question mode | one document with kind and exit_code, and --events is refused | works | CLI flags for diagnosis; `--json` document | C-DX-20 | P1 |


## Features, by the domain they serve


### execution: running gates honestly on this machine


#### J-EX-01 - reuse a previous result only when it is honestly the same inputs

- **What it lets you do:** reuse a previous result only when it is honestly the same inputs, started by: an unchanged gate is selected again; finished when: the gate is reported CACHED (not PASS), or re-run when anything it depends on changed.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Dagger - content-addressed incremental execution; a changed input re-runs the affected operations (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** the key covers the effective environment and input contents, not the gate's declaration.
- **Check:** `uv run pytest -q tests/test_cache.py::test_a_cached_gate_does_not_run_again` (C-EX-01).
- **Priority:** P1.


#### J-EX-02 - never be served a cached verdict for a gate that declares no inputs

- **What it lets you do:** never be served a cached verdict for a gate that declares no inputs, started by: a gate with no touches is selected twice; finished when: it runs both times, because an undeclared input is one that cannot be assumed unchanged.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** no product does this - caches by file or layer hash, so a target with no declared inputs still gets a hit (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** "declares nothing" and "declared something that matched nothing" are different, and neither is cached.
- **Check:** `uv run pytest -q tests/test_cache.py::test_a_gate_with_no_declared_inputs_is_never_cached` (C-EX-02).
- **Priority:** P1.


#### J-EX-03 - stop a hung gate without leaving its grandchildren running

- **What it lets you do:** stop a hung gate without leaving its grandchildren running, started by: a gate exceeds its timeout; finished when: the whole process group is killed and the result reports a timeout with its bound.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** plain shell + timeout(1) - kills the direct child; a suite started by the shell keeps running (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** the gate runs in its own session, so the kill covers what the shell started.
- **Check:** `uv run pytest -q tests/test_phase0.py::test_a_timeout_kills_the_whole_process_group` (C-EX-03).
- **Priority:** P0.


#### J-EX-04 - stop a run from the live view and know that nothing was verified

- **What it lets you do:** stop a run from the live view and know that nothing was verified, started by: the operator cancels from --ui-interactive; finished when: the gate's process group is killed and the result is CANCELLED, which fails the run.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Ctrl-C in a terminal - leaves the gate running against the database while the next run starts (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** cancel and timeout are reported apart, because the next move differs.
- **Check:** `uv run pytest -q tests/test_interactive.py::test_a_cancel_kills_the_gate_and_says_so` (C-EX-04).
- **Priority:** P1.


#### J-EX-05 - know which timeout bound applied and where it came from

- **What it lets you do:** know which timeout bound applied and where it came from, started by: a gate has a declared timeout, a history, or neither; finished when: each result records timeout_source and timeout_seconds (declared, default or derived).
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - a fixed per-job timeout-minutes (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a derived bound is never used below ten samples, where the p99 is the max.
- **Check:** `uv run pytest -q tests/test_runner.py::test_manifest_records_timeout_source` (C-EX-05).
- **Priority:** P2.


#### J-EX-06 - never run two gates that share one machine resource at once

- **What it lets you do:** never run two gates that share one machine resource at once, started by: two gates declare the same resource; finished when: they are placed in different sub-waves, deterministically.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - separate runners per job; nothing models a shared local database (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** gates with different leases share a sub-wave; only the same lease serializes.
- **Check:** `uv run pytest -q tests/test_schedule.py::test_two_gates_sharing_a_lease_never_overlap` (C-EX-06).
- **Priority:** P1.


#### J-EX-07 - see a gate that disagrees with itself instead of a coin-flip green

- **What it lets you do:** see a gate that disagrees with itself instead of a coin-flip green, started by: --repeat N runs each gate N times; finished when: the stability fraction is reported, and below 1.0 the gate is UNSTABLE and the run fails.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pytest-repeat - repeats tests; a mixed result is just a failure count (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** --allow-flaky excuses retry-passed flakies but never UNSTABLE.
- **Check:** `uv run pytest -q tests/test_repeat.py::test_a_gate_that_sometimes_passes_is_unstable` (C-EX-07).
- **Priority:** P1.


#### J-EX-08 - defer a known-failing gate with an expiry instead of deleting it

- **What it lets you do:** defer a known-failing gate with an expiry instead of deleting it, started by: a gate fails while quarantine_until is in the future; finished when: it still runs and still reports QUARANTINED, and stops being excused after the date.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pytest.mark.xfail - excuses a test unconditionally until someone removes the mark (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** the quarantine is reported, never silent, and the run's exit accounts for it.
- **Check:** `uv run pytest -q tests/test_quarantine.py::test_a_future_date_quarantines` (C-EX-08).
- **Priority:** P2.


#### J-EX-09 - tell a gate that failed from a gate that returned a code it said it never would

- **What it lets you do:** tell a gate that failed from a gate that returned a code it said it never would, started by: a gate declares exits = [0, 1] and exits 2; finished when: the result is a CONTRACT breach, a different finding from a tree failure.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - any non-zero step exit is one failure (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a code outside the declared alphabet is reported as a breach, not as a pass.
- **Check:** `uv run pytest -q tests/test_exits.py::test_a_code_outside_the_alphabet_is_a_breach` (C-EX-09).
- **Priority:** P1.


#### J-EX-10 - watch a tree and re-run the selection only once a change settles

- **What it lets you do:** watch a tree and re-run the selection only once a change settles, started by: files change while --watch is running; finished when: two consecutive scans agree, then the run repeats; a config change stops the watch at exit 2.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** watchexec / nodemon - re-runs on every filesystem event, often mid-write (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** a change seen in flight and settled next scan is still run (the debounce remembers it moved).
- **Check:** `uv run pytest -q tests/test_watch.py::test_the_debounce_waits_while_the_tree_is_still_moving` (C-EX-10).
- **Priority:** P2.


#### J-EX-11 - refuse to run a gate against a database that is not a scratch one

- **What it lets you do:** refuse to run a gate against a database that is not a scratch one, started by: any DSN is exported to a gate's environment; finished when: protected names, the maintenance database, an empty DSN and a DSN naming no database are refused before any command runs.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** a shell script + hope - connects to whatever DATABASE_URL says, including production (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** the database name is percent-decoded the way the driver resolves it.
- **Check:** `uv run pytest -q tests/test_guard.py::test_refuses_the_protected_production_database` (C-EX-11).
- **Priority:** P0.


#### J-EX-12 - know when a declared confinement was actually applied

- **What it lets you do:** know when a declared confinement was actually applied, started by: a gate declares denies = ["network"]; finished when: the run reports the sandbox backend that confined it, or why it did not.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - no per-step network confinement; the runner is the boundary (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** an unenforceable denial is refused at config load rather than reported as applied.
- **Check:** `uv run pytest -q tests/test_sandbox.py::test_macos_reports_the_sandbox_exec_backend` (C-EX-12).
- **Priority:** P1.


#### J-EX-13 - not waste wall clock starting gates after a failure

- **What it lets you do:** not waste wall clock starting gates after a failure, started by: --fail-fast and a gate fails; finished when: later waves are not started, and the summary names what did not run.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - cancel-in-progress stops running jobs but reports nothing per skipped job (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** the wave already in flight finishes, which is the honest boundary of the promise.
- **Check:** `uv run pytest -q tests/test_cache.py::test_fail_fast_reports_what_it_did_not_run` (C-EX-13).
- **Priority:** P1.


#### J-EX-14 - tell a run where nothing verified from one where the tree is broken

- **What it lets you do:** tell a run where nothing verified from one where the tree is broken, started by: a selection runs no gate, or every gate skips; finished when: the exit is 3 in both the shell and the JSON document.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - a workflow with all jobs skipped is green (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** the document and $? agree on the code.
- **Check:** `uv run pytest -q tests/test_exits.py::test_an_empty_selection_is_three_in_the_document_and_the_shell` (C-EX-14).
- **Priority:** P1.


#### J-EX-15 - cache on what a gate actually read when I opt in

- **What it lets you do:** cache on what a gate actually read when I opt in, started by: cache_on_observed = true and a recorded trace; finished when: the key covers observed reads, and an unobserved gate is not cached.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Dagger - keys operations by inputs, which the user must declare correctly (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** the declaration still bounds the observed set, and no trace means a miss.
- **Check:** `uv run pytest -q tests/test_cache.py::test_an_observed_key_follows_a_read_file` (C-EX-15).
- **Priority:** P2.


#### J-EX-16 - have a confinement change invalidate cached results

- **What it lets you do:** have a confinement change invalidate cached results, started by: a gate's denies changes; finished when: the cache misses, because the verdict was produced under a different boundary.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Dagger - cache keys cover the operation's inputs, not the sandbox policy (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** every verdict-bearing field of the gate is in the key by construction.
- **Check:** `uv run pytest -q tests/test_cache.py::test_a_denies_change_invalidates_the_cache` (C-EX-16).
- **Priority:** P1.


#### J-EX-17 - never be served a cache hit for a DSN the guard would refuse

- **What it lets you do:** never be served a cache hit for a DSN the guard would refuse, started by: a cache entry exists for a gate whose DSN is now protected; finished when: the guard refuses before the cache is consulted.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pre-commit - hooks run before anything else can excuse them (archived: `docs/research/sources/S05-precommit.md`).
- **Edge over the benchmark:** the guard runs before cache and before spawn.
- **Check:** `uv run pytest -q tests/test_cache.py::test_the_guard_runs_before_the_cache_is_consulted` (C-EX-17).
- **Priority:** P0.


#### J-EX-18 - let gates with unrelated leases run together

- **What it lets you do:** let gates with unrelated leases run together, started by: two gates declare different resources; finished when: they share a sub-wave instead of being serialized.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - separate runners mean nothing is shared, so nothing is learned about local resources (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** only the same lease serializes.
- **Check:** `uv run pytest -q tests/test_schedule.py::test_gates_with_distinct_leases_run_together` (C-EX-18).
- **Priority:** P2.


#### J-EX-19 - have gate env be a requirement while ambient env is allowlisted

- **What it lets you do:** have gate env be a requirement while ambient env is allowlisted, started by: a gate runs with the operator's environment around it; finished when: only allowlisted variables are inherited, and the gate's own env wins.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** tox - creates isolated environments so ambient state cannot leak in (archived: `docs/research/sources/S07-tox.md`).
- **Edge over the benchmark:** a developer's exported dev DSN cannot be used by a drop-all suite.
- **Check:** `uv run pytest -q tests/test_phase0.py::test_the_allowlist_keeps_what_a_gate_needs` (C-EX-19).
- **Priority:** P1.


#### J-EX-20 - have two gates with colliding log names keep distinct logs

- **What it lets you do:** have two gates with colliding log names keep distinct logs, started by: gate names sanitise to the same filename; finished when: each log is disambiguated with a digest.
- **Kind and domain:** new in `execution`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** just - recipe names are identifiers, so collisions cannot happen (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** sanitising is not injective, so the digest is appended only on collision.
- **Check:** `uv run pytest -q tests/test_phase0.py::test_two_gate_names_that_sanitise_alike_get_distinct_logs` (C-EX-20).
- **Priority:** P2.


### evidence: what a run records and hands to someone else


#### J-EV-01 - hand over a record that says what was verified and what was not

- **What it lets you do:** hand over a record that says what was verified and what was not, started by: a run finishes; finished when: a manifest names the tree, the commit, every gate's status, and the reason for anything not verified.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - a log and a check run status; the detail is the scrollback (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** tree hash and commit are recorded apart, because a dirty tree verifies something no commit describes.
- **Check:** `uv run pytest -q tests/test_phase0.py::test_a_run_writes_a_manifest_naming_the_tree` (C-EV-01).
- **Priority:** P1.


#### J-EV-02 - read a manifest written by an older build without breaking

- **What it lets you do:** read a manifest written by an older build without breaking, started by: the tool is upgraded and reads an old run directory; finished when: older manifests stay readable, because new fields are additive with defaults.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** ad-hoc CI logs - no stable document at all (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** the JSON document and $? agree, including an escalated code.
- **Check:** `uv run pytest -q tests/test_history.py -k "missing or old or readable"` (C-EV-02).
- **Priority:** P2.


#### J-EV-03 - get a failing run in a format my tooling already understands

- **What it lets you do:** get a failing run in a format my tooling already understands, started by: --junit or --sarif is asked for; finished when: JUnit maps CACHED/FLAKY through properties and SARIF is 2.1.0 with rule ids and no invented locations.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pytest --junitxml - JUnit for tests only, with no notion of cached or flaky as distinct states (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** CACHED and FLAKY are never represented as plain PASS without a property.
- **Check:** `uv run pytest -q tests/test_export.py -k "junit or cached or flaky or propert"` (C-EV-03).
- **Priority:** P1.


#### J-EV-04 - read a recorded run as one self-contained page

- **What it lets you do:** read a recorded run as one self-contained page, started by: --report is asked for; finished when: one HTML file with no external fetch, escaped and redacted, honest about being a tail.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** CI web UI - a hosted page that dies with the service (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** CACHED, FLAKY, UNSTABLE and QUARANTINED render as themselves.
- **Check:** `uv run pytest -q tests/test_report.py -k "self or escape or redact"` (C-EV-04).
- **Priority:** P1.


#### J-EV-05 - receive the run as an in-toto Statement with a typed predicate

- **What it lets you do:** receive the run as an in-toto Statement with a typed predicate, started by: --attest is asked for; finished when: a DSSE envelope carries a Statement whose subject is the tree digest and whose predicate lists verified and notVerified gates.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** SLSA provenance tooling - provenance for builds; a test-suite run has no predicate (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** gates that are not evidence are listed under notVerified, never dropped.
- **Check:** `uv run pytest -q tests/test_attest.py::test_the_gates_that_are_not_evidence_are_named_not_dropped` (C-EV-05).
- **Priority:** P2.


#### J-EV-06 - know whether a manifest is mine and unchanged

- **What it lets you do:** know whether a manifest is mine and unchanged, started by: --sign or --verify; finished when: SIGNED (0), INVALID (1) or UNSIGNED (3), each with its own meaning.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** sha256sum in a README - a digest nobody checks against a key (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** UNSIGNED is exit 3, because an unconfigured machine is not a tampered one.
- **Check:** `uv run pytest -q tests/test_sign.py::test_an_edited_manifest_is_invalid` (C-EV-06).
- **Priority:** P1.


#### J-EV-07 - make a gate depend on another repository's gate at a commit

- **What it lets you do:** make a gate depend on another repository's gate at a commit, started by: a gate declares requires; finished when: the requirement resolves against that repository's recorded manifests, pinned by commit prefix, or fails the run.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** running both repositories by hand - remember that the other one passed (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** an unmet requirement is a FAIL, not a skip, and it is checked before the cache.
- **Check:** `uv run pytest -q tests/test_requires.py -k "pinned or commit"` (C-EV-07).
- **Priority:** P1.


#### J-EV-08 - refuse stale cross-repository evidence

- **What it lets you do:** refuse stale cross-repository evidence, started by: a requirement sets max_age_days; finished when: evidence older than the bound, or with no readable timestamp, fails with the age and the bound.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** no product does this - a passing record is accepted forever (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** a timestamp with no offset is read as UTC, not local time.
- **Check:** `uv run pytest -q tests/test_requires.py::test_stale_requires_evidence_fails` (C-EV-08).
- **Priority:** P1.


#### J-EV-09 - know exactly which commands a config will execute before I agree to them

- **What it lets you do:** know exactly which commands a config will execute before I agree to them, started by: a config changed since it was acknowledged; finished when: the run stops and names the gates added, removed or rewritten.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pre-commit autoupdate - hooks run from a config nobody re-reads (archived: `docs/research/sources/S05-precommit.md`).
- **Edge over the benchmark:** the hash covers what executes, after matrix expansion and include merging, and not comments.
- **Check:** `uv run pytest -q tests/test_trust.py::test_a_rewritten_command_is_reported_with_both_sides` (C-EV-09).
- **Priority:** P0.


#### J-EV-10 - not have a corrupt trust record silently excuse an unreviewed command

- **What it lets you do:** not have a corrupt trust record silently excuse an unreviewed command, started by: trust.json exists but cannot be parsed; finished when: the run refuses, because "no record" and "record destroyed" must not share an answer.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** ad-hoc scripts - treat a missing or unreadable state file as "first run" (archived: `docs/research/sources/S05-precommit.md`).
- **Edge over the benchmark:** an absent file is a question not yet asked; an unreadable one was answered and lost.
- **Check:** `uv run pytest -q tests/test_trust.py -k "corrupt or unreadable"` (C-EV-10).
- **Priority:** P0.


#### J-EV-11 - be told a long run finished, with links to the artifacts

- **What it lets you do:** be told a long run finished, with links to the artifacts, started by: --notify after a run; finished when: the declared targets receive a redacted payload with paths/URLs only, never secrets.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** curl in a post step - whatever the URL holds, including credentials (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** a failed notification never changes the run's exit code.
- **Check:** `uv run pytest -q tests/test_notify.py -k "include or artifact or secret"` (C-EV-11).
- **Priority:** P2.


#### J-EV-12 - keep gate logs from being committed or read by another local account

- **What it lets you do:** keep gate logs from being committed or read by another local account, started by: a run directory is created; finished when: it is mode 0700 with its own ignore rule, and a tracked run dir is warned about.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** CI logs in a hosted service - shipped off the machine, with no local hygiene question (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a filesystem without modes is not a failure.
- **Check:** `uv run pytest -q tests/test_phase0.py::test_the_run_dir_gets_its_own_gitignore` (C-EV-12).
- **Priority:** P2.


#### J-EV-13 - know what the attested subject digest means

- **What it lets you do:** know what the attested subject digest means, started by: --attest; finished when: the subject names the tree digest and the predicate says it is not reproducible from a commit.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** SLSA provenance tooling - a subject digest from a build that is reproducible from its inputs (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** a consumer recomputing from a commit would see a mismatch and call it tampering, so the document says so.
- **Check:** `uv run pytest -q tests/test_attest.py::test_the_subject_names_the_tree_and_says_the_digest_is_not_from_a_commit` (C-EV-13).
- **Priority:** P2.


#### J-EV-14 - not be handed a SLSA lie

- **What it lets you do:** not be handed a SLSA lie, started by: --attest; finished when: the predicate type is this tool's own, and slsa-verifier rejects it on type.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** SLSA tooling - expects the SLSA predicate and the fields it defines (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** a verifier's rejection is the correct outcome, not a bug.
- **Check:** `uv run pytest -q tests/test_attest.py::test_the_predicate_is_not_a_slsa_type` (C-EV-14).
- **Priority:** P1.


#### J-EV-15 - have the DSSE envelope be byte-exact

- **What it lets you do:** have the DSSE envelope be byte-exact, started by: --attest; finished when: PAE counts bytes, not characters, and matches the spec.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** in-toto tooling - requires a correct pre-authentication encoding to verify (archived: `docs/research/sources/S10-intoto-statement.md`).
- **Edge over the benchmark:** a multi-byte character would break a character-counted PAE.
- **Check:** `uv run pytest -q tests/test_attest.py::test_pae_matches_the_dsse_specification` (C-EV-15).
- **Priority:** P2.


#### J-EV-16 - have my signature survive a reformatted file

- **What it lets you do:** have my signature survive a reformatted file, started by: a signed manifest is re-indented or reordered; finished when: the signature still verifies, because it covers canonical JSON.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** sha256sum in a README - breaks on any byte change, including whitespace (archived: `docs/research/sources/S09-slsa-provenance.md`).
- **Edge over the benchmark:** canonicalisation is over the parsed document, so formatting is not part of the claim.
- **Check:** `uv run pytest -q tests/test_sign.py::test_reindenting_the_file_does_not_invalidate_it` (C-EV-16).
- **Priority:** P2.


#### J-EV-17 - be told when cross-repo evidence was unsigned

- **What it lets you do:** be told when cross-repo evidence was unsigned, started by: a requirement with no signer resolves unsigned evidence; finished when: the evidence is accepted and the provenance line says unsigned.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** running both repos by hand - assumes a pass, with no provenance question at all (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** naming a signer turns it into a hard requirement.
- **Check:** `uv run pytest -q tests/test_requires.py::test_an_unsigned_manifest_satisfies_and_says_unsigned` (C-EV-17).
- **Priority:** P2.


#### J-EV-18 - have a broken webhook not break the run

- **What it lets you do:** have a broken webhook not break the run, started by: --notify and the target is unreachable; finished when: the failure is reported and the run's exit code is unchanged.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** curl in a post step - a failed post step fails the job (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** an operator who learns a webhook can fail a build removes the notifications.
- **Check:** `uv run pytest -q tests/test_notify.py::test_an_unreachable_host_is_reported_not_raised` (C-EV-18).
- **Priority:** P2.


#### J-EV-19 - know a cached verdict came from the shared store

- **What it lets you do:** know a cached verdict came from the shared store, started by: --cache-dir and a hit; finished when: the manifest records cache_source = shared (local otherwise).
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Dagger - a shared cache is opaque about where a result came from (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** the source is recorded per result, not inferred later.
- **Check:** `uv run pytest -q tests/test_cache.py::test_run_uses_shared_cache_dir_and_records_source` (C-EV-19).
- **Priority:** P2.


#### J-EV-20 - see an excused failure and its expiry in the record

- **What it lets you do:** see an excused failure and its expiry in the record, started by: a quarantined gate fails; finished when: the manifest records the quarantine date beside the failure.
- **Kind and domain:** new in `evidence`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** pytest.mark.xfail - no expiry: the excuse lives until someone edits the file (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** the expiry is a date, and the result is reported, not silent.
- **Check:** `uv run pytest -q tests/test_quarantine.py::test_the_manifest_records_the_expiry` (C-EV-20).
- **Priority:** P2.


### diagnosis: what the recorded history answers


#### J-DX-01 - know which gate is worth its runtime

- **What it lets you do:** know which gate is worth its runtime, started by: --health; finished when: each gate has a score and the reason for it, including "passes but was never shown to fail".
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions insights - a success percentage per workflow, with no notion of whether the gate can detect anything (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a gate that passed forty runs and never failed is reported as suspect, not healthy.
- **Check:** `uv run pytest -q tests/test_history.py -k "health or score"` (C-DX-01).
- **Priority:** P1.


#### J-DX-02 - tell whether a failure is one returning defect or forty different ones

- **What it lets you do:** tell whether a failure is one returning defect or forty different ones, started by: --clusters over history; finished when: failures are grouped by normalized signature, with count and run count per cause.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** grep over logs - every occurrence looks new; timestamps and pids hide the sameness (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** a cause seen once is never called chronic.
- **Check:** `uv run pytest -q tests/test_history.py -k "cluster or signature"` (C-DX-02).
- **Priority:** P2.


#### J-DX-03 - find two gates that claim the same thing but watch different inputs

- **What it lets you do:** find two gates that claim the same thing but watch different inputs, started by: --coverage; finished when: pairs with one `proves` and never-co-moving inputs are reported with the run count.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** nobody - reads the proves lines and assumes the claims are covered (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** divergent inputs alone are not a defect; the claim is what makes it one.
- **Check:** `uv run pytest -q tests/test_coverage.py -k "diverge or claim"` (C-DX-03).
- **Priority:** P2.


#### J-DX-04 - know whether the suite got worse since it was last green

- **What it lets you do:** know whether the suite got worse since it was last green, started by: --trend; finished when: two windows (since last green, N runs, or a run id) compared for new failures, flake rises and p95 slowdowns.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** eyeballing a dashboard - a single current number with no window and no baseline (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** no history is exit 3, not a clean trend.
- **Check:** `uv run pytest -q tests/test_trend.py::test_trend_last_green_window_and_regression` (C-DX-04).
- **Priority:** P1.


#### J-DX-05 - know who last touched the lines a failure names

- **What it lets you do:** know who last touched the lines a failure names, started by: --blame; finished when: each path:line in the failing log maps to commits, newest first, and uncommitted lines get their own row.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** git blame by hand, per line - four commands and an interruption for every failure (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** only paths the log names are blamed, never the touches set.
- **Check:** `uv run pytest -q tests/test_blame.py -k "uncommitted"` (C-DX-05).
- **Priority:** P2.


#### J-DX-06 - know which changed file a failure is actually reacting to

- **What it lets you do:** know which changed file a failure is actually reacting to, started by: --attribute BASE; finished when: a bisection over subsets of the diff, every probe a real run, names the file or refuses.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** commenting out changes one by one - hours of manual edits and reruns (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** both endpoints are confirmed first; neither reproducing is reported as a span, not a guess.
- **Check:** `uv run pytest -q tests/test_attribute.py::test_a_single_culprit_is_implicated_and_the_rest_cleared` (C-DX-06).
- **Priority:** P2.


#### J-DX-07 - know what a gate costs, not just how long it takes

- **What it lets you do:** know what a gate costs, not just how long it takes, started by: --cost; finished when: each gate is priced by duration times the lease it holds, cached and skipped runs priced at zero.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** CI billing minutes - one price per minute, whatever the gate holds (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a class with no declared weight is marked unweighted, not silently priced 1.0.
- **Check:** `uv run pytest -q tests/test_cost.py -k "weight or cached"` (C-DX-07).
- **Priority:** P2.


#### J-DX-08 - scrape the history as metrics

- **What it lets you do:** scrape the history as metrics, started by: --metrics; finished when: Prometheus text with escaped names and no absent series exported as zero.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** hosted CI dashboards - a proprietary API per vendor (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a rate is the query's business; only counts are exported.
- **Check:** `uv run pytest -q tests/test_metrics.py::test_a_quote_in_a_gate_name_does_not_break_the_scrape tests/test_metrics.py::test_an_unmeasured_gate_emits_no_rate` (C-DX-08).
- **Priority:** P2.


#### J-DX-09 - know whether a recorded run reproduces

- **What it lets you do:** know whether a recorded run reproduces, started by: --replay; finished when: the same tree's gates re-run with the cache off, verdicts compared, exclusions named.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** rerunning by hand - no comparison, no cache discipline, no tree check (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** a record whose gates were all cached compared nothing, and that is exit 3.
- **Check:** `uv run pytest -q tests/test_replay.py -k "tree or cache or nothing"` (C-DX-09).
- **Priority:** P1.


#### J-DX-10 - know whether the run will work before paying for it

- **What it lets you do:** know whether the run will work before paying for it, started by: --doctor; finished when: findings with stable codes for config, touches, proofs, guards, capabilities and sandbox, executing no gate.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** running it and reading the failure - the wall clock is the feedback (archived: `docs/research/sources/S01-act.md`).
- **Edge over the benchmark:** errors exit 2, warnings exit 0 unless --strict.
- **Check:** `uv run pytest -q tests/test_doctor.py -k "executes or code"` (C-DX-10).
- **Priority:** P1.


#### J-DX-11 - see what a run would do before it does it

- **What it lets you do:** see what a run would do before it does it, started by: --plan; finished when: selection, waves, resolved commands, probes, guard/sandbox verdicts, timeout sources and cache status, executing nothing.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** make -n - prints commands, knowing nothing about resources, guards or cache (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** an empty selection is exit 3.
- **Check:** `uv run pytest -q tests/test_plan.py -k "not_run or executes or no_subprocess"` (C-DX-11).
- **Priority:** P1.


#### J-DX-12 - understand why a gate has the status it has

- **What it lets you do:** understand why a gate has the status it has, started by: --explain; finished when: a deterministic why per gate from recorded fields (or a planned explanation when nothing is recorded).
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** reading the log - re-derive the reason from prose, differently every time (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** a named run id that does not exist is exit 2, not a fallback.
- **Check:** `uv run pytest -q tests/test_explain.py::test_explain_reads_a_recorded_run` (C-DX-12).
- **Priority:** P2.


#### J-DX-13 - not mistake an empty history for a clean trend

- **What it lets you do:** not mistake an empty history for a clean trend, started by: --trend with no recorded runs; finished when: exit 3 with a message that there is no history.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions insights - shows an empty chart that reads as zero (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** no history and no regression are different findings.
- **Check:** `uv run pytest -q tests/test_trend.py::test_trend_no_history_exits_3` (C-DX-13).
- **Priority:** P1.


#### J-DX-14 - have graph output be diffable

- **What it lets you do:** have graph output be diffable, started by: --graph dot twice over the same config; finished when: byte-identical output, with quotes escaped.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Dagger - its own trace viewer, not a diffable document (archived: `docs/research/sources/S06-dagger.md`).
- **Edge over the benchmark:** a quote in a gate name must not break the document.
- **Check:** `uv run pytest -q tests/test_graph.py::test_dot_is_deterministic_and_escaped` (C-DX-14).
- **Priority:** P2.


#### J-DX-15 - ask what the build can do with no config at all

- **What it lets you do:** ask what the build can do with no config at all, started by: --capabilities on a tree whose config is refused; finished when: the document answers, because it is a fact about the build.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - needs a repository and a workflow to say anything (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** the values come from the code constants, so they cannot drift.
- **Check:** `uv run pytest -q tests/test_capabilities.py::test_capabilities_json_answers_without_a_config` (C-DX-15).
- **Priority:** P1.


#### J-DX-16 - not be told a mutant was killed by the interpreter

- **What it lets you do:** not be told a mutant was killed by the interpreter, started by: --mutate on a gate; finished when: a mutant that does not parse is discarded, never counted as a kill.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** Stryker/mutmut - mutation scores that can count parse failures as kills (archived: `docs/research/sources/S04-pytest-exit.md`).
- **Edge over the benchmark:** a score of 100% on a gate that runs true is the failure this prevents.
- **Check:** `uv run pytest -q tests/test_mutate.py::test_a_mutant_the_interpreter_cannot_parse_is_not_a_kill` (C-DX-16).
- **Priority:** P2.


#### J-DX-17 - know whether a negative fact still holds

- **What it lets you do:** know whether a negative fact still holds, started by: --recheck; finished when: HOLDS, MOVED and UNREACHABLE are reported apart, with exit codes for each.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** curl -L in the finding - follows redirects and reports 200 for a branded 404 (archived: `docs/research/sources/S02-just.md`).
- **Edge over the benchmark:** unreachable is a fact about the machine, not the finding.
- **Check:** `uv run pytest -q tests/test_recheck.py::test_an_unreachable_fact_is_not_a_failure` (C-DX-17).
- **Priority:** P2.


#### J-DX-18 - see the counts a dependency proposal rests on

- **What it lets you do:** see the counts a dependency proposal rests on, started by: --order; finished when: the co-failure counts are printed beside each proposed edge.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - a needs graph written by hand (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** correlation over a handful of runs is not causation.
- **Check:** `uv run pytest -q tests/test_history.py::test_an_edge_is_proposed_when_one_failure_implies_the_other` (C-DX-18).
- **Priority:** P2.


#### J-DX-19 - choose whether warnings fail my preflight

- **What it lets you do:** choose whether warnings fail my preflight, started by: --doctor --strict; finished when: warnings become exit 2, errors always do.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - a warning is a log annotation nobody reads (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** the default is 0 on warnings so doctor stays usable.
- **Check:** `uv run pytest -q tests/test_doctor.py::test_strict_makes_warnings_exit_two` (C-DX-19).
- **Priority:** P2.


#### J-DX-20 - never get prose where I asked for a document

- **What it lets you do:** never get prose where I asked for a document, started by: --json with a question mode; finished when: one document with kind and exit_code, and --events is refused.
- **Kind and domain:** new in `diagnosis`.
- **Status:** works. This run added or confirmed the check that proves it.
- **Benchmark:** GitHub Actions - the API returns JSON, the CLI log does not (archived: `docs/research/sources/S08-gh-actions.md`).
- **Edge over the benchmark:** a wrapper parsing prose as JSON reports success for a table.
- **Check:** `uv run pytest -q tests/test_inspect_json.py::test_list_json` (C-DX-20).
- **Priority:** P1.


## What is not here

Workflow emulation, container orchestration, accounts, a hosted service - see `aim.md`'s
non-goals. The pool of candidates that did not make the target is in
`docs/research/innovation/README.md`, with why each lost.
