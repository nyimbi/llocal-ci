# Synthesis: the domain

## Executive synthesis

A CI system's real product is a verdict, and the domain's standards are about
making verdicts legible and checkable: an explicit exit-code contract (pytest,
sysexits), a typed claim with a subject (in-toto, SLSA), and deterministic
composition semantics (GitHub Actions). The surveyed tools implement execution
well and the verdict poorly. The domain therefore rewards a tool that treats the
verdict - its vocabulary, its record, its exportability - as the primary
artifact, with execution as the means.

## Problem framing

"What does a CI runner have to get right?" can be read as a process question
(execute, isolate, timeout) or an epistemic one (make a claim someone can
check). The process question is well served by existing tools and standards;
the epistemic one has conventions but no normative standard, which is exactly
where a product can contribute something real rather than another runner.

## Historical context and evolution

Exit statuses began as system-program categories (sysexits, 1990s), became a
public API when test runners documented theirs (pytest), and became a
supply-chain concern when attestations standardized the envelope (in-toto) and
the provenance predicate (SLSA). In parallel, CI moved from shell scripts to
declarative hosted workflows (GitHub Actions), and local-first engines brought
execution back. The trajectory is from "did the process succeed" toward "what
claim does this evidence support", and the last step - a CI verdict as a
verifiable claim - has not been taken by any product.

## Theoretical underpinnings

A verdict is a function `V: (tree, gate, environment) -> state` whose states must
partition into "verified", "not verified", and "unknown", and whose composition
over gates must be monotone: `V(all) <= min V(gate)` for the truth-bearing
states. Folding a `CACHED` into `PASS` violates monotonicity because the cached
state carries no information about the current tree: its likelihood ratio is 1.
The exit contract is a coarsening `E: states -> {0,1,2,3}` that must be
*consistent*: `E = 0` only if at least one state is "verified" and none is
"failed", and `E = 3` when nothing was verified. A contract is sound when no
assignment of states can produce `E = 0` with zero verified gates - the property
this tool's tests pin and the one that hosted badges violate.

## SOTA synthesis

Best-in-class per sub-problem: subprocess isolation and timeouts (modern runners,
including this one, kill process groups); declarative composition (GitHub
Actions); portable incremental execution (Dagger); exit-code documentation
(pytest); attestation envelopes (in-toto) and provenance predicates (SLSA);
secret scanning (gitleaks). Nothing combines them into a local tool whose every
gate verdict is recorded, separately named, and analyzable later, which is the
state of the art this product aims to be.

## Contested and open questions

- Should a local runner be a *superset* or a *subset* of hosted CI in strictness?
- Is a custom predicate acceptable, or must evidence masquerade as SLSA to be
  consumable? (This tool chooses honesty over compatibility: a custom type that
  verifiers reject on purpose.)
- How should a tool treat unverifiable-but-plausible evidence (unsigned
  manifests)? The domain's answer is to accept and label, not to refuse.
- Where does the boundary of "evidence" stop - is a log an artifact?

## Implications for design

- Publish the outcome vocabulary and keep it stable; every state gets a name.
- Make the exit contract total and consistent, and test the empty and
  all-skipped cases as first-class.
- Shape evidence as a subject plus a typed predicate, and never pretend the
  predicate is SLSA.
- Follow the declarative semantics users expect (matrix expansion, dependency
  waves, fail-fast) while keeping the tool's own stricter vocabulary.
- Integrate the scanner; do not grow one.

## Gaps and next research

No normative standard for a CI verdict exists to conform to, so conformance
cannot be demonstrated - only argued. Next research: survey Buildkite,
CircleCI and GitLab documentation for their verdict vocabularies, and check
whether any regulatory regime (SOX controls, ISO 27001 evidence) already defines
what a test-run record must contain; if so, that is the standard this tool
should be shaped to.
