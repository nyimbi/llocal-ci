"""`llocal-ci` — run a project's CI locally, from its `ci.toml`."""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import subprocess
import sys
from pathlib import Path

from . import config as config_mod
from . import schema
from .config import TIERS, ConfigError, Project
from .registry import EndpointError, configured_endpoint, decide
from .runner import (
    DEFAULT_TIMEOUT,
    GuardedRefusal,
    Run,
    gate_environment,
    run_gates,
    summarize,
    write_manifest,
)

#: Gates the tool ships, declared in ci.toml as `uses = "<name>"`. Resolved to
#: a `python -m` invocation of the shipped module, so a project never copies
#: the implementation and the two copies cannot drift.
#:
#: Discovered from the `llocal_ci.gates` entry-point group rather than listed
#: here. A hardcoded dict is a second copy of the registry that goes stale the
#: first time a gate is added to one and not the other — `gate.py` existed twice
#: in one tree and the deployed copy was not the one the checker read — and it
#: also means only this repository can ship a gate.
LIBRARY = dict(schema.SHIPPED_GATES)


def _resolve_uses(project: Project, config_path: Path) -> Project:
    """Replace each `uses = "<name>"` gate's command with the shipped module.

    The resolved command carries `--config`, so the gate reads the same file the
    registry came from. Without it the CLI parses one file while the gate parses
    a literal `ci.toml`, and the divergence is silent until the two differ.
    """
    resolved = []
    for gate in project.gates:
        if not gate.uses:
            resolved.append(gate)
            continue
        module = LIBRARY.get(gate.uses)
        if module is None:
            raise ConfigError(
                f"gate {gate.name!r}: `uses = {gate.uses!r}` is not a gate this tool ships. "
                f"Known: {', '.join(sorted(LIBRARY))}."
            )
        command = (
            f'{sys.executable} -m {module} --project-root "$PWD" '
            f"--config {shlex.quote(str(config_path))}"
        )
        resolved.append(dataclasses.replace(gate, run=command))
    return dataclasses.replace(project, gates=tuple(resolved))


def _default_cache_dir() -> Path:
    """The per-user shared cache: `$XDG_CACHE_HOME/llocal-ci` or `~/.cache/llocal-ci`.

    Pure: it computes the path and creates nothing. A read-only mode (`--plan`)
    asks for the same store the run will use without touching the disk, and the
    writer creates it owner-only when it first stores an entry.
    """
    import os

    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "llocal-ci"


def _cache_store(args: argparse.Namespace, project: Project, config_path: Path) -> Path | None:
    """The shared cache directory this invocation selects, or None for the local one.

    Precedence: `--local-cache` (force the per-run-dir cache), then
    `--cache-dir`, then config `cache_dir`, then the per-user default. The
    default is what makes reuse the normal case: the local cache lives under one
    run directory, while the shared store serves every run and every checkout of
    the project on the machine. A relative value resolves against the config's
    directory, not the working directory, so two checkouts agree on the path.
    """
    if getattr(args, "local_cache", False):
        return None
    chosen = getattr(args, "cache_dir", None) or project.cache_dir
    if not chosen:
        return _default_cache_dir()
    store = Path(chosen).expanduser()
    if not store.is_absolute():
        store = (config_path.parent / store).resolve()
    return store


def _list_verbose(project: Project, gates: tuple) -> int:
    """What each gate will actually run, without running it.

    `--list` prints a name and a promise. The gap between that and the command
    is where four separate defects lived: a `uses` gate resolved against the
    wrong `ci.toml`, a probe aimed at a port the DSN does not name, a `denies`
    that confines nothing on this platform, and a DSN the guard will refuse.
    Every one is visible in the resolved form and invisible in the summary, and
    the cost of finding out by running is the whole wall clock.

    The environment is printed as a diff against the allowlisted operator
    environment, not whole: a gate's env is mostly inherited and printing it
    verbatim buries the two variables the gate actually declares.

    The rows come from `doctor.gate_plan` — the same structured computation
    `--doctor` turns into findings — so the preview and the preflight cannot
    disagree about what a gate will run, what the guard will say, or what the
    sandbox will confine.
    """
    from . import guard
    from .doctor import gate_plan

    for gate in gates:
        # One structured computation per gate, shared with `--doctor`.
        plan = gate_plan(project, gate, project.source.parent if project.source else None)
        print(f"\n{gate.name}  [{gate.tier}]")
        print(f"  proves   {gate.proves or '(not stated)'}")
        print(f"  run      {gate.run}")
        if gate.uses:
            print(f"  uses     {gate.uses}")
        if gate.depends_on:
            print(f"  after    {', '.join(gate.depends_on)}")
        if gate.needs:
            print(f"  needs    {', '.join(gate.needs)}")
        if gate.resource:
            print(f"  resource {gate.resource}")
        if gate.timeout is not None:
            print(f"  timeout  {gate.timeout:g}s")
        if gate.exits:
            print(f"  exits    {', '.join(str(c) for c in gate.exits)}")
        if gate.expects:
            # Printed in the resolved form because the whole value of an
            # expectation is that a machine can re-derive it, and a declaration
            # nobody has read back is one nobody has checked.
            print(
                f"  expects  {gate.expects.get('kind')} "
                f"{gate.expects.get('url', '')} = {gate.expects.get('code', '')} "
                f"(observed {gate.expects.get('on', '')})"
            )
        if gate.requires:
            # Resolved here, not merely listed. A requirement is a claim about
            # another repository *right now*, and printing the declaration
            # without checking it is the same "declared but not applied" gap
            # `--list` exists to close for the guard and the sandbox.
            print("  requires")
            for line in plan.requires_lines:
                print(f"  {line}")
            if plan.requires_unmet:
                print("  REQUIRES UNMET — this gate will FAIL when it runs")

        env = plan.env
        declared = plan.declared_env
        if declared:
            print(
                "  env      (declared and inherited-from-project; inherited operator vars omitted)"
            )
            for key in sorted(declared):
                # Redacted on the same rule the guard's own messages use. A
                # preview that leaks the credential it refused to use is worse
                # than no preview: this output is read at a terminal that gets
                # scrolled back through and pasted into issues.
                print(f"           {key}={guard._redact(declared[key])}")

        # The guard's verdict, before the run pays for finding out.
        if plan.guard_refusals:
            print("  GUARD    REFUSES:")
            for line in plan.guard_refusals:
                print(f"           {line}")
        elif any(k in env for k in ("DATABASE_URL", "REDIS_URL")):
            print("  guard    passes")

        confinement = plan.confinement
        if gate.denies:
            state = "confined" if confinement.confined else "NOT CONFINED"
            print(f"  denies   {', '.join(gate.denies)} ({state})")
            if confinement.reason:
                print(f"           {confinement.reason}")

        # `proves` is the line the summary prints and the one an operator reads
        # to decide whether a gate is worth its runtime. It is free text, and a
        # claim that does not match the command is a green light labelled with a
        # different light's purpose. Checked against the *resolved* command, so
        # a `uses` gate is read through what it will actually run.
        for finding in plan.contract:
            print(f"  PROVES   {finding}")
    print()
    return 0


#: The option groups, in the order they print. A flat list of forty-six options
#: is not searchable by eye, and the order they happen to be declared in says
#: nothing about what any of them is for. The blurbs are one line each because
#: they print above the options they introduce, not instead of them.
_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("Run", "Run — the ordinary invocation, and what it does differently", ""),
    ("Inspect", "Inspect — answer a question about the gates or the history, and exit", ""),
    ("Diagnose", "Diagnose — a failure is in front of you and the question is which change", ""),
    ("Prove", "Prove — whether a gate can fail, and whether it can detect a defect", ""),
    ("Replay", "Replay — a recorded run, re-run to see whether it reproduces", ""),
    ("Output", "Output — the same run, for a machine or for somebody else", ""),
    ("Evidence", "Evidence — make a manifest verifiable, or hand it to supply-chain tooling", ""),
    ("Safety", "Safety — what you agreed to run", ""),
    ("Help", "Help — find an option, or read the longer note for one", ""),
)

