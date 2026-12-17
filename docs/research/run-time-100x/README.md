# Run time: can llocal-ci be 100x faster?

**Topic slug:** `run-time-100x`
**Research date:** 2026-12-17
**Decision this informs:** where to spend engineering effort to cut the time to run, and whether a language rewrite is part of it.
**Status:** framing written before searching; audit trail completed after execution.

## Market definition

**The question.** Reduce the wall-clock time of a llocal-ci run by a factor of 100, from `T` to `T/100`.

**Hidden assumptions.**

1. "Run" means one full invocation of llocal-ci over a project's gates, wall clock, on one developer machine.
2. The gates are the project's own commands (pytest, ruff, pyright, scripts), not something llocal-ci controls.
3. A 100x cut must preserve the verdict's meaning: a run that is 100x faster but verifies less is not the same run.
4. The machine has a handful of cores, not a cluster.
5. "Rewrite in Go" is one candidate among many, not the premise.

**Framings considered.**

- *A. Micro-optimisation of the runner.* Make Python startup, config parsing and scheduling faster. Measures in milliseconds; the run is seconds to minutes. Rejected as the frame: it cannot reach 100x even if the runner took zero time, because the gates dominate (measured: 134.8 s of gate time in a 135.4 s run).
- *B. Information-efficiency.* Do not run what cannot have changed, reuse what did not change, run what remains in parallel, and make each remaining gate cheaper. This is the frame that can reach 100x, and the one chosen: it is the product's existing thesis (honest evidence about a tree) applied to time.
- *C. Scale out.* Distribute gates over many machines. Rejected: the deployment is one developer machine, and a distributed runner is a different product.

**Why B.** The run is `wall = max over the schedule of gate time + runner overhead`. Runner overhead is measured at ~0.6 s of 135.4 s. So the only terms with 100x in them are *which gates run*, *how much of each is needed*, and *how many run at once*. A language rewrite changes the smallest term.

## Sub-questions

The DAG. Each is answered in its own lane and recorded with its sources.

- **Q1 - Baseline.** Where does the time actually go in a real run (per gate, per phase, runner overhead), measured, not guessed?
- **Q2 - Ceiling.** What is the maximum speedup the current gate set admits (Amdahl, critical path, caching limits)? What would 100x require of the verified fraction?
- **Q3 - Test impact analysis.** What is the state of the art for running only the tests a change can affect (Meta PTS, pytest-testmon, Microsoft TIA, Bazel target pruning), and what speedups are evidenced?
- **Q4 - Caching and remote execution.** What is the state of the art in content-addressed caching (Bazel action cache, Nix, sccache, ccache, Dagger), and what hit rates are evidenced?
- **Q5 - Incremental static analysis.** How fast can types/lint be when incremental (pyright, mypy daemon, ruff), and what is the evidence?
- **Q6 - Scheduling and parallelism.** How much does concurrency buy (pytest-xdist, Ninja pools, Bazel resources), and where does it stop?
- **Q7 - Startup and process overhead.** What does Python startup and per-gate process spawn actually cost, and what are the ways to cut it (import time, bytecode, daemon)?
- **Q8 - Language rewrite.** For a process-spawning, file-reading orchestrator, what would Go or Rust buy over Python, by evidence rather than folklore?
- **Q9 - Measurement.** How do we measure speedups honestly (hyperfine, warm/cold, variance, multiple runs), so a claimed 100x is not noise?
- **Q10 - Local-first dev loops.** What do the best local build/test loops do (Bazel server, Buck2 daemon, watchman, Turborepo, Nx) that a one-shot CLI does not?

## Method

**Source classes** (per sub-question, at least one class outside the vendor set):

- Official documentation of the tool whose method is claimed (pytest plugins, Bazel, Nix, sccache, ccache, pyright, mypy, uv, Python).
- Academic or industrial papers with measurements (Meta predictive test selection; test impact analysis literature).
- Independent measurement tools and methodology (hyperfine).
- This repository's own measurements (`manifest.json` timings, `--capabilities`, wall-clock benchmarks run here), which are primary evidence for Q1 and Q7.

