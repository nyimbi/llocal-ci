# llocal-ci

Run a project's CI locally, from a declarative `ci.toml`. No hosted runner, no
billing, no green badge that means nothing.

## What is this?

`llocal-ci` is a small, stdlib-first CI runner for your own machine. You declare
your gates (lint, types, tests, migrations, whatever) in one `ci.toml`, and the
tool runs them in dependency order, reports each one honestly, and exits with a
stable code a wrapper can branch on.

It exists because a hosted CI system can stop enforcing anything without saying
so: an expired account, a runner that never starts, a workflow file in a
directory nobody reads. A check you cannot watch run is not a check. This tool
runs the same gates where the code is written, so they can be watched, timed,
killed and asked awkward questions.

## What you get

- **Honest evidence.** A cache hit is `CACHED`, a skip is `SKIP`, a retry-pass is
  `FLAKY`, a disagreement across repeats is `UNSTABLE`. None of them is folded
  into `PASS`.
- **A stable exit contract.** `0` verified something, `1` a gate failed, `2` the
  invocation or config is wrong, `3` nothing failed but nothing was verified.
- **Selection by change.** Run everything, one tier, one gate, or the gates a
  diff can affect.
- **Proof, not vibes.** `--falsify` shows a gate can fail; `--mutate` asks which
  defect classes it cannot detect; `--coverage` finds two gates wearing one
  claim.
- **Evidence you can hand over.** Manifests, HTML reports, JUnit, SARIF,
  in-toto attestations, and optional Ed25519 signatures.
- **A safety model.** Environment allowlisting, a DSN guard, log redaction, and
  a trust check over the commands you agreed to run.

## Where to go next

| If you want to... | Read |
|---|---|
| install it and run something in five minutes | [Quick start](quickstart.md) |
| install it properly, with signing or a shared tool copy | [Installation](installation.md) |
| know why this is local when GitHub Actions exists, and how it compares | [Why local?](why-local.md) |
| understand the design and the honest-evidence rules | [How it works](how-it-works.md) |
| see what every verdict means and when to trust it | [Evidence you can check](honest-evidence.md) |
| see every mode and selector | [Using llocal-ci](usage.md) |
| write your own gates, matrix or cross-repo requirements | [Writing gates](gates.md) |
| hand the tool to a coding agent | [Agent prompts](agent-prompts.md) |
| make runs faster without weakening a verdict | [Performance](performance.md) |
| ship a gate of your own | [Gate plugins](plugins.md) |
| contribute to the tool | [Contributing](contributing.md) |

The source lives at
[github.com/nyimbi/llocal-ci](https://github.com/nyimbi/llocal-ci).
