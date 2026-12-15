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
- 60 jobs, 75 job checks (77 invariants in all); every check passing; each proven by one deliberate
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

## Findings from the foundation review (round 1, verdict `not yet`)

Folded into the plan as work, in the reviewer's order:

1. **Relabel and merge split families** - done: cache (6 -> 1), leases (2 -> 1),
   attestation (4 -> 1), signature (2 -> 1), requires (2 -> 1), notify (2 -> 1),
   trend (2 -> 1), doctor (2 -> 1). The 20-per-domain count is unchanged because
   the jobs the reviewer named as missing were added (below).
2. **Add the missing jobs** - done: `--falsify`/`require_falsification`,
   `--canary`/`--canary-guard`, `--changed`/`--staged`, `--affected`,
   `--no-cache`, `--only`, tier composition, the secrets gate, the ratchet gate,
   the read-only web view, plugin resolution, and what a signature without a
   public key does and does not prove.
3. **Stronger benchmarks** - partly done. Cache and lease jobs still cite
   Dagger/GitHub Actions; Bazel/Nix (cache keys), Slurm (leases), systemd
   (`SuccessExitStatus`), Drain3 (clusters), PELT/BOCPD (trend) and
   `git bisect run` (attribute) are NOT yet archived, so the strawman stands
   until their primary sources are fetched. Open.
4. **Re-cite every `sota`** - open. The reviewer found 20 of 60 citing GitHub
   Actions docs for methods they do not contain. Each must cite a source that
   contains the method or be marked unverified-provisional with its components
   and claim ids.
5. **Source the pain** - done partially: the `in_their_words` line is now
   labelled as the maintainer's words, marked provisional, because no user
   corpus exists. A real user quote needs issue-tracker archiving. Open.
6. **Catalog depth** - open: entries are generated from the target; acceptance
   criteria, success metric, non-goals and technical requirements per feature
   are still to write by hand.
7. **Header/count consistency** - done: the header no longer claims 12 per
   domain.
8. **Domain cut** - addressed by the merges (nothing is counted twice now);
   preflight still lives with history under `diagnosis`.
9. **Research depth** - open: 12 T1 vendor docs, no independent sources and no
   user voice; F-10/F-11/F-12 stay unresolved by construction.
10. **Architecture as a design** - open: the target architecture is a census
    plus rules. Where new modes live, a named owner/version for the manifest
    schema, and a finer layer cut are still to write.

Review round 2 must re-judge this revision; the run does not proceed to the
plan review until the foundation verdict is `sound`.

## Findings from the foundation review (round 2, verdict `not yet`)

1. Re-cite every `sota` (18 cite S08-gh-actions, 9 S04, 7 S02, S10 for DSSE PAE) -
   open; needs primary sources for each method family.
2. Replace strawman benchmarks (Bazel/Nix cache, ctest RESOURCE_LOCK / ninja
   pools / Bazel --local_resources leases, systemd KillMode/SuccessExitStatus,
   Drain3, PELT/BOCPD, git bisect run, TUF, Nix flake inputs, mutation testing) -
   open; same source work. Two `does` texts are wrong: watchexec HAS --debounce,
   tox composes `-e a,b` - fixed in the next target revision.
3. Deepen the research (independent sources, user corpus, pricing) - open.
4. Regenerate the catalog - done after this round (generated from the current
   target; still templated, hand-written technical notes are open).
5. Recount everything from one source of truth - done: 60 jobs, 72 job checks,
   77 invariants; the earlier 64/65 numbers in plan/commit were stale.
6. Finish merges or add `distinct_from` - partly done (8 families merged);
   51/60 jobs still have one check; open.
7. Settle what `new` means - done in aim.md: market-relative, absence claims
   provisional where unproven.
8. Reprioritise the strongest pool candidates ahead of parity features - open;
   the plan's M4 already lists them, but the target's floor still leans on
   parity capabilities.
9. Add claim ids and user evidence on the pain - open (provisional label added).
10. Re-cut or rename domains (`diagnosis` holds pre-run modes; trust sits in
    evidence) - open; a rename to `answers` and a `preflight` split is proposed.
11. Design the architecture for growth (mode-to-module map, manifest schema
    owner/version, finer layers) - open.
12. Narrow done states to what their checks prove - partly done (J-EV-01,
    J-EV-12, J-EX-21); open for the rest.
