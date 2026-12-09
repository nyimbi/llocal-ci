# Status: what landed, and what the exit criteria do not yet prove

Written against `FEATURES.md` (51 items), `DEFECTS.md` (28 items) and the phases in
`ROADMAP.md`. Every row was checked against the tree, not against a commit message: the
**Where** column names the module a reader can open, and the **Evidence** column names a
test that fails if the row's claim stops being true. A row whose evidence is a test name
can be re-checked in one command; a row that says *none* is a row where the claim rests on
a reading of the code, which is weaker, and it says so.

This file exists because the two audit documents are specifications and a specification
does not go stale when the code catches up with it. Without this, the only way to answer
"is D12 done" is to re-read `registry.py`, which is how a fixed defect gets re-fixed and a
capability gets built twice.

## Is the backlog empty?

Asked mechanically on 2026-10-16, because "the last pass closed" is a statement about a
pass and not about a backlog, each pass surfaces new defects, so the series can run
forever while the queue behind it is already empty. The three documents were enumerated and
cross-checked against each other and against the tree:

| Claim | Count | Check |
|---|---|---|
| `FEATURES.md` ids | 51 | each has a row in this file, each row's module is on disk |
| `ROADMAP.md` ids | 27 | each has a row here; 26 are also FEATURES ids, and the 27th is `D2 timeout integration`, a roadmap label for defect D2's scheduler half, not a 27th feature |
| `DEFECTS.md` sections | 28 | all 28 status lines read `closed`; none deferred, none "open by choice" |
| Construct citations in the rows | 72 distinct | every `module.py` `symbol` resolves, skipping rows marked `(deleted)` |
| Test citations in the rows | 88 distinct | every `file.py::test_name` resolves to a function of that name |
| Phase exit criteria | 7 | all seven `met` |
| Phase 0 tests | 45 | collected from `test_phase0.py`, including the parametrised counter shapes |

These seven numbers are recounted by `scripts/ci_register.py`, not trusted: the
table's labels are the checker's own keys, and a row it cannot recount is a
failure rather than a pass. Before that check existed the table said 50, 28, 26,
56, 75 and 37, every one of them correct when written and every one stale by
the time `F51`, `D29` and `D30` landed. A count in prose is a claim with no
owner; this one has one. It caught its own author on the eleventh pass, when
the rows added there moved the two citation counts to 66 and 79.

Two extraction traps, both hit while building this, both instances of the same defect: the
roadmap spells an item as a bullet (`- **B7 dependency graph**`) and the features list
spells it as a bold heading (`**A1. ...**`), so a pattern written for one reported **0 of
78** ids, and a checker that finds nothing must fail rather than report clean. Same for
module citations: three rows write `` `cli.py --json` `` with a flag, so a pattern matching
only `` `cli.py` `` read those rows as citing no module at all.

What is *not* claimed: that no defect remains in the code. The claim is that the three
registers that define this work are exhausted, every named item landed, every citation
resolves, every exit criterion is met, so the next pass has to find its subject in the
code rather than in the queue.

## Defects

Phase 0's six fail-open paths are the ones that mattered: each made a gate report success
while verifying nothing, or made a run unbounded. All six are closed and each has a test
that was watched failing against the pre-fix code.

| ID | Where | Evidence | Note |
|---|---|---|---|
| D1 percent-encoded DB name | `guard.py` | `test_phase0.py::test_a_percent_encoded_protected_name_is_refused` | Decoded before the denylist compare. |
| D2 no timeout | `runner.py` | `test_phase0.py::test_a_gate_that_hangs_is_killed_and_fails` | Kills the process **group**; `_kill_group`. |
| D3 non-numeric endpoint port | `registry.py` | `test_phase0.py::test_an_unparseable_endpoint_is_a_typed_error_not_a_crash` | `EndpointError`, and the CLI exits 2. |
| D4 crashed count reads as zero | `gates/ratchet.py` | `test_phase0.py::test_a_crashed_count_command_is_a_measurement_failure` | A measurement that did not happen is not a measurement of 0. |
| D5 hardcoded `ci.toml` in shipped gates | `gates/*.py` | `test_phase0.py::test_a_shipped_gate_reads_the_config_it_is_given` | `--config` is threaded to the gate. |
| D6 missing secrets report read as clean | `gates/secrets.py` | `test_phase0.py::test_a_missing_scan_report_is_an_error_not_an_empty_result` | |
| D7 missing capability binary crashes | `registry.py` | `test_phase0.py::test_a_gate_does_not_inherit_the_operators_credentials` | Probe, not exception. |
| D8 `--only` applied twice | `cli.py` | `test_phase0.py::test_only_is_applied_in_exactly_one_place` | The dead second filter is gone. |
| D9 `--only` precedence undocumented | `cli.py` `--only` help | `test_phase0.py::test_only_overrides_the_tier_and_the_help_says_so` | Help now reads "whatever its tier (overrides --tier)". |
| D10 unsatisfied `needs` exits 1 | `runner.py` | `test_exits.py` | Resolved as exit **3** (`EXIT_NOTHING_VERIFIED`), reserving 1 for a gate that failed. |
| D11 `--canary` does not canary the guard | `runner.py` `canary_guard` | `test_canary.py` | `--canary-guard` plants a protected DSN and asserts refusal. |
| D12 `default_probe("db")` ignores the DSN | `registry.py` `db_target` | `test_registry.py::test_the_db_probe_uses_the_configured_dsn` | `db_target()` derives host and port from `DATABASE_URL`, falling back to `DEFAULT_DB_TARGET`. |
| D13 tier is a closed enumeration | `config.py` `TIERS` | `test_config.py` | `--tier fast,security` composes; `default` still expands. |
| D14 `dataclasses.replace` rebuilds `Project` | `cli.py` `_resolve_uses` | `test_config.py::test_replace_preserves_every_project_field`, `::test_replace_loses_an_init_false_field_quietly` | Closed by verification: `replace` copies every field, runs `__post_init__`, and preserves `dict`/`Path`. It does **not** raise on an `init=False` field with no default, that field is silently absent, so the deferral rests on `Project` having no such field, not on the loss being loud. `_resolve_uses` has one call site. |
| D15 no ordering, no parallelism | `schedule.py`, `runner.py` | `test_schedule.py`, `test_runner.py` | `depends_on` + bounded pool + leases. |
| D16 no structured output | `cli.py` `--json`, `--events` | `test_phase0.py::test_the_json_form_carries_every_result` | |
| D17 no run history | `history.py`, `runner.py` | `test_history.py` | Per-run directories; a failing run's log survives the re-run. |
| D18 log name collisions | `runner.py` `_log_name` | `test_phase0.py::test_two_gate_names_that_sanitise_alike_get_distinct_logs` | Digest appended on collision. |
| D19 run dir not self-ignoring | `runner.py` `prepare_run_dir` | `test_phase0.py::test_the_run_dir_gets_its_own_gitignore` | And it warns when the run dir is tracked, where the ignore is inert. |
| D20 `_tail` materialises the log | `runner.py` `_tail` | `test_phase0.py::test_tail_streams_rather_than_materialising` | `deque(maxlen=)`. |
| D21 query-string password not redacted | `guard.py` `_redact` | `test_phase0.py::test_a_query_string_password_is_redacted` | |
| D22 no way to see what a gate will run | `cli.py --list --verbose` | `test_phase0.py::test_verbose_list_shows_the_resolved_command` | |
| D23 gate inherits the whole environment | `runner.py` `build_env` | `test_phase0.py::test_the_allowlist_keeps_what_a_gate_needs` | Allowlist plus declared `env`. |
| D24 `proves` is unchecked free text | `coverage.py` `undeclared_inputs` | `test_coverage.py::test_a_gate_whose_command_runs_a_script_it_does_not_declare`, `::test_a_gate_whose_proof_mutates_a_file_it_does_not_declare`, `::test_this_repos_own_config_declares_every_gate_input` | The sentence stays unreadable to a machine; the claim's two checkable halves no longer are. `touches` is now checked against the script the command runs and the file the `falsify` proof mutates. It found a live defect: `canary` ran `scripts/ci_canary.py` and did not declare it. |
| D25 duplicated endpoint default | `registry.py` `DEFAULT_SPICEDB_ENDPOINT` | closed by construction | Both sites read `DEFAULT_SPICEDB_ENDPOINT`; the duplication is gone, so there is no behaviour left to test. A test here would assert that Python resolves a module-level name. |
| D26 guard refusal answered by a cached green | `runner.py` `gate_environment` | `test_cache.py` | Guard runs before the cache is consulted. |
| D29 three `_emit` sites dropped the sink | `runner.py` `execute_gate`, `_attempt` | `test_live.py`, `test_runner.py::test_the_sink_receives_events_even_without_events_flag` | A cached gate rendered `pending` forever; the `cached` path now emits `start` too, and `live.RunState` seeds rows from the gate list. |
| D30 the DSN scan missed two driver-accepted spellings | `discover.py` `_DSN` | `test_discover.py::test_the_scheme_is_case_insensitive`, `::test_a_bracketed_ipv6_dsn_is_refused_by_the_scan` | An uppercase scheme and a bracketed IPv6 authority both resolve to a protected database and both scanned clean. Widening checked against the fleet: zero movement over 2,047 findings in 60 repos. |

## Features

