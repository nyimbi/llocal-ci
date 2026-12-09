# Agent prompts

Copy-paste prompts for giving `llocal-ci` to a coding agent. Each one states the
job, the evidence rule, and what "done" means, because an agent that can claim
success without evidence is the failure these prompts exist to prevent.

Before any of them, make sure the tool is installed and the repo has (or will
get) a `ci.toml`. The agent-facing summary of the tool is `llms.txt`; the
machine-readable contract is `llocal-ci --capabilities --json`.

## The standing rules

Paste this block at the start of an agent session, or keep it in the project's
agent instructions:

```text
You have llocal-ci available. Rules:
- Exit codes: 0 = something verified, 1 = a gate failed, 2 = invocation/config
  error, 3 = nothing failed but nothing verified. Never treat 3 as success.
- Never treat SKIP, CACHED, FLAKY, UNSTABLE or QUARANTINED as PASS.
- Prefer `--json` output for decisions; do not parse prose.
- Inspect before executing on a changed/untrusted config: `--doctor`, then
  `--list --verbose` or `--plan`. Do not run `--trust` without showing me the
  command changes first.
- Never weaken the guard, trust or sandbox to make a gate pass. Fix the code,
  the config or the environment, and say which.
- After a fix, re-run the same selection and show the exit code.
```

## Set up CI for a repository

```text
In this repository, create or update `ci.toml` for llocal-ci.

1. Inspect the project: language, test command, lint/type commands, database or
   service needs, and any existing CI config (.github/workflows, Makefile).
2. Write gates for lint, types and tests first, with honest `tier`, `proves`,
   `touches`, `needs` and `timeout` values. Add `resource` for anything that
   cannot share the machine. Only add gates you can actually run here.
3. Run `llocal-ci --doctor` and fix every error it reports (warnings: use
   judgement, but explain any you leave).
4. Run `llocal-ci --tier fast` and report the exit code and the summary.
5. If a gate fails because of the code, fix the code. If it fails because the
   declaration is wrong, fix the declaration and say which you did.
Do not add `--trust` or disable guards. Stop and ask if a need cannot be met.
```

## Fix a failing run

```text
A llocal-ci run is failing. Work it to a verified green.

1. Run `llocal-ci --tier fast --json` (or the exact selection I give you) and
   read the exit code.
2. For each failing gate, read its log under the run directory. Do not guess
   from the gate name.
3. Fix the cause. If the failure is environmental (missing service, port,
   credential), say so and stop rather than weakening the gate.
4. Re-run the same selection until it exits 0, then run the full suite once.
5. Report: what failed, the root cause, what changed, and the final exit code.
   A gate that is SKIP or CACHED is not fixed, say so if that is what remains.
```

## Add one gate

```text
Add a llocal-ci gate for <the check I want>.

- Put it in `ci.toml` with a unique `name`, `run`, `tier`, a `proves` line that
  is true, `touches` covering what it reads, and a `timeout`.
- If the command can exit non-zero for a non-failure reason, declare `exits`.
- Add a `falsify` mutation that breaks the thing it checks, then run
  `llocal-ci --falsify --only <name>` and show that it reports PROVEN.
- Run `llocal-ci --only <name>` and show the exit code.
```

## Investigate a flaky or unstable gate

```text
Gate <name> is unreliable. Find out whether it is the gate or the code.

1. `llocal-ci --repeat 5 --only <name>` and report the stability fraction.
2. `llocal-ci --replay latest` and compare verdicts for the same tree.
3. `llocal-ci --clusters` to see whether this cause has appeared before.
4. `llocal-ci --blame` for the lines the failure names.
5. If it is genuine flakiness in the code, fix it. If it is the gate's
   environment, say exactly what is shared or racy. Do not add retries or
   `--allow-flaky` as a fix unless I approve it.
```

## Inner loop while editing

```text
While you change <area>, use the fast loop:
  llocal-ci --changed --tier fast
after each meaningful edit, and `llocal-ci --tier fast` before you report done.
If `--changed` selects nothing, say so and run the fast tier instead, because an
empty selection exits 3 and verifies nothing.
```

## Cross-repo dependency

```text
This gate depends on <other-repo>'s <gate> at commit <sha>.

1. Confirm the other repo has recorded runs: `ls <other-repo>/.ci-runs`.
2. Add `requires = [{ repo = "<path>", gate = "<gate>", sha = "<sha>" }]` to the
   gate, plus `max_age_days = <N>` if I ask for freshness.
3. Run `llocal-ci --list --verbose --only <name>` and show the requires line.
4. Run the gate. An unmet requirement is a FAIL, not a skip; report it as such
   and do not edit the pin to whatever the other repo has without asking.
```

## Pre-commit check

```text
Before we commit: run `llocal-ci --staged --tier fast` (or the full default
selection if the change is broad) and report the exit code. If it exits 1, fix
the failures and re-run. If it exits 3, say which selection verified nothing.
Do not commit on a non-zero code without telling me.
```

## Review a `ci.toml` someone else wrote

```text
Review this ci.toml as if it were executing untrusted commands, because it is:

1. `llocal-ci --doctor` and `llocal-ci --list --verbose` (no execution).
2. Read every resolved command. Flag anything that writes outside the repo,
   touches a protected database, exfiltrates env, or disables a guard.
3. Check `touches` against what each command reads, and `proves` against what
   each command actually checks.
4. Only after I approve, run `llocal-ci --trust` and then the gates.
```

## What good agent behaviour looks like

- It runs `--doctor` before its first run.
- It quotes exit codes and gate statuses instead of saying "all good".
- It distinguishes "the tree is broken" (`1`) from "the machine cannot check
  it" (`3`) and from "the config is wrong" (`2`).
- It never makes a failing gate pass by editing its `touches`, `exits`,
  `retries`, `quarantine_until`, or by adding `--allow-flaky`.
- It reports what it could not verify, instead of omitting it.
