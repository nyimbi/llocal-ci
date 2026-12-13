# Plan: the whole change, in milestones

State: cycle 1. The target (3 domains, 20 new capabilities each) is established
and every check passes and has been proven. The product code is unchanged by
this cycle so far: the work below is the change the run will make from here.

Order rationale: groundwork once (M1), then the smallest user-visible evidence
wins (M2), then the architecture debt that everything else rides on (M3), then
the capabilities that need more design (M4), then a full re-measure and review
(M5). Each milestone leaves the product working, with the full suite and the
probe green.

## M1 - Freeze the baseline (done)

- Research archived (`docs/research/`), architecture modelled
  (`architecture-inventory.yaml`, `diagrams/`, `architecture.html`).
- 60 jobs, 64 invariants; every check passing; each proven by one deliberate
  break and restore (ledger in `docs/pfct/probe-ledger.json`).
- Baseline: 59/60 jobs working before the run (one check was mis-wired and was
  fixed here), 60/60 now.

## M2 - Evidence you can hand over (small, user-visible)

Items, each with its check added to `invariants.yaml` in the same commit:

1. **Evidence bundle** (`--bundle DIR`): copy the manifest, logs, attestation and
   signature into one directory with a README and a sha256 of each file, so a
   reviewer can open it offline. Check: a bundle contains every artifact and
   the digests verify.
2. **Redaction canary**: a test plants a secret-shaped value in a gate's output
   and asserts it appears in no export (report, JUnit, SARIF, attestation,
   notify payload). Check: the canary is absent from every rendered document.
3. **Evidence expiry** (`expires_after_days` on a run): the manifest records
   the date after which its claims may not be reused, and `requires` honours it
   for cross-repo evidence. Check: expired evidence fails.

## M3 - Decompose `cli.py` (architecture debt)

`main` is 1746 lines; every mode is a `if` branch inside it. Extract one mode
per commit into a named handler (`_run_doctor(args, ...)` and so on), starting
with the read-only question modes (lowest risk), and finish with the run path.
The CLI test suite (45 files name `cli`) is the safety net; the probe and the
full suite run after each extraction. No behaviour change is allowed in this
milestone - the extraction commits must leave every test untouched and green.

## M4 - Capabilities beyond the floor (from the innovation pool)

Chosen for evidenced pain and buildability; each gets a job, a check and a
catalog entry before it is built:

1. Run resume after a kill (`--resume`): finished gates are kept, pending ones
   start, same run id. Riskiest unknown: what a partial manifest may claim.
2. Weighted-cost budget (`--budget N`): stop starting gates past the budget and
   report the run as partial, never as complete.
3. Duration-floor suspicion: a gate that passes far below its own p1 is marked
   suspicious rather than green.
4. Deterministic scheduler replay: the manifest records wave, lease and start
   order, and a replay mode re-prints the schedule without running.
5. Fair lease aging so one long gate cannot starve another under `--jobs`.
6. Wilson interval on flake rates, printed only with the sample count.
7. Change-point detection on a gate's duration series (reported, never a
   decision).
8. Controlled causal replay between co-failing gates (replay one with the
   other disabled), with the sample size printed.
9. Gate scaffolder (`--new-gate NAME`): writes the plugin module, entry point,
   harness test and docs stub.
10. Starter config from the repository's shape (`--init`), every inferred field
    marked as inferred.

Items 6-8 are last: their value depends on samples a local history may not
have, and they must never turn into decisions.

## M5 - Re-measure and re-review

Full suite, probe, `score`, then one fresh review of every job (use and look),
the architecture, and the catalog/changes refresh. Findings become checks and
plan items; the loop repeats until `score` exits 0.

## Risks

- M3 can silently change CLI behaviour; mitigated by "tests untouched" per commit
  and by the probe.
- M4 item 1 (resume) touches manifest semantics; additive fields only, and the
  invariant that a partial run never claims a full verification.
- The floor is met with capabilities that mostly exist already; the reviewer
  may call some of them not-new against a competitor I did not survey. If so,
  they become `improve` jobs and the domain count is topped up from the pool.

## Kill list

- A statistical causal engine beyond controlled replay: samples too small.
- A GUI editor: not a job anyone here hires the tool for.
- Any capability whose only check would be "the flag exists".