#: The longer note for an option, printed by `--help-all` and searched by
#: `--search`. Kept beside the option rather than in a document so the two
#: cannot drift, and written only where the one-line help cannot carry the
#: reason — an option whose note restates its help is noise in the one place
#: a reader goes for detail.
_NOTES: dict[str, str] = {
    "--config": (
        "Reads this path instead of ./ci.toml. Relative to the working directory, "
        "not to the config — a config that pointed at another config would be a "
        "search path, and a gate set assembled from two files is one nobody can read."
    ),
    "--tier": (
        "An expression, not a name: comma-separated tiers compose, so "
        "`--tier fast,security` runs both. `default` expands to `fast,default` "
        "wherever it appears, so `--tier default,security` includes fast once."
    ),
    "--only": (
        "Replaces the tier selection entirely rather than filtering it. That is "
        "what makes `--tier fast --only an-a11y-gate` run the a11y gate, which is "
        "the useful reading for the inner loop — and it means the two flags do not "
        "compose."
    ),
    "--jobs": (
        "Concurrency is opt-in because sequential is deterministic, its output is "
        "readable, and the resource leases make concurrency *safe* rather than "
        "correct-by-luck. Once gates overlap the summary gains a critical path and "
        "an unattributed-time line: three 10s gates are 30s serially and 10s in "
        "parallel with identical per-gate durations, so tuning by 'slowest gate' "
        "optimises the schedule question with a per-gate number."
    ),
    "--fail-fast": (
        "Stops *starting* later gates. The wave already in flight completes, "
        "because killing a running gate to save the remainder of its own wave "
        "costs more than it saves and leaves the resource leases in an unknown "
        "state. That is the honest boundary of the promise."
    ),
    "--no-cache": (
        "A cached result is a claim about an earlier run of the same inputs. "
        "Useful when the inputs are what you doubt."
    ),
    "--repeat": (
        "A gate below 1.0 is UNSTABLE: neither a pass nor a failure, and it fails "
        "the run. A verdict that is a coin flip is not evidence either way."
    ),
    "--allow-flaky": (
        "An opt-in to a gate that failed and then passed — the most common way a "
        "suite lies is a flaky gate averaged into green, so it is an opt-in rather "
        "than the default. It does not reach UNSTABLE: there is no flag for a coin "
        "flip, because there should not be one."
    ),
    "--list": (
        "Answers without running anything, so it is safe on a tree whose gates "
        "you do not trust yet. Add --verbose for what each gate *will* run."
    ),
    "--verbose": (
        "Prints the resolved command, the effective environment, the guard's "
        "verdict and whether a declared `denies` is enforced on this platform, "
        "including the sandbox backend/reason (e.g. sandbox-exec/bwrap) or why it is "
        "unconfined. Four separate defects were only visible in the resolved form, "
        "and finding them by running costs the whole wall clock."
    ),
    "--schema": (
        "Answers before the config is read, because 'what does this build support' "
        "must be answerable on a tree whose config this build refuses. Includes "
        "schema-versioned config keys/features (e.g. matrix gate expansion, top-level "
        "include merges, cache_dir, notify include, requires.max_age_days freshness)."
    ),
    "--capabilities": (
        "The same question in one machine-readable document: version, schema, exit "
        "codes, result states, tiers, needs, denies, shipped gates, and the "
        "recommended agent loop. `--json` emits it as a document (`kind` and "
        "`exit_code` included); `--events` is refused, like every other question-"
        "answering mode. Read before the config, so it works on a tree this build "
        "refuses. Feature versions cover schema-gated keys such as matrix, top-level "
        "include, and cache_dir."
    ),
    "--doctor": (
        "Validates before the run pays for finding out: config keys, touches that "
        "match nothing, falsify proofs that cannot be applied, commands naming "
        "missing paths, guards that will refuse, capabilities that are down, and "
        "what the sandbox will and will not confine (backend/reason). Runs no gate "
        "command and needs no trust acknowledgement. `--json` emits a findings "
        "document; errors exit 2, warnings exit 0, unless `--strict`."
    ),
    "--explain": (
        "Why a gate has the status it has, from the recorded run (`--run-id`, "
        "default latest): a deterministic `why` per result, derived from the "
        "status and reason fields, never from a log. With no recorded runs it "
        "falls back to a planned explanation — selection, wave, skip verdict, "
        "cache key, guard, sandbox, trust — and says so. `--json` emits the rows; "
        "a named `--run-id` that does not exist is exit 2."
    ),
    "--plan": (
        "The run computed before it runs: selection with its reason, dependency "
        "waves, resolved commands, per-need probe status, guard and sandbox "
        "verdicts, timeout bounds and their sources, and cache hit/miss against "
        "the run directory the run will use. Executes nothing and needs no trust "
        "acknowledgement; capability probes are read-only machine questions. "
        "Empty selection is exit 3; the plan itself exits 0."
    ),
    "--strict": (
        "With `--doctor`: warnings exit 2 as well. Off by default, because a "
        "heuristic that fails the build is a heuristic the operator will learn to "
        "ignore; the flag is the opt-in to holding the tree to the advisories."
    ),
    "--health": (
        "Scores each gate on its own history and names the reason for the number. "
        "The finding it exists for: a gate that passed all forty runs and was never "
        "watched failing is equally consistent with a gate that checks nothing."
    ),
    "--history": (
        "The raw counts the score is computed from. Cached results are excluded "
        "from every rate — a gate cached 400 times and run twice has two samples."
    ),
    "--trend": (
        "Compares two history windows (A since the boundary, B the same-sized "
        "window before it) and flags regressions: new failures, flaky-rate rise "
        "> 10 percentage points, or p95 slower by >25% and >2s. No history exits 3."
    ),
    "--since": (
        "The trend boundary: `last-green` (default), a positive integer N (last N "
        "runs), or a run id. Read only with --trend."
    ),
    "--timeouts": (
        "Three sources, and the order is the design: a declared `timeout` wins "
        "outright, then a bound derived from the gate's own p99 plus headroom, then "
        "the default. A derived bound is never used below ten observed runs, where "
        "the p99 *is* the max, and never used above the default, which would loosen "
        "a bound the tool already applies from what may be a record of past hangs."
    ),
    "--adaptive-timeouts": ("Off by default so two runs of an unchanged tree do the same thing."),
    "--cache-dir": (
        "A shared content-addressed cache store. Entries live under "
        "<dir>/entries/<full-sha256>.json and hits report cache_source=shared. "
        "Default: config cache_dir, else $XDG_CACHE_HOME/llocal-ci (or "
        "~/.cache/llocal-ci). The key names the project, so different projects "
        "never share a verdict, while two checkouts of one project do."
    ),
    "--local-cache": (
        "Keep the cache inside this run directory (the pre-default behaviour). "
        "Overrides --cache-dir and config cache_dir for this invocation; useful "
        "when a shared store is suspect or the run directory is the unit you "
        "are inspecting."
    ),
    "--bundle": (
        "One recorded run as a directory a reviewer can open offline: the manifest "
        "(with any signature), every gate log, traces and the falsify ledger, plus a "
        "README and SHA256SUMS. The cache is deliberately not copied - it is machine "
        "state, not the record of what happened. Refuses a non-empty destination."
    ),
    "--expires-after-days": (
        "Records the date after which this manifest's claims must not be reused. A "
        "consumer that honours it (cross-repo `requires`) refuses expired evidence, so "
        "a green from long ago cannot answer for today's tree."
    ),
    "--cost": (
        "Duration times what the gate monopolises while it runs: a two-minute gate "
        "holding the `db` lease blocks every other database gate, a five-minute one "
        "holding nothing blocks nobody. Runs nothing — it reads the manifests."
    ),
    "--order": (
        "Proposes `depends_on` edges from co-failure and prints the counts it rests "
        "on, because correlation over a handful of runs is not causation and a "
        "shared third cause reads exactly the same way."
    ),
    "--coverage": (
        "Two gates claiming the same `proves` whose declared inputs never moved "
        "together are two gates wearing one claim, and a defect in the intersection "
        "is caught by neither. Divergent inputs are not themselves a defect — read "
        "each pair against what its `proves` line claims. Also reports a single "
        "gate whose command or `falsify` proof depends on a path outside its "
        "`touches`, which is a gate the selector will skip for a change that "
        "alters what it checks; that finding exits 1."
    ),
    "--clusters": (
        "Signatures survive what differs between two runs of one defect — a "
        "timestamp, an absolute temp path, a pid, a duration — so a defect that "
        "returns is one row and not forty."
    ),
    "--blame": (
        "Only the paths the *log* names are blamed, never the gate's `touches` set: "
        "the log is what the gate reacted to, and a gate declaring twenty files "
        "while failing on one would otherwise produce nineteen blames of noise."
    ),
    "--touches": (
        "A conditional frequency over the recorded diffs, not a correlation "
        "coefficient: the sample is a handful of runs and a coefficient on eight "
        "points is a number with a decimal point pretending to be a measurement."
    ),
    "--changed": (
        "The worktree change set without a base ref: `git diff --name-only "
        "--diff-filter=ACMR HEAD` unioned with `git ls-files --others "
        "--exclude-standard`, so uncommitted edits and brand-new files both "
        "reach the selector. Mutually exclusive with `--staged` and `--touches` "
        "(two answers to one question); a tree git cannot answer is exit 2, "
        "because an unknown change set is not an empty one."
    ),
    "--staged": (
        "The index against HEAD: what `git commit` would record, and what the "
        "gates should therefore verify before the commit exists. Mutually "
        "exclusive with `--changed` and `--touches`, and the same fail-closed "
        "contract when git cannot answer."
    ),
    "--watch": (
        "Run now, then again on every settled tree change. The loop is a parent "
        "of full runs: each cycle is an ordinary invocation with your own flags, "
        "so trust, guards, selection, and the manifest are the ones the tool "
        "already defines. Changes are debounced — a second scan one interval "
        "later must agree — and Ctrl-C stops cleanly with `watch stopped`. A "
        "config change stops the watch at exit 2: review it, then restart."
    ),
    "--interval": (
        "The watcher's poll interval and debounce window, in seconds (minimum "
        "0.2). One knob, because the two are the same question: how long must "
        "the tree be still before the change is real."
    ),
    "--affected": (
        "Propagation distance for a diff-based selection. `direct` runs the "
        "gates the change set touches; `deps` adds every gate that depends on "
        "them, transitively, because a gate whose prerequisite moved can break "
        "even when its own inputs did not. Prerequisites of the result are "
        "always included, whatever the distance. Applies only to a diff-based "
        "selection: `--affected deps` without `--touches`/`--changed`/"
        "`--staged` is exit 2, because a tier selection has no change set to "
        "propagate through."
    ),
    "--attribute": (
        "Applies subsets of the diff to a scratch tree checked out at BASE, runs "
        "the gate, and halves the set until one file is left — every probe a real "
        "run, and the logs kept. Exits 2 when nothing could be attributed."
    ),
    "--probes": (
        "Every probe is a real run of the gate, so the budget is a wall-clock "
        "decision. A file past it is reported as *not searched* rather than as "
        "'made no difference' — only one of those clears the file."
    ),
    "--observe": (
        "A syscall trace where a tracer can attach, and a before/after snapshot "
        "where it cannot. The two are kept in separate columns because a "
        "snapshot's empty read set reported as 'this gate reads nothing' is a "
        "confident wrong answer about a gate nobody watched."
    ),
    "--canary": ("A dispatcher you have never watched fail is not evidence it can fail."),
    "--canary-guard": (
        "Plants a DSN naming the maintenance database in every gate's *effective* "
        "environment — including a gate that overrides DATABASE_URL, which is the "
        "path the guard exists for — and requires the refusal."
    ),
    "--falsify": (
        "Proves a gate responds to one mutation a human wrote, which is a statement "
        "about a specific patch: a gate can be written to fail on exactly that "
        "patch and nothing else. `--mutate` asks the broader question."
    ),
    "--mutate": (
        "Mutants that do not parse are killed by the interpreter, not the gate, so "
        "they are discarded — counting them is how a score reaches 100% on a gate "
        "that runs `true`. A survivor is a question, not a verdict, which is why it "
        "exits 0."
    ),
    "--recheck": (
        "Re-derives the declared fact from the URL and the code with the standard "
        "library, so it works without `curl` and cannot be talked into a different "
        "answer by whatever the gate's shell does. It does not follow redirects, "
        "which is the behaviour that causes the rot in the first place."
    ),
    "--replay": (
        "The cache is off, because a served cache hit would report SAME for a gate "
        "that never executed — this tool's own defect class, inside the mode "
        "written to detect it. The tree is checked first: replaying against a "
        "different tree is a comparison of two runs, not a replay of one."
    ),
    "--replay-force": (
        "The acknowledgement that you want the comparison anyway, on a tree that "
        "has moved since the record was written."
    ),
    "--json": (
        "One document for the run, carrying an `exit_code` field that is the code "
        "the process actually exits with. A wrapper reads `$?` to decide and the "
        "document to report; a disagreement between them is a script taking one "
        "action and logging another. Refused (exit 2) by any mode that answers a "
        "question and returns before a run exists — `--health`, `--list`, "
        "`--history`, `--report` and the rest — because those printed the same "
        "table with and without it."
    ),
    "--events": (
        "One JSON object per line as gates start and finish, so a watcher can "
        "stream it. Goes to stdout, which is why `--ui` draws on stderr."
    ),
    "--ui": (
        "Refuses a stream that is not a terminal: its control codes are not output, "
        "and a run redirected to a file would get a log of cursor movements instead "
        "of a record. A gate that has used most of its own timeout is marked NEARLY "
        "*before* the bound, because the runner kills the process group the instant "
        "it elapses."
    ),
    "--ui-interactive": (
        "`--ui` plus the keyboard. `q` quits the *view* and lets the run finish, "
        "because reading the display should not be a decision with a side effect; "
        "`c` is the key that stops the run, and it kills the gate in flight the same "
        "way a timeout does — the whole process group, not the shell. A cancelled "
        "gate is reported as a failure and named as cancelled, never folded into a "
        "pass: it did not finish, so nothing was verified. Gates get /dev/null on "
        "stdin while this is on, because the view is reading the terminal and the "
        "two would otherwise race for the operator's keys."
    ),
    "--serve": (
        "Serves the recorded runs, read-only, and blocks until Ctrl-C — which is a "
        "clean stop and exits 0. No authentication: the server binds loopback and "
        "that is the whole boundary, so `--serve-host` refuses anything but a "
        "loopback address rather than publishing every gate's log to a network. "
        "Logs are redacted and escaped exactly as `--report` does it, and the "
        "document is self-contained — no CDN, no font, no fetch — because a local "
        "tool has to work on the machine with no network."
    ),
    "--serve-live": (
        "Runs the gates and serves them while they run, then exits with the run's "
        "own code. It exits when the run ends rather than staying up: a wrapper "
        "reading `$?` would otherwise block forever on a verdict that was settled "
        "the moment the last gate finished. It executes the project's gates, so it "
        "passes through the trust check like any other run — unlike `--serve`, "
        "which only reads."
    ),
    "--junit": (
        "A recorded run as JUnit XML, so a hosted consumer can read what this "
        "tool verified. Statuses keep their identity: CACHED and FLAKY pass "
        "carrying their `llocal_ci.status` property, QUARANTINED skips carrying "
        "its dates, UNSTABLE and FAIL fail with the cause in the type. Failing "
        "logs carry a redacted tail. A projection of the manifest, never a "
        "second source of truth; `--json`/`--events` are refused like every "
        "question-answering mode."
    ),
    "--sarif": (
        "A recorded run as SARIF 2.1.0, for code-scanning consumers: one result "
        "per non-pass gate, levels per the decision record (errors for what "
        "fails the run, warnings for what is excused), and no locations — the "
        "manifest records no file/line, and a fabricated location is a claim "
        "the evidence does not make."
    ),
    "--graph": (
        "The dependency structure of the current selection, as JSON or DOT: "
        "nodes carry tier, resource, depends_on, and the scheduler's own wave, "
        "and edges run prerequisite -> dependent. The critical path is marked "
        "only where a recorded run matches the selection exactly; otherwise "
        "every node says so. Read-only: no gate executes and no trust is "
        "needed. `--json`/`--events` are refused, because `--graph json` is "
        "the JSON output itself."
    ),
    "--report": (
        "One self-contained HTML file: no stylesheet link, no font, no CDN, no "
        "script — a CI artifact is read years after it was written, which is "
        "exactly when a CDN link is dead. Escaped, redacted, and honest about "
        "being a tail."
    ),
    "--notify": (
        "The long tiers are the ones worth having and the ones nobody sits "
        "through. Nothing is sent unless asked: `[[notify]]` declares where, this "
        "is the decision to send. A failed notification never changes the exit "
        "code, because an operator who learns otherwise learns to remove the "
        "notifications."
    ),
    "--metrics": (
        "Prometheus text exposition: a plain text contract, no client library, "
        "diffable in a repository. An absent series emits no sample rather than a "
        "zero, because a zero rate and an unmeasured gate are the same number and "
        "opposite findings."
    ),
    "--keygen": (
        "Once per machine, not per repo. Answers before the config is read, "
        "because a repo whose config this build refuses is still a repo you may "
        "want to be able to sign for."
    ),
    "--sign": (
        "Ed25519 via the optional `cryptography` extra. Not hand-rolled: an "
        "implementation written here would be unaudited arithmetic standing "
        "between a manifest and the claim it makes."
    ),
    "--verify": (
        "A signature does not attest that the gates ran, that they ran on the tree "
        "the manifest names, or that the tree is the one you meant — and the "
        "verifier prints that limit every time rather than documenting it once."
    ),
    "--public-key": (
        "Without it the check is against the key carried in the manifest, which "
        "answers only whether the file is intact. Anyone can generate a key and "
        "sign a lie, and the output says so."
    ),
    "--attest": (
        "Deliberately not a SLSA provenance predicate: the SLSA predicate is a "
        "claim about how an artifact was built, a test-suite run is none of those, "
        "and a consumer's policy would accept a statement whose fields mean "
        "something other than the policy assumes."
    ),
    "--trust": (
        "A gate's `run` is an arbitrary shell command read from a repository file. "
        "The environment allowlist, the DSN guard and the redaction all bound what "
        "a gate can reach; none of them covers *which commands you agreed to run*."
    ),
    "--help-all": "Adds the longer note for every option.",
    "--search": (
        "Matches option names, the one-line help and the longer notes, and prints "
        "the group each hit belongs to. Exit 2 when the term matches nothing, so a "
        "typo does not read as 'no such option'."
    ),
}