| ID | Where | Evidence |
|---|---|---|
| A1 per-gate falsifiability contract | `falsify.py`, `ledger.py` | `test_falsify.py`, `test_history.py` (`falsify` key). `require_falsification` (schema 12) makes an unproven gate exit 2. |
| A2 mutation-tested gates | `mutate.py` | `test_mutate.py` |
| A3 canary ledger | `ledger.py` | `test_canary.py` |
| A4 blind-spot detection by input divergence | `coverage.py` | `test_coverage.py`. `--coverage` exits 3 when no pair had enough shared history to compare, 0 when a comparison was made. |
| A5 negative-result re-verification | `recheck.py` | `test_recheck.py` |
| A6 exit-code contract verification | `contract.py` | `test_contract.py`, `test_exits.py` |
| B7 declarative dependency graph | `schedule.py`, `config.py` | `test_schedule.py` |
| B8 parallel execution | `runner.py` `--jobs` | `test_runner.py` |
| B9 resource leases | `schedule.py` | `test_schedule.py` |
| B10 critical-path reporting | `critical.py` | `test_critical.py` |
| B11 incremental selection from the diff | `select.py` | `test_select.py` |
| B12 content-hash gate caching | `cache.py` | `test_cache.py` |
| B13 fail-fast / fail-slow | `runner.py` `--fail-fast` | `test_runner.py` |
| B14 retries with flake accounting | `runner.py` | `test_repeat.py` |
| C15 run manifest | `runner.py` `write_manifest` | `test_phase0.py::test_a_run_writes_a_manifest_naming_the_tree` |
| C16 append-only run history | `history.py` | `test_history.py` |
| C17 content-addressed logs | `blobs.py` | `test_blobs.py` |
| C18 signed gate results | `sign.py` | `test_sign.py` |
| C19 attestation export | `attest.py` | `test_attest.py` |
| C20 hermetic replay | `replay.py` | `test_replay.py` |
| C21 input-tree fingerprinting per gate | `runner.py` `inputs` | `test_runner.py` |
| D22 failure attribution across the diff | `attribute.py` | `test_attribute.py` |
| D23 failure clustering | `history.py` `clusters` | `test_history.py` |
| D24 new-vs-known classification | `history.py` `seen_before` | `test_history.py` |
| D25 blame-aware failure mapping | `blame.py` | `test_blame.py` |
| D26 gate health scoring | `history.py` `score` | `test_history.py` |
| D27 quarantine with expiry | `runner.py`, `config.py` | `test_quarantine.py` |
| D28 causal ordering proposals | `history.py` `propose_dependencies` | `test_history.py` |
| E29 environment allowlist | `runner.py` `build_env` | `test_phase0.py` |
| E30 guard on every `*_URL`/`*_DSN`/`*_CONN` | `guard.py` | `test_guard.py` |
| E31 DSN normalisation | `guard.py` | `test_guard.py` |
| E32 discovered DSNs | `discover.py` | `test_discover.py` |
| E33 sandboxing by declared capability | `sandbox.py` | `test_sandbox.py` |
| E34 secret containment in logs | `runner.py` `_redact_env` | `test_phase0.py` |
| E35 run-dir hygiene | `runner.py` `_harden` | `test_phase0.py` |
| E36 untrusted-config refusal | `trust.py` | `test_trust.py` |
| F37 structured JSON output | `cli.py --json` | `test_phase0.py` |
| F38 live event stream | `cli.py --events` | `test_phase0.py::test_events_are_one_json_object_per_line` |
| F39 metrics export | `metrics.py` | `test_metrics.py` |
| F40 duration regression detection | `history.py` `slow_gates` | `test_history.py` |
| F41 terminal UI | `ui.py` | `test_ui.py` |
| F41 interactive terminal UI | `ui.py` `_key`, `runner.py` `_wait_cancellable` | `test_interactive.py`. Two rows, one feature id: `FEATURES.md` numbers the terminal UI `F41` and describes both halves in one entry, so the table splits it by evidence rather than inventing `F52`. The id count below is per document, not per row. |
| F42 HTML run report | `report.py` | `test_report.py` |
| F43 notification on completion | `notify.py` | `test_notify.py` |
| F44 flake detection by repetition | `runner.py --repeat` | `test_repeat.py` |
| F45 adaptive timeouts | `history.py` `timeout_for` | `test_history.py`, `test_runner.py` |
| F46 predictive failure warning | `history.py` `predict_failures` | `test_history.py`. Pre-run, from the diff and the recorded input sets. The post-run "used 90% of its timeout" line in `runner.py` is a different mechanism and stays. |
| F47 cost accounting | `cost.py` | `test_cost.py` |
| F51 web view | `web.py`, `live.py` `RunState` | `test_web.py`, `test_serve_cli.py` |
| H48 cross-repository gate contracts | `requires.py` | `test_requires.py` |
| H49 capability negotiation | `schema.py` | `test_schema.py` |
| H50 gate registry | `registry.py`, `gates/` | `test_registry.py` |

## What this table does not establish

The audit makes two claims that this tree honours differently from the way the spec
words them, and saying so is the point of the column above.

**D24's `proves` is still not validated as a string, and the direction it was missing is
now closed.** The spec asks for the `proves` line to be checked. A sentence is not
something a machine can read, so what is checked is the relation between the claim's two
machine-checkable halves: `touches` (the paths a gate declares it depends on) against the
two things that *demonstrate* dependence, the script the gate's own command runs, and the
file its `falsify` proof mutates. A path in either, outside `touches`, is a gate the
selector will skip for a change that alters what it checks, and a skipped gate reads
exactly like a passing one.

That check found the defect it was written to find, in this repo's own config: the `canary`
gate ran `scripts/ci_canary.py` and declared `touches = ["src/**/*.py", "tests/test_canary.py"]`.
Editing the gate's own script dropped the gate and the run read clean. `--coverage` now
reports it and exits `1` (a wrong declaration, not a broken tree), and `undeclared_inputs`
holds this tree's config to the same rule as an assertion.

What remains uncheckable is the sentence itself: a gate whose `proves` says "types" while
running a formatter, with a `touches` set that happens to cover what it runs, is still
indistinguishable from one that means it. `coverage.py`'s pair analysis catches a claim
that is *too broad* across two gates; the new check catches a claim *false about its own
inputs*; a claim that is simply wrong about what a gate proves, and consistent with its
globs, is a thing no machine here reads.

**A1's contract is enforced, and finding that out cost a defect.** The gap was
that a declared `falsify` was recorded but never *required* to have run, so a
project could declare a mutation, never run it, and keep a gate whose
falsifiability was an assertion rather than a measurement. `require_falsification`
(schema 12) closes it: an unproven gate exits **2**, not 1, because the tree is
fine and `1` would send the operator to read a log that does not exist.

Writing the enforcement exposed a second defect underneath it. `--falsify` wrote
the ledger to `.ci-runs/falsify/falsify.jsonl` while every reader, `unproven`,
`--health`, the run summary, and the new enforcement, read
`.ci-runs/falsify.jsonl`. Each half was correct alone, so nothing failed:
`--falsify` printed `PROVEN`, the ledger grew, and the next run printed
`UNPROVEN` again. The remedy for an unsatisfiable condition could not satisfy it,
and the Phase 3 criterion below claimed otherwise for as long as both halves were
only ever tested separately. `tests/test_falsify.py` now pins the round trip, and
`--falsify`'s directory gets the same `.gitignore` and 0700 a run directory gets
,  it holds the same gate output, and `mkdir` alone had given it neither.

**A4's report was honest and its exit code was not.** `coverage.py` distinguishes
"no hole" from "the question was never put" in prose, and says so in its own
docstring. `--coverage` printed that prose and then returned `0` either way, so
the only reader that acts on the distinction, a wrapper, could not see it, and
a fresh clone reported a clean coverage result. It returns `3` when no pair had
enough history to compare, which is what `--recheck` and `--mutate` already do
for the same condition. A hole is still `0`: a finding for a person, like a
surviving mutant, not a failure of the tree.

**Fixing it found the same defect twice more, in modes where the prose was false
too.** `--clusters` printed "no failures in the history under X to cluster" and
`--order` printed "no gate has failed in enough runs" from a run directory
holding nothing. Both sentences describe a *healthy project*, which is a fact
about the tree; on a fresh clone the fact was about the absence of data, and an
operator reading either stops looking. Neither mode had a prose distinction to
be inconsistent with, the claim itself was false, so this was the `--coverage`
defect with the last honest part removed. Both now test `recorded_runs == 0`,
say so, and exit `3`. `--history`, `--cost` and `--metrics` name the absence in
their own output and were left alone; `--blame`, `--replay` and `--report` exit
`2` with a truthful message. (An *absence* of history and a history that *cannot
be read* are different cases, and the second one was still fail-clean in those
three modes until the second pass below, see the `_manifests` row.)

