# The domain: what a CI runner must get right

The standards, conventions and failure records that define doing this job
properly, and why the field learned to care about each one.

## Sources

- S04-pytest-exit: pytest's documented exit codes, the model of an exit contract.
- S11-sysexits: the historical categorization of exit statuses for system programs.
- S09-slsa-provenance, S10-intoto-statement: what a verifiable claim about a
  build artifact is made of.
- S08-gh-actions: the declarative workflow model users bring with them.
- S03-gitleaks: the secrets pre-flight and why a scanner is its own product.
- S01-act, S02-just, S05-precommit, S06-dagger, S07-tox, S12-earthly: the
  competing execution models.

## Framing

"What does the domain require" has two readings: what a *runner* must do
(execute, isolate, report), or what a *CI system* must do (be a trustworthy
authority on whether a change may proceed). I take the second. The first is
solved by subprocess management; the second is where incidents come from, and a
standard that only covers the first is a standard for a toy.

## What was found

Three families of requirement recur.

1. **A contract for the outcome.** pytest publishes seven exit codes and treats
   them as public API (S04); sysexits categorizes errors so a wrapper can act
   without parsing text (S11). The lesson is that the outcome vocabulary is part
   of the interface, and a tool that returns 0 and 1 only forces every consumer
   to parse prose.

2. **Evidence with a typed claim.** in-toto separates *subject* (what is being
   claimed about) from *predicate* (the claim's type and content) (S10), and SLSA
   defines one predicate - provenance - as "where, when and how something was
   produced" (S09). A CI verdict is such a claim: it names a tree and asserts
   something about it. The standards say a consumer must be able to tell *what
   kind* of claim it holds, which is precisely what a bare green checkmark
   cannot.

3. **Declarative composition.** GitHub Actions established the vocabulary users
   now expect: named jobs, a dependency graph, a matrix that expands into
   concrete jobs, fail-fast, and per-step conditions (S08). Its semantics are
   the reference point for "what a CI config means", even for people who
   deliberately leave it.

Alongside these, the field's failure records teach the rest. Secret scanning
exists because credentials reach repositories (S03). Local-first engines exist
because remote feedback is slow and unobservable (S01, S06). Command runners
exist because builds were too clever (S02). Each product is a scar from a
failure the standards did not prevent.

## Decisions

- The domain is taken to require: an explicit outcome vocabulary, a recorded
  claim with a subject, deterministic composition semantics, and isolation
  (environment, secrets, filesystem).
- Exit codes follow the 0/1/2/3 split this tool uses (verified / tree broken /
  invocation wrong / nothing verified), which is a refinement of sysexits'
  categories rather than a new alphabet.
- Evidence is shaped to be exportable into the standards the domain already
  has (in-toto Statement, SLSA-style predicate fields) rather than a bespoke
  format.

## Rejected options

- *Follow sysexits exactly* (64 for usage, 69 for unavailable, ...). Rejected
  as the tool's primary contract: sysexits' categories are for system services,
  and its range is not what test runners or wrappers expect. The categories are
  kept in spirit; the contract is the four codes.
- *Adopt the GitHub Actions YAML dialect as the config format.* Rejected: the
  tool's own contract (tiers, needs, denies, proves, falsify, requires) has no
  place in it, and the emulation market already has a product.
- *Treat attestation as the evidence itself.* Rejected: an attestation says who
  claimed what, not that the claim is true. It is a carrier, and the manifest
  is the claim.

## Negative results

- No standard defines what a *local* CI verdict must contain. SLSA describes
  provenance for hosted build services; in-toto describes the envelope, not a
  test-run predicate. So the predicate here is local (`llocal-ci.dev/gates/v1`),
  which is a gap in the standards rather than a choice to be different.
- The sysexits conventions are documented as deprecated in base software on
  modern systems (S11), so they are evidence for the *idea* of categorized exit
  statuses, not for their exact values.

## Search lanes

- Exit-code conventions: pytest, sysexits.
- Evidence/attestation: SLSA provenance, in-toto Statement.
- Workflow semantics: GitHub Actions syntax.
- Execution models: act, just, tox, pre-commit, Dagger, Earthly.
- Security pre-flight: gitleaks.

## Citation discharge

- "The outcome vocabulary is part of the interface" cites S04 and S11 (F-06).
- "A claim needs a subject and a typed predicate" cites S09 and S10 (F-07).
- "Matrix/fail-fast semantics are the reference" cites S08 (F-09).
- "Secret scanning is a pre-flight" cites S03 (F-08).
- All discharged against the archived extracts; the standards' full texts are
  stored beside them.

## Depth review

The strongest counter-argument to this framing is that CI is a *service*
product and its standards are about isolation and cost, not evidence; someone
could say I have imported a security-tooling mindset into a developer
convenience product. The reply is the incident record: every entry in this
repository's register is a case of a verdict that did not mean what it said,
and the cheapest such failure is local. The weakest part is the absence of a
formal standard to measure against - I have cited conventions and specs, not
an accepted normative document for "CI verdict", because none exists. That is
recorded as a finding (no standard), not hidden.
