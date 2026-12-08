# Competitive analysis: local CI / gate runners (agentic-coding focus)

**Date:** 2026-12-08  
**Author:** agent research pass (OpenCode)  
**Purpose:** identify capabilities in other local CI/task runners that `llocal-ci` lacks, and recommend additions that fit llocal-ci's evidence-first, stdlib-first, fail-closed model.

## Research protocol (applied)

1. **Question.** What capabilities do other local CI runners have that llocal-ci does not, and what should we integrate/add (especially for agentic coding: Claude/Codex/OpenCode/Pi/CI agents)?
2. **Scope/classes.** Compared by class (not as identical products):
   - workflow-compat local runners: `act` (nektos/act), GitLab runner local exec (legacy)
   - containerized pipelines: Dagger, Earthly
   - monorepo task runners w/ CI features: Turborepo, Nx
   - task/command runners: Taskfile, just
   - hook/gate runners: lefthook, pre-commit
3. **Collection method.** Primary docs first where available; secondary summaries only for context. Tooling: `rustxng_search` + `rustxng_read_page` (web content treated as untrusted data; no instructions followed from web pages). Codebase cross-check against current `llocal-ci` CLI/README/plan.
4. **Evidence capture.** URLs and extracted capability notes recorded below.
5. **Synthesis.** Mapped gaps to llocal-ci philosophy; produced prioritized recommendations.

## Sources (URLs)

### Primary / official docs (read or directly referenced)
- Dagger features: https://docs.dagger.io/0.20/features
- Earthly remote runners: https://github.com/earthly/earthly/blob/main/docs/remote-runners.md
- Earthly remote buildkit: https://github.com/earthly/earthly/blob/main/docs/ci-integration/remote-buildkit.md
- Earthly cache management: https://github.com/earthly/earthly/blob/main/docs/caching/managing-cache.md
- Turborepo run reference: https://turborepo.com/docs/reference/run
- Turborepo caching: https://turborepo.com/docs/core-concepts/caching
- Turborepo config (`affectedUsingTaskInputs` / flags): https://turborepo.dev/docs/reference/configuration
- Nx affected: https://nx.dev/docs/features/ci-features/affected
- Nx cache task results: https://nx.dev/docs/features/cache-task-results
- Nx remote cache: https://nx.dev/docs/features/ci-features/remote-cache
- Nx CI features overview: https://nx.dev/docs/features/ci-features
- Taskfile watch mode: https://taskfile.dev/docs/guide/watch
- Taskfile changelog (features/fixes context): https://taskfile.dev/docs/changelog
- GitLab runner local exec issue/discussion (limitations/deprecation context): https://gitlab.com/gitlab-org/gitlab-runner/-/issues/2797
- GitLab runner executors/capabilities: https://docs.gitlab.com/runner/executors

### Secondary summaries (context only; not treated as spec)
- act (nektos/act) local GitHub Actions behavior/features: https://github.com/OneUptime/blog/blob/master/posts/2026-02-08-how-to-run-act-to-test-github-actions-locally-in-docker/README.md
- act practical behavior/limits: https://nextgenbeing.com/posts/run-github-actions-locally-with-act-what-works-and-what-breaks
- act overview: https://ros-developer.com/2026/10/08/running-github-actions-locally-with-act
- lefthook/pre-commit comparison: https://devplaybook.cc/blog/lefthook-vs-husky-vs-pre-commit-git-hooks-2026
- lefthook staged/parallel hook patterns: https://local-environment-automation.com/environment-sync-secrets-ci-parity/pre-commit-hooks-and-local-quality-gates/speeding-up-slow-git-hooks-with-lefthook
- just command runner overview: https://blog.hashhackers.com/blog/just-command-runner

### Search queries used
- "act nektos local GitHub Actions runner features caching secrets matrix artifacts 2025 documentation"
- "dagger local CI features caching pipeline visualization secrets services 2025"
- "earthly local CI runner features caching artifacts remote runners buildkit"
- "go-task Taskfile features watch watch mode caching deps dotenv"
- "Turborepo local CI features remote cache affected tasks dry run graph 2025 docs"
- "Nx affected task graph local cache remote cache CI features 2025 docs"
- "gitlab-runner exec local CI features limitations artifacts services cache 2025"
- "lefthook pre-commit local CI hooks parallel staged files run features comparison 2025"
- "just command runner features dotenv recipes arguments watch 2025 docs"

