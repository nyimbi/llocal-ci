# Synthesis: running 100x faster

| Topic | `run-time-100x` |
|---|---|
| Research dates | 2026-12-17 to 2026-12-18 |
| Audit trail | `docs/research/run-time-100x/README.md` |
| Claims | `docs/research/findings.yaml`, ids `F-PERF-Q01-01` onward |

## Executive synthesis

**A 100x reduction is not a speed problem, it is a work-elimination problem.** In the measured run, gates take 134.8 s of a 135.4 s wall clock and the runner itself takes about 0.6 s (F-PERF-Q01-01). By Amdahl's law, making the runner infinitely fast gains 0.4% (F-PERF-Q02-01). The only terms large enough are *which gates run*, *how much of each runs*, and *how many run at once*.

- **Repeat runs already exceed 100x.** A gate with unchanged inputs is served `CACHED` without executing (F-PERF-Q01-02), so a no-op re-run is seconds at most against 135 s. That is the honest 100x, and it exists today.
- **Cold changes are where the gap is.** For a changed tree the evidenced ceiling is smaller: Meta reports a 2x testing-cost reduction while still reporting over 95% of failures and 99.9% of faulty changes with predictive selection ([S39](https://arxiv.org/abs/1810.05286)) (F-PERF-Q03-01); parallelism is bounded by the critical path (F-PERF-Q02-03); incremental type checking removes a 5.8 s gate's startup (F-PERF-Q05-01).
- **No product or paper in the corpus shows 100x on a cold run.** The recommendation is a measured path: selection with reported recall, a warmer default cache, duration-aware sharding, and incremental analysis. Confidence: high on the bound and on caching; medium on selection's practical recall; low on ever reaching 100x cold.

## Problem framing

The question "reduce the time to run by 100x" hides the choice of what counts as a run. Three framings were considered in the audit note. Micro-optimisation of the runner measures milliseconds and cannot reach the target because the gates dominate. Scale-out across machines is a different product with different trust questions. Information efficiency, which asks whether the work can be avoided, is the only framing whose terms are large enough to contain 100x, and it is the one chosen. It is also the product's own thesis applied to time: a verdict should reflect what was actually verified, and a run should verify only what can have changed.

The decision this informs: where the next engineering effort goes, and whether a language rewrite is part of it.

## Historical context and evolution

| Date | Development | Why it mattered |
|---|---|---|
| 1976 | `make` | A dependency graph for builds; the first "only rebuild what changed" |
| 1991 | Booch names continuous integration | Integration as a frequent, automated act |
| 2001-2005 | CruiseControl, then Hudson/Jenkins | The hosted/central CI server becomes the authority |
| 2002 | ccache | Compiler output caching by command and inputs |
| 2003 | Nix | Content-addressed store objects with references |
| 2010 | tox | Declared environments for a Python test matrix |
| 2011 | Travis CI, pytest-xdist | Hosted CI for open source; test distribution |
| 2014-2016 | pre-commit, sccache, TIA, testmon | Local hooks, shared compiler caches, test impact analysis |
| 2015-2018 | Bazel, GitHub Actions, Meta predictive test selection | Hermetic builds; the workflow model; learned test selection |
| 2020-2022 | act, Dagger | Local replay of hosted workflows; programmable local pipelines |

Two paradigms recur: keep a long-lived server that holds state (Jenkins, Bazel server, mypy daemon) or run a fresh process per invocation (make, tox, llocal-ci). The daemon wins on latency, the one-shot wins on isolation and honesty about what ran. The dead end worth not repeating: treating the CI badge as the verdict, which is where the honesty thesis of this product comes from.

## Theoretical underpinnings

Let `T = O + Σ_g t_g x_g`, where `O` is runner overhead, `t_g` a gate's duration, `x_g ∈ [0,1]` the fraction of the gate that must run. In the measured run, `T = 135.4 s`, `O ≈ 0.6 s`, `t_tests = 116.6 s` (F-PERF-Q01-01).

**Amdahl.** If a fraction `p` of the work can be optimized by a factor `s`, the speedup is `S = 1/((1-p) + p/s)` ([S46](https://en.wikipedia.org/wiki/Amdahl%27s_law)). Runner-only optimization has `p = O/T = 0.0044`, so `lim_{s→∞} S = 1/(1-p) ≈ 1.004`. Test-selection optimization with the test gate cut to fraction `x` has `p ≈ 0.861`; to reach `S = 100` we need `1/100 = 0.139 + 0.861·x`, hence `x ≤ 0.00116`: **less than 0.12% of the test gate may run**. With 1340 tests that is roughly one to two tests, so cold 100x means verifying almost nothing, which no selection method in the corpus claims.

**Worked instance (selection at 90% cut).** Suppose selection runs 10% of the test gate at 95% recall of failures (Meta's reported recall at 2x cost, extrapolated further, F-PERF-Q03-01, marked inferred). Then `T' ≈ 0.6 + 10.2 + 11.7 + 5.8 ≈ 28.3 s`, a 4.8x speedup. Sharding the remaining tests over 8 workers lowers the 11.7 s to about 1.5 s plus straggler, giving `T' ≈ 18 s`, about 7.5x. Reaching 100x still requires the cached case.

**Sharding bound.** For `m` workers and a longest test `L`, the makespan of a list schedule is bounded by `C_max ≤ (4/3 - 1/(3m))·OPT` for longest-processing-time order, and trivially by `max(L, Σt/m)`. pytest-xdist's random distribution ([S38](https://github.com/pytest-dev/pytest-xdist)) can be much worse than LPT when one test is long; the bound is why duration-aware sharding is worth doing, and why the longest test is the floor (F-PERF-Q06-03).

**Cache.** A hit converts `t_g` to ~0 where the key matches. If the hit rate is `h`, `T = O + Σ (1-h_g) t_g`. At `h = 0.99` on the test gate, `T ≈ 0.6 + 1.2 + 18 ≈ 20 s`. The risk is exactly key completeness, since a wrong hit serves a verdict for a tree that no longer exists ([S13](https://bazel.build/remote/caching)) (F-PERF-Q04-01).

## SOTA synthesis

| Lever | Best method in the corpus | Evidenced effect | Confidence |
|---|---|---|---|
| Test selection | predictive selection with ML ranking ([S39](https://arxiv.org/abs/1810.05286)); coverage-based ([S37](https://testmon.org/blog/determining-affected-tests/)); dependency-map TIA ([S40](https://learn.microsoft.com/en-us/azure/devops/pipelines/test/test-impact-analysis)) | 2x testing cost at >95% failure recall, >99.9% faulty-change recall (S39, one deployment) | Medium |
| Caching | Bazel action cache + CAS ([S13](https://bazel.build/remote/caching)); Nix store objects ([S14](https://nixos.org/manual/nix/stable/store/store-object.html)); ccache/sccache ([S42](https://ccache.dev/manual/latest.html), [S41](https://github.com/mozilla/sccache)) | hit rate is the economic quantity; near-zero wall for hits | High |
| Incremental analysis | mypy daemon ([S44](https://mypy.readthedocs.io/en/stable/mypy_daemon.html)) | avoids a fresh start per check; no published speedup for this repo | Medium |
| Parallelism | pytest-xdist workers ([S38](https://github.com/pytest-dev/pytest-xdist)); Ninja pools ([S23](https://ninja-build.org/manual.html)) | up to core count for independent work, bounded by critical path | High |
| Startup | `-X importtime` measurement ([S45](https://docs.python.org/3/using/cmdline.html)) | ~80 ms answer mode, ~160 ms trivial run measured here | High |
| Measurement | hyperfine repeated runs with statistics ([S43](https://github.com/sharkdp/hyperfine)) | a single timed run is noise | High |

Pattern: the field converges on *avoiding work* (selection, caching, incrementality), and the products that feel fast are the ones with a warm cache and a fine-grained dependency graph, not the ones written in the fastest language.

## Contested and open questions

- **Recall at high selection rates.** Meta's numbers are at 2x cost; the recall at 10x or 100x is unmeasured, and the trade is contested (F-PERF-Q03-04). What would settle it: a labelled dataset of changes and affected tests, with recall and cost curves.
- **Random vs duration-aware sharding.** xdist distributes randomly; the makespan bound says LPT is better, but the durations must be known first (F-PERF-Q06-03). What would settle it: shard the same suite both ways and compare wall time.
- **Daemon vs one-shot.** A daemon wins latency but blurs "what actually ran" and holds state across runs; this product's honesty thesis prefers one-shot (F-PERF-Q10-02). What would settle it: measure the daemon's speedup against its trust cost.
- **Whether the cache's key is complete.** No independent audit exists (the stop of citation 3). What would settle it: an adversarial test that mutates a field the key ignores and checks for a stale hit.
- **Go rewrite.** Not contested as a measurement: the language share is under 1% (F-PERF-Q08-01). It is only a question of distribution.

## Implications for design

1. **Keep the 100x claim to the cached case, and make the cache the default.** A configured shared cache should be the default for the inner loop, with pre-warming from sibling checkouts (F-PERF-Q04-01, F-PERF-Q04-03).
2. **Add test-level selection as an opt-in gate mode**, reporting the tests skipped and the recall risk, not just the time saved (F-PERF-Q03-01, F-PERF-Q03-04). Opt-in because the operator, not the tool, can know whether the read set is stable.
3. **Shard the test gate by recorded duration**, using the same history the timeout derivation already reads (F-PERF-Q06-01, F-PERF-Q06-03).
4. **Make static analysis incremental** (a daemon or watch mode) when the types gate is a meaningful fraction (F-PERF-Q05-01).
5. **Measure startup before optimizing it.** `-X importtime` first; a rewrite only if the startup share grows (F-PERF-Q07-01, F-PERF-Q08-01).
6. **Adopt a benchmarking protocol**: hyperfine-style repeats, warm and cold separated, medians reported (F-PERF-Q09-01).
7. **Do not rewrite in Go for speed.** It can improve distribution and hook latency, not the 100x goal (F-PERF-Q08-01).

## Gaps and next research

- No labelled change-to-test dataset for this repository, so selection recall here is unknown. Re-review trigger: a dataset of 50+ historical changes with their affected tests.
- No measured duration of mypy daemon or pyright watch on this tree. Re-review when the types gate exceeds 20% of a run.
- The Meta paper's 2x is one deployment at one scale. Re-review on a new published measurement, or after this tool's own selection experiment.
- Startup was measured once; the import profile was not captured. Re-review with `-X importtime` output before any startup work.
- Distributed execution was out of frame. Re-open if the deployment stops being one machine.
