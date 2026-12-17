# Synthesis: competitive landscape

## Executive synthesis

The market is crowded at execution and empty at evidence. act replays hosted
workflows, tox standardizes matrices, pre-commit dispatches hooks, just runs
targets, Dagger and Earthly make pipelines portable and incremental, and
gitleaks owns scanning. Each is good at its job, and none of them records what a
verdict rests on: a green is an exit code with a story attached by the human
reading it. For a user deciding "may I proceed", the best current product is
still a person correlating logs.

## Problem framing

Two readings of "who are the competitors": products in the same category
(local runners) or products serving the same decision (any tool that says
pass/fail). I take the second, which is why tox and pytest's exit contract are
in the sample: they shape what users expect a verdict to look like even though
they are not runners.

## Historical context and evolution

The hosted-CI era centralized the verdict and made it opaque; the local-first
reaction brought execution back (act, Dagger, Earthly) and the Python ecosystem
kept its own runners (tox, pre-commit). Supply-chain security then invented
verifiable claims (in-toto, SLSA) for artifacts, not for test runs. The market's
trajectory is toward more evidence in more places, and the missing tile is the
local test-run verdict.

## Theoretical underpinnings

Competitively, the products are differentiated by *what they make cheap*: act
makes parity cheap, Dagger makes incremental execution cheap, tox makes
environment repetition cheap. Evidence honesty is expensive to add and hard to
copy because it requires changing the core data model (every result carries its
provenance), not adding a feature. That is a moat shaped like an invariant:
`score = (jobs covered) / (jobs claimed)`, and competitors' claimed/covered
ratio is visibly below 1 for the evidence jobs (they claim a pass; the check
they run is an exit code).

Formally, a product's claim ratio is `score = covered / claimed`, and the gap `1 - score` is the market's unserved fraction; the surveyed products have `score < 1` on the evidence jobs because their claimed verdict is an exit code while the covered claim is a recorded, checkable result. The moat is an invariant, not a feature: `score` can only rise if the data model carries provenance for every result, which is a cost `O(gates)` per run and `O(1)` per added claim.

## SOTA synthesis

For each job the best product today: workflow replay - act; matrix repetition -
tox; hook management - pre-commit; incremental pipelines - Dagger; scanning -
gitleaks; exit taxonomy - pytest; provenance - SLSA tooling. The composite user
of all these still lacks one thing: a single local tool whose verdicts are
analyzed together. That is the position this product occupies.

## Contested and open questions

- Whether users want parity (act) or strictness (this tool) - both exist.
- Whether a small tool can maintain a scanner (gitleaks shows the cost) or
  should integrate one (chosen here).
- Whether the supply-chain stack will model test runs; if it does, the custom
  predicate becomes a bridge rather than an endpoint.
- Pricing: Dagger/Cloud tiers versus free local tools; unmeasured here.

## Implications for design

- Do not compete on emulation or on being a general pipeline engine.
- Integrate the mature scanner; own the verdict, the record and the analysis.
- Export into the standards ecosystem (Statement + predicate, JUnit, SARIF)
  instead of inventing a closed format.
- Keep exit codes compatible with what wrappers already expect.

## Gaps and next research

No trial accounts were run, and pricing was not archived, so claims about what
users praise or pay are conditional. Next: run act and Dagger on a real
workflow, archive their pricing pages, and read their issue trackers for the
verdict-related complaints this run only infers.