_EPILOG = """\
exit codes
  0  every selected gate passed, was cached, or was quarantined
  1  a gate failed — the tree is broken
  2  the invocation or the config is wrong
  3  nothing failed, and nothing was verified

  3 is not a shade of 1. An unsatisfied `needs`, an empty tier selection and a
  diff no gate declares all run nothing: nothing failed, but nothing measured
  anything either, and the operator's next move is to fix the machine rather
  than the code.

common invocations
  llocal-ci --tier fast                 the inner loop
  llocal-ci --list --verbose            what each gate will run, without running it
  llocal-ci --only ruff-check           one gate, whatever its tier
  llocal-ci --touches HEAD              which gates this diff can affect
  llocal-ci --attribute HEAD~1          which changed file the failure is in
  llocal-ci --search timeout            find an option

environment
  CI_PROTECTED_DATABASES   comma-separated database names the guard refuses

See README.md for the reasoning behind each mode, and docs/improvements/ for the
defect register.
"""


def _option_rows(parser: argparse.ArgumentParser) -> list[tuple[str, str, str]]:
    """`(flag, group, text)` for every option, in the order the help prints them.

    Built from the parser's own actions rather than from a table here, because a
    table is a second copy of the help that goes stale the first time an option
    is added to one and not the other — and it would then be searched, and
    report a hit for a flag that does not exist.
    """
    rows: list[tuple[str, str, str]] = []
    groups = getattr(parser, "_action_groups", None) or []
    for group in groups:
        for action in getattr(group, "_group_actions", ()):
            if not action.option_strings:
                continue
            text = " ".join(
                filter(None, (action.help or "", _NOTES.get(action.option_strings[0], "")))
            )
            rows.append((" ".join(action.option_strings), group.title, text))
    if rows:
        return rows
    return [
        (
            " ".join(a.option_strings),
            "options",
            " ".join(filter(None, (a.help or "", _NOTES.get(a.option_strings[0], "")))),
        )
        for a in parser._actions
        if a.option_strings
    ]


def _search(parser: argparse.ArgumentParser, term: str) -> str:
    """Every option whose name, help or note contains `term`, by group."""
    needle = term.lower()
    hits = [
        row for row in _option_rows(parser) if needle in row[0].lower() or needle in row[2].lower()
    ]
    if not hits:
        return ""
    lines = [f"options matching {term!r}:", ""]
    current = ""
    for flag, group, _ in hits:
        if group != current:
            lines.append(f"{group}:")
            current = group
        lines.append(f"  {flag}")
    lines.append("")
    lines.append("Run `--help-all` for the longer note on any of them.")
    return "\n".join(lines)


