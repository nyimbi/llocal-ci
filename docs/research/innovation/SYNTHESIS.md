# Synthesis: innovation

## Executive synthesis

The innovation space is not "more CI features"; it is making the verdict itself
a first-class, checkable object. The pool of forty candidates concentrates in
three families - evidence you can hand over, execution that is honest about
what it did, and authoring that cannot silently drop a declaration - and all
three are combinations of parts that exist separately (manifests, attestations,
locks, schemas) but not together in a local runner. The candidates chosen for
the target are the ones whose pain is evidenced in this repository's register.

## Problem framing

"Innovate" can mean invent or recombine. I take recombination as the defensible
standard for a small product: each capability names the parts that exist and
where, and the novelty is the whole. The other reading (pure invention) cannot
be established from a documentation sample, so any claim to it would be a claim
without evidence.

## Historical context and evolution

CI innovated by centralizing execution (hosted), then by decentralizing it
(local-first engines), while supply-chain security independently invented
verifiable claims for artifacts. The evolution trend is toward more claims being
machine-checkable; the natural next step is the test-run verdict, which is the
most frequent claim developers make and the least documented.

## Theoretical underpinnings

Each candidate is scored by `value = pain_evidence x frequency x (1 - 1/effort)`
informally, but the sharper structure is information-theoretic: a capability is
valuable when it increases the mutual information between the user's decision
and the true state of the tree. A cached pass adds `I = 0`; a falsification-proof
pass adds positive information because the gate has a non-zero failure
likelihood on a bad tree. Evidence bundles and expiry add information about
*when* a claim may be used, i.e. they bound its staleness. Ranking candidates by
this quantity favours honesty features over convenience features, which matches
where the register's defects clustered.

The ranking is an expected-value identity: `value = pain_evidence × frequency × (1 - 1/effort)`, and the information-theoretic reading is `value ∝ I(decision; tree state)`, where a cached pass contributes `I = 0` and a falsification-proven pass contributes `I > 0` because the gate has non-zero failure likelihood on a bad tree. For a candidate with success probability `p` and cost `c`, the break-even condition is `p × benefit ≥ c`.

## SOTA synthesis

For the adopted candidates the best known methods are: in-toto Statement plus a
custom predicate for evidence export (S10, S09); SHA-256 content addressing with
atomic replace for shared caches (this repo, Dagger's approach); process-group
kills for cancellation (standard practice); Wilson intervals for small-sample
rates (statistics literature, not archived here); schema-by-key negotiation
(this repo). The plan names which method each item uses and which part is new.

## Contested and open questions

- Whether statistical analysis of a small local history is useful or noise.
- Whether evidence bundles should be a directory or an archive.
- Whether a custom predicate is a liability (verifiers reject it) or the only
  honest choice.
- Whether agents will consume the JSON or the prose.

## Implications for design

- Prefer capabilities that change what a verdict *means* over ones that change
  how fast it prints.
- Every new field is additive and defaulted, so old manifests stay readable.
- Anything that can silently drop a declaration (a config key, a check, an
  evidence field) deserves a refusal, not a warning.
- Record the pool, not just the winners, so a later run can revisit a rejected
  idea with new evidence.

## Gaps and next research

The SOTA for the statistical candidates is asserted from general knowledge, not
archived: Wilson intervals and change-point detection need their own sources
before a "new" job may claim them. The plugin-scaffolder candidate needs a
review of how other ecosystems (pytest plugins, pre-commit hooks) structure
their developer experience. Both are next-research items, not target items.
