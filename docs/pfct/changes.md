# Changes: what this run does for you

*Written for people. Kept current as milestones land. Latest revision: after the third foundation review (2026-12-15).*

## So far

- **The evidence behind every job is written down and checkable.** 60 jobs across
  three domains (running gates, evidence, diagnosis), 75 job checks, 77 invariants
  in all. Every check is a real test in this repository, has been observed failing
  once, and passes now (probe ledger).
- **Architecture documented and measured.** A dossier with six diagrams, a
  component inventory with dispositions and numbers: `cli.py` is the god
  component (`main` 1746 lines), `config.py` and `history.py` are the shared
  kernels, no module-level import cycles.
- **A research base.** 22 archived sources with quoted extracts and an index,
  findings F-01..F-12, and four topic syntheses. Absence claims are marked
  provisional where the sample cannot establish them.
- **A target with the owner's floor met:** 20 market-relative new capabilities
  in each domain, each mapped to a passing, proven check.

## What the reviews say, and what comes next

Three fresh foundation reviews returned `not yet`. Their remaining demands are
recorded in `plan.md`: finish re-citing `sota` against sources that contain the
methods, archive independent and user sources, merge or disambiguate the
remaining split families, hand-author the catalog's per-job fields, re-cut the
domains, and name the architecture contract. Then a plan review, the build
milestones M2-M5 (evidence bundle, redaction canary, evidence expiry, `cli.py`
decomposition, and ten capabilities beyond the floor), and a full review round.

## What has not changed yet

No product behaviour changed in this PFCT cycle: it measured, documented and
planned. The first user-visible change lands with M2.
