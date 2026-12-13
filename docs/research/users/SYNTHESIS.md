# Synthesis: users and their pain

## Executive synthesis

People who adopt a local CI runner are making a decision several times an hour,
and the products they use today automate the command while leaving the decision
to them. The gap between "the command exited 0" and "I may proceed" is where
every surveyed tool stops, and it is exactly where the expensive mistakes live:
a cached pass for a tree that no longer exists, a skip read as success, a flaky
gate averaged into green. The opportunity is not a faster runner; it is a
runner whose verdicts are worth trusting, fast enough that people actually run
them.

## Problem framing

The job is a decision under uncertainty: *does this evidence justify the next
action?* The user has limited time and an asymmetric loss function - a false
green costs far more than a false red - so the product's value is the
calibration of its verdicts, not the throughput of its subprocesses. Two
readings of the same prompt (a runner to *replicate* hosted CI, or a runner to
be *stricter* than it) lead to different products; the evidence in this
repository points to the second.

## Historical context and evolution

Local execution has moved through three eras. First, build scripts (make, shell)
where the exit code was the whole contract. Second, hosted CI, which moved the
contract off the machine and made it unobservable. Third, local-first engines
(act, Dagger, Earthly, just, tox, pre-commit) that bring execution back but stop
at re-running what the hosted system did, or at standardizing repetition.
Evidence standards evolved separately, in supply-chain security (in-toto, SLSA),
where the lesson was that a claim needs a typed predicate and a subject digest
before anyone can verify it. A CI tool has not yet joined the two.

## Theoretical underpinnings

The decision problem is Bayesian: the user updates on evidence `E` from a gate,
where the posterior depends on the likelihood ratio of `E` under "the tree is
good" versus "the tree is bad". A cached result from an earlier tree has a
likelihood ratio of 1 - it carries no information about this tree - yet tools
report it with the same symbol as a fresh pass, so the user's update is wrong by
exactly the information the cache silently removed. A falsification proof is
what establishes the likelihood ratio is not 1: a gate that was observed to fail
on a mutation has `Pr[fail | bad] > 0`, which a never-failing gate cannot show.
This is why "CACHED is not PASS" is not pedantry: it is the difference between
an update and no update, and why `require_falsification` turns a report into a
refusal (`Pr[green | bad] = 1` is a gate that cannot detect anything).

## SOTA synthesis

The best products in each lane do one thing excellently: act replays workflows
faithfully; Dagger and Earthly give content-addressed, portable, incremental
execution with full traces; tox standardizes environments; pre-commit manages
hooks across languages; pytest publishes an exit-code contract; SLSA and
in-toto define verifiable provenance; gitleaks is a complete local scanner. The
state of the art for *the combination* - a local runner whose per-gate verdicts
are honest, recorded, and analyzable across runs - is not any one product. The
best available approximation is assembling them: a task runner for execution, a
provenance tool for evidence, a scanner for secrets, and a human to remember
which green meant what.

## Contested and open questions

- Is "honest evidence" a feature users will pay for, or a quality they only
  notice when it is missing? The defect register says they notice when missing;
  no archived source says they look for it up front.
- Should the product emulate hosted CI or improve on it? act chose emulate;
  this tool chose improve. Both are defensible for different users.
- How much of the evidence chain should be automatic versus declared? Signing
  and attestation are standardized but add ceremony; the market has not decided.
- Whether agents are users: the JSON contract suggests yes, but an agent's
  trust in a document is only as good as the document's honesty.

## Implications for design

- Never present reused or partial evidence as fresh verification; every state
  keeps its own name and the summary counts them apart.
- Make the evidence exportable and verifiable by someone who was not there:
  manifest, attestation, signature, and standard formats for the tools
  downstream consumers already run.
- Make the fast loop fast, because an honest verdict nobody runs is worthless.
- Record enough per run that cross-run questions are answerable without
  re-running: what moved, what was claimed, what was cached from where.
- Treat the agent as a user with a stricter requirement: a machine-readable
  document that cannot lie is worth more than one that is easy to parse.

## Gaps and next research

Direct user voice is missing: no forum threads or review corpora were archived,
so the pain claims rest on product documentation and this repository's own
defect record. Next: archive issue threads from act/tox/pre-commit about trust
and latency, interview two or three developers who run CI locally, and test the
"stricter than hosted" hypothesis against people who already use act. Until
then, F-12 stays unresolved and the target marks user-facing claims as
provisional.
