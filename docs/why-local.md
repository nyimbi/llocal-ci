# Why local? And why not just GitHub Actions?

The short answer: hosted CI is the right place for the *team's* gate, and your
machine is the right place for the *decision you make forty times a day*. They
answer different questions, and llocal-ci is built for the second one.

This page explains the reasoning, and then compares llocal-ci with the tools
people actually choose between.

## What hosted CI is good at

GitHub Actions is a good product, and pretending otherwise would make the rest
of this page worthless. Its strengths are real:

- **A shared truth.** One run per commit that everyone can see, with the
  authority of "the gate for this pull request".
- **Isolation.** The runner is not your laptop, so a test that depends on your
  local database or your stray environment variable fails there too.
- **Elastic breadth.** Many operating systems, service containers, GPUs,
  scheduled jobs, and a marketplace of reusable actions.
- **Retention and provenance.** Logs, artifacts and attestations kept off the
  machine that produced them.

Those are properties a local runner cannot replace, and llocal-ci does not try.

## What hosted CI is bad at

The same design has costs, and every one of them is a reason a developer runs
something locally first:

1. **Latency.** A push-to-verdict round trip is minutes; an edit-verify loop is
   seconds. You cannot watch a hosted run from inside your editor's flow, and
   you make far fewer of them because each costs a wait.
2. **Opacity.** A green check is an assertion you cannot inspect while it
   happens. The workflow file that produced it may have changed, been skipped,
   or stopped enforcing anything, and the badge still shows green. A check you
   cannot watch run is not a check.
3. **Secrets leave the machine.** Every credential a hosted gate needs is
   copied into a third party's system (or a self-hosted runner you now operate).
   A gate that never needs a production-shaped DSN is a gate that cannot leak
   one.
4. **State is remote.** The logs, the manifests and the cache live in someone
   else's storage, with their retention policy and their API.
5. **Network dependence.** Offline on a train is still a working day.
6. **Cost and quota.** Private-repository minutes are metered; a long matrix is
   a bill.
7. **Cross-repository evidence.** When your workspace is eighty interdependent
   repositories that are not a monorepo, a hosted service knows nothing about
   the gate in the repository next door. Remembering that "the other one
   passed" is the only cross-repo mechanism hosted CI gives you.

## The split llocal-ci chooses

**Local for the inner loop and the evidence; hosted for the team gate.** Run
llocal-ci while you edit (fast tiers, change-set selection, caching), let it
record what was verified and what was not, and let the hosted system be the
shared authority for the merge. The two can run the same gates: llocal-ci
executes your commands, it does not ask them to be rewritten.

What local buys, concretely:

- the same verdicts seconds after an edit instead of minutes;
- the operator watches the gates run, with logs on their own disk;
- credentials never leave the machine (the guard refuses production-shaped
  DSNs outright);
- cross-repo requirements resolve against sibling checkouts' recorded runs;
- one machine-readable record per run that the hosted system never produces.

What it costs, honestly: you run it. A laptop is not clean, so a gate that
depends on ambient state can pass here and fail there - which is why the
environment is allowlisted, the run records the tree it verified, and the
manifest is exportable for the hosted run to compare against.

## How it compares

All rows are from each product's documentation, archived under
`docs/research/sources/` (see `docs/research/landscape/` for the full analysis),
not from trials. They describe the feature each product advertises.

| | llocal-ci | GitHub Actions | act | Dagger | Earthly | just | tox | pre-commit | Bazel |
|---|---|---|---|---|---|---|---|---|---|
| Where it runs | your machine | hosted GitHub runners (or self-hosted) | your machine (Docker) | your machine / any container runtime | your machine / remote runners | your machine | your machine | your machine | your machine / remote |
| Config | `ci.toml` with gates, tiers, needs, denies, proves | YAML workflows | your `.github/workflows` | code (SDKs) or container steps | `Earthfile` targets | `justfile` recipes | `tox.toml`/`tox.ini` envs | `.pre-commit-config.yaml` | `BUILD` files |
| Job model | gates with deps, waves, resource leases | jobs with `needs`, matrix, fail-fast | workflow jobs -> containers | containerized functions | make-like targets with layers | recipes | environments | hooks | targets with a build graph |
| Per-run evidence record | **manifest per run** (statuses, timings, reasons, cache source, timeout provenance) | run API, logs, artifacts | container logs | OpenTelemetry traces | build logs | command output | command output | hook output | build event protocol |
| Distinct result states | **PASS, CACHED, FLAKY, UNSTABLE, SKIP, QUARANTINED, CONTRACT, CANCELLED** | success / failure / skipped / cancelled | process exit | success / failure | success / failure | exit status | exit status | exit status | pass / fail / flaky / cached |
| Cache | content-addressed, shared per user, project-scoped | dependency cache actions | limited | content-addressed, incremental | layer cache | none | none | none | action cache + CAS |
| Prove a gate can fail | **`--falsify`, `require_falsification`** | none | none | none | none | none | none | none | none |
| Cross-repo requirement | **`requires` with commit pin, signer, freshness** | none (runs in one repo) | none | none | none | none | none | none | none (one workspace) |
| Secret/DSN guard before spawn | **yes** | secrets are injected; no database guard | passes env | passes env | passes env | passes env | passes env | passes env | passes env |
| Exit contract | **0/1/2/3, documented and tested** | step/job status | process exit | process exit | process exit | process exit | process exit | hook exit | process exit |
| Hand-off formats | JUnit, SARIF, HTML, in-toto/DSSE, Ed25519, bundle | artifacts, checks API | logs | OTel traces | images/artifacts | none | none | none | BEP |
| Cost | free, no service | metered minutes for private repos | free | free engine, paid cloud | free engine | free | free | free | free |

What the table does not show, and you should weigh:

- **Maturity and ecosystem.** GitHub Actions, Bazel and tox are years ahead in
  users, plugins and answers on the internet. llocal-ci is young and small.
- **Multi-platform matrices.** GitHub Actions and tox run the same job on many
  interpreters and operating systems out of the box; llocal-ci has tiers and
  shards, not a hosted fleet.
- **Team authority.** Only a hosted (or self-hosted server) system gives one
  answer everyone trusts for a pull request.

## When to choose what

- **You want the team's merge gate:** GitHub Actions (or your hosted system).
  Use llocal-ci beside it for the inner loop and the evidence.
- **You want to replay GitHub workflows faithfully:** act.
- **You want portable, containerized pipelines with strong caching:** Dagger,
  or Earthly if you like a Makefile-shaped model.
- **You want a command runner:** just.
- **You want a Python environment matrix:** tox.
- **You want git hooks:** pre-commit or lefthook.
- **You want a monorepo affected graph and task cache:** Nx or Turborepo.
- **You want hermetic, remote-executable builds:** Bazel.
- **You want a local verdict you can trust, record, analyze and hand over,
  with cross-repo evidence and no container requirement:** llocal-ci.

The honest summary: llocal-ci is not a replacement for any of them. It is the
piece they all leave out - the local run whose verdict is honest and whose
record is evidence.

## The evidence behind the comparison

- `docs/research/landscape/` - the surveyed products, job by job. Earthly's
  README records that Earthly Cloud (including Satellites) shut down on
  2025-07-16, which is why its row says "free engine" and no cloud.
- `docs/research/domain/` - what the domain requires of a CI verdict.
- `docs/research/users/` - who has the pain and what they said.
- `docs/research/run-time-100x/` - where the time goes and what a 100x would
  take.
- `docs/research/sources/` - every archived page the claims rest on.
