# Innovation: what should exist that no product offers yet

Candidate capabilities generated with the innovation lenses, one lens per
group, then filtered by evidence of real pain. The pool is recorded whole,
including the candidates that lost.

## Sources

- The archived product documentation: S01-act, S02-just, S03-gitleaks,
  S05-precommit, S06-dagger, S07-tox, S08-gh-actions, S09-slsa-provenance,
  S10-intoto-statement, S11-sysexits, S12-earthly.
- This repository's register and code (`docs/improvements/`, `src/llocal_ci/`),
  which records which gaps were real enough to cost a defect.

## Framing

"Innovation" here means: a capability that changes how the decision *may I
proceed* is made, not a feature that makes a command nicer to type. Two
readings: novel invention (nothing like it exists) or novel combination
(each part exists, the whole does not). I take the second as the honest
standard, because the first is rare and cannot be claimed from a documentation
sample; every candidate below says which parts exist where.

## What was found: the candidate pool

Lens in brackets. "Exists" names the closest thing in a surveyed product.

**Execution**
1. [TRIZ: separate the resource from the gate] Lease-aware scheduling that
   reorders waves by measured contention, not declaration order. Exists:
   resource leases (this tool); no product reorders by measured contention.
2. [Ideal Final Result] The runner disappears: `llocal-ci` is the only command,
   and every mode reads the same recorded truth. Exists: partially here.
3. [Outcome-driven] A run that resumes after a kill: finished gates are kept,
   pending ones start, with the same run id. Exists: none surveyed.
4. [Blue Ocean] A "budget" for weighted cost per run that stops starting gates
   when exceeded, reported honestly as partial. Exists: no product prices a run.
5. [Wardley] Cache pre-warming from a sibling checkout at the same tree.
6. [SIT: subtraction] Remove the cache: every verdict fresh, provenance still
   recorded. Rejected - speed is the reason people run it.
7. [Analogy: aviation checklists] A gate cannot be "done" until its evidence
   is signed off by the checklist of states it produced.
8. [Technology push] Deterministic replay of scheduler decisions from the
   manifest (waves, leases, starts) so a run can be audited exactly.
9. [Kano] Fair aging on leases so a long gate cannot starve another.
10. [Inversion] Fail the run if a gate passed *too fast* to have done its job
    (a duration floor derived from history), reported as suspicious.

**Evidence**
11. [TRIZ: conflict between sharing and integrity] Shared CAS cache across
    checkouts with full-key addressing (exists here), plus an integrity check
    that an entry was produced from the same gate definition.
12. [IFR] A manifest that is self-describing: subject + typed predicate +
    digest, exportable to any consumer (exists here, in-toto shaped).
13. [Outcome-driven] A diff of two runs: what changed in the tree, what changed
    in the verdicts, what was cached from where.
14. [Blue Ocean] Evidence bundles: one archive per run (manifest, logs,
    attestation, signature) that a reviewer can open offline.
15. [Wardley] A provenance chain linking each run to its predecessor.
16. [SIT] Remove the human from redaction assurance: a canary secret planted in
    a gate's output that must never appear in any export.
17. [Analogy: finance audit] A signed baseline for the ratchet, so a baseline
    edit is as reviewable as a code change.
18. [Technology push] Evidence expiry: a manifest states the date after which
    its claims may not be reused.
19. [Kano] Quarantine with an automatic expiry report, not just a date.
20. [Inversion] An export that is *deliberately* not SLSA: a custom predicate
    that verifiers reject by type (exists here) and a document explaining why.

**Analysis**
21. [TRIZ] A health score whose reasons are printed, not just the number
    (exists here: score + why).
22. [Outcome-driven] Flake rates with a confidence interval (Wilson), so
    "3/4 passed" is not read as 75%.
23. [Blue Ocean] Change-point detection over a gate's duration series: when did
    this gate start getting slower?
24. [Wardley] A causal test between co-failing gates: replay one with the other
    disabled.
25. [SIT] Remove the history: what can the current manifest alone tell you?
    (The explain mode exists here.)
26. [Analogy: security ops] Failure clustering by normalized signature
    (exists here) and per-gate entropy of signatures.
27. [Technology push] Forecast the next run's duration from history, with the
    p50 and p90.
28. [Kano] A Pareto of wasted wall-clock: which gates dominate the critical path
    (exists here as critical path; the Pareto is the increment).
29. [Inversion] What would make this gate useless? Generate the mutation that
    it cannot detect (exists here as --mutate) and rank gates by blind spots.
30. [Outcome-driven] Cross-repo dependency health: which requirements are stale,
    missing, unsigned across the workspace.

**Authoring**
31. [TRIZ] Matrix expansion without name collisions (exists here).
32. [IFR] One config file that includes many (exists here).
33. [Blue Ocean] A gate scaffolder: `new gate` writes the plugin module, entry
    point, test harness and docs section.
34. [Wardley] Schema versioning by key rather than by number (exists here).
35. [SIT] Remove the CLI: every mode addressable through one document API.
    Rejected - the CLI is the product's ergonomics.
36. [Analogy: compiler diagnostics] A config error that names the key, the file,
    the line and the fix (exists here: key + suggestion).
37. [Technology push] Infer `touches` from an observed trace and propose the
    globs (partially here: doctor reports undeclared reads).
38. [Kano] A generated starter `ci.toml` from the repository's shape.
39. [Inversion] A config that refuses to load when a gate cannot be falsified
    (exists here: require_falsification).
40. [Outcome-driven] Search over the notes, not just the flags (exists here).

## Decisions

The pool keeps every candidate, and the ones the target adopts are those whose
pain is evidenced by the register or by a surveyed product's own motivation: the
verdict/evidence family (12, 13, 14, 16, 22-23, 30), the execution-honesty family
(1, 3, 4, 8, 10) and the authoring family (31-34, 37-40). Rejected candidates are
marked above with the reason; the main rejections are features that only make
typing nicer (35) or that remove the speed that makes the tool used (6).

## Rejected options

- *Remove the cache* (6): honesty by slowness; users would stop running it.
- *Remove the CLI* (35): the CLI is where trust and selection live.
- *A full statistical causal engine* (24 as specified): the sample sizes in a
  local history cannot support it; the plan keeps a controlled replay instead.
- *A proprietary evidence format*: rejected in favour of in-toto/JUnit/SARIF.

## Negative results

- No surveyed product documents a falsification proof, an evidence expiry, or a
  cross-run provenance chain, so these are combinations rather than inventions.
  Absence in eleven sources is not proof of a market absence (F-10, F-11).
- Some candidates turned out to describe what this repository already does
  (21, 26, 29, 31, 32, 34, 36, 40). They are kept as "new relative to the
  market", which is the standard, and marked as existing here.

## Search lanes

Ten lenses, each generating candidates over all four domains: TRIZ, Ideal Final
Result, outcome-driven jobs, Blue Ocean, Wardley mapping, SIT, analogy,
technology push, Kano, inversion.

## Citation discharge

- Candidates that claim no product does them rest on the landscape findings
  (F-10, F-11) and are marked unresolved where the sample cannot prove absence.
- Candidates about standards (11, 12, 20) cite S09 and S10 directly.
- Candidates about matrix and includes cite S08 for the user-expected semantics.

## Depth review

The weakest candidates are the statistical ones (22, 23, 27): history samples
are small, so an interval or a change-point may be noise. The plan treats them as
reported statistics with explicit sample counts rather than decisions. The
strongest are the evidence ones (14, 16, 18), because their value is independent
of statistics: a bundle or a canary either exists or does not.