def _full_help(parser: argparse.ArgumentParser) -> str:
    """The ordinary help, then every longer note. Nothing is repeated: the notes
    are printed for the options that have one, and the one-line help already
    carried the rest."""
    parts = [parser.format_help().rstrip()]
    noted = [(flag, _NOTES[flag]) for flag in _NOTES]
    if noted:
        parts.append("")
        parts.append("longer notes")
        for flag, note in noted:
            parts.append(f"  {flag}")
            parts.append(f"      {note}")
    return "\n".join(parts)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llocal-ci",
        description=(
            "Run a project's CI locally, from a ci.toml. No hosted runner.\n"
            "\n"
            "Options are grouped below; `--search TERM` greps them, and "
            "`--help-all`\nadds the longer note for each. Exit codes: 0 pass, "
            "1 a gate failed,\n2 the invocation or config is wrong, 3 nothing "
            "failed and nothing was verified."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    groups = {key: parser.add_argument_group(title, blurb) for key, title, blurb in _GROUPS}
    groups["Run"].add_argument("--config", default=config_mod.CONFIG_NAME, help="path to ci.toml")
    groups["Run"].add_argument(
        "--tier",
        default="default",
        metavar="TIERS",
        help=(
            "which tiers to run, comma-separated for more than one. "
            f"Known: {', '.join(TIERS)}; `default` includes fast"
        ),
    )
    groups["Run"].add_argument(
        "--only",
        default=None,
        action="append",
        metavar="GATE",
        help=(
            "run these gates by name, whatever their tier (overrides --tier). "
            "Repeat the flag to name more than one"
        ),
    )
    groups["Run"].add_argument(
        "--changed",
        action="store_true",
        help=(
            "select gates by the uncommitted change set: `git diff HEAD` plus "
            "untracked files, through the same `touches` matcher --touches uses"
        ),
    )
    groups["Run"].add_argument(
        "--staged",
        action="store_true",
        help=(
            "select gates by the staged change set: `git diff --cached`, through "
            "the same `touches` matcher --touches uses"
        ),
    )
    groups["Run"].add_argument(
        "--affected",
        default="direct",
        choices=("direct", "deps"),
        help=(
            "how far the change set propagates: `direct` runs the gates the "
            "diff touches; `deps` also runs every gate that depends on them, "
            "transitively. Requires a diff-based selection (--touches/"
            "--changed/--staged)"
        ),
    )
    groups["Run"].add_argument(
        "--watch",
        action="store_true",
        help=(
            "run now, then re-run the selection on every settled tree change; Ctrl-C stops cleanly"
        ),
    )
    groups["Run"].add_argument(
        "--interval",
        default=1.0,
        type=float,
        metavar="SECONDS",
        help="the watcher's poll interval, and its debounce window (minimum 0.2)",
    )
    groups["Prove"].add_argument(
        "--canary",
        action="store_true",
        help=(
            "replace every command with `false`; proves the runner reports failure. "
            "Add --canary-guard to prove the guard refuses too"
        ),
    )
    groups["Prove"].add_argument(
        "--canary-guard",
        action="store_true",
        help=(
            "plant a protected DSN in every gate's environment and require the guard "
            "to refuse it — `--canary` alone proves nothing about the guard"
        ),
    )
    groups["Inspect"].add_argument("--list", action="store_true", help="list gates and exit")
    groups["Inspect"].add_argument(
        "--verbose",
        action="store_true",
        help=(
            "with --list: print each gate's resolved command, effective environment, "
            "guard verdict, and confinement — what it *will* run, without running it"
        ),
    )
    groups["Inspect"].add_argument(
        "--schema",
        action="store_true",
        help="print the config schema this build implements, and the gates it ships",
    )
    groups["Inspect"].add_argument(
        "--capabilities",
        action="store_true",
        help=(
            "print what this build can do — exit codes, result states, tiers, "
            "shipped gates, agent commands — as text or, with --json, as a document"
        ),
    )
    groups["Inspect"].add_argument(
        "--doctor",
        action="store_true",
        help=(
            "validate config, touches, falsify proofs, guards, and sandbox readiness "
            "without running gates; --json emits a findings document"
        ),
    )
    groups["Inspect"].add_argument(
        "--strict",
        action="store_true",
        help="with --doctor: warnings become exit 2 (errors always are)",
    )
    groups["Inspect"].add_argument(
        "--explain",
        action="store_true",
        help=(
            "explain a recorded run's results (or, with no runs, what a run "
            "would do); --json emits the rows"
        ),
    )
    groups["Inspect"].add_argument(
        "--plan",
        action="store_true",
        help=(
            "compute the run without running it: selection, waves, resolved "
            "commands, need probes, guard/sandbox verdicts, timeouts, cache "
            "status; --json emits the plan document"
        ),
    )
    groups["Run"].add_argument("--run-dir", default=None, help="where gate logs are written")
    groups["Run"].add_argument(
        "--jobs",
        type=int,
        default=1,
        metavar="N",
        help="run up to N independent gates concurrently (default 1: sequential)",
    )
    groups["Inspect"].add_argument(
        "--history",
        action="store_true",
        help="show per-gate history (pass rate, flake, duration trend) and exit",
    )
    groups["Inspect"].add_argument(
        "--trend",
        action="store_true",
        help=(
            "summarise pass/fail/flake/duration drift across two history windows "
            "(default: since the last green run); --json emits a trend document"
        ),
    )
    groups["Inspect"].add_argument(
        "--since",
        default="last-green",
        metavar="VALUE",
        help=(
            "with --trend: window boundary — 'last-green' (default), a positive "
            "integer N (last N runs), or a run id"
        ),
    )
    groups["Inspect"].add_argument(
        "--adaptive-timeouts",
        action="store_true",
        help=(
            "derive each gate's timeout from its own p99 plus headroom, where the "
            "gate declares none"
        ),
    )
    groups["Inspect"].add_argument(
        "--timeouts",
        action="store_true",
        help="show the timeout each gate would run under, and where the number came from, and exit",
    )
    groups["Diagnose"].add_argument(
        "--blame",
        action="store_true",
        help=(
            "map the lines the newest failing log names to the commits that last "
            "touched them, and exit"
        ),
    )
    groups["Inspect"].add_argument(
        "--clusters",
        action="store_true",
        help=(
            "group failures across the history by normalised cause, so a chronic "
            "one is distinguishable from a new one, and exit"
        ),
    )
    groups["Inspect"].add_argument(
        "--order",
        action="store_true",
        help="propose `depends_on` edges from co-failure in the history, and exit",
    )
    groups["Inspect"].add_argument(
        "--coverage",
        action="store_true",
        help=(
            "find pairs of gates claiming the same `proves` whose declared inputs "
            "never moved together, and exit"
        ),
    )
    groups["Prove"].add_argument(
        "--mutate",
        action="store_true",
        help=(
            "mutate the files each gate declares it `touches` and report which "
            "classes of defect the gate fails to notice"
        ),
    )
    groups["Prove"].add_argument(
        "--mutants",
        type=int,
        default=12,
        metavar="N",
        help="with --mutate: sites to test each gate against (default 12)",
    )
    groups["Prove"].add_argument(
        "--recheck",
        action="store_true",
        help=(
            "re-derive every gate's declared `expects` fact (a URL's status code) "
            "and report what moved, and exit"
        ),
    )
    groups["Inspect"].add_argument(
        "--health",
        action="store_true",
        help="score each gate on its history and exit (which gates are worth their runtime)",
    )
    groups["Run"].add_argument(
        "--fail-fast",
        action="store_true",
        help="stop starting gates after the first failure (the wave in flight completes)",
    )
    groups["Run"].add_argument(
        "--no-cache",
        action="store_true",
        help="re-run every gate, ignoring results cached for identical inputs",
    )
    groups["Run"].add_argument(
        "--local-cache",
        action="store_true",
        help="keep the cache inside this run directory instead of the shared per-user store",
    )
    groups["Run"].add_argument(
        "--cache-dir",
        default=None,
        metavar="PATH",
        help=(
            "shared content-addressed cache directory (overrides config cache_dir). "
            "Stores entries as <dir>/entries/<sha256>.json; default is per-run-dir cache"
        ),
    )
    groups["Run"].add_argument(
        "--repeat",
        type=int,
        default=1,
        metavar="N",
        help=(
            "run each gate N times and report the fraction that passed. A gate "
            "below 1.0 is UNSTABLE: not a pass, and it fails the run"
        ),
    )
    groups["Run"].add_argument(
        "--allow-flaky",
        action="store_true",
        help="exit 0 when the only non-passes are gates that passed on retry",
    )
    groups["Output"].add_argument("--json", action="store_true", help="emit the run as JSON")
    groups["Output"].add_argument(
        "--events",
        action="store_true",
        help="emit one JSON object per line as gates start and finish",
    )
    groups["Prove"].add_argument(
        "--falsify",
        action="store_true",
        help="prove each gate can fail, by applying its declared `falsify` mutation",
    )
    groups["Safety"].add_argument(
        "--trust",
        action="store_true",
        help="acknowledge the current ci.toml's commands, so the next change stops the run",
    )
    groups["Diagnose"].add_argument(
        "--touches",
        default=None,
        metavar="BASE",
        help="run only gates whose declared `touches` globs a `BASE..HEAD` diff affects",
    )
    groups["Diagnose"].add_argument(
        "--attribute",
        default=None,
        metavar="BASE",
        help=(
            "narrow a failing gate's cause to the changed files, by bisecting the "
            "`BASE..HEAD` diff against the gate in a scratch tree"
        ),
    )
    groups["Diagnose"].add_argument(
        "--probes",
        type=int,
        default=None,
        metavar="N",
        help="with --attribute: probe budget (default 8); each probe is a real gate run",
    )
    groups["Replay"].add_argument(
        "--run-id",
        default="latest",
        metavar="RUN_ID",
        help="which recorded run --replay and --report read (default: latest)",
    )
    groups["Replay"].add_argument(
        "--replay",
        action="store_true",
        help="re-run a recorded run's gates on the same tree and report what did not reproduce",
    )
    groups["Replay"].add_argument(
        "--replay-force",
        action="store_true",
        help="compare against a recorded run even though the tree has changed since",
    )
    groups["Output"].add_argument(
        "--notify",
        action="store_true",
        help="send the run's outcome to every [[notify]] target whose events cover it",
    )
    groups["Output"].add_argument(
        "--report",
        default=None,
        nargs="?",
        const="-",
        metavar="PATH",
        help="render a recorded run as a self-contained HTML document",
    )
    groups["Output"].add_argument(
        "--bundle",
        default=None,
        metavar="DIR",
        help="copy a recorded run (manifest, logs, traces) into DIR with a README and SHA256SUMS",
    )
    groups["Output"].add_argument(
        "--expires-after-days",
        type=int,
        default=None,
        metavar="N",
        help="record in this run's manifest the date after which its claims must not be reused",
    )
    groups["Inspect"].add_argument(
        "--cost",
        action="store_true",
        help="what each gate costs, weighted by the resource lease it holds",
    )
    groups["Output"].add_argument(
        "--metrics",
        default=None,
        nargs="?",
        const="-",
        metavar="PATH",
        help="export the run history as Prometheus metrics (default: stdout)",
    )
    groups["Output"].add_argument(
        "--junit",
        default=None,
        nargs="?",
        const="-",
        metavar="PATH",
        help=(
            "export a recorded run as JUnit XML for CI consumers "
            "(default: stdout); CACHED/FLAKY carry their status properties"
        ),
    )
    groups["Output"].add_argument(
        "--sarif",
        default=None,
        nargs="?",
        const="-",
        metavar="PATH",
        help=(
            "export a recorded run as SARIF 2.1.0 for code-scanning consumers "
            "(default: stdout); no result for a plain pass, no fabricated locations"
        ),
    )
    groups["Output"].add_argument(
        "--graph",
        default=None,
        choices=("json", "dot"),
        metavar="FORMAT",
        help=(
            "the dependency structure of the current selection, as JSON or DOT; "
            "read-only, no execution"
        ),
    )
    groups["Evidence"].add_argument(
        "--sign",
        action="store_true",
        help="sign this run's manifest with the local key, so it can be verified elsewhere",
    )
    groups["Evidence"].add_argument(
        "--keygen",
        action="store_true",
        help="create the local Ed25519 signing key (refuses to overwrite one)",
    )
    groups["Evidence"].add_argument(
        "--verify",
        default=None,
        nargs="?",
        const="latest",
        metavar="MANIFEST",
        help="verify a signed manifest: a path, or 'latest' for this project's newest run",
    )
    groups["Evidence"].add_argument(
        "--public-key",
        default=None,
        metavar="PATH",
        help="the public key --verify checks against (default: the local one)",
    )
    groups["Evidence"].add_argument(
        "--attest",
        default=None,
        nargs="?",
        const="-",
        metavar="PATH",
        help="export a recorded run as an in-toto/DSSE attestation (default: stdout)",
    )
    groups["Diagnose"].add_argument(
        "--observe",
        action="store_true",
        help="run each gate under a tracer to see what it actually reads, and "
        "compare with `touches`",
    )
    groups["Output"].add_argument(
        "--ui",
        action="store_true",
        help="draw a live per-gate view on the terminal (needs a tty; the run's "
        "record still goes to stdout)",
    )
    groups["Output"].add_argument(
        "--ui-interactive",
        action="store_true",
        help="like --ui, and drive it: q quit the view, space pause, enter expand "
        "the selected gate's log, j/k select, c cancel the run (needs a tty on stdin)",
    )
    groups["Output"].add_argument(
        "--serve",
        nargs="?",
        const=0,
        type=int,
        default=None,
        metavar="PORT",
        help="serve the recorded runs in a browser and block until Ctrl-C "
        "(default: an ephemeral port, printed)",
    )
    groups["Output"].add_argument(
        "--serve-live",
        nargs="?",
        const=0,
        type=int,
        default=None,
        metavar="PORT",
        help="run the gates, serve them live in a browser, and exit with the "
        "run's code when they finish",
    )
    groups["Output"].add_argument(
        "--serve-host",
        default="127.0.0.1",
        metavar="HOST",
        help="the address to bind for --serve/--serve-live (loopback only: the "
        "server has no authentication)",
    )
    groups["Help"].add_argument(
        "--help-all",
        action="store_true",
        help="print every option's longer note as well",
    )
    groups["Help"].add_argument(
        "--search",
        default=None,
        metavar="TERM",
        help="print the options whose name, help or note matches TERM, and exit",
    )
    return parser


def _manifest_path(argument: str, run_dir: Path) -> Path | None:
    """Resolve `--verify`'s argument: a manifest path, a run directory, or
    `latest` for this project's newest run.

    A *run* directory is accepted, because `--run-dir` prints one and the obvious
    next thing to type is the directory rather than the file inside it. A bare
    directory that is not a run is refused rather than read: `.ci-runs` itself
    contains `trust.json` and `falsify.jsonl`, and treating whichever entry a
    glob returns first as a manifest is how a verifier reports on the wrong file.
    """
    if argument == "latest":
        from .report import latest as newest

        try:
            return run_dir / newest(run_dir) / "manifest.json"
        except Exception:
            return None
    given = Path(argument)
    if given.is_dir():
        given = given / "manifest.json"
    return given if given.is_file() else None


def _fanout(*sinks: object) -> object:
    """One sink that feeds several, or `None` when there are none.

    `run_gates` takes one `sink`, and giving it a second parameter would be a
    second contract for the same event — which is exactly the shape of the
    defect this exists to avoid: `_emit` grew a `sink` argument and three of its
    twelve call sites forgot it. One argument, several consumers.
    """
    live = [s for s in sinks if s is not None]
    if not live:
        return None
    if len(live) == 1:
        return live[0]

    def fan(event: dict) -> None:
        for sink in live:
            sink(event)  # type: ignore[operator]

    return fan


def main(argv: list[str] | None = None) -> int:
    # Line-buffered: a full run takes many minutes and its progress is the
    # point. Python block-buffers stdout when it is not a tty, so redirecting a
    # run to a file (`llocal-ci > run.log`) otherwise shows nothing until the
    # process exits — and a progress report that only appears at the end is not
    # a progress report.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)

    parser = _parser()
    args = parser.parse_args(argv)

    # Both answer a question about the options themselves, so they are handled
    # here rather than in argparse: `--help-all` must print *and* exit 0, which
    # argparse's own help action cannot do without a second parser, and
    # `--search` exits 2 on no match — a typo reading as "no such option" is the
    # failure mode the search exists to prevent.
    if args.help_all:
        print(_full_help(parser))
        return 0
    if args.search is not None:
        found = _search(parser, args.search)
        if not found:
            print(
                f"no option matches {args.search!r}. Run --help to list them all.",
                file=sys.stderr,
            )
            return 2
        print(found)
        return 0

    # Refused rather than resolved by precedence. `--serve` reads a recorded run
    # and `--serve-live` runs the gates, so asking for both asks one process to
    # be two servers on two ports it was given one of. Picking a winner would
    # silently drop a flag the operator typed; the refusal names which pair
    # conflicts, like every other bad invocation here (exit 2).
    if args.serve is not None and args.serve_live is not None:
        print(
            "--serve and --serve-live cannot both be given: --serve reads the runs "
            "already recorded, --serve-live runs the gates and serves them. Pick one.",
            file=sys.stderr,
        )
        return 2

    # `--json` and `--events` are claims about the *run's* output. The inspection
    # modes answer a question and exit before a run exists, so both flags were
    # accepted and silently dropped: `--health --json` printed the same table as
    # `--health`, byte for byte, and a wrapper parsing stdout as JSON got a
    # traceback or an empty document. That is the failure this tool exists to
    # refuse — a flag that reads as applied and is not — so the pair is refused
    # by name, like `--serve`/`--serve-live` above.
    inspection = [
        name
        for name in (
            "schema",
            "capabilities",
            "doctor",
            "explain",
            "plan",
            "clusters",
            "trend",
            "list",
            "coverage",
            "mutate",
            "recheck",
            "order",
            "blame",
            "timeouts",
            "health",
            "history",
            "cost",
            "falsify",
            "canary_guard",
        )
        if getattr(args, name)
    ]
    # The other modes that answer a question rather than run gates. `--report`
    # and `--metrics` write a document; `--attest` and `--verify` read one.
    # None of them has a run to emit, and each dropped the flag the same way.
    if args.report is not None:
        inspection.append("report")
    if args.metrics is not None:
        inspection.append("metrics")
    if args.attest is not None:
        inspection.append("attest")
    if args.verify is not None:
        inspection.append("verify")
    if args.replay:
        inspection.append("replay")
    if args.attribute is not None:
        inspection.append("attribute")
    if args.junit is not None:
        inspection.append("junit")
    if args.sarif is not None:
        inspection.append("sarif")
    if args.graph is not None:
        inspection.append("graph")
    if args.trend:
        inspection.append("trend")
    if args.bundle is not None:
        inspection.append("bundle")
    # Truthiness for the boolean flags, `is not None` for the optional-value
    # ones. `--sign` and `--replay` are `store_true` with a `False` default, so
    # `is not None` is always true there and made `--json` refuse every
    # ordinary run.
    if args.sign:
        inspection.append("sign")
    # A mode in this set emits its *own* JSON document (`kind` + `exit_code`),
    # so `--json` is a claim it honours rather than a run output it drops. The
    # set grows only when a mode's document schema is implemented and tested;
    # every other inspection mode keeps refusing `--json`.
    json_doc_modes = {
        "capabilities",
        "doctor",
        "explain",
        "plan",
        "list",
        "history",
        "health",
        "coverage",
        "timeouts",
        "cost",
        "clusters",
        "order",
        "trend",
        "bundle",
    }
    if inspection and args.events:
        print(
            f"--events cannot be combined with --{inspection[0]}: that mode answers a "
            "question about the config or the recorded runs and exits, so there is "
            "no run to stream. Ask for one or the other.",
            file=sys.stderr,
        )
        return 2
    if inspection and args.json and not set(inspection) <= json_doc_modes:
        print(
            f"--json cannot be combined with --{inspection[0]}: that mode answers a "
            "question about the config or the recorded runs and exits, so there is "
            "no run to emit. Ask for one or the other.",
            file=sys.stderr,
        )
        return 2

    # Two answers to one question is a contradiction, not a preference: the
    # worktree, the index, and a base ref are three different change sets, and
    # a run that picked one silently would not be reporting on the one asked
    # for. Refused at the boundary, before the config is read.
    if args.changed and args.staged:
        print(
            "--changed and --staged ask different questions (the worktree versus "
            "the index); pick one.",
            file=sys.stderr,
        )
        return 2
    if (args.changed or args.staged) and args.touches:
        print(
            "--changed/--staged and --touches are two answers to one question "
            "(the current change set versus a diff against a base); pick one.",
            file=sys.stderr,
        )
        return 2
    if args.affected != "direct" and not (args.touches or args.changed or args.staged):
        print(
            "--affected deps propagates through a change set; this selection has "
            "none. Pair it with --touches, --changed, or --staged.",
            file=sys.stderr,
        )
        return 2
    if args.interval < 0.2:
        print(
            f"--interval must be at least 0.2 seconds, not {args.interval:g}: a "
            "faster poll measures the editor's keystrokes, not the tree.",
            file=sys.stderr,
        )
        return 2

    if args.keygen:
        # Before the config is read: minting a key is a fact about this machine,
        # not about a project, and a repo whose config this build refuses is
        # still a repo you may want to be able to sign for.
        from .sign import SignError, generate, key_dir, public_text

        try:
            key_path, _ = generate()
        except SignError as exc:
            print(f"signing error: {exc}", file=sys.stderr)
            return 2
        print(f"created {key_path} (mode 0600) and {key_dir() / 'signing.pub'}")
        print(f"public key: {public_text()}")
        return 0

    if args.schema:
        # Printed before the config is read: the question "what does this build
        # support" must be answerable on a tree whose config this build refuses.
        print(f"llocal-ci {schema.tool_version()} — config schema {schema.SCHEMA}")
        print("keys by the version that introduced them:")
        for key, needed in sorted(schema.FEATURES.items(), key=lambda kv: (kv[1], kv[0])):
            print(f"  {needed}  {key}")
        print(f"shipped gates: {', '.join(sorted(LIBRARY)) or '(none)'}")
        print(
            "bump rule: a new ci.toml key bumps schema.SCHEMA and is added to "
            "schema.FEATURES in the same commit."
        )
        return 0

    if args.capabilities:
        # Before the config is read, like `--schema`: the question "what can this
        # build do" must be answerable on a tree whose config it refuses.
        from .capabilities import document, render

        doc = document()
        if args.json:
            import json as _json

            print(_json.dumps(doc, indent=2, sort_keys=False))
        else:
            print(render(doc))
        return 0

    path = Path(args.config).resolve()

    # The history questions — what failed, why, how often — are about the run
    # directory, not about the gate set, so they are answered before the config
    # is read. `--clusters` in particular is the command an operator reaches for
    # on a tree whose config this build refuses: a chronic failure and a config
    # this build cannot parse are two findings, and one must not hide the other.
    if args.trend:
        from .trend import TrendError
        from .trend import build as build_trend
        from .trend import render as render_trend

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        try:
            doc = build_trend(run_dir, since=args.since)
        except TrendError as exc:
            message = str(exc)
            if args.json:
                print(json.dumps({"kind": "trend", "exit_code": 3, "error": message}, indent=2))
            else:
                print(f"cannot trend: {message}", file=sys.stderr)
            return 3
        if args.json:
            print(json.dumps(doc, indent=2))
        else:
            print(render_trend(doc))
        return 0

    if args.clusters:
        from .history import (
            clusters as cluster_failures,
        )
        from .history import (
            recorded_runs,
            unreadable_manifests,
        )

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        found = cluster_failures(run_dir, gate=set(args.only or ()))
        if args.json:
            if not found:
                if not recorded_runs(run_dir):
                    damaged = unreadable_manifests(run_dir)
                    print(
                        json.dumps(
                            {
                                "kind": "clusters",
                                "exit_code": 3,
                                "clusters": [],
                                "note": (
                                    "no readable history: manifests are damaged"
                                    if damaged
                                    else "no history"
                                ),
                            },
                            indent=2,
                        )
                    )
                    return 3
                print(json.dumps({"kind": "clusters", "exit_code": 0, "clusters": []}, indent=2))
                return 0
            print(
                json.dumps(
                    {
                        "kind": "clusters",
                        "exit_code": 0,
                        "clusters": [
                            {
                                "gate": c.gate,
                                "count": c.count,
                                "runs": list(c.runs),
                                "first_seen": c.first_seen,
                                "causes": list(c.causes),
                                "chronic": c.chronic,
                            }
                            for c in found
                        ],
                    },
                    indent=2,
                )
            )
            return 0
        if not found:
            # "no failures" and "no history" are different answers, and this
            # sentence gave the first from a run directory holding nothing. An
            # operator reads "no failures" as a fact about the tree and stops
            # looking; the fact was about the absence of data. Same class as
            # `--coverage`, where the prose distinguished the two and the exit
            # code did not — here neither did, so the claim itself was false.
            if not recorded_runs(run_dir):
                # A third answer, and the one that made "there are none" false:
                # a directory of damaged manifests has runs, and none of them
                # can be read. The exit code is the same 3 — nothing could be
                # put to the question — but the sentence must not claim the
                # runs do not exist.
                damaged = unreadable_manifests(run_dir)
                if damaged:
                    print(
                        f"no readable history under {run_dir} to cluster: "
                        f"{len(damaged)} manifest(s) are there but damaged "
                        f"({', '.join(sorted(damaged))})"
                    )
                    return 3
                print(
                    f"no history under {run_dir} to cluster: a cluster is a claim "
                    "about runs, and there are none to make it from."
                )
                return 3
            print(f"no failures in the history under {run_dir} to cluster")
            return 0
        print(f"{'gate':20} {'count':>5} {'runs':>5}  {'first seen':20} cause")
        for cluster in found:
            cause = cluster.causes[0] if cluster.causes else ""
            if len(cause) > 60:
                cause = cause[:59] + "…"
            print(
                f"{cluster.gate:20} {cluster.count:>5} {len(cluster.runs):>5}  "
                f"{cluster.first_seen:20} {cause}"
            )
            # Only worth printing when it is a different claim from the row: a
            # second example that reads the same as the first is noise dressed
            # as evidence.
            for extra in cluster.causes[1:]:
                print(f"{'':20} {'':>5} {'':>5}  {'':20} {extra[:60]}")
        chronic = [c for c in found if c.chronic]
        if chronic:
            print(
                f"\n{len(chronic)} cause(s) failed in every run they appeared in. Re-running "
                "will not clear them: they are chronic, not intermittent."
            )
        return 0

    try:
        project = _resolve_uses(config_mod.load(path), path)
        # Selection is part of the same boundary, and it raises the same error
        # from the same module. It used to be outside the `try`: `--tier
        # nonsense` — a typo in the command, not a fact about the tree — escaped
        # as a traceback and exited **1**, which the tool's own table defines as
        # "a gate failed, the tree is broken". The message naming the seven
        # valid tiers was in the traceback, so the operator's fix was readable;
        # what was wrong was the exit code, and it sent a wrapper looking for a
        # failure that does not exist. `--only nope` already answered `2` for the
        # identical mistake one line below, and `config.load` one line above.
        gates = project.tier(args.tier)
        if args.only:
            # A sharded gate is addressed by its parent name, which selects
            # every shard; a full shard name still selects exactly one. Every
            # name must match something: a typo among several names would
            # otherwise run a subset and report success.
            chosen: list = []
            for name in args.only:
                matched = project.matching(name)
                if not matched:
                    raise ConfigError(f"no gate named {name!r} in {path}")
                chosen.extend(matched)
            gates = tuple(chosen)
    except ConfigError as exc:
        print(f"ci.toml error: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        # The watcher is a parent of full runs, dispatched here where the
        # config is loaded: it needs the project root and `copy_excludes` to
        # snapshot the tree honestly, and every cycle is a child invocation
        # with the operator's own flags, so trust/guards/selection/manifest
        # are the tool's existing ones and cannot drift from a manual run.
        from . import sandbox as sandbox_mod
        from .watch import build_excludes, strip_watch_flags, watch

        run_dir_name = Path(args.run_dir).name if args.run_dir else ".ci-runs"
        excludes = build_excludes(
            scratch=sandbox_mod.SCRATCH_EXCLUDES,
            copy_excludes=project.copy_excludes,
            run_dir_name=run_dir_name,
        )
        child_argv = strip_watch_flags(list(argv if argv is not None else sys.argv[1:]))
        return watch(
            child_argv,
            path.parent,
            interval=args.interval,
            excludes=excludes,
            config=path,
        )

    # The diff, computed once and carried into the run so the manifest records
    # what was under test. Without it a later run holds verdicts with no record
    # of the inputs that produced them, and F46's question — which gates failed
    # in the runs where *these* files moved — has nothing to read.
    changed: list[str] = []
    if args.touches:
        from .select import affected, changed_files

        gates = affected(gates, path.parent, args.touches)
        changed = changed_files(path.parent, args.touches) or []

    if args.changed or args.staged:
        # The same matcher as `--touches`, fed a change set this invocation
        # names instead of a diff. An unknown set is exit 2: the selection has
        # no answer to build on, and "run everything" would hide that.
        from .select import changed_worktree_files, select_gates, staged_files

        files = changed_worktree_files(path.parent) if args.changed else staged_files(path.parent)
        if files is None:
            print(
                "cannot determine changed files: this is not a git repository, "
                "or git failed, so the selection has no answer to build on.",
                file=sys.stderr,
            )
            return 2
        gates = select_gates(gates, files)
        changed = files

    if args.affected == "deps" and (args.touches or args.changed or args.staged):
        # The fixpoint runs before `with_dependencies` below, so the result
        # carries both directions: what depends on the change, and what the
        # result itself needs first.
        from .schedule import with_dependents

        gates = with_dependents(project.gates, gates)

    # `depends_on` is a prerequisite, so a selection carries it. `--only
    # tests-ci` used to run tests-ci alone against whatever db-prepare had
    # left, and `--tier fast` dropped a dependency declared in `default`.
    from .schedule import with_dependencies

    gates = with_dependencies(project.gates, gates)

    # A capability endpoint that cannot be parsed is a config error, reported
    # before any gate runs. Validated here at the boundary rather than relying
    # on the probe: `Probe` is `Callable[[str], bool]`, so the probe must stay
    # total, and a total probe cannot report a typo — it can only report
    # unavailability, which would read as an honest skip for a config mistake.
    if any("spicedb" in gate.needs for gate in gates):
        try:
            configured_endpoint()
        except EndpointError as exc:
            print(f"capability error: SPICEDB_ENDPOINT: {exc}", file=sys.stderr)
            return 2

    # The environment guard sees every DSN the runner exports; it cannot see one
    # written into the source. That is the recorded incident — ten test modules
    # hardcoding the production DSN, two of them seeding it — and it is the one
    # path an environment control structurally cannot cover. Refused before any
    # gate runs, so nothing has connected by the time the report is printed.
    if project.scan_dsns:
        from .discover import ScanError, report, scan

        try:
            # A variable every gate receives: the project's `[env]`, or one
            # each gate sets itself. Only these make a source fallback dead.
            per_gate = [set(g.env) for g in gates] or [set()]
            exported = frozenset(set(project.env) | set.intersection(*per_gate))
            findings = scan(path.parent, project=project.project, exported=exported)
        except ScanError as exc:
            # A scan that could not run is not a scan that found nothing. Left
            # unguarded, this escaped `main` and was reported as exit 1 — "a
            # gate failed, the tree is broken" — which sends the operator to
            # look at their gates for a permissions problem in the tree.
            print(f"cannot scan for connection strings: {exc}", file=sys.stderr)
            return 2
        if findings:
            print(report(findings), file=sys.stderr)
            return 2

    decisions = decide(gates, env=project.env)

    # A gate's `run` is arbitrary code from a file. The environment is
    # allowlisted, the DSNs guarded, the logs redacted — none of which covers
    # *which commands you agreed to run*. Refused before execution, and the
    # refusal names the gates that are new rather than saying "something
    # changed", because the latter is not actionable and gets acknowledged
    # unread.
    run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
    # Modes that answer a question about the run directory rather than adding to
    # it. Named once because two decisions below read it: the trust check skips
    # them (they execute nothing), and so does the writability probe — refusing
    # `--history` on a read-only checkout would be a check whose jurisdiction
    # exceeded its subject, and it answered honestly there before.
    reads_only = (
        args.list
        or args.history
        or args.coverage
        or args.order
        or args.recheck
        or args.mutate
        or args.health
        or args.metrics is not None
        or args.report is not None
        or args.cost
        or args.verify is not None
        or args.attest is not None
        or args.attribute is not None
        or args.timeouts
        or args.blame
        or args.doctor
        or args.explain
        or args.plan
        or args.junit is not None
        or args.sarif is not None
        or args.graph is not None
        # `--serve` only reads the run directory and serves it; it executes
        # nothing. `--serve-live` is deliberately *not* here: it runs the
        # project's gates, so it goes through the trust check like any other
        # run, for the reason stated at `--observe` below.
        or args.serve is not None
    )
    # `--mutate` is in that list for the trust check, which it skips because it
    # never runs the project's gates as declared — but it still writes its
    # campaigns to the run directory, so it is a writer here.
    if not reads_only or args.mutate:
        # Probed rather than inferred, and here rather than at each writer. Five
        # modes create this directory and all five failed the same way: `mkdir`
        # raised `OSError`, which escaped `main` as a traceback and exited **1**.
        # `--run-dir /root/nope` — a mistyped path, a read-only mount, a full
        # disk — reported "a gate failed, the tree is broken", the tool's own
        # definition of `1`, which is not what happened and sends a wrapper
        # looking for a failure that does not exist. The run directory is part
        # of the invocation, so an unusable one is `2`, the code a bad
        # `--config` already gets. Creating it is the probe: an unwritable path
        # has a dozen causes and `os.access` answers a different question.
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(
                f"cannot use run directory {run_dir}: {exc.strerror or exc}. "
                "It is where gate logs and the run history go; point --run-dir "
                "somewhere writable.",
                file=sys.stderr,
            )
            return 2

    if not reads_only:
        from . import trust

        # `--trust` is the escape hatch, and it is checked *first*: the operator
        # has said they are reading the config now, so a record they cannot read
        # is exactly what this flag exists to replace. The refusal below tells
        # them to pass it, and a refusal its own remedy cannot clear is the
        # "remedy for an unsatisfiable condition" defect.
        if args.trust:
            trust.acknowledge(run_dir, project)
        else:
            # A record that exists but cannot be read is refused, not treated as
            # "no record yet". `load` returning `{}` for a corrupt file made the
            # first-run branch fire: the config was acknowledged without being
            # read, the unreviewed command ran, and the record was rewritten to
            # include it — so a corrupt `trust.json` bypassed the one gate that
            # exists to stop an unreviewed command, and the bypass outlived the
            # corruption. Exit 2, like every other invocation-level refusal.
            try:
                known = trust.load(run_dir)
                changes = trust.unacknowledged(project, run_dir)
            except trust.TrustError as exc:
                print(f"cannot verify the config: {exc}", file=sys.stderr)
                return 2
            if changes:
                print(trust.report(changes), file=sys.stderr)
                return 2
            if not known:
                trust.acknowledge(run_dir, project)

    if args.doctor:
        # After config load/selection, before the trust boundary: doctor runs no
        # gate command, so it neither executes nor needs acknowledgement of
        # declared commands. `--touches`/`--only`/`--tier` selection was applied
        # above, so the checks are scoped to what will run.
        from . import doctor as doctor_mod

        findings = doctor_mod.collect(
            project, path, gates, run_dir=run_dir if run_dir.is_dir() else None
        )
        if args.json:
            print(
                json.dumps(
                    doctor_mod.document(project, path, gates, findings, strict=args.strict),
                    indent=2,
                )
            )
        else:
            print(doctor_mod.render(project, path, gates, findings))
        return doctor_mod.exit_code(findings, strict=args.strict)

    if args.explain:
        # Recorded when a run resolves; planned, with a note, when none does.
        # A named --run-id that cannot be read is an invocation error (2); the
        # default `latest` falling through to the planned explanation is not.
        from . import explain as explain_mod
        from .report import ReportError
        from .report import latest as latest_run

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        explicit = args.run_id != "latest"
        root = project.source.parent if project.source else path.parent
        if args.only:
            selection = "only:" + ",".join(args.only)
        else:
            selection = f"tier:{args.tier}"
        if args.touches:
            selection += f"+touches:{args.touches}"
        rid = ""
        try:
            rid = latest_run(run_dir) if not explicit else args.run_id
            _, rows = explain_mod.recorded_rows(run_dir, rid)
            mode, note = "recorded", ""
        except (ReportError, explain_mod.ExplainError) as exc:
            if explicit:
                print(f"cannot explain: {exc}", file=sys.stderr)
                return 2
            rows = explain_mod.planned_rows(
                project, gates, root, selection_note=selection, run_dir=run_dir
            )
            mode, note = "planned", "no recorded runs; showing planned explanation"
            print(f"note: {note}", file=sys.stderr)
        if args.json:
            print(
                json.dumps(
                    explain_mod.document(
                        mode,
                        project=project.project,
                        config=str(path),
                        rows=rows,
                        run_id=rid if mode == "recorded" else "",
                        note=note,
                    ),
                    indent=2,
                )
            )
        else:
            print(
                explain_mod.render(mode, rows, run_id=rid if mode == "recorded" else "", note=note)
            )
        return 0

    if args.plan:
        # The run computed, not run: every field comes from the logic the run
        # itself will use, so the plan cannot drift from the outcome.
        from . import plan as plan_mod

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        root = project.source.parent if project.source else path.parent
        if not gates:
            print(
                "nothing selected: this invocation would run no gates.",
                file=sys.stderr,
            )
            return 3
        selection = {
            "tier": args.tier,
            "only": list(args.only or []),
            "touches": args.touches,
            "changed": bool(args.changed),
            "staged": bool(args.staged),
            "affected": None,
        }
        cache_store = _cache_store(args, project, path)
        doc = plan_mod.build(
            project,
            path,
            gates,
            root=root,
            run_dir=run_dir,
            selection=selection,
            cache_store=cache_store,
        )
        if args.json:
            print(json.dumps(doc, indent=2))
        else:
            print(plan_mod.render(doc))
        return 0

    if args.attribute is not None:
        from .attribute import (
            DEFAULT_PROBES,
            AttributionError,
            attribute,
        )
        from .attribute import (
            report as attribute_report,
        )

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        chosen = [g for g in gates if not args.only or g.name == args.only]
        if not chosen:
            print(f"no gate named {args.only!r} in this config", file=sys.stderr)
            return 2
        budget = DEFAULT_PROBES if args.probes is None else args.probes
        try:
            results = [
                attribute(project, gate, path.parent, run_dir, base=args.attribute, budget=budget)
                for gate in chosen
            ]
        except AttributionError as exc:
            # Exit 2, the code for an invocation or configuration the tool
            # cannot act on. An exception escaping `main` is reported as exit
            # **1**, "a gate failed, the tree is broken", which would blame the
            # diff for a datastore the guard had already refused.
            print(f"cannot attribute: {exc}", file=sys.stderr)
            return 2
        for result in results:
            print(attribute_report(result))
        # `2` when nothing could be attributed: the search ran and established
        # nothing, which is a finding about the question rather than about the
        # tree, and a wrapper reading `$?` must be able to tell them apart.
        return 0 if any(r.conclusive for r in results) else 2

    if args.list:
        if args.json:
            rows = []
            for gate in gates:
                row: dict[str, object] = {
                    "name": gate.name,
                    "tier": gate.tier,
                    "proves": gate.proves,
                    "run": gate.run,
                    "depends_on": list(gate.depends_on),
                    "resource": gate.resource,
                    "timeout": gate.timeout,
                    "needs": list(gate.needs),
                }
                if args.verbose:
                    # The same structured rows the verbose table prints.
                    from .doctor import gate_plan

                    plan = gate_plan(
                        project, gate, project.source.parent if project.source else path.parent
                    )
                    row["guard"] = "refused" if plan.guard_refusals else "passes"
                    row["sandbox"] = {
                        "confined": plan.confinement.confined,
                        "reason": plan.confinement.reason,
                    }
                    row["env_keys"] = sorted(plan.env)
                    row["contract"] = list(plan.contract)
                rows.append(row)
            print(json.dumps({"kind": "list", "exit_code": 0, "gates": rows}, indent=2))
            return 0
        if not args.verbose:
            for gate in gates:
                depends = f" after {','.join(gate.depends_on)}" if gate.depends_on else ""
                print(f"{gate.tier:9} {gate.name:22} {gate.proves or gate.run}{depends}")
            return 0
        return _list_verbose(project, gates)

    if args.coverage:
        from .coverage import (
            claimed_pairs,
            examined_pairs,
            holes,
            jurisdiction_report,
            undeclared_inputs,
        )
        from .coverage import report as coverage_report

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        claims = {g.name: g.proves for g in project.gates}
        found = holes(run_dir, claims)
        examined = examined_pairs(run_dir, claims)
        # The single-gate half of the same question, and the one that needs no
        # history: a gate whose command or proof touches a path outside its
        # declared `touches` is a gate the selector will skip for a change that
        # alters what it checks. Computed before either report prints, so the
        # JSON document and the prose read the same findings.
        undeclared = undeclared_inputs(project.gates)
        if args.json:
            # The same exit semantics as the human report: an undeclared input
            # is a config finding (1), no comparable history is 3, else 0.
            exit_code = 1 if undeclared else (3 if not found and not examined else 0)
            print(
                json.dumps(
                    {
                        "kind": "coverage",
                        "exit_code": exit_code,
                        "holes": [
                            {
                                "gates": list(h.gates),
                                "claim": h.claim,
                                "support": h.support,
                                "moved": h.moved,
                                "reason": h.reason,
                            }
                            for h in found
                        ],
                        "examined": examined,
                        "undeclared": [
                            {"gate": u.gate, "path": u.path, "why": u.why} for u in undeclared
                        ],
                    },
                    indent=2,
                )
            )
            return exit_code
        print(coverage_report(found, examined=examined, claimed=claimed_pairs(claims)))
        # Printed after the pair report because a hole is about history and the
        # undeclared input is about the declaration in force now.
        print()
        print(jurisdiction_report(undeclared))
        # `3` when no pair had enough history to compare, for the reason the
        # report itself gives: "no hole" and "the question was never put" are
        # different answers, and the report already distinguishes them in prose.
        # Exiting 0 there made the distinction unreadable to the only reader
        # that acts on it — a wrapper — and made a fresh clone report a clean
        # coverage result. `--recheck` and `--mutate` return 3 for the same
        # condition. An undeclared input is a *finding* about the config, which
        # is `1`: the tree is fine, the declaration is wrong, and a wrapper must
        # be able to tell that from a clean result.
        if undeclared:
            return 1
        if not found and not examined:
            return 3
        return 0

    if args.mutate:
        from .mutate import campaigns
        from .mutate import report as mutate_report

        results = campaigns(
            project,
            gates,
            path.parent,
            run_dir=Path(args.run_dir) if args.run_dir else None,
            budget=max(1, args.mutants),
        )
        print(mutate_report(results))
        # A survivor is a question, not a verdict — it is either a hole in the
        # gate or an equivalent mutant, and only a human reading four lines can
        # say which. So a survivor does not fail the run; a campaign that
        # *measured nothing* does, with exit 3, because that is this tool's own
        # defect class and the one reading a report must never be able to give
        # to "nothing ran" is "clean".
        measured = [r for r in results if not r.reason and r.tested]
        if not measured:
            return 3
        return 0

    if args.recheck:
        from .recheck import MOVED, UNREACHABLE, recheck
        from .recheck import report as recheck_report

        findings = recheck(project.gates)
        print(recheck_report(findings, declared=len(project.gates)))
        # A moved fact is a finding that is now asserting something false, which
        # is a defect in the register rather than a machine condition — so it
        # exits 1. Unreachable is the machine, and exits 3: nothing failed and
        # nothing was verified. Collapsing the two would make a laptop without
        # network look like a rotted finding.
        if any(f.verdict == MOVED for f in findings):
            return 1
        if not findings or any(f.verdict == UNREACHABLE for f in findings):
            # Nothing declared is *also* nothing verified. Exiting 0 there is
            # this tool's own defect class: a mode that checked nothing and
            # reported success.
            return 3
        return 0

    if args.order:
        from .history import propose_dependencies, recorded_runs, unreadable_manifests

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        edges = propose_dependencies(run_dir)
        declared = {(g.name, d) for g in gates for d in g.depends_on}
        if args.json:
            if not edges:
                if not recorded_runs(run_dir):
                    damaged = unreadable_manifests(run_dir)
                    print(
                        json.dumps(
                            {
                                "kind": "order",
                                "exit_code": 3,
                                "edges": [],
                                "note": (
                                    "no readable history: manifests are damaged"
                                    if damaged
                                    else "no history"
                                ),
                            },
                            indent=2,
                        )
                    )
                    return 3
                print(
                    json.dumps(
                        {
                            "kind": "order",
                            "exit_code": 0,
                            "edges": [],
                            "note": "no gate has failed in enough runs to propose from",
                        },
                        indent=2,
                    )
                )
                return 0
            print(
                json.dumps(
                    {
                        "kind": "order",
                        "exit_code": 0,
                        "edges": [
                            {
                                "gate": e.gate,
                                "depends_on": e.depends_on,
                                "support": e.support,
                                "total": e.total,
                                "reason": e.reason,
                                "already_declared": (e.gate, e.depends_on) in declared,
                            }
                            for e in edges
                        ],
                    },
                    indent=2,
                )
            )
            return 0
        if not edges:
            # Same distinction as `--clusters` above, and the same false claim
            # without it: "no gate has failed in enough runs" describes a
            # project whose gates are stable, which is not what an empty run
            # directory shows.
            if not recorded_runs(run_dir):
                damaged = unreadable_manifests(run_dir)
                if damaged:
                    print(
                        f"no readable history under {run_dir} to propose from: "
                        f"{len(damaged)} manifest(s) are there but damaged "
                        f"({', '.join(sorted(damaged))})"
                    )
                    return 3
                print(
                    f"no history under {run_dir} to propose from: co-failure is a "
                    "claim about runs, and there are none to make it from."
                )
                return 3
            print(
                "no dependency to propose: no gate has failed in enough runs, "
                "with another gate failing every time it did."
            )
            return 0
        print("PROPOSED depends_on (from co-failure in the history, not from causation):")
        for edge in edges:
            mark = " (already declared)" if (edge.gate, edge.depends_on) in declared else ""
            print(f"  {edge.gate} depends_on {edge.depends_on}{mark}")
            print(f"    {edge.reason}")
        print(
            "\nCorrelation over a handful of runs is not causation: a third cause "
            "reads exactly this way. Add the edge only where it is also true by "
            "construction."
        )
        return 0

    if args.blame:
        from .blame import latest_log, map_failure
        from .blame import report as blame_report

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        # Defaulted to the failing gates, not to all of them: the flag answers
        # "why did this break", and a mapping for a gate that passed has no
        # question behind it. `--only` narrows further, and a gate named there
        # is mapped whether or not it failed, because asking is the question.
        chosen = [g for g in gates if args.only == g.name] if args.only else list(gates)
        if not chosen:
            print(f"no gate named {args.only!r} in this config", file=sys.stderr)
            return 2
        mapped = 0
        for gate in chosen:
            log = latest_log(run_dir, gate.name)
            if log is None and not args.only:
                continue
            mapping = map_failure(gate, path.parent, log)
            print(blame_report(mapping))
            if mapping.blames:
                mapped += 1
        if not mapped:
            print(
                f"no failing gate in {run_dir} had a log with a mappable location. "
                "`--blame --only <gate>` maps a gate that did not fail, which is "
                "how a log you kept by hand gets read."
            )
        return 0 if mapped else 2

    if args.timeouts:
        from .history import MIN_TIMEOUT_SAMPLES, suggested_timeouts, timeout_for

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        stats = suggested_timeouts(run_dir)
        rows = []
        for gate in gates:
            bound, origin = timeout_for(run_dir, gate, DEFAULT_TIMEOUT)
            rows.append({"name": gate.name, "timeout": bound, "source": origin})
        thin = [g.name for g in gates if g.name not in stats and g.timeout is None]
        if args.json:
            print(
                json.dumps(
                    {"kind": "timeouts", "exit_code": 0, "gates": rows, "thin": sorted(thin)},
                    indent=2,
                )
            )
            return 0
        print(f"{'gate':24} {'timeout':>9}  source")
        for row in rows:
            print(f"{row['name']:24} {row['timeout']:>8.1f}s  {row['source']}")
        # A gate with too little history is the reason the feature does nothing
        # on a fresh tree, and saying so is the difference between "no
        # suggestion" and "the tool is broken". (`thin` is computed above the
        # table so the JSON document and the prose read the same list.)
        if thin:
            print(
                f"\n{len(thin)} gate(s) have fewer than {MIN_TIMEOUT_SAMPLES} observed "
                "runs, so there is no p99 to derive from and the default stands: "
                + ", ".join(sorted(thin)[:5])
            )
        return 0

    if args.health:
        from .history import load, score, unreadable_manifests
        from .ledger import unproven

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        history = load(run_dir)
        # A score is computed from the runs that could be read. A damaged
        # manifest is not a low score for that gate — it is no evidence, which
        # is a different verdict, and the reader has to be told which.
        damaged = unreadable_manifests(run_dir)
        if damaged:
            print(
                f"warning: {len(damaged)} manifest(s) under {run_dir} cannot be read "
                f"({', '.join(sorted(damaged))}), so every score below rests on "
                "fewer runs than the directory holds",
                file=sys.stderr,
            )
        unproven_names = set(unproven(gates, run_dir))
        assessments = [
            score(gate, history.get(gate.name), proven=gate.name not in unproven_names)
            for gate in gates
        ]
        assessments.sort(key=lambda a: (a.score, a.gate))
        if args.json:
            print(
                json.dumps(
                    {
                        "kind": "health",
                        "exit_code": 0,
                        "gates": [
                            {
                                "name": a.gate,
                                "score": a.score,
                                "verdict": a.verdict,
                                "why": list(a.reasons),
                            }
                            for a in assessments
                        ],
                        "damaged": sorted(damaged),
                        "unproven": sorted(unproven_names),
                    },
                    indent=2,
                )
            )
            return 0
        print(f"{'gate':24} {'score':>5}  verdict      why")
        for a in assessments:
            why = "; ".join(a.reasons) if a.reasons else "no findings"
            print(f"{a.gate:24} {a.score:>5}  {a.verdict:12} {why}")
        hollow = [a for a in assessments if a.verdict in ("suspect", "hollow")]
        if hollow:
            print(
                f"\n{len(hollow)} gate(s) score below 70. A gate that cannot fail is a "
                "green light with no bulb in it; `llocal-ci --falsify` is how a "
                "suspicion becomes evidence."
            )
        return 0

    if args.history:
        from .history import load, slow_gates, unreadable_manifests

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        history = load(run_dir)
        # Named before the table, not after: every rate below is computed over
        # the readable runs, and a reader who sees "3 runs" needs to know a
        # fourth exists and could not be counted.
        damaged = unreadable_manifests(run_dir)
        if damaged:
            print(
                f"warning: {len(damaged)} manifest(s) under {run_dir} cannot be read "
                f"and are not in the counts below ({', '.join(sorted(damaged))})",
                file=sys.stderr,
            )
        if args.json:
            if not history:
                exit_code = 3 if damaged else 0
                print(
                    json.dumps(
                        {
                            "kind": "history",
                            "exit_code": exit_code,
                            "gates": [],
                            "damaged": sorted(damaged),
                            "note": (
                                "no readable history: manifests are damaged"
                                if damaged
                                else "no history yet"
                            ),
                        },
                        indent=2,
                    )
                )
                return exit_code
            slow = slow_gates(run_dir)
            print(
                json.dumps(
                    {
                        "kind": "history",
                        "exit_code": 0,
                        "gates": [
                            {
                                "name": name,
                                "runs": gate.runs,
                                "observed": gate.observed,
                                "pass_rate": gate.pass_rate,
                                "flake_rate": gate.flake_rate,
                                "median_seconds": gate.median_seconds,
                                "p95_seconds": gate.p95_seconds,
                                "health": gate.health(),
                            }
                            for name, gate in sorted(history.items())
                        ],
                        "slow": {name: stats for name, stats in sorted(slow.items())},
                        "damaged": sorted(damaged),
                    },
                    indent=2,
                )
            )
            return 0
        if not history:
            if damaged:
                print(
                    f"no readable history under {run_dir}: "
                    f"{len(damaged)} manifest(s) are there but damaged"
                )
                return 3
            print(f"no history under {run_dir} yet")
            return 0
        print(
            f"{'gate':24} {'runs':>5} {'obs':>4} {'pass%':>6} {'flake%':>7} "
            f"{'median':>8} {'p95':>8}  health"
        )
        for name, gate in sorted(history.items()):
            print(
                f"{name:24} {gate.runs:>5} {gate.observed:>4} {gate.pass_rate * 100:>5.0f}% "
                f"{gate.flake_rate * 100:>6.0f}% "
                f"{gate.median_seconds:>7.2f}s {gate.p95_seconds:>7.2f}s  {gate.health()}"
            )
        slow = slow_gates(run_dir)
        if slow:
            print("\nSLOWER THAN THEIR OWN p95:")
            for name, stats in sorted(slow.items()):
                print(
                    f"  {name}: {stats['latest']:.1f}s vs p95 {stats['p95']:.1f}s "
                    f"({stats['factor']:.1f}x)"
                )
        return 0

    if args.report is not None:
        from .report import write as write_report

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        destination = None if args.report == "-" else Path(args.report)
        return write_report(run_dir, args.run_id, destination)

    if args.bundle is not None:
        from . import bundle as bundle_mod
        from .export import ExportError

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        try:
            doc = bundle_mod.build(run_dir, args.run_id, Path(args.bundle))
        except (bundle_mod.BundleError, ExportError) as exc:
            print(f"bundle error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(doc, indent=2))
        else:
            print(f"bundled run {doc['run_id']} -> {doc['path']} ({len(doc['files'])} file(s))")
        return 0

    if args.graph is not None:
        # A projection of the selection's structure, dispatched with the other
        # read-only answers: no execution, no trust, and the optional critical
        # path only where a recorded run matches this selection.
        import json as _json

        from . import graph as graph_mod

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        doc = graph_mod.build(gates, run_dir=run_dir if run_dir.is_dir() else None)
        if args.graph == "dot":
            print(graph_mod.render_dot(doc), end="")
        else:
            print(_json.dumps(doc, indent=2))
        return 0

    if args.junit is not None or args.sarif is not None:
        # Exports are projections of the manifest, dispatched like `--report`:
        # a recorded run, a named --run-id or the newest readable one, and a
        # missing run is exit 2 rather than an empty document.
        from . import export

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        try:
            manifest, rid = export.load_run(run_dir, args.run_id)
        except export.ExportError as exc:
            print(f"cannot export: {exc}", file=sys.stderr)
            return 2
        try:
            if args.junit is not None:
                doc = export.render_junit(manifest, run_dir, run_id=rid)
                destination = None if args.junit == "-" else Path(args.junit)
            else:
                doc = export.render_sarif(manifest, run_dir, run_id=rid)
                destination = None if args.sarif == "-" else Path(args.sarif)
        except export.ExportError as exc:
            print(f"cannot export: {exc}", file=sys.stderr)
            return 2
        return export.write(doc, destination)

    if args.serve is not None:
        from .web import Server, WebError

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        try:
            live_server = Server(run_dir=run_dir, host=args.serve_host, port=args.serve)
        except WebError as exc:
            print(f"serve error: {exc}", file=sys.stderr)
            return 2
        # The URL is printed from the `ready` callback, not before: with no port
        # given it is `0` until the socket binds, so printing first announced
        # `http://127.0.0.1:0/` — a URL that reaches nothing, from the one flag
        # whose whole job is to say where to look. A port given explicitly is
        # known either way, and this still prints it.
        live_server.serve_forever(
            lambda bound: print(f"serving {run_dir} at {bound.url} — Ctrl-C to stop")
        )
        return 0

    if args.cost:
        from .cost import measure
        from .cost import report as cost_report
        from .history import unreadable_manifests

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        # The ledger prices what it could read. A damaged manifest is a run
        # whose cost nobody measured, which is not the same as a cheap one, and
        # this is the document that decides which gate gets removed.
        damaged = unreadable_manifests(run_dir)
        if damaged:
            print(
                f"warning: {len(damaged)} manifest(s) under {run_dir} cannot be read "
                f"({', '.join(sorted(damaged))}), so the totals below cover fewer "
                "runs than the directory holds",
                file=sys.stderr,
            )
        ledger = measure(project, run_dir)
        if args.json:
            print(
                json.dumps(
                    {
                        "kind": "cost",
                        "exit_code": 0,
                        "runs": ledger.runs,
                        "wall_seconds": ledger.wall_seconds,
                        "total": ledger.total,
                        "costs": [
                            {
                                "gate": c.gate,
                                "seconds": c.seconds,
                                "runs": c.runs,
                                "resource": c.resource,
                                "weight": c.weight,
                                "weighted": c.weighted,
                                "unreadable": c.unreadable,
                            }
                            for c in ledger.costs
                        ],
                        "unmeasured": [c.gate for c in ledger.unmeasured()],
                        "damaged": sorted(damaged),
                    },
                    indent=2,
                )
            )
            return 0
        print(cost_report(ledger))
        return 0

    if args.observe:
        # Not read-only: it executes the gates. It therefore passes through the
        # trust check above like any other run — a mode that runs a repository's
        # commands while exempting itself from the acknowledgement that governs
        # running them is the trust check's own blind spot.
        from .observe import (
            NONE,
            Observation,
            ObserveError,
            Snapshot,
            as_json,
            discrepancies,
            observe_snapshot,
            record,
            traced,
        )
        from .observe import (
            report as observe_report,
        )

        root = path.parent
        run_dir.mkdir(parents=True, exist_ok=True)
        observations: list[Observation] = []
        declared = {gate.name: gate.touches for gate in gates}
        for gate in gates:
            command = gate.run
            before = Snapshot.take(root)
            # The same environment an ordinary run builds, guard included. The
            # audit and the run must observe the same command, or the audit
            # describes one the operator never executes.
            try:
                obs_env = gate_environment(project, gate)
            except GuardedRefusal as exc:
                print(f"cannot observe {gate.name}: {exc}", file=sys.stderr)
                return 2
            try:
                seen = traced(
                    command,
                    root,
                    timeout=float(gate.timeout or DEFAULT_TIMEOUT),
                    gate=gate.name,
                    env=obs_env,
                )
            except ObserveError as exc:
                # The fallback is weaker and says so. Reporting the refusal as
                # an empty read set would be a confident wrong answer about a
                # gate nobody watched.
                if not exc.ran:
                    # The tracer never attached, so the command never ran and
                    # the snapshot's two halves would differ by nothing at all.
                    # Running it here is what makes the fallback an observation.
                    try:
                        subprocess.run(
                            command,
                            shell=True,
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=float(gate.timeout or DEFAULT_TIMEOUT),
                            check=False,
                            env=obs_env,
                        )
                    except (subprocess.TimeoutExpired, OSError):
                        pass  # the snapshot below still reports what it saw
                after = Snapshot.take(root)
                seen = observe_snapshot(before, after, gate=gate.name)
                seen = Observation(
                    gate=seen.gate,
                    method=seen.method,
                    reads=seen.reads,
                    writes=seen.writes,
                    why=f"{exc} — fell back to a snapshot",
                )
            observations.append(
                Observation(
                    gate=seen.gate,
                    method=seen.method if seen.method != NONE else NONE,
                    reads=seen.reads,
                    writes=seen.writes,
                    why=seen.why,
                    declared=gate.touches,
                )
            )
        found = discrepancies(observations, declared)
        # Nothing observed is nothing to record. `record` replaces the file, so
        # calling it with an empty list *deletes* the traces a previous
        # `--observe` recorded — and those traces are the only thing that lets a
        # `cache_on_observed` gate be cached. The next ordinary run then prints
        # "has no recorded trace … Run `--observe` first", to an operator who
        # just ran it: the remedy for an unsatisfiable condition unable to
        # satisfy it, which is the shape `falsify_all`'s default run directory
        # had. An empty file is a claim that gates were observed and found to
        # read nothing; that is not what happened.
        if observations:
            record(run_dir, observations)
        if args.json:
            print(json.dumps(as_json(observations, found), indent=2, sort_keys=True))
        else:
            print(observe_report(observations, found))
        # `3` when no gate was observed, matching `--mutate` and `--falsify`:
        # all three produce evidence, and none of them produced any. `--observe`
        # runs the gates, so an empty selection means it executed nothing — the
        # report already says so in prose, and `0` told a wrapper the opposite.
        # Not `1`: nothing failed.
        return 0 if observations else 3

    if args.attest is not None:
        from .attest import AttestError
        from .attest import export as export_attestation

        destination = None if args.attest == "-" else Path(args.attest)
        try:
            return export_attestation(
                run_dir,
                args.run_id,
                destination,
                config_path=str(path),
                # The live config, so the predicate can carry each gate's
                # `proves` and `resource` — and can say it has none when the
                # export was built without one, rather than reporting them empty.
                declared={gate.name: gate for gate in project.gates},
            )
        except AttestError as exc:
            print(f"attestation error: {exc}", file=sys.stderr)
            return 2

    if args.verify is not None:
        from .sign import SIGNED, UNSIGNED, SignError, describe, verify

        manifest = _manifest_path(args.verify, run_dir)
        if manifest is None:
            print(f"no manifest to verify at {args.verify}", file=sys.stderr)
            return 2
        # No key named means no key trusted. The manifest carries its own, so
        # the check degrades to "is this document intact" rather than failing —
        # but the output says so, because verifying against a key that travelled
        # with the thing it vouches for is not the same claim.
        try:
            key = Path(args.public_key).read_text(encoding="utf-8") if args.public_key else None
            document = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"cannot read {manifest}: {exc}", file=sys.stderr)
            return 2
        except SignError as exc:
            print(f"signing error: {exc}", file=sys.stderr)
            return 2
        try:
            verdict, detail = verify(document, key)
        except SignError as exc:
            # `verify` raises for a document it cannot read — a manifest that
            # parses as a list, say. That is "cannot check", not "tampered", and
            # the same `2` the unreadable-file case above gets.
            print(f"signing error: {exc}", file=sys.stderr)
            return 2
        print(f"{manifest}\n  {describe(verdict, detail, trusted_key=key is not None)}")
        # `UNSIGNED` exits 3, not 1. Nothing was verified and nothing was
        # disproved, which is the tool's own distinction: an unconfigured
        # machine is not a tampered one, and a wrapper must be able to tell
        # them apart.
        if verdict == UNSIGNED:
            return 3
        return 0 if verdict == SIGNED else 1

    if args.metrics is not None:
        from .metrics import write as write_metrics

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        destination = None if args.metrics == "-" else Path(args.metrics)
        return write_metrics(run_dir, destination)

    if args.replay:
        from .replay import replay

        # Not a read-only mode: replay executes the recorded gates, so it passes
        # through the trust check above like any other run. A mode that runs a
        # repo's commands while exempting itself from the acknowledgement that
        # governs running them would be the trust check's own blind spot.
        return replay(
            project,
            gates,
            Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs",
            args.run_id,
            path,
            force=args.replay_force,
        )

    if args.falsify:
        from .falsify import falsify_all

        return falsify_all(
            project,
            gates,
            path.parent,
            run_dir=Path(args.run_dir) if args.run_dir else None,
        )

    # The live view, when asked for. Built before the banner so a refusal (no
    # tty) exits 2 without having printed a header for a run that will not
    # happen — and closed in a `finally`, because a view that raised out of the
    # run without restoring the cursor leaves a terminal the operator cannot
    # read, which is worse than the hang it was there to show.
    view = None
    if args.ui or args.ui_interactive:
        from .ui import Live, UiError

        try:
            view = Live(
                gates=[(g.name, g.run) for g in gates],
                title=f"llocal-ci — {project.project} — tier {args.tier}",
                interactive=bool(args.ui_interactive),
            )
        except UiError as exc:
            print(f"ui error: {exc}", file=sys.stderr)
            return 2

    # The web view, when asked for. Same rule as the terminal one: built before
    # the banner so a bad bind address exits 2 without a header for a run that
    # will not happen. It is stopped in an outer `finally` rather than in the
    # run's own, so the port is released on every path out of `main` *and* the
    # server outlives the last gate — see the note there.
    web_server = None
    web_state = None
    if args.serve_live is not None:
        from .live import RunState
        from .web import Server, WebError

        run_dir = Path(args.run_dir) if args.run_dir else path.parent / ".ci-runs"
        web_state = RunState(gates=[(g.name, g.run) for g in gates])
        try:
            web_server = Server(
                run_dir=run_dir,
                state=web_state,
                title=project.project,
                host=args.serve_host,
                port=args.serve_live,
            )
        except WebError as exc:
            print(f"serve error: {exc}", file=sys.stderr)
            return 2
        web_server.start()
        print(f"serving {web_server.url} — live, closes when the run ends")

    if not args.events and not args.json:
        print(f"llocal-ci — {project.project} — tier {args.tier} ({len(gates)} gates)")
        print(f"config: {path}")
        print()

    if args.canary_guard:
        from .runner import canary_guard

        if not args.events and not args.json:
            print(f"llocal-ci — {project.project} — guard canary ({len(decisions)} gates)")
            print()
        results = canary_guard(project, decisions)
        for result in results:
            print(f"  {result.status:5} {result.name}: {result.detail}")
        outcome = Run(results=results)
        summarize(outcome)
        return outcome.exit_code()

    # The observed read sets recorded by an earlier `--observe`, for the gates
    # that opted into keying on them. Read here rather than in the runner so the
    # runner stays pure in its inputs — and so a gate that did not opt in never
    # sees an observation at all.
    observed: dict[str, tuple[str, ...]] = {}
    if any(gate.cache_on_observed for gate in project.gates):
        from .observe import load_recorded

        for seen in load_recorded(run_dir):
            if seen.can_see_reads():
                observed[seen.gate] = seen.reads
        missing = sorted(
            gate.name
            for gate in project.gates
            if gate.cache_on_observed and gate.name not in observed
        )
        if missing:
            # Named, not silently uncached. A gate opted into observation but
            # never observed is a gate that will re-run every time, and the
            # operator should learn that from the tool rather than from the
            # absence of a speed-up.
            print(
                "  note: "
                + ", ".join(missing)
                + " set `cache_on_observed` but has no recorded trace, so they "
                "will not be cached. Run `--observe` first.",
                file=sys.stderr,
            )

    # F46, before anything runs. A prediction printed *after* the run is not a
    # prediction; the whole point is that the operator can choose to run an
    # expensive gate deliberately, or shrink the diff, rather than discovering
    # the failure at the end. Silent when the history has no rule, which is the
    # common case on a young project and not worth a line saying nothing.
    if changed and not (args.events or args.json or args.ui):
        from .history import (
            predict_failures,
            prediction_report,
            recorded_runs,
            unreadable_manifests,
        )

        # The *selected* gates, not every gate in the project: predicting a
        # failure for a gate this invocation will not run is advice nobody can
        # act on, and a warning the operator cannot act on is one they learn to
        # skip — which costs the true ones.
        predictions = predict_failures(run_dir, tuple(gates), changed)
        if predictions:
            # The report prints its sample size — "from the diff and 12 run(s)
            # of history" — and a damaged manifest makes that number smaller
            # than the history. A frequency presented over a denominator the
            # reader cannot see the holes in is the whole defect class.
            damaged = unreadable_manifests(run_dir)
            print(
                prediction_report(
                    predictions, recorded=recorded_runs(run_dir), unreadable=len(damaged)
                )
            )

    try:
        if view is not None:
            view.start()
        cache_store = _cache_store(args, project, path)
        outcome = run_gates(
            project,
            decisions,
            run_dir=run_dir,
            canary=args.canary,
            events=args.events,
            quiet=args.events or args.json or args.ui or args.ui_interactive,
            jobs=max(1, args.jobs),
            fail_fast=args.fail_fast,
            use_cache=not args.no_cache,
            repeat=max(1, args.repeat),
            observed=observed,
            # Both views, when both were asked for. The runner takes one sink, so
            # the fan-out is here rather than in it: a second sink argument would
            # be a second contract for the same event, and the one that got
            # forgotten is the defect this whole change started from.
            sink=_fanout(
                view.sink if view is not None else None,
                web_state.sink if web_state is not None else None,
            ),
            adaptive=args.adaptive_timeouts,
            changed=changed,
            # Only the interactive view owns the terminal, so only it takes the
            # gates' stdin away. A plain `--ui` writes to stderr and reads
            # nothing, and changing what a gate sees when nothing asked for it
            # would make the run's behaviour depend on how it was displayed.
            cancel=view.cancel if view is not None and view.interactive else None,
            gate_stdin=subprocess.DEVNULL if view is not None and view.interactive else None,
            cache_store=cache_store,
        )
    finally:
        # Closed before the summary prints, and it erases its own frame: the
        # summary is authoritative and per-gate, and leaving the transient frame
        # above it prints every result twice with a stale elapsed time on the
        # first copy.
        if view is not None:
            view.close()

    # The web server outlives the run on purpose: the last second of a run is
    # the one a reader came for — the verdict — and a server shut down the
    # instant `run_gates` returned answered the very next poll with a
    # connection reset, so the page never showed the PASS it had already been
    # sent. It was started *before* the run's `try`, so an outer one releases
    # it; that also frees the port on the sign-error path below, which returns
    # from inside this block.
    try:
        manifest = write_manifest(
            outcome, project, path, expires_after_days=args.expires_after_days
        )

        if args.sign:
            from .sign import SignError, describe, fingerprint, public_text, sign_file

            # Refused loudly rather than skipped: a run that asked to be signed and
            # was not produces an unsigned manifest that the operator will later
            # describe as signed, which is a worse outcome than a failed flag.
            try:
                if manifest is None:
                    raise SignError("this run wrote no manifest to sign")
                sign_file(manifest)
                print(f"signed {manifest} with key {fingerprint(public_text())}")
            except SignError as exc:
                print(f"signing error: {exc}", file=sys.stderr)
                return 2

        # Asked to run something, ran nothing: nothing failed and nothing was
        # verified, which is `3` — the same code an all-skipped run gets, for the
        # same reason. It returned `1`, so a wrapper reading `$?` could not tell an
        # empty selection from a broken tree and would go looking for a failure that
        # does not exist.
        if not outcome.results:
            print("no gates ran. Refusing to report success.", file=sys.stderr)

        # The final code is settled *here*, before anything reads it. The summary,
        # the notification and the JSON document all describe the same run, and a
        # reader that saw a different code from `$?` would be reading a different
        # verdict — which is what happened: `--json` published `"exit_code": 0` for
        # a run the shell saw as 1, and under `require_falsification` as 2.
        code = outcome.exit_code(allow_flaky=args.allow_flaky)
        if project.require_falsification:
            from .ledger import unproven

            stale = unproven(tuple(gates), run_dir)
            if stale:
                # Reported whatever the run's own verdict is — it is a fact about
                # the config either way — but the exit code defers to a worse
                # finding. A gate that actually failed is a failure of the *tree*,
                # and `1` sends the operator to a log that exists; overriding it
                # with `2` says "fix ci.toml" about a build that is broken, which is
                # the wrong instruction, and a wrapper reading `2` as "not a tree
                # failure" would ignore a real one. So the escalation applies only
                # to a run that would otherwise report success.
                print(
                    f"\n{len(stale)} gate(s) have no falsification proof and "
                    "`require_falsification` is set: "
                    + ", ".join(stale[:5])
                    + ("..." if len(stale) > 5 else ""),
                    file=sys.stderr,
                )
                print("Run `llocal-ci --falsify` to record one.", file=sys.stderr)
                if code == 0:
                    code = 2

        if args.notify and project.notify:
            from .notify import dispatch
            from .notify import report as notify_report

            # After the manifest, so the notification is built from the record
            # rather than from the live run: the two can then never describe
            # different runs. And never part of the exit code — a webhook that is
            # down is not a defect in the tree.
            artifacts: dict[str, str] = {"run_dir": str(run_dir / outcome.run_id)}
            if args.attest is not None:
                artifacts["attest"] = str(Path(args.attest)) if args.attest != "-" else "-"
            if args.report is not None:
                artifacts["report"] = str(Path(args.report)) if args.report != "-" else "-"
            if args.serve_live is not None:
                artifacts["web"] = f"http://127.0.0.1:{args.serve_live}"
            outcomes = dispatch(
                list(project.notify),
                run_dir,
                outcome.run_id,
                project=project.project,
                exit_code=code,
                artifacts=artifacts,
            )
            if not args.json and not args.events:
                print(notify_report(outcomes))

        if not args.json and not args.events:
            summarize(outcome, history_dir=run_dir, gates=gates)

        if args.json:
            print(
                json.dumps(
                    outcome.as_dict(project.project, str(path), code=code), indent=2, sort_keys=True
                )
            )
    finally:
        if web_server is not None:
            web_server.shutdown()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
