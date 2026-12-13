# Users and their pain

Who uses a local CI runner, what they are trying to get done, where it hurts, and
what that costs them. Evidence is the archived sources for the products these
users already use (act, just, tox, pre-commit, Dagger, Earthly), plus the design
record in this repository.

## Sources

- S01-act: the feedback-latency pitch of running GitHub Actions locally.
- S02-just: the "command runner, not a build system" positioning.
- S05-precommit: multi-language hooks managed from one local entry point.
- S06-dagger, S12-earthly: local-first, repeatable, content-addressed pipelines.
- S07-tox: standardizing a test matrix across environments.
- This repository's defect register (`docs/improvements/`), which is user pain
  written down after the fact: every entry is a case where a green was not a
  green.

## Framing

Three assumptions sit inside "who uses this":

1. *The user is a developer on one machine.* They are, but the person who pays
   for a wrong green is often the reviewer or the on-call engineer downstream,
   so the pain is asymmetric: the runner's user gets the convenience, someone
   else gets the consequence.
2. *The product is a runner.* Read that way, speed is the only axis. Read
   instead as an *evidence* product, the axis is whether the verdict can be
   trusted, and speed is a constraint.
3. *Users want hosted CI emulation.* Some do (act's users). Others want the
   opposite: a local contract that is stricter than the hosted one.

I take the second reading: the pain this product answers is "the green does not
mean what it says", and latency is the reason people stop running things
locally. The first and third readings are recorded as adjacent markets.

## What was found

The recurring job is a decision, made several times an hour: *may I proceed?*
It appears as "did my change break anything" (fast loop), "is this failure mine
or the machine's" (triage), "can I merge" (pre-commit), "can I ship" (release
evidence). The surveyed products each automate one of those decisions, and each
stops at the same place: they execute commands and report an exit status. Tox
repeats across environments; just runs targets; pre-commit dispatches hooks;
act replays workflows; Dagger and Earthly make the pipeline portable and
incremental. None of them records *what the verdict rests on*, so the human
reconstructs it from scrollback, or trusts it.

The cost of that gap is measurable in the register of this repository: cached
results counted as passes, skips folded into green, retries averaged into
success, gates that had never been watched failing. Each was a decision made on
evidence that looked stronger than it was. In the users' terms: a developer
loses an afternoon to a failure that was a cache hit for a tree that no longer
exists, or ships a change behind a gate that checked nothing.

## Decisions

- Users are treated as decision-makers, not command-runners, so a mode that
  answers a question (history, clusters, coverage, trend) is a first-class
  product surface, not an extra.
- The person downstream of a wrong green is treated as a user too, which is why
  evidence is exportable (JUnit, SARIF, attestation, signature) rather than
  terminal-only.
- Speed is framed as a constraint on trust: the fast loop must be fast enough
  that people run it, or the honest verdict never happens.

## Rejected options

- *Optimize purely for hosted-CI parity.* Rejected as the primary goal: act
  already occupies it, and parity inherits the hosted model's dishonesty (a
  workflow that silently stops enforcing).
- *Treat the agent as the only user.* Tempting for a tool with a JSON contract,
  but an agent reading a dishonest document is worse off than a human reading
  honest prose; the document has to be honest first.
- *Build for the monorepo team.* The evidence of this workspace is many small
  interdependent repositories, so cross-repository evidence was kept in scope.

## Negative results

- No archived source showed users asking for a *stricter* local verdict than
  the hosted one; the demand for honesty is inferred from defect records, not
  from a user's own words. Marked as inference (F-12 is unresolved).
- Searches for review threads on act and tox were not archived in this run, so
  user complaints are represented only through product documentation. That is a
  gap, and it is why the pain claims are marked provisional rather than fact.

## Search lanes

One lane per product family: runner/emulator (act), command runner (just),
matrix runner (tox), hook framework (pre-commit), pipeline engine (Dagger,
Earthly), CI specification (GitHub Actions), evidence standards (SLSA, in-toto),
exit-code conventions (pytest, sysexits), scanner integration (gitleaks). Each
lane's material is in `docs/research/sources/` and mapped in
`sources/INDEX.md`; the findings they support are in `findings.yaml` (F-01..F-12).

## Citation discharge

- "Developers lose time to slow remote feedback" is supported by S01-act's own
  Fast Feedback claim (F-01) and S06-dagger's local-first framing (F-02).
- "Local tools stop at exit codes" is supported directly: S02-just (F-03),
  S07-tox (F-04), S05-precommit (F-05).
- "Evidence standards exist for supply-chain claims" is supported by S09 and
  S10 (F-07).
- "Nobody ties a green to a falsification proof" is *not* discharged. It is an
  absence claim over a partial sample, recorded as unresolved (F-10), and any
  later run that finds a counterexample should overturn it.

## Depth review

Read back against the brief: the three load-bearing conclusions are (a) the
decision, not the command, is the job; (b) evidence honesty is the
differentiator, not local execution; (c) downstream consumers are users of the
evidence. The strongest evidence against (b) is Dagger's content-addressed
incremental execution, which is evidence-like; I read it as answering "what
re-ran", not "what was verified", and the distinction survives the source text.
What is weakest is the direct user voice, which is a real gap and is named as
one rather than papered over with inferred quotes.
