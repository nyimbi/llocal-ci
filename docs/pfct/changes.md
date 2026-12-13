# Changes: what this run does for you

*Written for people. Kept current as milestones land.*

## So far (cycle 1)

- **The evidence behind every job is now written down and checkable.** 60 jobs
  across three domains (running gates, evidence, diagnosis), each with a check
  that is a real test in this repository. Every check has been observed failing
  once and passing now, so none of them is decoration.
- **Architecture documented and measured.** A dossier (`architecture.html`)
  with six diagrams, a component inventory with dispositions, and the numbers:
  `cli.py` is the god component (`main` is 1746 lines), `config.py` and
  `history.py` are the shared kernels, and there are no import cycles.
- **A research base.** Twelve archived sources (act, just, gitleaks, pytest,
  pre-commit, Dagger, tox, GitHub Actions, SLSA, in-toto, sysexits, Earthly),
  each with quoted extracts and an index, plus findings and four synthesis
  documents.
- **One defect found and fixed while measuring:** a probe selector that could
  never fail was replaced with a real test, which is why the baseline reads
  59/60 and not 60/60.

## What comes next

The plan (`plan.md`) carries: evidence bundles and a redaction canary, then the
extraction of `cli.py`'s per-mode handlers, then the capabilities beyond the
floor (resume, budget, suspiciously-fast gates, scheduler replay, fair leases,
and the statistics that must never become decisions).

## What has not changed yet

No product behaviour changed in this cycle: the run measured and planned. The
first user-visible change lands with M2.
