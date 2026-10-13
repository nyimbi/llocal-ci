"""Run the gates and report honestly.

The rules this encodes, each one a defect that shipped somewhere:

* **Read the command's own exit status.** Output is redirected to a log file
  and never piped through `tail`/`head`: a pipe returns the last stage's status,
  so `pytest | tail -5` reports tail's success and a red suite reads green. The
  verdict line is read from the log file after the fact.
* **A skip is not a pass.** Skips are listed separately and never counted in
  the pass tally. A run asked to verify something that verified nothing fails.
* **A failure shows its evidence.** The last lines of the failing gate's log
  are printed with the log path, so the operator does not have to guess.
* **The guard runs before any command.** A DSN that names a protected database
  fails its gate with no DDL issued.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Project
from .guard import GuardError, guard_dsn
from .registry import Decision

#: Variables the runner exports, and which must pass the guard. A project may
#: add more through `[env]`, but these are the ones a schema-mutating gate
#: reads, so they are checked by name.
GUARDED_VARS = ("DATABASE_URL", "TEST_DATABASE_URL", "ADMIN_DATABASE_URL")

#: Variable families the dynamic loader reads, and which macOS's SIP strips when
#: a *protected* binary (`/bin/sh`, `make`) execs a child. The runner runs every
#: gate through `shell=True` — a gate's command may use `cd`, `&&`, a pipe — and
#: that shell is `/bin/sh`, so a `DYLD_FALLBACK_LIBRARY_PATH` the project sets is
#: dropped before the gate sees it. WeasyPrint cannot dlopen pango/harfbuzz
#: without it, so a certificate endpoint silently degrades to HTML and the tests
#: asserting a PDF content type fail with no clue why. The value is not lost —
#: the shell strips what it *inherits*, but a value it sets itself passes to its
#: children — so the runner re-applies these as a command prefix.
LOADER_VARS = ("DYLD_FALLBACK_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH")

TAIL_LINES = 40


@dataclass
class Result:
    name: str
    status: str  # PASS | FAIL | SKIP
    seconds: float
    reason: str = ""
    log: Path | None = None
    detail: str = ""


@dataclass
class Run:
    results: list[Result] = field(default_factory=list)

    @property
    def failed(self) -> list[Result]:
        return [r for r in self.results if r.status == "FAIL"]

    @property
    def skipped(self) -> list[Result]:
        return [r for r in self.results if r.status == "SKIP"]

    @property
    def passed(self) -> list[Result]:
        return [r for r in self.results if r.status == "PASS"]

    def exit_code(self) -> int:
        """1 on any failure, and 1 when the run verified nothing.

        A run in which every gate skipped checked nothing, so exiting 0 would
        report success for an empty result — the failure mode this tool exists
        to prevent. `--only` on a gate whose capability is absent is the common
        case: the operator asked for a verification and got none.
        """
        if self.failed:
            return 1
        if self.results and not self.passed:
            return 1
        return 0


def _tail(path: Path, lines: int = TAIL_LINES) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _log_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name) + ".log"


def _prefix_loader_vars(command: str, env: dict[str, str]) -> str:
    """Re-apply the loader variables the gate's shell would strip.

    The runner executes every gate through `shell=True`, and on macOS that
    shell is `/bin/sh`, which SIP treats as protected: `DYLD_*` in the
    environment it inherits is removed before the gate runs. The value is not
    lost to the shell itself — a variable the shell sets passes to its children
    — so it is re-applied here as a prefix, in `VAR='value' cmd` form so the
    assignment reaches only this command and the value is quoted once.

    Only variables that are actually set are prefixed, and a project on Linux
    sees the same treatment for `LD_LIBRARY_PATH`, where the loader reads it for
    the same purpose. A value containing a single quote is escaped rather than
    dropped: silently discarding a library path is how the WeasyPrint failure
    hid for so long.
    """
    parts = []
    for var in LOADER_VARS:
        value = env.get(var)
        if value:
            escaped = value.replace("'", "'\\''")
            parts.append(f"{var}='{escaped}'")
    if not parts:
        return command
    return " ".join(parts) + " " + command


def run_gates(
    project: Project,
    decisions: list[Decision],
    *,
    run_dir: Path,
    canary: bool = False,
    only: str | None = None,
) -> Run:
    """Execute the decisions in order, guarding DSNs before any command."""
    run_dir.mkdir(parents=True, exist_ok=True)
    outcome = Run()

    for decision in decisions:
        gate = decision.gate
        if only and gate.name != only:
            continue
        if not decision.run:
            print(f"  SKIP  {gate.name}: {decision.reason}")
            outcome.results.append(Result(gate.name, "SKIP", 0.0, reason=decision.reason))
            continue

        # Precedence, weakest first: the project's `[env]` defaults, then the
        # operator's environment (so a run can be pointed at another cluster or
        # a guard canary without editing the committed config), then the gate's
        # own `env`. A gate's `env` is a *requirement* — "this suite needs this
        # database" — so it wins over ambient state: a developer with a dev
        # `DATABASE_URL` exported must not have a `drop_all`-ing service suite
        # run against it.
        gate_env = {
            **project.env,
            **os.environ,
            **gate.env,
            "ENVIRONMENT": os.environ.get("ENVIRONMENT", "test"),
            "DEBUG": os.environ.get("DEBUG", "false"),
        }

        # The guard, before anything executes. A refusal is a FAIL. Run it on
        # the gate's *effective* env: a gate that overrides a DSN is exactly
        # the case the guard exists for, and checking only the project defaults
        # would let a per-gate override reach production.
        try:
            for var in GUARDED_VARS:
                if var in gate_env:
                    gate_env[var] = guard_dsn(var, gate_env.get(var), project=project.project)
        except GuardError as exc:
            print(f"  FAIL  {gate.name}: {exc}")
            outcome.results.append(Result(gate.name, "FAIL", 0.0, detail=str(exc)))
            continue

        log = run_dir / _log_name(gate.name)
        command = "false" if canary else gate.run
        command = _prefix_loader_vars(command, gate_env)
        print(f"  RUN   {gate.name} — {gate.proves or gate.run}")
        started = time.monotonic()
        with log.open("w", encoding="utf-8") as handle:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=project.source.parent if project.source else None,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=gate_env,
            )
        elapsed = time.monotonic() - started

        if proc.returncode == 0:
            print(f"  PASS  {gate.name} ({elapsed:.1f}s)")
            outcome.results.append(Result(gate.name, "PASS", elapsed, log=log))
        else:
            print(f"  FAIL  {gate.name} (exit {proc.returncode}, {elapsed:.1f}s)")
            print(f"        log: {log}")
            tail = _tail(log)
            if tail:
                print("        " + "\n        ".join(tail.splitlines()))
            outcome.results.append(
                Result(gate.name, "FAIL", elapsed, log=log, detail=f"exit {proc.returncode}")
            )

    return outcome


def summarize(run: Run) -> None:
    print()
    print("=" * 60)
    print(f"  {len(run.passed)} passed, {len(run.failed)} failed, {len(run.skipped)} skipped")
    if run.failed:
        print("  FAILED:")
        for result in run.failed:
            print(f"    - {result.name} ({result.detail})")
    if run.skipped:
        print("  SKIPPED (not counted as passes):")
        for result in run.skipped:
            print(f"    - {result.name}: {result.reason}")
    print("=" * 60)