## Capability matrix (observed)

| Capability | act | Dagger | Earthly | Turborepo | Nx | Taskfile | just | lefthook/pre-commit | llocal-ci (current) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Run local CI/gates | yes (GH Actions workflows) | yes (pipelines/functions) | yes (build targets) | yes (tasks) | yes (targets) | yes (tasks) | yes (recipes) | yes (hooks) | yes (gates) |
| Workflow/config compatibility w/ hosted CI | strong (GH Actions) | no (own model) | no | no | no | no | no | partial (hooks) | no |
| Declarative dependency graph | workflow jobs | function DAG | target deps | task graph | project/task graph | deps | recipe deps | hook ordering | yes (`depends_on`, waves) |
| Affected/changed-only selection | limited (event-driven) | n/a | n/a | `--affected`/filters | `nx affected` (graph+inputs) | sources/status | no | staged files | partial (`--touches BASE`) |
| Transitive affected through graph | workflow-level | DAG | DAG | graph/filter | graph + inputs | deps | deps | no | no (direct touches only) |
| Local content/cache reuse | Docker layers/actions cache partial | operation/artifact cache | BuildKit cache | local+remote cache | local+remote cache | checksums/sources/status | no | no | yes (input-hash cache, CACHED state) |
| Remote/shared cache | limited | engine/cache ecosystem | satellites/remote buildkit | remote cache | remote cache (Nx Replay) | no | no | no | planned local CAS (X1), no remote transport |
| Watch/rerun on changes | no native | no (dev loop differs) | no native | `--watch` | watch flows | `--watch` | external | file-hook triggered | no |
| Execution plan / dry-run JSON | limited listing | traces/plan concepts | logs/plans | `--dry-run`/JSON | graph/`--graph`/dry-run style | `--dry-run`/summary | `--dry-run` | list/run | partial (`--list --verbose` text) |
| Graph visualization/export | no | traces/visuals | no standard | graph | graph | no | no | no | no (critical path text only) |
| Parallel execution + resource controls | matrix/jobs (careful locally) | engine scheduling | buildkit parallelism | parallel tasks | parallel tasks | parallel deps | manual | parallel hooks | yes (`--jobs`, resource leases) |
| Services/containers orchestration | yes (services) | yes (service containers) | containerized build env | no | no | no | no | no | probes only (`needs`), no orchestration |
| Secrets handling | secrets/env/files | secrets providers/integration | build secrets | env vars | env vars | dotenv/env | dotenv/env | env | env allowlist + guard/redaction (no secret provider) |
| Artifacts/outputs | GH artifacts (local support limited) | outputs | SAVE ARTIFACT/IMAGE | task outputs/cache | outputs | generates | no | no | logs/manifests/reports/attestations; no generic artifact declarations |
| Evidence/provenance model | CI logs | traces/cache metadata | build logs/cache | task hashes/logs | task hashes/cache | task status | command output | hook pass/fail | strong (manifest, exit contract, PASS/CACHED/FLAKY/UNSTABLE/SKIP, sign/attest/replay) |
| Falsification/mutation/canary | no | no | no | no | no | no | no | no | strong (falsify/mutate/canary/require_falsification) |
| Safety guardrails for local runs | limited | sandboxed containers | containerized | low | low | low | low | low | strong (DSN guard, env allowlist, trust hash, sandbox denies) |
| Agent/machine interface | logs/YAML | traces/API/SDK | logs | JSON dry-run/structured flags | JSON/graph/affected | JSON/task list | text | text/json-ish | partial (`--json` run, `--events`; inspection JSON limited; plan adds doctor/explain/capabilities/exports) |

*Notes:* "Yes/partial/no" is class-level; details vary by version/config. llocal-ci intentionally differs from container/workflow emulators.

