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

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from . import sandbox
from .schedule import schedule

#: Guards the log-name allocator, which two concurrent gates can otherwise
#: interleave: both sanitise to the same name, both see it free, one log
#: overwrites the other.
_log_lock = Lock()

from .config import Project
from .guard import GuardError, guard_dsn
from .registry import Decision

#: Variables the runner exports, and which must pass the guard. A project may
#: add more through `[env]`, but these are the ones a schema-mutating gate
#: reads, so they are checked by name.
GUARDED_VARS = ("DATABASE_URL", "TEST_DATABASE_URL", "ADMIN_DATABASE_URL")

#: Suffixes that mark a variable as naming a datastore. Any variable matching
#: one of these is guarded, whether or not it is in `GUARDED_VARS` — a project
#: that adds `REPLICA_DATABASE_URL` must not have to remember to tell the tool.
GUARDED_SUFFIXES = ("_DATABASE_URL", "_DSN", "_CONN", "_CONNINFO", "_URL")

#: Variables a gate receives beyond its declared env. Everything else in the
#: operator's environment is withheld: a gate is an arbitrary shell command
#: from a repository file, and inheriting the whole environment hands it every
#: credential the operator has exported. The guard inspects three names while
#: the gate could read all of them.
ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TMP",
    "TEMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "SHELL",
    "USER",
    "LOGNAME",
    "PWD",
    "TZ",
    "VIRTUAL_ENV",
    "UV_CACHE_DIR",
    "CI",
    "ENVIRONMENT",
    "DEBUG",
    "PYTHONPATH",
    "PYTHONHASHSEED",
    "PYTHONDONTWRITEBYTECODE",
    "GITLEAKS_BIN",
)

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

#: How long a gate may run before it is killed. A gate that blocks on a prompt,
#: a socket read with no deadline, or a deadlock otherwise holds the run
#: forever, and every gate behind it never runs. That is this tool's own defect
#: class one level up: the operator's only signal is a quiet terminal.
DEFAULT_TIMEOUT = 1800.0


@dataclass
class Result:
    name: str
    status: str  # PASS | FAIL | SKIP
    seconds: float
    reason: str = ""
    log: Path | None = None
    detail: str = ""
    timed_out: bool = False


@dataclass
class Run:
    results: list[Result] = field(default_factory=list)
    #: `YYYYMMDDTHHMMSS-<sha>`, identifying this run's directory. Every run
    #: writes its own, so the evidence of a failing run is not destroyed by the
    #: re-run you did to read it.
    run_id: str = ""
    run_dir: Path | None = None
    started: str = ""
    finished: str = ""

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

    def as_dict(self, project: str = "", config: str = "") -> dict:
        """The run as a document, for `--json`.

        Every consumer of this tool is a shell script and none of them can read
        prose; the reporting was honest and human-only.
        """
        return {
            "run_id": self.run_id,
            "project": project,
            "config": config,
            "started": self.started,
            "finished": self.finished,
            "exit_code": self.exit_code(),
            "counts": {
                "passed": len(self.passed),
                "failed": len(self.failed),
                "skipped": len(self.skipped),
            },
            "gates": [
                {
                    "name": r.name,
                    "status": r.status,
                    "seconds": round(r.seconds, 3),
                    "reason": r.reason,
                    "detail": r.detail,
                    "timed_out": r.timed_out,
                    "log": str(r.log) if r.log else None,
                }
                for r in self.results
            ],
        }


