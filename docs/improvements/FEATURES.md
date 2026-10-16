# Functional expansion — 50 capabilities for llocal-ci

This audit was written against `7df3df0`, where the tool was ~1,125 lines across eight
files. It is not that any more — 14,100 lines across 37 modules as of 2026-10-16 — and
the anchors below are `7df3df0` line numbers, so treat them as historical. The
capabilities are the durable part; `STATUS.md` carries which of the 50 have landed.

The tool answers one question — *did each declared check run, and what did it say?* — and
answers it honestly. Everything below extends the question.

The organising principle is the tool's own thesis, from README:6-10: **a check you cannot
watch run is not a check**. Each capability below is a way of making more of the
verification observable, attributable, reproducible, or cheap enough that it actually runs.
Features that merely add gates are not here; a gate is what the tool already does.

Each entry states the *mechanism* (what changes in the code) and the *lift* (what becomes
possible that is not possible now). Anchors name the file and line the change lands on.

---

## A. Verification integrity — proving the gates can fail

The `--canary` flag (`runner.py:178`) proves the dispatcher reports failure. It does not
prove any individual gate *can* fail, and it does not canary the guard (D11). This family
generalises canarying from a flag into an enforced property of every gate.

**A1. Per-gate falsifiability contract.** Each gate declares, in `ci.toml`, a mutation that
must make it fail — a file to plant, a symbol to break, a value to corrupt. The runner
applies the mutation in a scratch worktree, runs the gate, and asserts non-zero.
*Mechanism:* `Gate` gains `falsify = { mutate, expect }` (`config.py:45-61`); a new
`canary.py` drives `git worktree add` + patch + run. *Lift:* "this gate has never once
failed" becomes a detected condition rather than a suspicion. This is the single highest-
value capability in this document: the global lessons record five separate incidents where
a gate was green because it was never wired to anything.

