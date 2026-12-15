# Changes: what this run does for you

*Written for people. Kept current as milestones land. Latest revision: 2026-12-15, after the evidence-bundle and expiry build.*

## Shipped in this run

- **`--bundle DIR`** - one recorded run as a directory you can hand to someone:
  the manifest (with any signature), every gate log, traces and the falsify
  ledger, plus a README and a `SHA256SUMS` they can verify. The cache is left
  out on purpose: it is machine state, not the record of what happened.
- **`--expires-after-days N`** - the manifest records the date after which its
  claims should not be reused, and a cross-repo requirement refuses expired (or
  unreadably dated) evidence even when the pinned gate passed. A green from long
  ago cannot answer for today's tree.

## The evidence behind every job

62 jobs across three domains (running gates, evidence, answers), 78 job checks,
80 invariants in all. Every check is a real test in this repository, has been
observed failing once, and passes now. The owner's floor of 20 new capabilities
per domain is met in each (20/20/20). Jobs working 62/62, baseline 59/62.

## What the reviews say, and what comes next

Three fresh foundation reviews returned `not yet`; their demands are recorded
in `plan.md` and partly done (sota re-citation against stronger sources, domain
rename, north star, catalog regeneration). Next: plan review, then the remaining
capabilities beyond the floor and a full review round.