#: Credential shapes redacted from a gate's log before it is printed. A failing
#: suite prints its own config, and that config holds the DSN — so the
#: credential lands in the terminal and the scrollback, which is where it then
#: gets pasted into a bug report.
#:
#: Deliberately not gitleaks. Redaction that shells out to a binary which may
#: not be installed is redaction that silently does nothing on the machine that
#: lacks it — the failure mode is a control that reports itself applied and is
#: not. `secrets.py` already owns the thorough ruleset and can afford a missing
#: binary, because there the binary *is* the check.
_SECRET_SHAPES = (
    re.compile(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key)(\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(://[^:/@\s]+):([^@/\s]+)@"),  # user:password@ in a URL
    re.compile(r"(?i)(preshared[_-]?key|bearer)\s*[=:]?\s*(\S+)"),
)


def redact_log(text: str) -> str:
    """Mask credential-shaped strings before a log tail reaches the terminal."""
    out = text
    for pattern in _SECRET_SHAPES:
        if pattern.groups == 2:
            out = pattern.sub(r"\1:***@", out)
        else:
            out = pattern.sub(r"\1\2***", out)
    return out


def _tail(path: Path, lines: int = TAIL_LINES) -> str:
    """The last `lines` lines of a log, in O(lines) memory.

    A `read_text().splitlines()[-40:]` materialises the whole file to display
    forty lines. A gate that prints a stack-trace loop or a verbose test run
    writes hundreds of megabytes, and the tail is what gets held in memory for
    it. `deque(maxlen=...)` keeps only the window.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            window = deque(handle, maxlen=lines)
    except OSError:
        return ""
    return "".join(window).rstrip("\n")


def _log_name(name: str, taken: set[str] | None = None) -> str:
    """A log filename for a gate, unique among `taken`.

    Sanitising is not injective — `a-b` and `a_b` both become `a_b` — so two
    distinct gate names can address one log file and the second gate's output
    silently replaces the first's. Gate names are unique; their sanitisations
    are not. A disambiguating digest is appended on collision.
    """
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
    candidate = safe + ".log"
    if taken is None or candidate not in taken:
        return candidate
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    return f"{safe}.{digest}.log"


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


def build_env(project: Project, gate_env: dict[str, str]) -> dict[str, str]:
    """The environment a gate runs in.

    Precedence, weakest first: the allowlisted part of the operator's
    environment, then the project's `[env]` defaults, then the gate's own
    `env`. A gate's `env` is a *requirement* — "this suite needs this
    database" — so it wins over ambient state: a developer with a dev
    `DATABASE_URL` exported must not have a `drop_all`-ing service suite run
    against it.

    The operator's environment is filtered through `ENV_ALLOWLIST` rather than
    passed whole. A gate is an arbitrary shell command read from a repository
    file; handing it every exported credential is a control that exists and is
    not applied — the guard inspects three DSN names while the gate can read
    all of them. `LOADER_VARS` are included so the loader path survives to the
    prefix step.
    """
    inherited = {
        key: os.environ[key]
        for key in (*ENV_ALLOWLIST, *LOADER_VARS)
        if key in os.environ
    }
    merged = {**inherited, **project.env, **gate_env}
    merged.setdefault("ENVIRONMENT", "test")
    merged.setdefault("DEBUG", "false")
    return merged


def _guarded_names(env: dict[str, str]) -> list[str]:
    """Every variable in `env` that names a datastore.

    The three names in `GUARDED_VARS` plus anything matching
    `GUARDED_SUFFIXES`. A project that adds `REPLICA_DATABASE_URL` gets the
    guard without editing the tool; enumerating a fixed three is how a
    credential-bearing variable slips past a control written to catch exactly
    it.
    """
    names: set[str] = set(GUARDED_VARS)
    names.update(k for k in env if k.endswith(GUARDED_SUFFIXES))
    return sorted(names)


def _kill_group(proc: subprocess.Popen) -> None:
    """Kill a gate and everything it spawned.

    Gates run through `shell=True`, so the direct child is a shell and the real
    work is its grandchild. `proc.kill()` leaves `pytest` running against the
    same database, and the *next* run then fails with a deadlock in a table it
    never touches — a self-inflicted concurrency bug that reads as a real one.
    The child is started in its own session, so the whole group can be signalled
    at once.
    """
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # already gone
        proc.kill()


def run_gates(
    project: Project,
    decisions: list[Decision],
    *,
    run_dir: Path,
    canary: bool = False,
    only: str | None = None,
    events: bool = False,
    quiet: bool = False,
    jobs: int = 1,
) -> Run:
    """Execute the decisions in order, guarding DSNs before any command.

    `quiet` suppresses the human progress lines so a machine-readable mode has
    clean stdout — the events or the JSON document are the output then, and
    prose interleaved with them makes both unparseable.
    """
    def say(line: str) -> None:
        # `events` implies quiet: one JSON object per line is not a format that
        # tolerates prose interleaved with it, and a consumer that has to skip
        # human lines to parse the stream is a consumer that will get it wrong.
        if not quiet and not events:
            print(line)
    run_dir.mkdir(parents=True, exist_ok=True)
    # Gate logs hold whatever the gate printed, which for a failing suite can
    # include credential material. The run dir is the tool's own, so it states
    # its own ignore rule rather than relying on every project's `.gitignore`.
    ignore = run_dir / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    _harden(run_dir)

    outcome = Run()
    outcome.run_id = _new_run_id(project.source.parent if project.source else None)
    logs_dir = run_dir / outcome.run_id
    logs_dir.mkdir(parents=True, exist_ok=True)
    outcome.run_dir = logs_dir
    outcome.started = _utcnow()
    taken_logs: set[str] = set()

    say = _printer(quiet, events)
    gates = [d for d in decisions if not only or d.gate.name == only]
    runnable = [d for d in gates if d.run]
    for decision in gates:
        if not decision.run:
            say(f"  SKIP  {decision.gate.name}: {decision.reason}")
            outcome.results.append(
                Result(decision.gate.name, "SKIP", 0.0, reason=decision.reason)
            )
            _emit(events, {"event": "skip", "gate": decision.gate.name, "reason": decision.reason})

    # Sequential is the default: it is deterministic, its output is readable,
    # and the resource leases below make concurrency safe rather than making it
    # correct-by-luck. `--jobs` opts in.
    if jobs and jobs > 1 and len(runnable) > 1:
        ordered = schedule(runnable, jobs=jobs)
    else:
        ordered = [[d] for d in runnable]

    for wave in ordered:
        if len(wave) == 1:
            outcome.results.append(
                execute_gate(
                    project, wave[0], logs_dir=logs_dir, taken=taken_logs,
                    say=say, events=events, canary=canary,
                )
            )
            continue
        with ThreadPoolExecutor(max_workers=len(wave)) as pool:
            futures = {
                pool.submit(
                    execute_gate, project, d, logs_dir=logs_dir, taken=taken_logs,
                    say=say, events=events, canary=canary,
                ): d
                for d in wave
            }
            for future in futures:
                outcome.results.append(future.result())

    # Report in declaration order, whatever order the waves executed in. A
    # report whose order depends on the scheduler's internal grouping is a
    # report that changes when you add `--jobs`, and a diff between two runs of
    # the same tree would then show noise.
    order = {gate.name: index for index, gate in enumerate(project.gates)}
    outcome.results.sort(key=lambda r: order.get(r.name, len(order)))
    outcome.finished = _utcnow()
    return outcome


def _printer(quiet: bool, events: bool):
    """A progress printer, silent when the output is machine-readable.

    `events` implies quiet: one JSON object per line does not tolerate prose
    interleaved with it, and a consumer that has to skip human lines to parse
    the stream is a consumer that will get it wrong.
    """
    def say(line: str) -> None:
        if not quiet and not events:
            print(line, flush=True)
    return say


def execute_gate(
    project: Project,
    decision: Decision,
    *,
    logs_dir: Path,
    taken: set[str],
    say,
    events: bool,
    canary: bool,
) -> Result:
    """Guard, run, and classify one gate. Pure in its inputs, so the sequential
    and parallel drivers share one implementation.

    A second copy of this logic for the concurrent path is how the two diverge
    — the guarded-env step, the process-group kill, or the timeout would be
    fixed in one and not the other.
    """
    gate = decision.gate
    gate_env = build_env(project, gate.env)

    # The guard, before anything executes. A refusal is a FAIL. Run it on the
    # gate's *effective* env: a gate that overrides a DSN is exactly the case
    # the guard exists for, and checking only the project defaults would let a
    # per-gate override reach production.
    try:
        for var in _guarded_names(gate_env):
            if var in gate_env:
                gate_env[var] = guard_dsn(var, gate_env.get(var), project=project.project)
    except GuardError as exc:
        say(f"  FAIL  {gate.name}: {exc}")
        _emit(events, {"event": "fail", "gate": gate.name, "detail": str(exc)})
        return Result(gate.name, "FAIL", 0.0, detail=str(exc))

    with _log_lock:
        name = _log_name(gate.name, taken)
        taken.add(name)
    log = logs_dir / name
    command = "false" if canary else gate.run
    # A declared `needs` is enforced, not only probed. A sandbox that silently
    # does not apply converts "this gate was confined" into an assumption nobody
    # checked, so an unconfined gate says so on its own line.
    confinement = sandbox.plan(gate, project.source.parent if project.source else None)
    if not canary:
        command = confinement.command
    command = _prefix_loader_vars(command, gate_env)
    if confinement.reason:
        say(f"        {confinement.reason}")
    timeout = gate.timeout if gate.timeout is not None else DEFAULT_TIMEOUT
    say(f"  RUN   {gate.name} — {gate.proves or gate.run}")
    _emit(events, {"event": "start", "gate": gate.name, "command": command, "timeout": timeout})
    started = time.monotonic()
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=project.source.parent if project.source else None,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=gate_env,
            # Its own session, so a timeout can signal the whole tree the gate
            # spawned rather than just the shell.
            start_new_session=True,
        )
        try:
            returncode = proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.wait()
            returncode, timed_out = -9, True
    elapsed = time.monotonic() - started

    if timed_out:
        say(f"  FAIL  {gate.name} (timeout after {timeout:.0f}s)")
        say(f"        log: {log}")
        _emit(events, {"event": "fail", "gate": gate.name, "seconds": elapsed, "timed_out": True})
        return Result(
            gate.name, "FAIL", elapsed, log=log,
            detail=f"timeout after {timeout:.0f}s", timed_out=True,
        )

    if returncode == 0:
        say(f"  PASS  {gate.name} ({elapsed:.1f}s)")
        _emit(events, {"event": "pass", "gate": gate.name, "seconds": round(elapsed, 3)})
        return Result(gate.name, "PASS", elapsed, log=log)

    say(f"  FAIL  {gate.name} (exit {returncode}, {elapsed:.1f}s)")
    say(f"        log: {log}")
    tail = redact_log(_tail(log))
    if tail:
        say("        " + "\n        ".join(tail.splitlines()))
    _emit(events, {"event": "fail", "gate": gate.name, "seconds": round(elapsed, 3), "exit": returncode})
    return Result(gate.name, "FAIL", elapsed, log=log, detail=f"exit {returncode}")


def _utcnow() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_run_id(root: Path | None) -> str:
    """`<utc-stamp>-<tree-hash>`, so two runs never share a directory.

    The tree hash — not the commit — is the identity of what was verified: a
    run on a dirty tree verified something no commit describes.
    """
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{tree_hash(root)}"


def _harden(run_dir: Path) -> None:
    """Owner-only permissions, and refuse a run dir git is already tracking.

    The logs hold whatever the gate printed, which for a failing suite can be a
    DSN and a credential. `.gitignore` keeps that out of a *commit*; mode 0700
    keeps it out of another local account, and the two cover different readers.

    A run dir inside a tracked path is the case `.gitignore` cannot fix: if
    `.ci-runs/` is already in the index, the ignore file is inert and the next
    `git add -A` commits the logs. Warned rather than refused — the operator's
    fix is a one-line `git rm -r --cached`, and refusing would strand them.
    """
    try:
        run_dir.chmod(0o700)
    except OSError:
        pass  # a filesystem without modes (a mounted share) is not a failure
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(run_dir)],
            cwd=run_dir,
            capture_output=True,
            check=False,
        )
    except OSError:
        return
    if proc.returncode == 0:
        print(
            f"warning: {run_dir} is tracked by git, so its .gitignore is inert and "
            "gate logs will be committed. Run: git rm -r --cached " + str(run_dir),
            file=sys.stderr,
        )


def tree_hash(root: Path | None) -> str:
    """A digest of the tracked working tree, or `nogit` outside a repository."""
    if root is None:
        return "nogit"
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "nogit"
    if head.returncode != 0:
        return "nogit"
    digest = hashlib.sha256()
    digest.update(head.stdout.strip().encode())
    digest.update(status.stdout.encode())
    return digest.hexdigest()[:8]


def _emit(enabled: bool, event: dict) -> None:
    """One JSON object per line, for a watcher.

    The stdout is already line-buffered (`cli.py`), which was added so a
    redirected run reports progress; this makes the output worth consuming by
    something other than a human.
    """
    if enabled:
        print(json.dumps(event, sort_keys=True), flush=True)


def write_manifest(run: Run, project: Project, config: Path) -> Path | None:
    """Record what produced this run's verdict, beside its logs.

    "Which code produced this green" is unanswerable without it — and the
    identity that matters is the tree, not the commit, because a run on a dirty
    tree verified something no commit describes.
    """
    if not run.run_dir:
        return None
    manifest = {
        **run.as_dict(project.project, str(config)),
        "tree": tree_hash(project.source.parent if project.source else None),
        "config_sha256": _file_digest(config),
        "env": {k: _redact_env(k, v) for k, v in sorted(project.env.items())},
    }
    path = run.run_dir / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _redact_env(key: str, value: str) -> str:
    """A declared env value, with anything credential-shaped masked."""
    if any(word in key.upper() for word in ("PASSWORD", "SECRET", "TOKEN", "KEY")):
        return "***"
    return guard_redact(value)


def guard_redact(value: str) -> str:
    from .guard import _redact

    return _redact(value) if "://" in value else value


def summarize(run: Run, history_dir: Path | None = None, gates: tuple = ()) -> None:
    """The run's verdict, with what the history adds to it.

    Two facts the per-run view cannot express and that decide what to do next:
    whether a failure is **new** or a recurrence, and whether a gate has ever
    been shown able to fail. Without the first, every failure looks equally
    urgent and the operator learns to triage by guesswork; without the second, a
    gate that verifies nothing is indistinguishable from one that verifies
    everything.
    """
    print()
    print("=" * 60)
    print(f"  {len(run.passed)} passed, {len(run.failed)} failed, {len(run.skipped)} skipped")
    if run.failed:
        print("  FAILED:")
        for result in run.failed:
            label = _classify(history_dir, run, result)
            print(f"    - {result.name} ({result.detail}){label}")
    if run.skipped:
        print("  SKIPPED (not counted as passes):")
        for result in run.skipped:
            print(f"    - {result.name}: {result.reason}")
    if history_dir is not None and gates:
        _report_unproven(history_dir, gates)
    print("=" * 60)


def _classify(history_dir: Path | None, run: Run, result: Result) -> str:
    if history_dir is None:
        return ""
    from .history import seen_before

    detail = f"{result.detail} {result.log or ''}"
    if seen_before(history_dir, result.name, detail, exclude_run=run.run_id):
        return "  [KNOWN — same failure as an earlier run]"
    return "  [NEW — not seen in this history]"


def _report_unproven(history_dir: Path, gates: tuple) -> None:
    from .ledger import unproven

    stale = unproven(gates, history_dir)
    if stale:
        shown = ", ".join(stale[:5]) + ("..." if len(stale) > 5 else "")
        print(f"  UNPROVEN ({len(stale)}): {shown}")
        print("    These gates have never been shown to fail. `llocal-ci --falsify`.")