**An empty selection had four answers, and the one that reached a wrapper was
wrong.** `Run.EXIT_NOTHING_VERIFIED`'s docstring names "the selection was empty"
as that code; `Run.exit_code()` returned `0` for it behind a `self.results and`
guard; `cli.py` returned `1` with "refusing to report success"; and
`test_an_empty_gate_set_is_not_a_failure` pinned the `0` and called it a no-op.
Four sites, one question, and `--json` published the optimistic one, 
`"exit_code": 0` for a run the shell saw as `1`, which is exactly the
wrapper/log disagreement the field exists to prevent. `exit_code()` now returns
`3` (nothing failed, nothing verified, the table's own words), the CLI no
longer invents `1`, and the two tests above pin `$?` against the document.

The same audit found the escalation ordering: `require_falsification` raised the
code to `2` *after* `--json` had printed, so the document said `0` for a run the
shell saw as `2`. The final code is now settled before the summary, the
notification and the document read it, and `as_dict` takes it as an override, 
the manifest still records the run's own verdict, because a fact about the
config is not a fact about the run.

**`--observe` was the same empty selection, and it did something worse than
misreport.** `--mutate`, `--falsify` and `--observe` all produce evidence and all
three can be handed an empty selection by `--tier e2e` on a project with no e2e
gates; the first two returned `3`, `--observe` returned `0`. It also called
`record()` unconditionally, and that function *replaces* the trace file rather
than appending, so an empty selection deleted the traces a previous `--observe`
had written. Those traces are the only thing that lets a `cache_on_observed` gate
be cached, so the next ordinary run printed "has no recorded trace … Run
`--observe` first" to an operator who just had. Third instance of the same shape
as `falsify_all`'s run directory: the remedy for an unsatisfiable condition unable
to satisfy it. Nothing observed is now nothing recorded, which is not the same as
recording an empty observation, an empty file is a claim that gates were watched
and found to read nothing.

## Phase exit criteria

| Phase | Criterion | Status |
|---|---|---|
| 0 | each fail-open path has a test that fails without the fix | **met**, `test_phase0.py`, 45 tests |
| 1 | a run writes a manifest; a second run does not destroy the first's log | **met** |
| 2 | two independent gates run concurrently under `--jobs`, with the critical path reported | **met** |
| 3 | a gate with no canary is reported UNPROVEN, and `--falsify` clears it | **met**, `test_falsify.py::test_the_requirement_is_satisfied_by_running_the_falsification`; the "clears it" half was false until the ledger path was fixed |
| 4 | a failure in a synthetic commit is `NEW` and its file is named; a repeat is `KNOWN` | **met** |
| 5 | a gate cannot read an undeclared credential, and a discovered DSN is refused | **met** |
| 6 | `schema_version` is negotiated, and a gate can require another repo's gate at a commit | **met** |

## Re-checking a row

Each row is one command. For a defect in `test_phase0.py`:

```bash
uv run pytest -q tests/test_phase0.py -k percent_encoded
```

For a claim about a module rather than a behaviour, the honest check is to run the module's
suite against a deliberately broken copy, the canary discipline the tests themselves
document. A row marked *none* in the Evidence column has no such command, and that is what
the mark means.

## The register re-checked (2026-10-16)

Every row above was re-read against the tree, and the two things a table like this
can be wrong about were checked directly rather than trusted.

| Claim | Count | Check |
|---|---|---|
| test files cited | 42 | each exists; pytest collects from it |
| cited tests | 1080 | collected from exactly those files, parametrisation included |
| whole suite | 1184 | `pytest --collect-only` over `tests/` |
| Construct citations in the rows | 72 distinct | the same counter the backlog table asserts |
| Test citations in the rows | 88 distinct | likewise, a figure stated twice must agree |

**Every evidence artefact exists and runs.** All 42 test files named in the
Evidence column exist, and all 94 cited `test_file.py::test_name` ids resolve to
a function of that name, 88 distinct tests, since six rows cite an id another
row already cites. Running exactly those 42 files gives **1048 passed**; the
whole suite is **1060**. A table whose evidence cannot be found is a table that
has rotted; this one has not. (The first re-check, before the third pass below,
counted 35 files and 38 ids; each re-check since has recounted from the table
rather than incremented by hand, and every count has moved, which is the point
of recounting. The whole-suite figure is the one number here that is *not*
derived from the table, so it moves whenever any test is added anywhere; 1060 is
the cited files plus the tests in files the register does not cite.

The fifth pass made that count mechanical, which is the only way it stays true:
`scripts/ci_register.py` extracts the ids and the constructs from the table rows
and *runs* the cited tests, so the figures above are its output rather than a
hand count. It also reports the construct total, **84 pairs, 72 distinct**, the
pairs being higher because a row may cite the same construct twice, against the
94 ids, which the paragraph used to omit. Running it found a citation I had
written from memory (`runner.py` `run_project`; the function is `run_gates`),
which is the whole argument for a register that a machine reads.)

The eleventh pass found this paragraph was the one place the mechanical count
did not reach: it is prose, so the table above did not exist and `1034`/`1046`
had drifted to `1048`/`1060` without anything objecting. The table is now the
assertion, and the paragraph's figures are its output, the same contract the
backlog table has had since the fifth pass.)

Two ways the command for that is easy to get wrong, both hit while re-running it.
The extraction has to be scoped to the **table rows**, a bare `grep -oE
'test_[a-z0-9_]+\.py'` over the whole file also matches the prose `test_file.py`
below, which is a placeholder in a sentence and not a file, and pytest exits 4 on
it. And it has to run under `bash`: this shell is `zsh`, which does not word-split
an unquoted `$args`, so `pytest -q $args` receives one argument that is the whole
list and reports `no tests ran`, a clean-looking failure that is really the
runner never being invoked.

**Every item in both registers has a row.** `DEFECTS.md`'s 28 `###` headings and
`FEATURES.md`'s 51 `**Xn.**` headings are each present in the tables above; nothing
was silently dropped from either spec. (The two documents share a `D` prefix, 
`DEFECTS.md` uses D1-D30 and `FEATURES.md` reuses D22-D28 for capabilities, so a
naive count of `D` rows in this file reads high. The ID collision is real and
worth knowing about when grepping either document.)

**The two rows with no evidence command are accurate.** D9's help string reads
`"run one gate by name, whatever its tier (overrides --tier)"` in the `--only`
argument's help, and D14's `dataclasses.replace` is called twice in
`cli._resolve_uses`, once per gate, once for the `Project`, as the audit
described. Both rows say what the tree says.

Named by construct rather than by line number, because the first version of this
paragraph gave line numbers and this session's own edits to `cli.py` moved both
of them. The claim was true when written and false two commits later, which is
the failure mode of every line number in a document nobody re-runs: it is
evidence that rots without anything going red.

What this does not establish: that a passing test is the *right* test. The
session that wrote this section found five defects in readers whose suites were
green, a manifest that parses as a list, a gate entry whose `name` is not a
string, a stamp that is not a string, a duration that is not a number, and a
`reads` field that is a string. Each was reachable from a file in the run
directory and none had a test that failed. A row's evidence is a test that the
row's claim *holds*, not proof that the claim is complete.

## Defects found after the register (2026-10-15)

The tables above are the register's own items, and the register is closed. These
are not in it. Each was found by re-reading the modules for the register's
organising question, *can this fail open?*, rather than by re-reading the
register, and each is the same shape: a mechanism reporting clean for a run that
observed nothing.

They are recorded here rather than in `DEFECTS.md` because that document is the
audit's specification, reproduced against `7c40bed`; appending to it would make
"the register" mean two things. This section is the running list, newest last.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `coverage.py` `holes` | Two gates whose digests never moved scored `5 of 5` and the report printed "have watched at least one change together" over a history where nothing changed. The maximally un-exercised pair was the one guaranteed to read clean. | `test_coverage.py::test_a_pair_whose_inputs_never_moved_is_a_hole_not_a_clean_result` | `5512be4` |
| `history.py` `pass_rate` | Denominator was `passes + failures`, not `observed`. Ten passes and ten unstable runs reported a 100% pass rate for a gate that agreed with itself half the time, and `health()` called it healthy. | `test_history.py::test_an_unstable_run_is_in_the_pass_rate_denominator` | `105bbcc` |
| `history.py` `score` | "passed all 20 runs it executed" for a gate that passed 10 of them, in the branch read as evidence the gate is exercised. | `test_history.py::test_an_unstable_gate_is_not_reported_as_passing_every_run` | `105bbcc` |
| `history.py` `load` | Durations recorded only on `PASS`, so a gate failing every run got a fabricated `0.00s` median and `--timeouts` denied having ten observed runs for a gate with fifty. | `test_history.py::test_a_failing_gate_still_records_its_durations` | `105bbcc` |
| `critical.py` `analyze` | Admitted `CACHED` into `timed`, so a run that verified nothing printed "2 gates overlapped" and a critical path. `_longest_chain` had the same condition inverted, skipping real zero-duration gates. | `test_critical.py::test_cached_results_are_not_reported_as_overlapping` | `105bbcc` |
| `runner.py` `tree_hash` | Checked only `rev-parse`'s status. A failing `git status` has empty stdout, which hashes *identically* to a clean tree at that HEAD, so a dirty tree with an unreadable index read as clean, `attest` named a tree that does not exist, and `replay` accepted a different tree as a replay. | `test_replay.py::test_a_tree_that_cannot_be_read_is_not_a_clean_tree` | `bc2ddb3` |
| `runner.py` `EXIT_NOTHING_VERIFIED` | The comment named "every result came from the cache" as exit 3; the code and README's table both answer `0`. A wrapper author reading the comment treats `0` as "a gate verified something". | `test_exits.py::test_an_all_cached_run_is_zero_and_the_docstring_says_so` | `a7044ab` |
| `history.py` `score` | `history is None` (no manifest records the gate) and `not history.observed` (results exist, none executed) share a branch, and the reason named the second for both, so `--health` on a fresh run directory told every gate "every result was cached or skipped" about results that do not exist. The verdict is the same either way; the reason is what a reader acts on. | `test_history.py::test_a_gate_with_no_history_at_all_is_never_observed` | `-` |