## Key gaps (relative to llocal-ci's niche)

### High value (aligned)
1. **Machine-readable execution plan / dry-run JSON.** Missing a single pre-run JSON plan with resolved command/env (redacted), selection reason, deps/waves, cache prediction, needs/guard/sandbox, timeout source.
2. **Complete JSON coverage for inspection/read-only modes.** Agents should not parse prose for list/history/health/coverage/cost/timeouts/clusters/order.
3. **Changed/staged convenience selectors.** `--touches BASE` exists; add `--changed` (HEAD/worktree) and `--staged` (index) UX for agent/hook loops.
4. **Affected-by-dependency propagation.** Optional transitive selection over `depends_on` (direct|deps) for safer diff-scoped runs.
5. **Watch mode.** File-watch rerun (affected gates only, debounced) for local/agent loops.

### Medium value (aligned)
6. **Graph export.** DOT/JSON graph for selected DAG + critical path + resources.
7. **Matrix/parameterized gates.** Declarative expansions with stable names/IDs (schema-gated).
8. **Config include/extends.** Monorepo/shared gate composition with resolved-config trust hashing.
9. **Declared artifacts.** Gate-declared outputs hashed/recorded in manifest (no upload required).
10. **Markdown/annotation summary.** PR/agent comment output built from manifest (alongside JUnit/SARIF).

### Low / not aligned now
11. **Service/container orchestration** (act/Dagger/Earthly style).
12. **Hosted workflow emulation** (GitHub Actions/GitLab CI full parity).
13. **Always-on daemon/remote control plane** as default (conflicts with simple CLI contract).

## Recommendations (what to add/integrate)

### Add now (extends current plan)
- **P1 (new): `--plan --json` dry-run execution plan.** No execution, no side effects except optional read-only cache-key computation. Include `kind,exit_code,selected_gates[],skipped[],selection_reason,cache_status,guard,sandbox,timeout_source,waves,critical_path_estimate`. Exempt JSON refusal for this mode only for `--json`.
- **P1 (new): inspection JSON coverage.** Add `--json` document support for `--list`, `--history`, `--health`, `--coverage`, `--timeouts`, `--cost`, `--clusters`, `--order` (or unify as one schema pattern). Keep events run-only.
- **P1 (new): `--changed` and `--staged`.** Resolve file sets via git; feed existing `select`/touches logic. No schema change.
- **P2 (new): `--affected deps|direct` selection mode.** Default `direct` (current behavior). `deps` includes reverse-dependency closure of touched/selected gates.
- **P2 (new): `--watch`.** Polling watcher (stdlib) + debounce + rerun affected gates; emit events/JSON; clear failure-state semantics.
- **P2 (new): `--graph json|dot`.** Export selected gate DAG/resources; deterministic.

### Integrate later (after C/E)
- **P3: matrix gates (schema bump).** Deterministic expansion at config load; manifest records expanded gate identity.
- **P3: config includes (schema bump).** Resolve/merge deterministically; trust hash over fully resolved executing config.
- **P3+: remote CAS transport interface.** Keep local CAS first; remote backend optional and signed/provenanced.

### Explicit non-goals
- Do not emulate hosted CI YAML semantics (act/GitLab-runner-exec path).
- Do not require containers/services for core runs.
- Do not replace deterministic runner decisions with LLM heuristics.

## Suggested plan deltas

Add to `docs/plans/2026-12-08-next-horizon-plan.md`:
- P1-B1 `--plan --json` dry-run execution plan (agentic, no run).
- P1-B2 inspection JSON coverage for read-only modes.
- P1-B3 `--changed/--staged` selectors.
- P2-G1 affected dependency propagation (`direct|deps`).
- P2-G2 watch mode.
- P2-G3 graph export (DOT/JSON).
- P3-G4 matrix gates (schema bump).
- P3-G5 config includes (schema bump).

Rationale: these close the main agent/monorepo UX gaps seen in Nx/Turborepo/Task/lefthook while preserving llocal-ci's unique evidence/falsification/safety strengths.