**Inclusion:** a source is included when it documents the method it is cited for, is public and retrievable, and (for a speedup claim) carries a measurement, not an adjective.

**Exclusion:** marketing pages without numbers, undated benchmarks, a tool's comparison with a competitor as the only source, and anything that cannot be archived.

**Search lanes:** native web search in this harness, then direct fetches of the documentation named above. Every query is logged verbatim in `## Search lanes`.

**Prior corpus reuse:** the PFCT run's existing archive already holds Bazel's action cache, Nix store objects, Ninja pools, Python subprocess, Nx affected graphs, lefthook and Dagger. They are reused by id (sha256-verified by the gate) and not refetched.

## Sources

Sixteen sources are cited by this topic's findings: eleven archived in this run
(S37 testmon, S38 xdist, S39 Meta PTS, S40 Microsoft TIA, S41 sccache, S42
ccache, S43 hyperfine, S44 mypy daemon, S45 Python cmdline, S46 Amdahl, S48 this
repository's measured manifest) and five reused from the prior corpus (S13
Bazel cache, S14 Nix store, S23 Ninja pools, S30 Nx, S32 lefthook), each
sha256-verified by the research gate.

Classes and credibility bands (DEEP-RESEARCH.md section 4): official
documentation of the named tool (vendor, 0.50, +0.10 when verifiable in the
product), open-source project documentation (oss, 0.60), one industrial paper
with measurements (review, 0.70), one encyclopaedia article used only for the
Amdahl formula (repo, 0.30, never ranking evidence), and this repository's own
manifest (repo, 0.30, primary measurement of this product, not a market source).

**PRISMA flow.** Identified for this question: 17 candidates (11 fetched this
run, 6 named from prior corpus or earlier fetches). Screened: 17. Excluded: 1
(the pyright documentation, fetched and dropped because it documents neither
watch nor incremental mode; its files were removed rather than registered).
Included and archived: 16. Cited in findings: 16.

## Decisions

| Decision | Evidence | Rejected alternative | Reversal condition |
|---|---|---|---|
| Frame as information efficiency, not micro-optimisation | 134.8 s gate time vs 0.6 s runner overhead (S48) | Faster runner (Go rewrite) | If a run's gates were sub-second and overhead dominated |
| Use this repo's manifest as the baseline | It is the only measurement of a real run (S48) | Benchmark a synthetic project | If the gate mix changed so much that the breakdown no longer generalises |
| Reuse prior-corpus sources by id | They are sha256-verified (S13, S14, S23, S30, S32) | Refetch | If a source is stale (180/365-day rule) |
| Treat test selection as the main 100x lever | Meta's measured 2x at 95%/99.9% recall (S39), testmon and TIA mechanisms (S37, S40) | Parallelism alone | If a selection method shows high recall at 100x, or if a full run is already sub-second |
| Not archive a Go/Rust benchmark | The language share is measured, so a benchmark would not change the bound (S48, S46) | Benchmark Python vs Go startup | If startup ever becomes a load-bearing fraction |

## Rejected options

- **Rewrite in Go.** Rejected as the route to 100x: the language-dependent share is startup plus per-event work, measured well under 1% of wall (F-PERF-Q08-01). It remains a legitimate packaging choice, not a performance one.
- **Distribute the run across machines.** Rejected: the deployment is one developer machine, and a distributed runner is a different product with different trust and evidence questions.
- **Cache without selection.** Rejected as the whole answer: a cache hit is only as safe as its key (S13), and the tests gate changes on every edit, so a selection step is still needed for the common case.
- **Rely on vendor documentation alone.** Rejected: no vendor documents a measured 100x, and the one industrial measurement (S39) is what anchors the estimate.

## Negative results

- `pyright` documentation: fetched, and it does not describe watch or incremental mode in the archived pages. Dropped, not registered.
- `watchexec` README (S20): does not mention `--debounce`; the debounce claim could not be archived from it.
- arXiv 1810.05245 is not the predictive test selection paper; the abstract was about stochastic optimisation. Corrected to 1810.05286 (S39).
- Harness web search: unavailable in this environment (keyless access error). No query returned results through lane 1.
- No archived source reports an end-to-end 100x speedup of a test suite. The largest evidenced reduction is Meta's 2x infrastructure-cost factor (S39).