**A2. Mutation-tested gates.** A gate that asserts a property (a schema constraint, a
route's reachability) is run against a mutated source tree; surviving mutations are
reported. *Mechanism:* reuse A1's worktree machinery with a mutation operator set
(rename symbol, invert predicate, delete branch). *Lift:* distinguishes "the test suite
passes" from "the test suite can detect this class of defect" — the difference between
Wakili's 24 unreachable `/ops/*` endpoints behind a green suite and actual coverage.

**A3. Gate canary ledger.** Every canary run appends to a signed ledger: gate, mutation,
timestamp, observed exit. *Mechanism:* JSONL under `.ci-runs/canary.jsonl`. *Lift:* a gate
whose canary has not been re-run since its last modification is flagged. Directly encodes
the "re-canary a gate after every change to it" rule.

**A4. Blind-spot detection by input-set divergence.** Two gates that claim the same
`proves` value are run against a mutation; if both survive, the mutation is in neither's
jurisdiction. *Mechanism:* group by `proves`, intersect surviving mutation sets.
*Lift:* finds the coverage hole where two gates both *look* like they cover a class.

**A5. Negative-result re-verification.** A gate whose evidence is a status code or a
negative assertion records its expected *shape*, and the tool re-checks it on a schedule.
*Mechanism:* `proves` gains a machine-checkable form; a `--recheck` mode re-runs just those.
*Lift:* the Lindela `[E:S-032]` / Fleet `[E:S-008]` class — a true negative finding whose
status line rotted to the opposite answer — becomes self-detecting.

**A6. Exit-code contract verification.** A gate declares its full exit-code alphabet
(`0` pass, `1` findings, `2` config error, `3` skipped-internally). The runner asserts the
observed code is in the declared set. *Mechanism:* `Gate.exits: tuple[int, ...]`, checked
at `runner.py:193`. *Lift:* a tool that starts exiting 2 on a config problem stops being
read as a pass. Closes D4 at the contract level rather than the counter level.

---

## B. Execution model — from a list to a graph

Today: a sequential loop over file order (`runner.py:140-204`), O(Σ t_i). This family makes
the registry a dependency graph and the runner a scheduler.

**B7. Declarative dependency graph.** `depends_on = ["db-prepare"]` replaces positional
ordering. *Mechanism:* topological sort in a new `graph.py`; `config.py:149-157` validates
that every named dependency exists. *Lift:* inserting a gate stops being an act of
positional surgery. Directly fixes D15.

**B8. Parallel execution with a bounded worker pool.** Independent gates run concurrently.
*Mechanism:* `asyncio` + `Semaphore(N)`, or a process pool; logs already go to separate
files (`runner.py:177`) so isolation is free. *Lift:* wall-clock falls from Σ t_i toward
the critical path. For a 40-gate registry this is the difference between an inner loop
nobody runs and one they do — and a check nobody runs is the failure the tool exists for.

**B9. Resource leases.** Gates declare exclusive access to a named resource (a database, a
port, a docker network). *Mechanism:* `resource = "db:wakili_svc"`; the scheduler serialises
same-resource gates while parallelising across resources. *Lift:* parallelism becomes safe
for DB-backed gates, which is where the time actually goes. Encodes the
`DeadlockDetectedError` incident as a scheduling constraint rather than an operator's
memory.

**B10. Critical-path reporting.** The summary shows which gate determined the run's
duration and what would happen if it were parallelised or removed. *Mechanism:* record
start/end per gate, compute the graph's critical path. *Lift:* CI tuning becomes an
optimisation over a measured objective instead of guesswork.

**B11. Incremental gate selection from the diff.** Gates declare the path globs they are
sensitive to; a run selects only gates whose inputs changed. *Mechanism:* `touches =
["services/**"]`; intersect with `git diff --name-only <base>`. *Lift:* the fast tier
becomes sub-second on a docs-only change, which is what makes a pre-commit hook viable.

**B12. Gate-level caching keyed by content hash.** A gate's result is reused when its
inputs (declared globs + the command + the env subset that matters) hash identically.
*Mechanism:* content-addressed cache under `.ci-runs/cache/`; a cache hit is reported as
`CACHED`, never as `PASS` — a cached result is a claim about a previous run and must be
visibly distinct from a verification that just happened. *Lift:* the ratchet's cost
becomes amortised. The reporting distinction is the whole design: conflating the two is
how a cache becomes a lie.

**B13. Fail-fast and fail-slow modes.** `--fail-fast` stops at the first failure;
`--exhaustive` (default) runs everything to give the operator the full picture. *Mechanism:*
scheduler policy. *Lift:* the inner loop gets a fast no, the pre-push run keeps the
complete result.

**B14. Retry policy per gate with flake accounting.** A gate may declare `retries = 2`; a
gate that passes only on retry is reported `FLAKY`, not `PASS`. *Mechanism:*
`Result.status` gains `FLAKY`; the summary counts it separately. *Lift:* the most common
way a CI suite lies — a flaky gate averaged into green — becomes visible. `exit_code`
(`runner.py:74-86`) treats FLAKY as non-passing unless the project opts in.

---

## C. Evidence and provenance

Today: a log file, overwritten each run (`runner.py:177`), no record of what produced it.

**C15. Run manifest.** Every run writes a manifest: git SHA, dirty-tree hash, tool version,
resolved commands, effective env (with secrets redacted), per-gate timing and exit.
*Mechanism:* `manifest.py`, written to `.ci-runs/<run-id>/manifest.json`. *Lift:* "which
code produced this green" becomes answerable, including for a dirty tree — the tree hash,
not the commit, is the identity.

**C16. Append-only run history.** Runs accumulate under a run-id directory rather than
overwriting a fixed log path. *Mechanism:* `.ci-runs/<utc-timestamp>-<sha>/`. *Lift:*
fixes D17. The previous run's evidence survives the re-run you did to look at it.

**C17. Content-addressed gate logs.** Logs stored by content hash with the manifest
referencing them, so identical output across runs is stored once. *Mechanism:* hash on
write, hardlink on match. *Lift:* history without unbounded disk growth; a 40-gate suite
run 50 times a day does not accumulate 2,000 near-identical files.

**C18. Signed gate results.** Each gate result is signed with a local key and the manifest
carries the signature. *Mechanism:* ed25519 via a dependency-free implementation or
`cryptography`. *Lift:* a run's evidence becomes transferable — a colleague or a server can
verify the claim "this passed on that tree" without trusting the reporter. This is what
makes the tool's output usable as an artifact rather than a terminal scroll.

**C19. Attestation export.** The manifest plus signatures export to in-toto / SLSA
provenance shape. *Mechanism:* a serialiser over C15+C18. *Lift:* local verification plugs
into supply-chain tooling without adopting a hosted runner. The tool's reason for existing
(README:6-10) is independence from a hosted runner; provenance export is how that
independence stops costing you the artifact a hosted runner would have produced.

**C20. Hermetic replay.** A recorded run can be re-executed from its manifest against the
same tree hash, and the tool asserts the results match. *Mechanism:* `llocal-ci --replay
<run-id>`. *Lift:* non-determinism becomes measurable. A gate that passes on replay and
failed originally is flaky by proof rather than by suspicion.

**C21. Input-tree fingerprinting per gate.** Each gate records a hash of the files it
actually read (via `fs_usage`/`dtruss` on macOS, `strace` on Linux, or a declared-glob
fallback). *Mechanism:* syscall trace around the gate. *Lift:* replaces declared `touches`
globals (B11) with observed inputs, which is the difference between a checker and a guess.

---

## D. Diagnosis — from "it failed" to "this is why"

**D22. Failure attribution across the diff.** On failure, the tool identifies which changed
file is causally implicated by bisecting the diff against the gate. *Mechanism:* apply
file subsets in a scratch worktree, binary search. *Lift:* the operator gets "this gate
fails iff `services/auth.py` is present" instead of a 40-line tail.

**D23. Failure clustering.** Across runs in the history, failures are clustered by
signature (normalised stack trace / error text) so recurring causes collapse into one
entry with a count. *Mechanism:* signature normaliser + clustering over C16. *Lift:* the
distinction between a chronic problem and a new one, which the current per-run view cannot
express.

**D24. New-vs-known failure classification.** A failure whose signature appears in the
baseline history is marked `KNOWN` with its first-seen run; a novel one is marked `NEW`.
*Mechanism:* signature index over C16. *Lift:* attention goes to what changed. Directly
mirrors the ratchet's philosophy — refuse to get worse — applied to failures rather than
counts.

**D25. Blame-aware failure mapping.** For a failed gate, map the failing lines to the
commits that last touched them. *Mechanism:* `git blame` over the gate's log-referenced
paths. *Lift:* the operator's next question ("who changed this and why") is answered in the
same report.

**D26. Gate health scoring.** Each gate gets a score from its history: pass rate, flake
rate, duration trend, canary age (A3). *Mechanism:* computed over C16. *Lift:* a gate that
has not failed in 400 runs and has no canary is a candidate for the "never once failed"
suspicion; a gate that flakes 5% is a candidate for quarantine. Neither is visible today.

**D27. Quarantine with expiry.** A flaky gate can be quarantined: it runs, reports, and
does not fail the build — for a bounded number of days, after which it fails again.
*Mechanism:* `Result.status = QUARANTINED` with an expiry in `ci.toml`. *Lift:* the
temptation to delete a flaky gate (which loses the check permanently) is replaced by a
bounded, visible deferral that forces resolution. This is the pressure-valve design that
keeps a gate from being switched off — the failure mode the tool was built to prevent.

**D28. Causal gate ordering from observed failures.** When gate B fails only in runs where
gate A also failed, the tool proposes `depends_on`. *Mechanism:* correlation over history
plus the D22 bisect. *Lift:* the dependency graph (B7) bootstraps itself from evidence
rather than from an operator's reading of the file.

---

## E. Security posture

**E29. Environment allowlist for gates.** A gate receives only declared variables plus a
small allowlist, not the operator's whole environment. *Mechanism:* build `gate_env` from
`project.env` + `gate.env` + `ALLOWED` (PATH, HOME, TMPDIR, LANG, the loader vars) instead
of `**os.environ` (`runner.py:156-162`). *Lift:* fixes D23. A repository-controlled shell
command stops being able to read every credential the operator has exported. The guard
inspects three named DSNs while the gate can read all of them; this closes that gap.

**E30. Guard on every `*_URL` / `*_DSN` / `*_CONN` variable, not a fixed three.**
*Mechanism:* pattern-match variable names in `gate_env` rather than iterating
`GUARDED_VARS` (`runner.py:32`). *Lift:* a project that adds `REPLICA_DATABASE_URL` gets
the guard automatically instead of silently. Same shape as the "control that exists is not
applied" defect — 19 call sites out of 27.

**E31. DSN normalisation to the form the driver will use.** *Mechanism:* percent-decode
before the denylist comparison (`guard.py:96-112`) — `unquote(database_name(dsn))`, and
nothing else, because libpq does not normalise trailing slashes or dot segments and
refusing shapes that cannot connect is over-refusal. *Lift:* closes D1, the S1 guard
bypass. The general form: the guard must compare names in the same normal form the driver
resolves them in, and the only way to know that form is to test it against the driver.

**E32. Guard the DSNs a gate *discovers*, not only those exported.** A gate's own config
files and `.env` files are scanned for DSN-shaped strings and checked. *Mechanism:* pre-run
scan of tracked config files for connection-string patterns, reusing `guard_dsn`.
*Lift:* closes the residual hole in D1 — the DSN hardcoded in a test module is exactly
the path that bypasses an environment guard. This is the "grep the source for the DSN too"
lesson made mechanical. (This cited `D1/D30`; the audit defines D1–D26 and never defines a
D30. The second half of the claim is real and lives in `ROADMAP.md` as E32's own exit
criterion — "a DSN hardcoded in a test module is refused before the gate runs" — so the
label pointed at nothing while the substance was recorded one document away. A citation to
a finding that does not exist is worse than no citation: it reads as load-bearing.)

**E33. Gate sandboxing by declared capability.** A gate declares what it needs (`fs:write`,
`net`, `docker`); the runner enforces it (`sandbox-exec` on macOS, `bubblewrap` on Linux).
*Mechanism:* `needs` extends to enforcement rather than detection (`registry.py:45-65`).
*Lift:* `needs` becomes a security boundary instead of a skip condition. A lint gate that
declares no network cannot exfiltrate.

**E34. Secrets-material containment in logs.** Detected secret-shaped strings in a gate log
are redacted before the tail is printed (`runner.py:199-201`). *Mechanism:* run the
configured gitleaks ruleset over the log tail. *Lift:* fixes the residual exposure in D19 —
a failing test that prints its config prints the credential into the terminal and the
scrollback.

**E35. Run-dir hygiene.** The run dir is created with a `.gitignore` containing `*`, mode
0700, and a check that it is not inside a tracked path. *Mechanism:* `cli.py:101` after
`run_dir` resolution. *Lift:* fixes D19 without relying on every project's `.gitignore`.

**E36. Untrusted-config refusal.** `ci.toml` from an untrusted branch is detected (a gate
command is arbitrary code) and the run requires an explicit acknowledgement. *Mechanism:*
compare the config's git blob hash against the last acknowledged one. *Lift:* a run of a
fetched branch stops being an unreviewed code execution with your environment.

---

## F. Observability

**F37. Structured JSON output.** `--json` emits the full run as a document. *Mechanism:* a
serialiser over `Run`/`Result` (`runner.py:48-86`). *Lift:* fixes D16. Every consumer of
this tool today is a shell script and none of them can read its result.

**F38. Live progress stream.** A machine-readable event stream (one JSON object per line)
as gates start, finish, and fail. *Mechanism:* emit on the same line-buffered stdout the CLI
already configures (`cli.py:71-73`). *Lift:* an editor, a tmux pane, or a watcher can render
progress without scraping prose. The line-buffering at `cli.py:71-73` was added for exactly
this reason; this makes the output worth consuming.

**F39. Prometheus/OpenTelemetry export.** Run and gate durations, pass/fail/flake counts
exported as metrics. *Mechanism:* optional exporter over C15. *Lift:* CI health becomes a
time series rather than a memory. Duration regressions are visible as a trend instead of
being noticed when a run finally feels slow.

**F40. Duration regression detection.** A gate whose duration exceeds its historical p95 by
a factor is flagged. *Mechanism:* statistics over C16. *Lift:* the "test suite got 4x
slower over three months and nobody noticed" failure, caught at the commit that caused it.

**F41. Terminal UI with live per-gate status.** A curses/rich view showing each gate's
state, elapsed, and the failing tail. *Mechanism:* a renderer over F38. *Lift:* the
operator watching a 10-minute run can see which gate is stuck — the D2 hang becomes visible
immediately rather than after the run fails to end. **Built, and driven** (`--ui`,
`--ui-interactive`, `ui.py`): `q` quit, `space` pause, `j`/`k` select, `enter` expand the
selected gate's log, `c` cancel the run. Cancel kills the gate's process group, and the
interactive flag is separate from `--ui` because it redirects the gates' stdin — the run's
behaviour must not depend on how it was displayed.

**F42. HTML run report.** A self-contained report with per-gate results, timings, logs, and
the diff. *Mechanism:* a templating step over C15. *Lift:* shareable evidence. A CI result
you can attach to a PR body is a different artifact from a terminal scrollback.

**F43. Slack/ntfy/webhook notification on completion.** *Mechanism:* a post-run hook.
*Lift:* the long tiers (`e2e`, `live`) become usable unattended, which is what makes them
worth having.

**F51. Web view, live and recorded.** A browser view of the same run state the terminal
renders. `--serve-live` runs the gates and serves them while they run, then exits with the
run's own code; `--serve` serves the recorded runs read-only and blocks until Ctrl-C.
*Mechanism:* a stdlib `ThreadingHTTPServer` over the same `live.RunState` the terminal view
reduces, polled through `/api/state` rather than streamed. *Lift:* a run watched from
another machine or a phone, and — the part that matters — a subscriber that joins *late*
still sees every gate, because the state is seeded from the gate list rather than learned
from events. Numbered after F47 because ids are allocated in writing order, not by section.

Three controls, each with a test that shows it can fail: loopback-only bind (`--serve-host`
refuses anything else), containment of the log path inside the run directory, and a `Host`
guard so a page the operator visits cannot reach the loopback server through their browser.
Every log byte goes through the same redactor the terminal view uses.

---

## G. Adaptive and statistical

**F44. Flake detection by repeated execution.** `--repeat N` runs each gate N times and
reports a stability fraction. *Mechanism:* scheduler over B8. *Lift:* flakiness measured
rather than inferred; a gate with 0.9 stability is quantified instead of cursed at.

**F45. Adaptive timeouts.** A gate's timeout is set from its own p99 plus headroom rather
than a fixed number. *Mechanism:* C16 history feeds D2's timeout. *Lift:* timeouts that do
not need hand-tuning and do not fire spuriously — which is the condition under which people
keep a timeout rather than disabling it.

**F46. Predictive failure warning.** A gate whose inputs changed in a way historically
correlated with its failure is flagged before the run. *Mechanism:* D28's correlation
model. *Lift:* the operator runs the expensive gate deliberately instead of discovering it.

**F47. Cost accounting per gate.** Duration × resource class, reported per run and per
commit. *Mechanism:* B9's leases plus C15 timings. *Lift:* "what does this gate cost us"
becomes a number, which is the only way a gate is ever removed on evidence rather than on
impatience.

---

## H. Ecosystem and composition

**H48. Cross-repository gate contracts.** A gate can declare a dependency on another repo's
gate having passed at a given SHA, with the attestation (C19) as the proof. *Mechanism:*
`requires = { repo = "../situ-cloudevents", gate = "types", sha = "..." }`, resolved from
the local attestation store. *Lift:* the multi-repo workspace (`~/src/pjs/*`, 80+ projects)
gets cross-repo verification without a monorepo. Today the only cross-repo mechanism is
running both by hand and remembering.

**H49. Capability negotiation between tool and project.** The tool publishes the gate
schema version and features it supports; `ci.toml` declares the minimum it requires. A
config using `falsify` on an old tool fails at load with a clear message instead of
silently ignoring the key. *Mechanism:* `schema_version` in `ci.toml`, checked in
`config.load` (`config.py:95`). *Lift:* the tool is installed editable and shared by every
project (README:15-19); the moment one project's config outruns the installed tool, the
failure is silent today. This is the version-skew defect the shared-install design creates.

**H50. Gate marketplace / registry.** Shipped gates (`gates/`, `cli.py:18-21`) are
discovered from an installed entry-point group rather than a hardcoded `LIBRARY` dict, so a
third-party package can ship gates. *Mechanism:* `importlib.metadata.entry_points`. *Lift:*
the `uses` mechanism stops being limited to what this repository contains, and the tool
becomes a platform rather than a script.

---

## The three that matter most

If only three are built:

- **A1, per-gate falsifiability.** It converts the tool's central claim from an aspiration
  into an enforced property, and it is the defect class with the most recorded incidents.
- **B8 + B7, parallel dependency-aware execution.** It is the difference between a check
  that runs and a check that does not, and "does not run" is the failure the tool exists
  to prevent.
- **E31 + E32, guard normalisation and discovered-DSN coverage.** The guard is the one
  component whose failure destroys data rather than time, and it currently has a
  one-character bypass.

## Complexity summary

| Capability | Current | After |
|---|---|---|
| Run wall-clock | O(Σ t_i) | O(critical path) with B7+B8 |
| Incremental selection | O(all gates) | O(affected gates) with B11 |
| Cached run | O(Σ t_i) | O(hash inputs) with B12 |
| Log tail | O(n) memory, `runner.py:89-94` | O(k) with `deque(maxlen=k)` |
| Failure triage | O(runs × log length), manual | O(clusters) with D23 |
| Guard comparison | O(1) exact match | O(1) normalised match |
