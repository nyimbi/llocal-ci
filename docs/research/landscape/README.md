# Competitive landscape: who serves these users today

Each product, what it does job by job, what it charges, what users praise and
complain about, and which product is best at each job.

## Sources

- S01-act (nektos/act), S02-just, S05-precommit, S06-dagger, S07-tox,
  S12-earthly: product documentation of the competitors.
- S08-gh-actions: the platform most users come from.
- S03-gitleaks: the scanner these tools delegate to.
- Pricing is not archived in this run; where it matters, it is stated as the
  vendor's published model at the time of reading and marked to re-check.

## Framing

"Competitor" means a product a user could choose instead for the same decision.
Three readings: a workflow emulator (act), a general pipeline engine (Dagger,
Earthly), a task/test/hook runner (just, tox, pre-commit). I take all three,
because a user choosing between them is asking one question - *how do I know
this change is safe?* - and each answers part of it.

## What was found

| Job | Today | Who is best | Notes |
|---|---|---|---|
| run the gates locally | act (replays workflows), just (targets), tox (envs), pre-commit (hooks) | act for parity; tox for matrix | none records a verdict beyond exit status |
| decide what to re-run | Dagger/Earthly (content-addressed) | Dagger | incremental execution, but no "was this verified" question |
| keep a machine-readable record | GitHub Actions API, Dagger traces | Dagger (OTel) | traces are observability, not evidence |
| prove a gate can fail | - | nobody | the falsification job has no product |
| cross-repo dependency evidence | - | nobody | monorepo tools assume one tree |
| secrets pre-flight | gitleaks / pre-commit | gitleaks | a dedicated scanner, integrated rather than reinvented |
| exit-code contract | pytest | pytest | documented, versioned, public |
| attest the result | SLSA tooling (slsa-verifier), in-toto | the supply-chain stack | for builds; test runs are not modelled |

Costs: act, just, tox, pre-commit and gitleaks are free and open source; Dagger
and Earthly have open-source engines with commercial cloud tiers; GitHub Actions
is metered per minute for private repositories. The workaround cost - a person
correlating logs across runs - is the largest line item and the one no product
prices.

## Decisions

- Benchmarks are chosen per job: act for workflow emulation, tox for matrix
  repetition, Dagger for incremental execution, gitleaks for scanning, pytest
  for exit contracts, SLSA tooling for attestation.
- The product does not compete on emulation; it competes on the verdict.

## Rejected options

- *Buildkite/CircleCI as the primary benchmark.* Rejected for v1: they are
  hosted services whose local story is a CLI wrapper, and the archived evidence
  here is thinner. Recorded as next research.
- *Bazel/Pants/Buck as benchmarks.* They are build systems with test subcommands;
  their caching is the relevant part, already represented by Dagger, and their
  scale assumptions do not match this workspace.

## Negative results

- No product's documentation advertises per-gate evidence honesty, falsification
  proofs, or cross-run analysis of what a verdict rests on. Absence in a sample
  of eleven sources is not proof of absence in the market (F-10, F-11 are
  unresolved by construction).
- Pricing pages were not archived, so no quantitative comparison of cost is
  made; the cost claims above are marked to re-check.

## Search lanes

Emulator (act), command runner (just), matrix runner (tox), hooks
(pre-commit), pipeline engines (Dagger, Earthly), hosted reference (GitHub
Actions), scanner (gitleaks), evidence standards (SLSA, in-toto).

## Citation discharge

- "Local replication already exists": S01 (F-01).
- "Pipeline engines compete on incremental execution": S06, S12 (F-02).
- "Command runners stop at exit codes": S02 (F-03), S07 (F-04), S05 (F-05).
- "The scanner is its own product": S03 (F-08).
- "The evidence standards are supply-chain standards": S09, S10 (F-07).

## Depth review

The strongest objection is that I benchmarked documentation rather than
experiencing the products: no trial accounts were run for act, Dagger or
Earthly in this session, so "what users praise and complain about" is thin and
inferred. That is a real limitation and is recorded rather than hidden. The
conclusion it does not shake is the one about verdicts: every product's own
documentation describes execution, not evidence, and that is the claim the
target rests on.