## Search lanes

- **Lane 1** (native harness search): attempted, `websearch` returned "Anonymous keyless access is unavailable for this request". Lane unavailable.
- **Lane 2** (rustxng search, available): one query, `Predictive Test Selection Meta Facebook paper arXiv Machalica`, 2026-12-17, 5 results, used to resolve the correct arXiv id (1810.05286).
- **Lane 3** (direct fetch of documentation named in the plan): all other sources, by URL recorded in `sources.yaml`.

## Citation discharge

**Claim 1: the runner's own speed cannot deliver 100x.**
Requirement: the speedup of a partly optimisable system is bounded by the serial fraction, `S = 1/((1-p) + p/s)` (S46, Amdahl's law).
Conditions: (1) the run's time partitions into optimisable and fixed parts; (2) the fixed part is measured rather than assumed.
Discharge: (1) wall 135.4 s = 134.8 s gate time + ~0.6 s runner overhead (S48); (2) the overhead is measured from the same manifest.
Derivation: with p = 0.004 and s unbounded, S ≤ 1/(0.996) ≈ 1.004. So a rewrite that eliminated the runner entirely gains 0.4%.
Stop: this says nothing about multi-machine execution, where the serial fraction is different.

**Claim 2: test selection is the only evidenced lever with order-of-magnitude headroom.**
Requirement: a change-based selection can cut cost while bounding the failures it misses (S39).
Conditions: (1) the recall loss is measured; (2) the cost reduction is measured.
Discharge: (1) over 95% of test failures and over 99.9% of faulty changes reported; (2) 2x reduction in testing infrastructure cost.
Derivation: 2x is evidenced; 100x is not, and the recall at 100x is unmeasured. So the recommendation is to invest where the mechanism is proven and to measure recall at each increment, not to claim 100x.
Stop: one industrial deployment, one repository scale; testmon (S37) and TIA (S40) describe mechanisms without a comparable recall figure.

**Claim 3: cache reuse is safe only to the extent its key is complete.**
Requirement: an action cache is keyed by a hash of the action and its inputs, and serves the stored result for that key (S13).
Conditions: (1) the key covers every input that can change the verdict; (2) a hit is reported as a hit, not as a fresh pass.
Discharge: (1) this tool derives the key from the gate dataclass, excluding only verdict-neutral fields (measured in this repository's tests); (2) a hit is `CACHED`, a distinct state.
Derivation: reuse converts `t_g` to ~0 for a gate, which is the only term large enough for 100x; its risk is exactly key completeness.
Stop: no independent audit of the key's completeness exists; the stop is a named gap.

## Depth review

Axes (0-3):
- **Specificity: 3.** The baseline is a real manifest with per-gate seconds and a wall clock; the ceiling is derived from it with a formula and a worked instance.
- **Independence: 2.** One industrial paper and open-source docs, but no independent benchmark of llocal-ci itself and no third-party measurement of test selection outside Meta. The Wikipedia source is low-credibility and used only for a formula.
- **Corroboration: 2.** The Amdahl conclusion is corroborated by the measurement and the formula; the 2x selection factor rests on one paper.
- **Contradiction: 2.** The contested finding (selection recall vs cost) records both sides; no vendor claim was contradicted because no vendor claimed a 100x.
- **Completeness: 2.** Covers gates, selection, caching, parallelism, startup, rewrite and measurement; does not cover distributed execution or hardware.
- **Actionability: 3.** Each recommendation names the change, the expected saving, and the check that would show it.

**Weakest claim:** that test selection can reach 100x. It cannot be shown from the evidence; Meta's measured factor is 2x. What would change it: a selection method with measured recall above 99% at 100x cost reduction, or a run whose full suite is already sub-second.

**What was not checked:** llocal-ci's own selection recall (no labelled dataset of changes and affected tests exists in this repo), the recall of testmon on this suite, and the cost of the incremental tools (mypy daemon, pyright) on this tree.

**What was fixed during research:** the wrong arXiv id (1810.05245 to 1810.05286), the pyright source (dropped as not covering the claim), and the decision to use the measured manifest rather than an estimate for the baseline.