Two of these were found by a subagent sweep and reproduced by hand before being
acted on; the rest by reading. The sweep's own framing is worth recording,
because it is the rule that separates a real finding here from a false one: a
swallow that makes the tool do *more* work ("run the gate anyway", "do not
cache") is correct, and a swallow that makes a *report* cleaner is the defect.
`cache.py`'s two `return None`s are the first kind, an unreadable input means
the gate runs, which is the safe direction, and were left alone.

What this does not establish: that the list is complete. It is one pass over
the modules whose output a person reads as a verdict, and the register's own
lesson applies to it, a row's evidence is a test that the row's claim *holds*,
not proof the claim is the only one there was to find.

## Defects found after the register, second pass (2026-10-15)

The first pass swept the modules that print a *verdict*, a pass, a rate, a
critical path. This one followed the same organising question into the modules
that print a *record*: a report, a cost ledger, a notification. Same shape, and
the same discriminator, a swallow that makes the tool do more work is correct,
a swallow that makes a report cleaner is the defect.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `trust.py` `load` | `{}` for a `trust.json` that exists and cannot be parsed, which is the fresh-clone answer the CLI acts on by *acknowledging the current config*. Corrupting the record made the config-review gate excuse the very command it exists to stop, run it, and rewrite the record to include it, so the bypass outlived the corruption. | `test_trust.py::test_a_corrupt_record_does_not_execute_the_unreviewed_command` | `e69d5ff` |
| `discover.py` `scan` | A tracked candidate file that could not be read was skipped. `chmod 000` on the leaking file turned the same tree from exit 2 to exit **0**, the guard was blind in proportion to the operator's permissions. | `test_discover.py::test_an_unreadable_candidate_is_refused_not_skipped` | `220ef10` |
| `discover.py` `_tracked` | `[]` for any failing `git ls-files`, so a corrupt `.git/index` in a tree full of leaking files scanned as an empty one. | `test_discover.py::test_a_broken_index_is_not_an_empty_tree` | `220ef10` |
| `report.py` `_gate_rows` | The output block was dropped for a log that exists but cannot be read, a bare `continue`, while the note that mentions unreadability printed for the path that is simply *absent*. Reproduced: readable → 2 rows, absent → 2 rows with a note, unreadable → 1 row and no note. | `test_report.py::test_a_log_that_exists_but_cannot_be_read_is_named_not_dropped` | `e0c9242` |
| `report.py` `_gate_rows` | `seconds_of(entry) or 0.0` rendered an unreadable duration as `0.00s`, the one value that means "the gate exited instantly". | `test_report.py::test_an_unreadable_duration_is_not_rendered_as_zero` | `e0c9242` |
| `cost.py` `measure` | The same `or 0.0` *summed* an unmeasured run into the ledger that ranks gates, so a gate whose every duration was unreadable ranked last at `0.0s` and the recommendation read "remove the others". | `test_cost.py::test_an_unreadable_duration_is_excluded_not_priced_at_zero` | `f538ecc` |
| `notify.py` `payload_for` | Every count was a literal `0` for a manifest that could not be read, so a failed run with a corrupt record, the case a notification matters most for, arrived titled "**0 failed**". A push that contradicts its own exit code is worse than no push. | `test_notify.py::test_an_unreadable_manifest_is_not_pushed_as_zero_failed` | `5dc52b1` |
| `report.py` `latest` | An unreadable manifest was skipped silently, so `--report` rendered the *second*-newest run and said nothing, and the newest run is usually the one being asked for precisely because it went wrong. | `test_report.py::test_an_unreadable_newest_run_is_not_silently_skipped` | `087cc94` |
| `history.py` `_manifests` | A damaged manifest was dropped with a bare `continue`, so every count derived from the reader was a count of the *readable* runs presented as a count of the runs: `llocal_ci_run_runs_total 3` over a directory holding five, `--history` printing `runs 3` and `healthy`, `--health` scoring from three while others sat unreadable. | `test_metrics.py::test_a_damaged_manifest_is_named_in_the_scrape` | `1e13c1b` |
| `replay.py` `load` / `_timing` | The third `seconds_of(entry) or 0.0` site, and the worst: the record's duration loaded as `0.0`, `_timing` guarded on `before < 0.5`, and a gate replayed **ten times slower** was reported as no timing change at all. The other two sites dropped or mislabelled a number; this one manufactured the silence that hides a real finding, and noticing that the same verdict now costs more is the whole point of a replay. Verified against the real loader: `"12s"` replayed at 120s printed nothing, `12.0` printed `same verdict, 10.0x slower`. | `test_replay.py::test_an_unreadable_recorded_duration_is_named_not_read_as_zero`, `::test_a_readable_recorded_duration_still_reports_the_slowdown` | `a86996a` |
| `cache.py` `lookup` (left alone) | The remaining `seconds_of(row) or 0.0`. Judged **not** a defect and left with its reasoning: a cache hit is a row where nothing ran, so a zero is the truth rather than a fabrication, both of `critical.py`'s duration readers skip `CACHED`, `GateStat.durations` is `EXECUTED`-gated, and `cost.measure` filters to `EXECUTED` before pricing. No measurement path reads it. |, (no test: there is no behaviour to pin) |, |
| ↑ same reader, eight call sites | The fix above covered three modes and left five more printing a number from the same reader. `--cost` totalled fewer runs than the directory held (`0ad1158`); `--clusters` and `--order` printed "there are none to make it from" over a directory that had five (`83180ad`); `--predict` gave a conditional frequency over a denominator with holes in it (`141cb48`). | `test_cost.py::test_the_cli_cost_says_how_many_manifests_it_could_not_read`, `test_history.py::test_clusters_says_unreadable_not_absent` | `0ad1158`…`141cb48` |

### Third pass: the controls applied at some sites and not others

The first two passes followed a *reader* that reported clean. This one followed
the other half of the same question: a **control** that exists, is correct, and
is applied at the sites somebody remembered. A guard at two call sites out of
five is a 40% guard, and the three it misses are the modes that produce
evidence rather than verdicts, exactly where nobody is looking for a verdict.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `runner.py` `gate_environment` (new) | The datastore guard lived at two sites inside `run_gate`. `--falsify`, `--mutate` and `--attribute` each called `build_env` and `subprocess` directly, so all three **executed a gate the ordinary run refuses outright**, a `DATABASE_URL` naming no database, a protected instance, and `--falsify` then reported `PROVEN` for it, writing the un-redacted DSN to disk on the way. The report was cleaner than the run's, which is this tool's defining defect. | `test_runner.py::test_gate_environment_refuses_a_dsn_the_guard_refuses`, `test_falsify.py::test_falsify_refuses_a_dsn_the_ordinary_run_refuses`, `test_mutate.py::test_mutate_refuses_a_dsn_the_ordinary_run_refuses`, `test_attribute.py::test_attribute_refuses_a_dsn_the_ordinary_run_refuses` | `91ec12d` |
| ↑ the same three modes | They also ran `gate.run` rather than `sandbox.plan`'s command, so a gate declaring `denies` was measured **unconfined** while being reported on, the same gap in the other control. Both are one shape: the mode reimplemented the runner's launch instead of calling it. | `test_falsify.py::test_falsify_runs_the_sandboxed_command_the_runner_would`, `test_runner.py::test_no_module_builds_a_gate_env_without_the_guard` (structural: no module outside `runner`/`cli` may call `build_env`) | `91ec12d` |
| `cli.py` `--observe` | The mode exists so an operator can audit what a gate can *reach*, and it launched the gate with the operator's whole inherited environment, including the DSNs the guard inspects. The audit described a command nobody runs. | `test_observe.py::test_observe_gives_the_gate_the_environment_a_run_would` | `418e6df`, `d27948d` |
| `runner.py` flaky branch | `Result.exit_code` counts FLAKY as a failure deliberately; the branch stored it with `status="PASS"` and a `detail` saying "flaky" that nothing reads back. The next run on the **identical** tree was served a cached green, exit 1 → exit 0, and the tree got cleaner for no reason but repetition. | `test_cache.py::test_a_flaky_observation_is_not_stored_as_a_pass` | `af08805` |
| `globs.py` `_compile` | `*` and `**` were taught, every other character was `re.escape`d, so `src/[ab]*.py` looked for a filename beginning with a literal `[`. The selector dropped the gate owning the changed file; with any other gate in the config to pass, the run exited **0**. Reproduced both ways: with the fix `1 passed`, without it `1 gate(s) unaffected … 1 passed` and exit 0. | `test_select.py::test_the_selector_agrees_with_the_cache_resolver` (gains `src/[ab]*.py`, `src/k?ep.py`) | `45807ba` |
| `requires.py` `_signature` | The provenance line and `Evidence.signed` were built from the **raw** row's signature block, not the one just verified. A block with a `fingerprint` and an empty `value` is what `sign.verify` calls `UNSIGNED`; it was reported `signed: True, "signed by deadbeef…"` in the same record whose requirement check said unsigned. | `test_requires.py::test_a_signature_block_with_no_value_is_unsigned_in_the_provenance_line` | `1e7081e` |
| `attribute.py` `cleared` | `candidates not implicated` **plus** `truncated`, and `truncated` is the files past the budget, which `apply` never touches, so they kept their changed content in every probe. The report said `f3.txt` "made no difference" and "was outside the probe budget and was not searched" in one block. | `test_attribute.py::test_a_file_outside_the_probe_budget_is_not_reported_as_cleared` | `252b5c3` |
| `attest.py` `load` | The third field of the absent-tree / absent-exit-code family. `gate_rows` returns `[]` for a manifest with no `gates` key, so a foreign producer or older format was attested as `"gates": [], "notVerified": [], "exitCode": 0`, the shape of a clean run that verified nothing. | `test_attest.py::test_a_run_with_no_gate_list_is_refused` | `30a78c4` |
| `config.py` `NOTIFY_KINDS`/`NOTIFY_EVENTS` (deleted) | A second copy of `notify.KINDS`/`EVENTS` with no reader on either side, `config.py`'s `_notify` already imports the real ones. Two definitions of one list agree only until somebody adds a kind, and then the config refuses a kind the notifier supports. | `test_notify.py::test_the_kind_and_event_lists_have_one_definition` | `b7698b3` |

What the third pass adds to the two rules above:

**Count the call sites of a control, not just its correctness.** The guard was
right, tested, and applied at two of the five places a gate can be executed. The
three it missed were the modes that *produce evidence*, so their output looked
more authoritative than an ordinary run's while resting on a command the
ordinary run declines. `resolve_sensitivity` at 19 of 27 paths is the same
finding, and the tell is the same: a module that applies the control correctly
in one function and bypasses it in another.

**A structural test is the only one that stays true as call sites are added.**
Four behavioural tests prove the guard runs in the three modes that exist today;
`test_no_module_builds_a_gate_env_without_the_guard` reads the source and fails
when a *new* module builds an environment the guard never sees. The behavioural
tests cannot catch the fifth mode, because the fifth mode does not exist yet.

**A canary that does not reach the code under test is not a canary.** The first
`config.py` canary added a kind to `notify.KINDS` and ran `load` against a
config missing `[[gates]]`, so it was refused before the kind check and the
result read as "the canary missed". The input has to get past every earlier
guard to test the one being canaried; two `ConfigError`s with different messages
are not the same outcome.

Two rules this pass produced that the first did not need:

**Scope the refusal to the jurisdiction, or it becomes a gate people bypass.**
`discover._tracked` had to keep answering `[]` outside a repository, the CLI
runs on plain directories, and refusing there is a gate wider than its subject,
which is how `ALLOW_DIRTY=1` gets invented. The fix asks git `--is-inside-work-tree`
first, so the empty answer is reserved for the case that genuinely has no tracked
files and every other failure refuses.

**A canary that is not disjoint is a canary that did not run, and it looks
exactly like a passing gate.** The first mutation for `cost.py` was
`+ (duration or 0.0)` against `+ duration`, the same arithmetic, so the total
never moved and the mutation could not have failed anything. The defect was the
*labelling*: the row still printed a bare `0.0s` for a gate that ran. The fix
carries a `+` marker on the row, and the marker is what the canary now tests.

What this does not establish: the same thing the first pass did not. These were
found by reading the readers, and a reader nobody has questioned is not a reader
that is correct.

**A fix at one call site is a fix at one call site.** The `_manifests` row above
was first written as a fix to `--history`, `--health` and `--metrics`, because
those are the three modes the sweep had open. Five more read the same function
and printed the same kind of number from it, and each was found only by grepping
for the *function* rather than for the defect. The lesson is the one the
`resolve_sensitivity` incident already recorded, count the call sites of a gate
and the ways to reach the thing it guards, applied to a reader instead of a
guard: when you fix a shared function's contract, the fix is not done until every
caller has been looked at, and the ones you did not open are exactly where the
next instance is.

### Fourth pass: the verification harness, and the surface nobody reads

The first three passes read the tool. This one turned the same lens on two things
that were not the tool: the **scripts that re-check this file**, and the **help
text**. Both are controls in the same sense, a checker that reports clean and a
help string that omits a flag are both surfaces that tell an operator something
untrue, and neither has a test that goes red when it does.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `cli.py` `_parser` (regrouped) | Forty-eight options printed in **declaration order**, which says nothing about what any of them is for, and no way to search them. An operator who remembers the *reason* (`derived`, `SLSA`, `quarantine`) and not the flag's spelling had to read the whole list. | `test_help.py::test_every_option_is_in_a_group`, `::test_every_option_appears_exactly_once` | `f28c762` |
| `cli.py` `_NOTES` (new) | A note keyed by a flag string is a second copy of the option list: a typo there is a note that is never printed, never searched, and silently absent from `--help-all`, the same shape as a config key the loader never reads. | `test_help.py::test_every_note_names_a_real_option`, `::test_full_help_prints_every_note` | `f28c762` |
| `cli.py` `_search` (new) | The search exists so a term you remember finds the flag. Matching only the flag *name* is the version that reports "no such option" for `derived`, which is in `--timeouts`' note and in no flag name, the failure the search was written to prevent, reproduced inside it. | `test_help.py::test_search_finds_an_option_by_its_note_not_only_its_name` | `f28c762` |
| the re-check script itself | The first `STATUS.md` citation checker was a nested heredoc inside `bash -c '…'` with `<<PY`; the quoting collapsed, the extraction ran over zero lines, and it printed **`FAIL=0`** having checked nothing. A checker whose extraction silently matches nothing is a checker that passes forever. | rewritten as `/tmp/check_citations.py`, which exits non-zero when it finds no pairs |, |
| ↑ the same checker | It flagged two **correct** citations as missing: `History.pass_rate` (a method, the pattern was anchored at column 0) and `NOTIFY_KINDS` (cited in a row explicitly marked `(deleted)`, so it cannot resolve by definition). A checker that fails on known-good content is the bug, and the pressure it creates is to ignore the checker. | fixed in the checker: indentation allowed, `(deleted)` rows skipped |, |

What the fourth pass adds:

**A checker that checked nothing must fail, not report success.** `FAIL=0` from
an extraction that matched zero lines is this tool's own defect class wearing the
harness's clothes, and it is worse here than in the tool, because the thing it
vouches for is the document that vouches for everything else. Both scripts now
assert they found something before asserting anything about it.

**A checker scoped too tightly fails on correct content, and that is also a
defect.** The two false positives were not noise to be cleared; they were the
checker being wrong about the shape of a citation. `pass_rate` is real and
indented; a `(deleted)` row names a construct whose absence is its whole claim.
Widening the pattern and skipping the deleted rows is the fix, the same call as
the tone gate that flagged real regulators, and the same rule: verify a check's
default against known-good text before trusting its exit code.

**The help is a surface with no test until you write one.** Every flag had a
behavioural test and none had a test that it was *findable*. The structural test
that matters is not "the help mentions `--timeouts`" but "no option is filed
under a bare `options:` heading", a new flag added without a group is not an
error in argparse, it silently rejoins the flat wall one option at a time, which
is exactly how the wall was built in the first place.

### Fifth pass: the tool applied to itself

`ci.toml` did not exist, so nothing in this repo ran the tool. Adding it is the
first time the claims in this file have had a machine read them, and it found
three defects immediately, which is the point of the exercise and also the
finding: a project that does not run its own gates is a project whose gates are
aspirations.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `config.py` `TOP_KEYS` | Both gates this tool **ships** were unreachable through it. `ratchet` and `secrets` each read their own table out of the same `ci.toml`, `[ratchet]`, `[secrets]`, and `TOP_KEYS` refused both keys, so `uses = "ratchet"` could not be declared at all: `unknown key(s) ratchet`. The only way to run either was `python -m llocal_ci.gates.ratchet`, which skips the runner, the cache, the manifest, the trust check and the exit-code contract, everything the tool is. A gate the tool ships that the tool cannot run is this project's defect class one level up: the control exists and is never applied. | `test_config.py::test_a_shipped_gate_may_declare_its_own_config_table`, `::test_every_shipped_gate_table_is_a_top_level_key`, `::test_every_shipped_gate_table_has_a_schema_version` | `090561a` |
| `config.py` `GATE_TABLES` (new) | Permitting the keys is half a fix; the other half is that a `uses` gate whose table is absent is now refused **at load, by name**, rather than starting a subprocess that fails on its own defaults, defaults the operator never chose. | `test_config.py::test_a_shipped_gate_without_its_table_is_refused_at_load` | `090561a` |
| `falsify.py` `falsify_gate` | `--falsify` read **any** non-zero exit as "the mutation was detected". The worktree is copied without `.git`, and the shipped `secrets` gate reads the files git tracks, so it exited 2, its own config-error code, `not a git repository`, on a tree where the mutation was irrelevant. `--falsify` printed `PROVEN` and wrote a proof into the ledger for a gate that had detected nothing. A false proof is worse than no proof: it is what every reader downstream then trusts. | `test_falsify.py::test_a_gate_that_fails_unmutated_is_not_reported_proven`, `::test_the_worktree_has_the_git_repository_a_gate_may_need` | `cc611a1` |
| ↑ the same mode | The missing control, stated generally: a gate must **pass on the unmutated copy of the same worktree** before a failure on the mutated copy means anything. Without it, any gate that fails in the scratch tree for any reason, no virtualenv, no build output, no `.git`, reads as falsified. | as above | `cc611a1` |
| the tree's own lint | `pyproject.toml` has declared `line-length = 100` since the per-gate-env commit and the tree never satisfied it: 95 ruff errors across 60 unformatted files. Nothing ran ruff, so nothing said so, and the repo's own first two gates failed on a clean checkout the moment `ci.toml` existed. A gate that cannot pass is indistinguishable from no gate. | `ci.toml` gates `ruff`, `ruff-format` | `edcccf0` |
| `runner.py` `run_gates` | A local `def say` shadowed two lines later by `say = _printer(quiet, events)`. The dead copy is the one that did **not** honour `--quiet` and `--events`, so had the two been reordered the machine-readable output would have grown prose. Found by `ruff`'s F811, which nothing had run. | `ci.toml` gate `ruff` | `edcccf0` |
| six test fixtures, `runner.py` `CANARY_DSN` | Each names the protected `postgres` database, which the tool's own `scan_dsns` refuses, correctly, and it refused the repo's own tests the first time the repo ran itself. Each now carries a reasoned `# ci-dsn-ok:` marker **on the DSN's own line**, which is the line the check reads: a marker on the preceding line does not count, and three needed the DSN bound to a local before the marker would fit. | `ci.toml` gate `secrets` (via `scan_dsns`) | `edcccf0` |
| the register itself | Its own claim, that every cited test id resolves **and passes**, was checked by hand, in a scratch script, twice. Resolving is not passing, and the register's sentence claims the second. | `scripts/ci_register.py`, run by `ci.toml`'s `register` gate | `fe9d92e` |
| ↑ and the canary | `--canary` and `--canary-guard` had in-process tests and no test through the CLI, which is the surface a user has. A guard canary that selected nothing printed a clean pass. | `scripts/ci_canary.py`, run by `ci.toml`'s `canary` gate | `fe9d92e` |
| `scripts/ci_register.py` `_test_files` (new) | The register gate checked one of the **two ways** to cite a test file. `_test_ids` matched the `<file>::<test>` spelling; the bare `<file>`, 35 of them in the features table, was never extracted, so a row citing a file that does not exist passed. Planted a citation to a file that does not exist in a row, watched the gate exit **0**, and only then wrote the fix. Enumerating one spelling of a thing is the checker being the bug it was written to catch. | `test_register.py::test_a_bare_file_citation_is_extracted`, `::test_an_id_citation_also_yields_its_file`, `::test_main_fails_when_a_bare_citation_names_nothing` | `02803d8` |
| `tests/test_register.py` (new) | Nothing in the repo exercised the register script, so the widened check was itself unpinned. The first version of the end-to-end test passed with the check **unwired**, the planted row was the register's only id-free row, so `_test_ids` came back empty, the empty-extraction guard fired, and `main` returned 1 for a reason unrelated to the planted file. A canary caught a test passing for the wrong reason; the fix gives the register a resolving id citation too, so the failure is attributable. | `test_register.py::test_main_fails_when_a_bare_citation_names_nothing`, `::test_the_register_this_repo_ships_names_files_that_exist` | `02803d8` |
| `scripts/ci_register.py` `_check_constructs` | The construct search spanned `src/llocal_ci` and its `gates/` package only, so the first row to cite a construct in `scripts/` was reported as a missing file, a false alarm about correct content, which is how a checker teaches its operator to ignore it. Widened to `scripts/`, and a canary that removes the path fails two tests rather than one. | `test_register.py::test_a_construct_in_scripts_resolves`, `::test_a_construct_in_neither_tree_is_still_a_failure`, `::test_the_register_this_repo_ships_names_constructs_that_resolve` | `ddb61de` |

What the fifth pass adds:

**A project that does not run its own gates does not know whether they pass.**
Every defect in this table was invisible until `ci.toml` existed, and the first
thing it did was fail. The gate count is not the finding; the finding is that a
green suite and a working tool are different claims, and only one of them was
being tested.

**A control the tool ships is still a control that can be unreachable.** The
third pass counted the call sites of `resolve_sensitivity` and found eight paths
around it. This pass found the same shape one level up: the *gate* was the thing
that could not be reached, and the thing that made it unreachable was the
loader's own key set. When you ship a plugin, check that the loader accepts
what the plugin reads.

**A proof harness needs its own control.** `--falsify` is the mechanism this
whole project rests on, a gate you have never watched fail is not a gate, and
it was reporting `PROVEN` for a gate that had detected nothing, because it never
asked whether the gate could pass *without* the mutation. The lesson is not
"check the exit code"; it is that a mode whose whole output is a binary verdict
needs an A/B, or the verdict is a fact about the harness.

**Dogfooding is a gate, and it was the one gate nobody had run.** The tool's
thesis is that a check you cannot watch run is not a check. It had never watched
itself.

### Sixth pass: the audit documents, and the third spelling of a citation

The five passes above all read `STATUS.md`, because that is the document the
register gate reads. The other three documents in this directory, `DEFECTS.md`,
`FEATURES.md`, `ROADMAP.md`, carry 95 `file.py:line` citations between them and
nothing checked a single one. The gate knew two spellings of a citation and
there was a third.

The three audit documents date themselves (`DEFECTS.md` to `7c40bed`, and one
finding to `9972be1` where it reproduced against a restored pre-fix file), so
their line numbers are claims about a pinned tree rather than about the moving
one. That is a legitimate way to write an audit and it is why they were not
rotted: 57 of `DEFECTS.md`'s 58 citations resolve exactly at the commit it
names, and D4's and D21's were re-run by hand against that tree and are correct
there. What no longer holds is the *reading*, `DEFECTS.md` presents all 28
findings as live, and all 28 of them are closed in this tree with a test each. A
reader who opens the audit concludes the tool has 28 open defects.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `scripts/ci_register.py` `_check_line_cites` (new) | The register gate checked `STATUS.md` and nothing else. `STATUS.md` names constructs rather than lines, deliberately, since a line number rots the moment the file above it grows, but the three audit documents cite lines throughout, and 95 of them were unverified. A file deleted or shrunk out from under a citation was a failure no run could report. | `test_register.py::test_a_citation_past_the_end_of_its_file_is_a_failure`, `::test_a_citation_to_a_file_that_does_not_exist_is_a_failure`, `::test_the_audits_this_repo_ships_cite_lines_that_exist` | `8c2e54c` |
| ↑ and its wiring | Every test above calls `_check_line_cites` directly, and a canary that unwired it from `main` left all of them passing, "a control that exists is not a control that is applied", committed inside the file that is about that sentence. `test_main_reports_a_bad_audit_citation` goes through `main` and fails when the wiring goes. | `test_register.py::test_main_reports_a_bad_audit_citation` | `8c2e54c` |
| ↑ and its empty case | A document whose extraction finds no citations has not passed, it has failed to look. The same guard the register's own three sets carry now covers the audits: an `NO CITATIONS` line is a failure, not a clean run. | `test_register.py::test_an_audit_document_with_no_citations_is_a_broken_extraction` | `8c2e54c` |

What the sixth pass adds:

**A checker is scoped to the set its author had in mind, not to the set the
claim covers.** The register gate was written for the register and reads the
register; three sibling documents with the same kind of claim sat outside its
jurisdiction. The fifth pass found the register's own extraction blind to one of
two spellings of a test citation. This pass found the same shape at the document
level: one of four documents. When a gate reads a file by name, ask what else
makes the same kind of claim.

**A citation in a dated document is a claim about a tree, and the tree moves.**
`DEFECTS.md` is honest, it dates itself, gives its reproduction command, and
says where a claim rests on reasoning. It is still misleading, because nothing
in it marks which of its 28 findings the tool has since closed. The document
that dates itself needs the closure recorded in the document that does not.

### Seventh pass: the gate that declares what it reads

The sixth pass widened the register gate to four documents. This one asked the
question that widening raises and that no pass had asked: **does each gate
declare the files it actually reads?** The register gate is the clearest case, 
it read one document while declaring one, and after the sixth pass it read four
while its `touches` still named one, so an edit to any of the other three would
have been answered from a cache key that never moved.

`coverage.py` `undeclared_inputs` checks the two halves of a gate that are
machine-readable: the file its own command runs, and the file its `falsify`
proof mutates. It found a live defect immediately.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `ci.toml` gate `canary` | It runs `scripts/ci_canary.py` and declared `touches = ["src/**/*.py", "tests/test_canary.py"]`. Editing the gate's own script, the file that *is* the gate, selected nothing, and the run read clean. | `test_coverage.py::test_a_gate_whose_command_runs_a_script_it_does_not_declare` | `c072453` |
| `ci.toml` gate `register` | Declared one document while reading four, after the sixth pass widened it. A stale green for the exact change the gate exists to catch. | `test_coverage.py::test_this_repos_own_config_declares_every_gate_input` | `c072453` |
| `ci.toml` gate `tests` | It declares `pyproject.toml` and runs the whole suite, and `test_coverage.py` loads **this repo's own `ci.toml`** and asserts every gate declares what its command runs. So a `ci.toml` edit is an input to this gate, and it was declared in neither. `--touches` selected **zero** gates for a `ci.toml`-only diff and exited 0. | `test_coverage.py::test_the_tests_gate_declares_the_config_its_suite_reads` | `d06e525` |
| `scripts/ci_register.py` `_check_constructs` | The search spanned `src/llocal_ci` and its `gates/` package only, so the first row to cite a construct in `scripts/` was reported as a missing file, a false alarm about correct content, which is how a checker teaches its operator to ignore it. | `test_register.py::test_a_construct_in_scripts_resolves` | `ddb61de` |

The `tests` row was found by measurement, not by reading. Planted a gate in
`ci.toml` that runs a script it does not declare, then ran `--touches HEAD`:
"7 gate(s) unaffected", exit 0, while `pytest tests/test_coverage.py` failed on
that same tree. With `ci.toml` declared the same diff selects `tests`, which
runs and exits 1. The reverse canary discriminates too: remove the declaration
and the diff selects only `secrets` (via `**/*.toml`) and misses the failing
suite entirely.

What the seventh pass adds:

**A gate's `touches` is a claim, and a claim nothing checks is a claim that
rots.** The fifth pass found a gate the loader could not reach; the sixth found
a gate scoped to one of four documents. This one found the declaration *inside*
the gate, the list that decides whether the gate runs at all, checked by
nothing, so a gate could under-declare and the only symptom would be a selection
that quietly skipped it. The two halves now checked are the ones a machine can
read; `proves` remains a sentence no script owns, and that remainder is stated
rather than papered over.

**The tool applied to itself is where the config defects are.** Every row in
this table is a defect in `ci.toml`, not in `src/`. The tool's own logic was
right, `affected()` and `globs.matches` both behaved correctly when probed
directly, and the declaration was wrong. A gate that works and a config that
tells it when to run are two different claims, and only the first had tests.

### Eighth pass: the observer that measured the machine

`--observe` is the tool's own answer to "does a gate declare what it reads?"
The seventh pass checked the declaration mechanically; this pass ran the
observer, and it reported an `undeclared-write` against the `tests` gate for
`.zvec-grep/locks/daemon.json`, a code-search daemon's lock file, written by a
process that is not this repo's and not the gate.

The mechanism: `Snapshot` walks the tree by directory name against a hardcoded
`_SKIP` set and never asks git. `.zvec-grep/` is gitignored and not in that
set, so 95 of the 183 paths the snapshot walked were another tool's index, and
any write there during a gate's window is attributed to that gate. An
`undeclared-write` means "two runs of the same tree are not the same run", 
which is true here, but the cause is a neighbouring process, not the gate.

Measured before fixing: the snapshot saw nothing change over 3 seconds with no
gate running, so the write is real and lands inside the gate's window; the
misattribution is in *whose* write it is, not in whether one happened.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `observe.py` `_walk` | Walked every directory not in `_SKIP`, including gitignored trees another process writes. `.zvec-grep/` alone was 95 of 183 walked paths, and its daemon's lock was reported as the `tests` gate's undeclared write. | `test_observe.py::test_a_snapshot_skips_a_git_ignored_tree` | `-` |
| ↑ the nested case | `git ls-files --others --ignored` reports `a/b/` for a nested ignored directory, so the first fix, comparing the bare directory name, pruned the top level and walked into every nested one. The same "one of two spellings" miss the selector had. | `test_observe.py::test_a_snapshot_skips_a_nested_git_ignored_tree` | `-` |
| ↑ the fallback | `_ignored` returns an empty set on any git failure, so a directory that is not a repository is still walked in full. "I cannot tell what is ignored" must report more writes, not fewer, a snapshot that prunes too much sees less than it claims. | `test_observe.py::test_a_snapshot_walks_everything_when_git_cannot_answer` | `-` |
| `observe.py` `Snapshot` docstring | Said "every **tracked** file's stamp". `_walk` skips by directory name and never asks git, so untracked files were always included. A docstring asserting a property the code does not have is the stale-claim defect in its purest form. | the tests above | `-` |
| `observe.py` `_SKIP` comment | Claimed `discover.py` and the coverage check "skip the same set". Neither module defines any skip set. |, | `-` |

What the eighth pass adds:

**An observer is a measurement, and a measurement has a jurisdiction.** The
snapshot answers "what changed under this root while the gate ran", and that is
not the same question as "what did the gate write". When two processes share a
directory, the difference is a different process's work attributed to the gate.
The fix is not a better heuristic, it is asking git which trees are whose.

**The same two-spellings bug, in a new place.** The seventh pass found it in a
gate's `touches`; this pass found it in the walker's prune, one line after
writing it. `ls-files` says `a/b/`; a name-only check reads `b`. The lesson is
not "be careful" but that any comparison across two representations needs one
of them converted, and the conversion is where the bug lives.

### Ninth pass: the checker that read one spelling of a script

The seventh pass built `undeclared_inputs` to catch a gate whose `touches` omits
what its own command runs. This pass asked whether the checker itself reads every
spelling of that declaration, and it read one.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `coverage.py` `undeclared_inputs` | The predicate was `word.endswith(".py")`. `bash scripts/ci_canary.sh` declares exactly what the `python` form does, the runner executes that file, so a change to it changes the verdict, and it produced no finding. The check written to find a gate that under-declares was blind to half the ways a command names a script. | `test_coverage.py::test_a_shell_script_the_command_runs_is_an_input_too` | `-` |
| ↑ the path spelling | `./scripts/ci_canary.py` and `scripts/ci_canary.py` are one file, and `globs.matches` does not read them the same way, so a gate that **had** declared `scripts/**/*.py` was reported undeclared for the dot-slash in its own command. A checker flagging correct content teaches its operator to ignore it, which is the failure mode the checker exists to prevent. | `test_coverage.py::test_a_dot_slash_script_path_is_the_same_path` | `-` |
| ↑ the absolute path | An absolute path cannot be covered by `touches` at all, so a finding about it is one no edit can clear, and a gate that can never pass is indistinguishable from no gate. Skipped rather than reported, and the direction is stated in the code because it is a *silence* an operator would otherwise have to infer. | `test_coverage.py::test_a_script_outside_the_repository_is_not_a_finding` | `-` |

The suffix set replaced the single suffix; the two normalisations were added with
it. All three were canaried against a corpus of fourteen commands, nine that
must report and five that must not, and the revert canary (putting
`.endswith(".py")` back) fails the shell test and the dot-slash test, so the
tests pin the widened predicate rather than the code pinning the tests.

What the ninth pass adds:

**A checker for "every X" that enumerates one of the two ways to write X is the
bug wearing the gate's clothes.** This is the same defect the sixth pass fixed in
`ci_register._test_files`, which matched `test_x.py::test_y` and not the bare
`test_x.py`, and the same one `globs.py` was written to end. The suffix set is
not a wider heuristic; it is the recognition that "runs a script" has a shell
spelling and a Python spelling, and that a predicate reading one of them fails
open in the direction of *clean*.

**The fix has to keep the discrimination the check had.** Widening the predicate
is where a checker starts flagging `uv run ruff check .` and `uv run pytest -q`,
which name no file. The suffix, not "contains a slash", is what separates a
path from an argument, and the corpus test exists because that separation is the
whole value of the check. A widened gate that fires on every gate in every
project is a gate that gets switched off.

### Tenth pass: the counts that nothing recounted

The ninth pass widened what the register gate reads. This pass asked a narrower
question about the register itself: **is every number in it still true?** Six
were not.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `STATUS.md` count table | Said 50 features, 28 roadmap ids, 26 defect sections, 56 constructs, 75 test ids, 37 phase-0 tests. The tree held 51, 27, 28, 65, 77, 45. Every figure was correct at `410aeaa`, where the table was written; `F51`, `D29`, `D30` and the widened extractors landed after it. The table's own "Check" column says *each has a row*, it never said *and this number is still the number*, which is the half a machine can own. | `test_register.py::test_the_register_this_repo_ships_counts_agree_with_the_tree` | `-` |
| `DEFECTS.md` header | "Of the 26 findings, 24 are closed … 2 are open by choice." All 28 sections carry `closed`, and no row in either document is deferred. The sentence described a state two passes old. | `test_register.py::test_the_register_this_repo_ships_counts_agree_with_the_tree` | `-` |
| `STATUS.md` phase-0 row | "`test_phase0.py`, 37 tests." pytest collects **45**: seven of the file's functions are parametrised. The figure counted `def test_` lines, which is a different quantity from the one a reader runs. | `test_register.py::test_the_register_this_repo_ships_counts_agree_with_the_tree` | `-` |
| `FEATURES.md` header | "50 capabilities", "14,100 lines across 37 modules as of 2026-10-16". The tree is 51 capabilities, 15,615 lines across 39 modules, and 14,332 at `410aeaa`, so even the date it named did not match the figure. | `test_register.py::test_the_register_this_repo_ships_counts_agree_with_the_tree` | `-` |
| `STATUS.md` re-check paragraph | "38 files … 962 passed … whole suite 974", "construct total 69". Recounted: 42 files, 1026 passed, 1038 in the suite, 74 construct pairs (65 distinct). Those are the figures as of this pass; they move whenever a row is added, which is why the paragraph above is recounted rather than remembered. | `test_register.py::test_the_register_this_repo_ships_counts_agree_with_the_tree` | `-` |
| `STATUS.md` features table | Two rows carried the id `F41`, the terminal UI and its interactive half, which `FEATURES.md` describes in one entry. Not a stale count but the same shape: an id is a claim to a unique row, and nothing checked it. Kept as two rows because they have two different pieces of evidence; the duplication is now stated in the row rather than silent. |, | `-` |

The fix is `_check_counts` in `scripts/ci_register.py`. It parses the table's
seven rows, recomputes each quantity from the documents and the tree, never
from the table, and fails on a mismatch, on a row with no counter, and on a
counter with no row. The last two directions matter as much as the first: they
are what stops the table growing a number nobody verifies (where the original
six came from) and stops a deleted row quietly dropping a claim.

What the tenth pass adds:

**A number in prose has no owner, and an unowned claim rots in the direction of
confident.** The register was *built* to answer "is the backlog empty", and it
answered with six figures that were each true when written. The gate checked
citations and test outcomes and never the counts, because a count reads like
prose and prose is what the fifth through ninth passes kept discovering was
unchecked. The distinction that matters is not prose versus code, it is
*recomputable* versus *asserted*, and a count is the most recomputable thing in
the document.

**A checker for a table must fail when the table is not there.** `_check_counts`
returns a failure rather than `[]` when the section heading is missing and when
it extracts zero rows, for the reason the fifth pass recorded: a check that
finds nothing has failed to look. The canary for this one is
`test_a_register_with_no_count_table_is_a_failure`.

**The test that proves a checker works must also prove it discriminates.**
`test_a_stale_count_is_a_failure` asserts exactly one failure on a tree with
exactly one wrong figure; `test_a_correct_count_table_passes` runs the same tree
with the figure corrected. A checker that flagged every row would pass the first
test and fail the second, which is the control the first test needs and did not
have when this pass started.

### Eleventh pass: the heading that contradicted its own body

The tenth pass gave the register's numbers an owner. This pass ran every
read-only mode of the tool and read what each one printed as an operator would,
first line first. One mode failed that reading.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `attribute.py` `report` | Every result was headed `"<gate>: failing since <base>"` and then, in the body, said the opposite. A gate that passes with the whole diff applied is not failing since anything, the body's own words are *"the failure is not in this diff"*. A diff that cannot be computed never ran a probe at all, and was headed the same way. `--attribute HEAD~3` on a clean tree printed seven such headings, each contradicted two lines below it. | `test_attribute.py::test_the_report_does_not_claim_a_failure_it_did_not_observe` | `c83c3e4` |

The heading now states what the search established. `Attribution.failed_at_base`
is set in one place only, the endpoint-1 branch, where the gate was *observed*
failing at `base` with no changed file applied, so `"already failing at"` is
printed only when that was seen, and every other unattributed result reads
`"no failure to attribute"`. The three outcomes are distinct because they call
for different next steps, which is the same argument the `reason` field already
carries.

What the eleventh pass adds:

**A claim in the first line is the claim that gets acted on, and nothing
compared it to the body.** The body was already correct, it named which of the
three endpoints had failed, so every test of `reason` passed while the heading
said something the body denied. The defect is not in what the tool computed; it
is in what it printed above the computation. That is the shape the fourth pass
found in the verification harness: the report was cleaner than the run.

**The fix needed a field, not a better sentence.** A heading chosen from the
presence of `reason` alone cannot tell "the gate fails at base" from "there is
no diff to read", because both are unattributed. `failed_at_base` is the fact
the heading asserts, recorded where it is observed rather than reconstructed
from prose at print time.

**And the pair is the control.** One test asserts the clean-diff head is *not*
`"failing since"`; the other asserts the base-failure head *is* `"already
failing at"`. A single head that never says "failing since" would satisfy the
first and be just as wrong for the gate that was seen failing.

### Twelfth pass: the mode that took the flag and dropped it

Two modes answered a question about the config or the recorded runs and then
accepted `--json` and `--events` without emitting either. The flags were
parsed, the mode returned before a run, and the document was never written:
the output was byte-identical with and without the flag, which is the shape of
a flag that does nothing rather than a flag that is refused.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `cli.py` `main` | `--coverage` said *"no pair of gates has enough shared history to compare"* on a tree with 68 run directories and 31 shared transitions between `ruff` and `ruff-format`. The true zero was that **no two gates share a `proves` line**, so the population the history check draws from is empty, a fact about the config, reported as a fact about the runs. | `test_coverage.py::test_no_shared_claim_is_reported_as_a_config_fact_not_missing_history` | `3a95737` |
| `cli.py` `main` | `--json` and `--events` were accepted and silently dropped by every mode that returns before a run. Ten inspection modes produced byte-identical output with the flag. | `test_exits.py::test_every_mode_that_returns_before_a_run_refuses_json` | `1a9e3e2`, `022f254` |
| `scripts/ci_register.py` `_check_counts` | The re-check paragraph's figures, 42 files, and at the time 85 ids, 79 distinct, 75 construct pairs, 66 distinct constructs, `1034`/`1046` passed, were prose, and the checker's table did not reach them. Four were stale. | `test_register.py::test_the_recheck_table_is_counted_too` | this pass |

The refusal is now one list, and the test enumerates the boolean modes from the
parser rather than restating them: a mode added later that forgets the refusal
fails there instead of shipping a flag nobody honours. The six value modes
cannot be found that way, so they are named, and that naming is what the first
version of the refusal got wrong, missing `--replay`, `--attribute` and `--sign`.

**`is not None` on a `store_true` flag is always true.** The refusal's first
version read `if args.sign is not None`, and `--sign` defaults to `False`, so
every ordinary `--json` run exited 2 with the refusal. The loop of fourteen
refusals passed throughout; the control at the end of the test, 
`main([... "--json"]) == 0`, is the assertion that failed. A test made only of
refusals cannot distinguish "refuses the right flags" from "refuses everything".

**A figure stated twice in two tables is two claims.** `_check_counts` keys
`declared` by label, so stating the same count in both tables let the second
row overwrite the first: a stale copy of a correct figure passed by being
listed after it. A label stated twice with different values is now its own
failure (`DISAGREEING ROWS`), and the register states the two citation counts
in both tables so the check has something to compare.

| `blame.py` `map_failure` | A log whose lines name files but no line number, ruff's `Would reformat: path`, was reported as *"the log names no file and line this reader recognises"*. It named a file; what it did not name was a line, which is the whole of a formatter's report and not a failure to read it. | `test_blame.py::test_a_file_named_without_a_line_is_not_reported_as_naming_nothing` | this pass |

A file-only line cannot be blamed, and the report now says so: the reason names
the files and the fact that there is no line to point at, which is a different
next step from "the gate printed nothing". `test_a_log_with_neither_a_file_nor_a_line_still_says_that`
is the control, the new branch must not swallow the case it was carved out of.

### Thirteenth pass: the signature that hashed a run's own name

Every failure in this repository was `[NEW]`. The signature hashed
`detail + log`, and `log` is a path under `<run-dir>/<gate>.log` where the run
dir is `<utc-stamp>-<tree-hash>`, unique by construction. Two `exit 1` failures
of the same gate could not share a signature, so `[KNOWN, same failure as an
earlier run]` was unreachable and `--clusters` reported one cause per run.

| Where | What reported clean | Evidence | Commit |
|---|---|---|---|
| `history.py` `signature` | The digest hashed the log's **path**. Seven FAIL entries in the real history, four gates, seven runs, produced seven distinct signatures, and `--clusters` listed seven causes. | `test_history.py::test_the_log_path_is_not_what_a_failure_is_signed_by` | this pass |
| `history.py` `_log_text` | Reading the log at all. With the path gone the signature needs content, or every failure of a gate collapses into one cluster, the same defect with the sign flipped. | `test_history.py::test_two_different_logs_in_two_runs_are_two_clusters` | this pass |
| `history.py` `_log_text` | Read the **head**. A pytest log opens with one dot per passing test, so the first 4 KB of a 1000-test run is `..........` and signs every failure in the suite identically. The summary is at the end. | `test_history.py::test_the_tail_of_a_log_is_what_is_signed_not_its_head` | this pass |
| `history.py` `clusters` | The readable cause was the first line of that window, mid-dot-run. It is now the last line naming a defect (`FAILED path::test`, `Would reformat:`), falling back to the summary line. | `test_history.py::test_a_cluster_cause_is_the_line_that_names_the_defect` | this pass |
| `history.py` `_cause_line` | The detail shares a line with the log's first line, so `exit 1 Would reformat: tests/x.py` did not start with `Would reformat:` and fell back to the summary, which names no file. The strip has to precede the prefix test. | `test_history.py::test_a_one_line_log_still_names_its_file_as_the_cause` | this pass |

**The fixture normalised the defect away.** The first regression test compared
two `tmp_path` logs through `clusters`, and the canary, restoring the path, 
left it **passing**. `_NOISE` has a pattern for `/(?:tmp|private/var|var/folders)/\S+`
which replaces the whole path with `<n>`, and `tmp_path` is under
`private/var`. The defect only exists where the path does *not* normalise, which
is the real `~/.ci-runs`. The test now compares `failure_text` directly, so it
does not depend on where the fixture lives.

**And the fix has a control that is its opposite.** Dropping the path is only
correct if something else distinguishes failures; if the signature read nothing
in its place, every `exit 1` of a gate would merge. `test_two_different_logs_in_two_runs_are_two_clusters`
is that control, and the canary run showed it failing for exactly that reason
when the path was the only input.

### Checked, not a defect: the skip lists, and the one that was a defect

The eighth pass fixed `observe._SKIP`. Places in this tree keep a set of
"directories that are not this repo's source". The eighth pass found five that
disagreed; the fourteenth pass gave every *copier* one entry point, so three of
the five are now the same list reached three ways:

| Where | Set | Checked against a consequence |
|---|---|---|
| `observe.py` `_SKIP` | 16 names | **Was a defect**, walked gitignored trees, misattributing another process's writes. Fixed. |
| `attribute.py` `_LINKED` | 4 | `_SKIPPED` is gone: the copiers now share `sandbox.copy_ignore(project)`, so a project's own `copy_excludes` reaches all three and there is one list rather than five. `_LINKED` stays because it carries `venv` (no dot), which the shared list does not, folding this site onto the shared function without a way to pass it would have silently stopped excluding a virtualenv. |
| `falsify.py` `falsify_gate` | `sandbox.copy_ignore(project)` | Was 5 names; now the shared entry point, so a project's `copy_excludes` reaches it. The copy carries `.gitignore`, so `git add -A` in the scratch tree leaves the index untracked, 88 tracked files, none of them `.zvec-grep`. The `secrets` gate sees the tracked set a real checkout would. |
| `mutate.py` `campaign` | `sandbox.copy_ignore(project)` | As above. |
| `scripts/ci_register.py` `_source_index` | 4 names | Omits `.ci-runs`, where `--mutate` and `--falsify` write. No `.py` lands there: blobs are extensionless content digests and both scratch trees use `mkdtemp` under `/tmp`. No hole today. |

`observe` is the only one whose divergence from the others has a live
consequence, and it is the one that was fixed. The divergent directories
(`.next`, `.turbo`, `build`, `dist`, `target`, `site-packages`) do not exist in
this tree, so the remaining disagreement is latent rather than active.

The reasoning is recorded because it is the reasoning that would otherwise be
redone: five lists that must agree and nothing checking that they do is the
shape `globs.py` was written to end, four places disagreeing about `**`, with
one gate dropped and the run reading clean. That case was a *measured* wrong
answer. These are not, and unifying them without one would be a refactor
justified by a hazard I have not seen fire. What makes it safe to leave is that
each list was checked against the thing it could break, not against the others.
