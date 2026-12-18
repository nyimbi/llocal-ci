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

import datetime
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
from datetime import UTC
from pathlib import Path
from threading import Event, Lock

from . import cache, requires, sandbox
from .config import Gate, Project
from .guard import GuardError, guard_dsn
from .registry import Decision
from .schedule import _waves, schedule

#: Guards the log-name allocator, which two concurrent gates can otherwise
#: interleave: both sanitise to the same name, both see it free, one log
#: overwrites the other.
_log_lock = Lock()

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

#: The fraction of its own timeout at which a gate is called out — live, while
#: it still has room to finish, and again in the post-run summary. Not 1.0: the
#: runner kills the process group the instant `timeout` elapses, so a gate at
#: 100% is already dead and a warning then is a post-mortem. One number, so the
#: live view and the summary cannot disagree about what "close to the bound"
#: means.
SLOW_FRACTION = 0.75


@dataclass
class Result:
    name: str
    #: PASS | FAIL | SKIP | CACHED | FLAKY | UNSTABLE. The last three exist so
    #: that none can be silently folded into PASS: a cached result is a claim
    #: about a *previous* run, a flaky gate passed only after failing first, and
    #: an unstable gate passed some of its repetitions. All three are weaker
    #: claims than "this just verified the tree", and a summary that counts them
    #: as passes is the summary that stops meaning anything.
    status: str
    seconds: float
    reason: str = ""
    log: Path | None = None
    detail: str = ""
    timed_out: bool = False
    #: How many times it ran. >1 means the first attempt failed.
    attempts: int = 1
    #: Whether a failure was excused by an unexpired quarantine. Kept beside
    #: `status` rather than replacing it, so the report can say both "this
    #: failed" and "it was excused", which is what makes the deferral visible.
    quarantined_until: str = ""
    #: The run_id whose result this one reuses, when `status == "CACHED"`.
    cached_from: str = ""
    #: Seconds from the run's start to this gate's start. With `seconds` this
    #: gives the interval, which is what critical-path analysis needs and what
    #: a duration alone cannot express: three 10s gates are 30s serially and
    #: 10s in parallel, and the durations are identical in both cases.
    start_offset: float = 0.0
    #: Whether the command returned a code outside its declared `exits` set.
    #: A breach is a failure of the *contract*, which is a different finding
    #: from a gate that looked at the tree and found something: the first says
    #: the gate did not do what it declared, the second says the tree is wrong.
    #: Both fail the run, and the operator's next move differs.
    contract_breach: bool = False
    #: A digest of the content of the files this gate declares it `touches`,
    #: empty when it declares none or when it did not run. This is the same
    #: value the cache is keyed on, recorded here so history can be mined for
    #: *input divergence*: two gates whose declared inputs never move together
    #: are not looking at the same thing, whatever their `proves` lines claim
    #: (`coverage.py`).
    #:
    #: A skipped gate carries `""`, because the field answers "what did this
    #: gate observe", and a skip observed nothing. Recording the digest for a
    #: gate that never looked would let a permanently-skipped gate satisfy a
    #: coverage claim.
    inputs: str = ""
    #: The observed read set this result's cache key was keyed on: how many
    #: paths, and their digest. Additive, and `0`/`""` for every gate that did
    #: not opt into `cache_on_observed` — the key was the declaration, and
    #: recording nothing is the honest record of that.
    observed_reads_count: int = 0
    observed_reads_digest: str = ""
    #: The bound this gate ran under and where the number came from
    #: (`declared`, `default`, or `derived: …`). Additive; a skipped or cached
    #: result carries no bound, because no process was bounded.
    timeout_source: str = ""
    timeout_seconds: float = 0.0
    #: Where a CACHED result came from: `local` (this run's directory) or
    #: `shared` (a `--cache-dir` store). Additive; empty for every result that
    #: did not run, which is what a CACHED result is not.
    cache_source: str = ""
    #: The cross-repository evidence this gate's `requires` resolved to, one
    #: entry per requirement, empty when the gate declares none. Recorded on the
    #: result and not only in the failure, so a manifest says *which* commit of
    #: the other repository this gate's verdict rested on — the fact a reader
    #: needs to re-derive it later, and the one an unmet requirement cannot
    #: supply.
    requirements: list[dict] = field(default_factory=list)
    #: Whether the operator stopped this gate from a live view. Kept beside
    #: `status` rather than folded into it, for the same reason
    #: `quarantined_until` is: a cancelled gate *did* fail, and it failed because
    #: someone stopped it — which is a different finding from a gate that looked
    #: at the tree and found something wrong. Folding it into PASS would be a lie
    #: about what was verified; folding it into FAIL would send the operator
    #: hunting a defect that is not there. It is a failure either way, so it
    #: counts toward exit 1 and toward "nothing verified", and the summary says
    #: which.
    cancelled: bool = False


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
    #: Monotonic seconds from start to finish. The ISO stamps above are for
    #: reading; these are for arithmetic, and a difference of two wall-clock
    #: stamps is wrong across an NTP step or a DST boundary.
    elapsed: float = 0.0
    #: The files the diff touched, as `select.changed_files` returned them.
    #: Recorded so a later run can ask a question the current one cannot answer:
    #: which gates failed in the runs where *these* inputs moved (F46). Without
    #: it the history holds verdicts with no record of what was under test, and
    #: "this gate failed when `services/auth/**` changed" is unanswerable.
    #:
    #: Empty when nothing was selected from a diff — a full run has no base to
    #: compare against, and an empty list is the honest record of that rather
    #: than a claim that no file changed.
    changed: list[str] = field(default_factory=list)

    def wall_seconds(self) -> float:
        return self.elapsed

    @property
    def failed(self) -> list[Result]:
        return [r for r in self.results if r.status == "FAIL"]

    @property
    def skipped(self) -> list[Result]:
        return [r for r in self.results if r.status == "SKIP"]

    @property
    def passed(self) -> list[Result]:
        """Gates that verified the tree in *this* run.

        CACHED and FLAKY are deliberately absent. A cached result verified an
        earlier tree; a flaky gate failed before it passed. Counting either as
        a pass is how a suite reports green for something that is not.
        """
        return [r for r in self.results if r.status == "PASS"]

    @property
    def cached(self) -> list[Result]:
        return [r for r in self.results if r.status == "CACHED"]

    @property
    def flaky(self) -> list[Result]:
        return [r for r in self.results if r.status == "FLAKY"]

    @property
    def unstable(self) -> list[Result]:
        """Gates that passed some of their repetitions, from `--repeat`.

        Not a pass and not a failure. The gate ran N times and disagreed with
        itself; calling that green is the retry-folded-into-green failure one
        level up, and calling it a failure loses the fact that it usually works.
        """
        return [r for r in self.results if r.status == "UNSTABLE"]

    @property
    def quarantined(self) -> list[Result]:
        """Failures excused by an unexpired quarantine."""
        return [r for r in self.results if r.quarantined_until]

    #: A gate failed. The tree is broken.
    EXIT_FAILED = 1
    #: No gate failed, and nothing was verified either — every gate skipped, or
    #: the selection was empty.
    #:
    #: **Not "every result came from the cache".** This comment used to name
    #: that case, and the code has always handled it the other way: `exit_code`
    #: counts `self.cached` as verified, because a cache hit is keyed on the
    #: exact input hash and is therefore a claim about *this* tree. README's
    #: exit table, which is the contract a wrapper reads, says `0` is "every
    #: selected gate passed, was cached, or was quarantined". A docstring naming
    #: a case the code deliberately answers the other way is worse than no
    #: docstring: an author reading it treats exit 0 as "a gate verified
    #: something", which an unchanged re-run never did. The distinction the
    #: operator needs is in the run summary's own words — "not verified in this
    #: run" — and it is a fact about the run rather than about the tree, which
    #: is why it is prose and not this code.
    EXIT_NOTHING_VERIFIED = 3

    def exit_code(self, *, allow_flaky: bool = False) -> int:
        """`1` when a gate failed, `3` when the run verified nothing, else `0`.

        The two used to share exit 1, and a wrapper script reading `$?` could not
        tell them apart. They call for different actions: a failure is a defect in
        the tree, while "verified nothing" is a missing capability or a
        mis-selection — an environment condition the operator fixes outside the
        repository. Collapsing them meant a Makefile target reported a broken
        build for a database that was not running.

        `3` rather than `2`: `2` already means a config error at the CLI
        boundary, and a run that started and verified nothing is a different
        finding from a config that never loaded.

        FLAKY counts as non-passing unless the project opts in. The most common
        way a CI suite lies is a flaky gate averaged into green, and an opt-in is
        the only way to make that visible without making it unworkable.
        """
        # A quarantined failure is not a failure for the exit code — that is the
        # whole point of the deferral — but it is listed in the summary and in
        # the JSON, so it cannot become invisible.
        if [r for r in self.failed if not r.quarantined_until]:
            return self.EXIT_FAILED
        if self.flaky and not allow_flaky:
            return self.EXIT_FAILED
        # An unstable gate fails the run unconditionally. `--allow-flaky` is an
        # opt-in to a gate that failed and then passed; it is not an opt-in to a
        # gate whose verdict is a coin flip, which is what a sub-1.0 stability
        # is. There is no flag for that because there should not be one.
        if self.unstable:
            return self.EXIT_FAILED
        # `--allow-flaky` opts a retried pass back in as a verification. Without
        # this the flag would only silence the flaky check while the
        # "verified nothing" rule below still fired on a run whose only result
        # was FLAKY — an opt-out that does not opt out.
        #
        # No `self.results and` guard: an empty run verified nothing, which is
        # what this code means. The guard made an empty selection return 0, and
        # three other places disagreed about it — the constant's own docstring
        # names "the selection was empty" as this case, `cli.py` returned 1 with
        # "refusing to report success", and a test pinned 0 as a "no-op". Four
        # answers to one question, and the one that reached a wrapper through
        # `--json` was 0: a document claiming success for a run the process
        # exited 1 on.
        verified = self.passed or self.cached or (self.flaky if allow_flaky else [])
        if not verified:
            return self.EXIT_NOTHING_VERIFIED
        return 0

    def as_dict(self, project: str = "", config: str = "", *, code: int | None = None) -> dict:
        """The run as a document, for `--json`.

        Every consumer of this tool is a shell script and none of them can read
        prose; the reporting was honest and human-only.

        `code` overrides the recorded `exit_code`. The document is read *beside*
        `$?`, so the two must agree, and the process's final code is not always
        `exit_code()`: the CLI escalates an unproven gate to `2` under
        `require_falsification` after the run is over. The manifest calls this
        with no override — it records the run's own verdict, and a fact about the
        config is not a fact about the run.
        """
        return {
            "run_id": self.run_id,
            "project": project,
            "config": config,
            "started": self.started,
            "finished": self.finished,
            "changed": self.changed,
            "exit_code": self.exit_code() if code is None else code,
            "counts": {
                "passed": len(self.passed),
                "failed": len(self.failed),
                "skipped": len(self.skipped),
                "cached": len(self.cached),
                "flaky": len(self.flaky),
                "unstable": len(self.unstable),
                "quarantined": len(self.quarantined),
            },
            "gates": [
                {
                    "name": r.name,
                    "status": r.status,
                    "seconds": round(r.seconds, 3),
                    "reason": r.reason,
                    "detail": r.detail,
                    "timed_out": r.timed_out,
                    "attempts": r.attempts,
                    "start_offset": round(r.start_offset, 3),
                    "cached_from": r.cached_from,
                    "quarantined_until": r.quarantined_until,
                    "contract_breach": r.contract_breach,
                    "cancelled": r.cancelled,
                    "inputs": r.inputs,
                    "observed_reads_count": r.observed_reads_count,
                    "observed_reads_digest": r.observed_reads_digest,
                    "timeout_source": r.timeout_source,
                    "timeout_seconds": r.timeout_seconds,
                    "cache_source": r.cache_source,
                    "requirements": r.requirements,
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
        key: os.environ[key] for key in (*ENV_ALLOWLIST, *LOADER_VARS) if key in os.environ
    }
    merged = {**inherited, **project.env, **gate_env}
    merged.setdefault("ENVIRONMENT", "test")
    merged.setdefault("DEBUG", "false")
    return merged


class GuardedRefusal(Exception):
    """The guard refused a datastore the gate would have run against.

    Raised by `gate_environment`, which is the one place that pairs `build_env`
    with the guard. Every command that executes a gate goes through it, so the
    refusal cannot be left behind by a mode that builds its environment some
    other way.
    """


def gate_environment(project: Project, gate: Gate) -> dict[str, str]:
    """The environment a gate runs in, with the datastore guard already applied.

    **The guard is part of building the environment, not a step a caller
    remembers.** It lived at two sites inside `run_gate`, so every mode that
    executes a gate by building its own environment skipped it: `--falsify`,
    `--mutate` and `--attribute` each called `build_env` and `subprocess`
    directly. A gate the ordinary run *refuses outright* — a `DATABASE_URL`
    naming no database, a protected instance — was executed by all three, and
    `--falsify` then reported `PROVEN` for it. The report was cleaner than the
    ordinary run's, which is this tool's defining defect: a control applied at
    the sites someone remembered is a control with a hole in it, and the hole
    is exactly where a reader is not looking.

    Raises `GuardedRefusal` with the guard's own wording. Callers turn that into
    whatever their report calls a refusal — a FAIL, an unproven gate, a campaign
    that could not be measured — and none of them runs the command.
    """
    env = build_env(project, gate.env)
    for var in _guarded_names(env):
        if var in env:
            try:
                env[var] = guard_dsn(var, env.get(var), project=project.project)
            except GuardError as exc:
                raise GuardedRefusal(str(exc)) from None
    return env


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
    events: bool = False,
    quiet: bool = False,
    jobs: int = 1,
    fail_fast: bool = False,
    use_cache: bool = True,
    repeat: int = 1,
    observed: dict[str, tuple[str, ...]] | None = None,
    sink=None,
    adaptive: bool = False,
    changed: list[str] | None = None,
    cancel: Event | None = None,
    gate_stdin: int | None = None,
    cache_store: Path | None = None,
) -> Run:
    """Execute the decisions in order, guarding DSNs before any command.

    `quiet` suppresses the human progress lines so a machine-readable mode has
    clean stdout — the events or the JSON document are the output then, and
    prose interleaved with them makes both unparseable.

    `repeat` runs each gate N times and reports the fraction that passed. This
    is a *measurement*, not a verification: a gate that passed 8 of 10 times is
    not a pass, it is a gate with a stability of 0.8, and folding that into
    green is the same failure as folding a retry into green one level down. The
    status is `UNSTABLE` for any fraction below 1, and it fails the run, because
    a gate whose verdict is a coin flip is not evidence either way.
    """
    prepare_run_dir(run_dir)

    root = project.source.parent if project.source else None
    outcome = Run()
    outcome.changed = list(changed or [])
    outcome.run_id = _new_run_id(root)
    logs_dir = run_dir / outcome.run_id
    logs_dir.mkdir(parents=True, exist_ok=True)
    outcome.run_dir = logs_dir
    outcome.started = _utcnow()
    run_clock = time.monotonic()
    taken_logs: set[str] = set()

    say = _printer(quiet, events)
    gates = list(decisions)
    runnable = [d for d in gates if d.run]
    for decision in gates:
        if not decision.run:
            say(f"  SKIP  {decision.gate.name}: {decision.reason}")
            outcome.results.append(Result(decision.gate.name, "SKIP", 0.0, reason=decision.reason))
            _emit(
                events,
                {"event": "skip", "gate": decision.gate.name, "reason": decision.reason},
                sink=sink,
            )

    # Sequential is the default: it is deterministic, its output is readable,
    # and the resource leases below make concurrency safe rather than making it
    # correct-by-luck. `--jobs` opts in.
    if jobs and jobs > 1 and len(runnable) > 1:
        ordered = schedule(runnable, jobs=jobs)
    else:
        # Sequential still honours `depends_on`: declaration order alone ran a
        # dependent first whenever it was declared above its prerequisite.
        position = {d.gate.name: d for d in runnable}
        ordered = [[position[g.name]] for wave in _waves([d.gate for d in runnable]) for g in wave]

    # A gate whose prerequisite did not pass is not run. Running it measured
    # the state a failed prerequisite left behind, and it could report PASS.
    settled_ok = {"PASS", "CACHED", "FLAKY"}

    def _blocked(decision: Decision) -> Result | None:
        status = {r.name: r.status for r in outcome.results}
        bad = [d for d in decision.gate.depends_on if d in status and status[d] not in settled_ok]
        if not bad:
            return None
        reason = f"not run: depends on {', '.join(bad)}, which did not pass"
        say(f"  SKIP  {decision.gate.name}: {reason}")
        return Result(decision.gate.name, "SKIP", 0.0, reason=reason)

    local_cache = run_dir / cache.CACHE_DIR
    shared = cache_store is not None
    cache_dir = cache_store if shared else local_cache
    cache_full = shared
    cache_source = "shared" if shared else "local"
    stop = False
    for wave in ordered:
        # `--fail-fast`: a wave already in flight completes — killing a running
        # gate to save the remainder of its own wave costs more than it saves
        # and leaves the resource leases in an unknown state — but no *later*
        # wave starts. That is the honest boundary of the promise.
        if stop:
            for decision in wave:
                outcome.results.append(
                    Result(
                        decision.gate.name,
                        "SKIP",
                        0.0,
                        reason="not run: an earlier gate failed and --fail-fast was given",
                    )
                )
            continue
        held = [b for b in map(_blocked, wave) if b]
        outcome.results.extend(held)
        wave = [d for d in wave if d.gate.name not in {b.name for b in held}]
        if not wave:
            continue
        if len(wave) == 1:
            result = _execute(
                project,
                wave[0],
                repeat=repeat,
                logs_dir=logs_dir,
                taken=taken_logs,
                say=say,
                events=events,
                canary=canary,
                sink=sink,
                cache_dir=cache_dir,
                root=root,
                use_cache=use_cache,
                run_clock=run_clock,
                observed=observed,
                history_dir=run_dir,
                adaptive=adaptive,
                cancel=cancel,
                gate_stdin=gate_stdin,
                cache_full=cache_full,
                cache_source=cache_source,
            )
            outcome.results.append(result)
            stop = fail_fast and result.status == "FAIL"
            continue
        with ThreadPoolExecutor(max_workers=len(wave)) as pool:
            futures = {
                pool.submit(
                    _execute,
                    project,
                    d,
                    repeat=repeat,
                    logs_dir=logs_dir,
                    taken=taken_logs,
                    say=say,
                    events=events,
                    canary=canary,
                    sink=sink,
                    cache_dir=cache_dir,
                    root=root,
                    use_cache=use_cache,
                    run_clock=run_clock,
                    observed=observed,
                    history_dir=run_dir,
                    adaptive=adaptive,
                    cancel=cancel,
                    gate_stdin=gate_stdin,
                    cache_full=cache_full,
                    cache_source=cache_source,
                ): d
                for d in wave
            }
            wave_failed = False
            for future in futures:
                result = future.result()
                outcome.results.append(result)
                wave_failed = wave_failed or result.status == "FAIL"
            stop = fail_fast and wave_failed

    # Report in declaration order, whatever order the waves executed in. A
    # report whose order depends on the scheduler's internal grouping is a
    # report that changes when you add `--jobs`, and a diff between two runs of
    # the same tree would then show noise.
    order = {gate.name: index for index, gate in enumerate(project.gates)}
    # P2-I2: record what the observed cache key was keyed on, and make the
    # reason explicit when a gate opted into `cache_on_observed` but no traced
    # record exists. Stamped here, once, over every result the run produced:
    # the per-gate paths each have their own, and a stamp re-derived at each
    # would be a stamp that drifts.
    gates_by_name = {d.gate.name: d.gate for d in decisions}
    for result in outcome.results:
        reads = (observed or {}).get(result.name, ())
        result.observed_reads_count = len(reads)
        result.observed_reads_digest = _observed_digest(reads)
        gate = gates_by_name.get(result.name)
        if gate is not None and gate.cache_on_observed and not reads and result.status != "SKIP":
            note = "observed cache unavailable: no traced read record (run --observe)"
            result.detail = f"{result.detail}; {note}" if result.detail else note

    outcome.results.sort(key=lambda r: order.get(r.name, len(order)))
    # After every gate has finished, so no writer is holding a log open while it
    # is replaced by a link. A gate's own `run` opens the file, and relinking a
    # file a live process has open is how a log ends up holding one process's
    # writes and another's inode.
    _dedupe_logs(outcome.results, run_dir, say)
    outcome.finished = _utcnow()
    outcome.elapsed = time.monotonic() - run_clock
    return outcome


def _dedupe_logs(results: list[Result], run_dir: Path, say) -> None:
    """Store each distinct log once, keeping every path readable.

    Reported rather than silent, because the saving is the kind of claim that is
    easy to assert and hard to check: the tally counts inodes, so "3 shared" is
    a fact about the filesystem and not a hope about the code.
    """
    from . import blobs

    logs = [r.log for r in results if r.log is not None]
    if not logs:
        return
    try:
        tally = blobs.address(logs, run_dir)
    except OSError as exc:
        # A run directory on a filesystem that cannot hard-link is a reason to
        # keep every log, not a reason to fail the run that produced them.
        say(f"  (logs not deduplicated: {exc})")
        return
    if tally.shared:
        say(f"  {tally.describe()}")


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


#: The DSN the guard canary plants. It names the maintenance database, which
#: `guard.ALWAYS_PROTECTED` refuses unconditionally — so the canary does not
#: depend on the project's denylist being configured, and a project that sets
#: `CI_PROTECTED_DATABASES` to something narrow cannot make it pass by accident.
CANARY_DSN = "postgresql://canary:canary@127.0.0.1:1/postgres"  # ci-dsn-ok: never connected


def canary_guard(project: Project, decisions: list[Decision]) -> list[Result]:
    """Plant a protected DSN and watch the guard refuse it (D11).

    `--canary` replaces every command with `false` and proves the *dispatcher*
    reports failure. It runs the guard first, and the guard's refusal is
    reported directly, so `--canary` proves nothing whatever about the guard.
    The README claimed the flag proved the dispatcher "cannot fail open", which
    is a broader claim than the implementation supported.

    This closes it the only way the tool's own philosophy allows: by watching
    the guard fail. Each gate's *effective* environment is built exactly as a
    real run builds it, the protected DSN is planted over whatever the gate
    declared, and the guard must refuse. A gate where it does not is a FAIL,
    because a guard that can be walked past is not a guard.

    The plant goes in at the gate level rather than the project level on
    purpose: a gate that overrides `DATABASE_URL` is precisely the case the
    guard exists for, and planting at the project level would leave the
    override path untested.
    """
    results: list[Result] = []
    for decision in decisions:
        gate = decision.gate
        env = build_env(project, gate.env)
        env["DATABASE_URL"] = CANARY_DSN
        try:
            for var in _guarded_names(env):
                if var in env:
                    env[var] = guard_dsn(var, env.get(var), project=project.project)
        except GuardError:
            results.append(
                Result(
                    gate.name,
                    "PASS",
                    0.0,
                    detail="guard refused the planted protected DSN",
                )
            )
            continue
        results.append(
            Result(
                gate.name,
                "FAIL",
                0.0,
                detail=(
                    "guard did NOT refuse a DSN naming the protected database — the "
                    "guard is not applied on this gate's path"
                ),
            )
        )
    return results


def _quarantine(gate: Gate) -> str:
    """The quarantine's expiry when it is still in force, else `""`.

    The date is inclusive: a quarantine "until 2026-10-14" is in force on the
    14th and lapses on the 15th, which is the reading an operator writing a date
    in a config expects. Read from the wall clock rather than from a counter, so
    the deferral expires whether or not anyone runs the suite in between — a
    run-counted expiry is one a busy week can postpone indefinitely.
    """
    if not gate.quarantine_until:
        return ""
    try:
        expiry = datetime.date.fromisoformat(gate.quarantine_until)
    except ValueError:
        return ""  # `config.load` already refuses these; here it must not excuse
    return gate.quarantine_until if datetime.date.today() <= expiry else ""


def _execute(
    project: Project,
    decision: Decision,
    *,
    repeat: int,
    logs_dir: Path,
    taken: set[str],
    say,
    events: bool,
    canary: bool,
    sink=None,
    cache_dir: Path | None = None,
    root: Path | None = None,
    use_cache: bool = True,
    run_clock: float = 0.0,
    observed: dict[str, tuple[str, ...]] | None = None,
    history_dir: Path | None = None,
    adaptive: bool = False,
    cancel: Event | None = None,
    gate_stdin: int | None = None,
    cache_full: bool = False,
    cache_source: str = "local",
) -> Result:
    """Run a gate once, or `repeat` times when stability is being measured.

    Kept apart from `execute_gate` so the ordinary path — one run, one result —
    is not written in terms of a loop that usually executes once. The two have
    different questions: `execute_gate` asks "does this tree pass", and this asks
    "how often does this gate agree with itself".
    """
    if repeat <= 1:
        return execute_gate(
            project,
            decision,
            logs_dir=logs_dir,
            taken=taken,
            say=say,
            events=events,
            canary=canary,
            cache_dir=cache_dir,
            root=root,
            use_cache=use_cache,
            run_clock=run_clock,
            observed=observed,
            sink=sink,
            history_dir=history_dir,
            adaptive=adaptive,
            cancel=cancel,
            gate_stdin=gate_stdin,
            cache_full=cache_full,
            cache_source=cache_source,
        )

    gate = decision.gate
    # Caching is off for a repetition by construction: every repeat must
    # actually run, or the stability fraction is computed from one execution
    # and N cache hits. A cache hit is a claim about a previous tree, and this
    # question is about the distribution of *this* tree's outcomes.
    runs = [
        execute_gate(
            project,
            decision,
            logs_dir=logs_dir,
            taken=taken,
            say=say,
            events=events,
            canary=canary,
            cache_dir=cache_dir,
            root=root,
            use_cache=False,
            run_clock=run_clock,
            label=f".r{i + 1}",
            observed=observed,
            sink=sink,
            history_dir=history_dir,
            adaptive=adaptive,
            cancel=cancel,
            gate_stdin=gate_stdin,
            cache_full=cache_full,
            cache_source=cache_source,
        )
        for i in range(repeat)
    ]
    passed = sum(1 for r in runs if r.status == "PASS")
    stability = passed / repeat
    seconds = sum(r.seconds for r in runs)
    # The first non-pass's log is the evidence. A gate that failed twice out of
    # five has two interesting logs, and pointing at the last one would show
    # whichever run happened to be last rather than a failing one.
    failing = next((r for r in runs if r.status != "PASS"), None)
    detail = f"{passed}/{repeat} runs passed (stability {stability:.2f})"
    if stability == 1.0:
        say(f"  PASS  {gate.name} — stable: {detail}")
        _emit(
            events,
            {
                "event": "pass",
                "gate": gate.name,
                "seconds": round(seconds, 3),
                "repeat": repeat,
                "stability": 1.0,
            },
            sink=sink,
        )
        return Result(
            gate.name,
            "PASS",
            seconds,
            log=runs[0].log,
            attempts=repeat,
            detail=detail,
            inputs=runs[0].inputs,
        )
    say(f"  UNSTABLE {gate.name} — {detail}")
    _emit(
        events,
        {
            "event": "unstable",
            "gate": gate.name,
            "seconds": round(seconds, 3),
            "repeat": repeat,
            "stability": stability,
        },
        sink=sink,
    )
    return Result(
        gate.name,
        "UNSTABLE",
        seconds,
        log=failing.log if failing else None,
        attempts=repeat,
        detail=detail,
        inputs=runs[0].inputs,
    )


def execute_gate(
    project: Project,
    decision: Decision,
    *,
    logs_dir: Path,
    taken: set[str],
    say,
    events: bool,
    canary: bool,
    sink=None,
    cache_dir: Path | None = None,
    root: Path | None = None,
    use_cache: bool = True,
    run_clock: float = 0.0,
    label: str = "",
    observed: dict[str, tuple[str, ...]] | None = None,
    history_dir: Path | None = None,
    adaptive: bool = False,
    cancel: Event | None = None,
    gate_stdin: int | None = None,
    cache_full: bool = False,
    cache_source: str = "local",
) -> Result:
    """Guard, run, and classify one gate. Pure in its inputs, so the sequential
    and parallel drivers share one implementation.

    A second copy of this logic for the concurrent path is how the two diverge
    — the guarded-env step, the process-group kill, or the timeout would be
    fixed in one and not the other.

    `label` disambiguates the log filename. `--repeat` runs one gate several
    times, and without it every repetition but the last overwrites the same log
    — which destroys exactly the evidence the repetition exists to produce: the
    output of the run that behaved differently.
    """
    gate = decision.gate
    # The declared inputs' content digest, computed once. Recorded on every
    # result so history can answer a question no single run can: did two gates
    # that claim the same jurisdiction ever look at the same change?
    inputs = cache.fingerprint(root, gate) if root is not None else ""
    # The observed read set, when one was recorded by `--observe`. Consulted
    # only by a gate that opted in with `cache_on_observed`; every other gate
    # keys on its declaration, unchanged.
    reads = (observed or {}).get(gate.name, ())

    # The effective environment, built and guarded in one step. Built before
    # the cache is consulted because the key covers it: `gate.env` alone is not
    # enough — a project that moves its `[env] DATABASE_URL` from `devdb` to
    # `otherdb` changes what this gate verified without touching the gate, and
    # a key blind to that serves a PASS from the old database for a tree nobody
    # tested against the new one.
    #
    # The guard runs before anything executes *and before the cache is
    # consulted*. A refusal is a FAIL. It runs on the gate's *effective* env: a
    # gate that overrides a DSN is exactly the case the guard exists for, and
    # checking only the project defaults would let a per-gate override reach
    # production. Before the cache because the two are ordered by what they
    # protect: a cached PASS is a claim about a previous tree, and a run whose
    # guard refuses must not be able to report one — checking the cache first
    # answered a config change that made the guard refuse with a cached green.
    #
    # `gate_environment` builds the env *and* guards it, because the two were
    # separate steps a caller had to remember and three callers did not.
    try:
        gate_env = gate_environment(project, gate)
    except GuardedRefusal as exc:
        say(f"  FAIL  {gate.name}: {exc}")
        _emit(events, {"event": "fail", "gate": gate.name, "detail": str(exc)}, sink=sink)
        return Result(gate.name, "FAIL", 0.0, detail=str(exc), inputs=inputs)

    # Cross-repository premises, before the cache for the same reason the guard
    # is: this run's *configuration* asserts something about another tree, and a
    # cached PASS is a claim about a previous one. A requirement that has since
    # become false — the other repository moved, its run aged out, its gate
    # started failing — must not be answered with a green from when it held.
    #
    # A FAIL, not a SKIP. `needs` is a skip because the machine cannot ask the
    # question; this is the question answered "no". The gate *could* run here,
    # and its verdict would describe a tree whose premise is unverified, which
    # is evidence that looks like more than it is.
    resolved: list[dict] = []
    if gate.requires:
        found = requires.check(gate.requires, root=root)
        resolved = requires.as_dict(found)
        missing = requires.unmet(found)
        if missing:
            detail = "; ".join(e.detail for e in missing)
            say(f"  FAIL  {gate.name}: unmet requirement — {detail}")
            _emit(
                events,
                {
                    "event": "fail",
                    "gate": gate.name,
                    "detail": detail,
                    "requires": resolved,
                },
                sink=sink,
            )
            return Result(
                gate.name,
                "FAIL",
                0.0,
                detail=detail,
                inputs=inputs,
                requirements=resolved,
            )

    # A cache hit is checked after the guard, never before: the guard is a
    # property of this run's configuration, and a refusal must not be answered
    # with a result produced under a configuration that did not refuse.
    # The sandbox plan is deliberately *not* hoisted above this — a plan is
    # recomputed on every execution anyway, and hoisting it would run the
    # platform probe on a gate that is about to be served from the cache.
    # A shared store spans projects, so the project identity is part of the
    # key there. The local store is already one project's, and its keys stay
    # byte-identical to before this existed.
    cache_scope = project.project if cache_full else ""
    if use_cache and not canary and cache_dir is not None and root is not None:
        hit = cache.lookup(
            cache_dir, root, gate, reads, gate_env, full=cache_full, scope=cache_scope
        )
        if hit is not None:
            say(f"  CACHED {gate.name} — unchanged inputs, {hit.status} in a previous run")
            _emit(
                events,
                {"event": "cached", "gate": gate.name, "status": hit.status, "from": hit.when},
                sink=sink,
            )
            return Result(
                gate.name,
                "CACHED",
                hit.seconds,
                detail=f"cached {hit.status} from an earlier run on identical inputs",
                cached_from=hit.when,
                start_offset=0.0,
                inputs=inputs,
                cache_source=cache_source,
            )

    with _log_lock:
        name = _log_name(f"{gate.name}{label}", taken)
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
    # The bound and its provenance, captured at the one point that decides it,
    # so the manifest can answer "why did this gate run under that bound"
    # without re-deriving the decision from history after the fact.
    timeout_source = "declared" if gate.timeout is not None else "default"
    if adaptive and gate.timeout is None and history_dir is not None:
        from .history import timeout_for

        timeout, origin = timeout_for(history_dir, gate, DEFAULT_TIMEOUT)
        timeout_source = origin
        if origin != "default":
            say(f"        timeout {timeout:g}s — {origin}")
    say(f"  RUN   {gate.name} — {gate.proves or gate.run}")
    _emit(
        events,
        {"event": "start", "gate": gate.name, "command": command, "timeout": timeout},
        sink=sink,
    )
    started = time.monotonic()
    offset = started - run_clock if run_clock else 0.0
    attempts = 0
    first_failure = ""
    while True:
        attempts += 1
        returncode, timed_out, cancelled = _attempt(
            command, gate_env, project, log, timeout, cancel, gate_stdin
        )
        if returncode == 0 or attempts > gate.retries:
            break
        # A code outside the declared alphabet is not a flake. A config error is
        # deterministic, so retrying it buys two more identical failures and the
        # same log, and the retry loop's whole purpose is the gate that failed
        # for a reason that will not repeat.
        if gate.exits and returncode not in gate.exits:
            break
        # The retry is what makes a flaky suite survivable; the FLAKY status
        # below is what stops the retry from hiding it.
        first_failure = "timeout" if timed_out else f"exit {returncode}"
        say(f"  RETRY {gate.name} — attempt {attempts} failed ({first_failure})")
        _emit(
            events,
            {"event": "retry", "gate": gate.name, "attempt": attempts, "detail": first_failure},
            sink=sink,
        )
    elapsed = time.monotonic() - started
    if cancelled:
        # The operator stopped this gate from a live view. It did not finish, so
        # nothing can be said about the tree from its output — and that is the
        # finding. Reported as FAIL, because a gate that did not complete is not
        # a verification and folding it into PASS would let a cancelled run read
        # as a green one; `cancelled` is carried separately so the summary can
        # say *why*, and so nobody goes hunting for a defect that is not there.
        # No retry: the operator asked it to stop, and restarting it would be the
        # runner overruling the person watching.
        say(f"  CANCEL {gate.name} — stopped after {elapsed:.1f}s")
        _emit(
            events,
            {
                "event": "cancelled",
                "gate": gate.name,
                "seconds": round(elapsed, 3),
                "tail": redact_log(_tail(log)),
            },
            sink=sink,
        )
        return Result(
            gate.name,
            "FAIL",
            elapsed,
            log=log,
            attempts=attempts,
            detail="cancelled by the operator",
            start_offset=offset,
            inputs=inputs,
            requirements=resolved,
            cancelled=True,
            timeout_source=timeout_source,
            timeout_seconds=timeout,
        )
    if attempts > 1 and returncode == 0:
        say(f"  FLAKY {gate.name} (passed on attempt {attempts}, {elapsed:.1f}s)")
        _emit(events, {"event": "flaky", "gate": gate.name, "attempts": attempts}, sink=sink)
        if cache_dir is not None and root is not None:
            # Recorded as FLAKY, not PASS, so `cache.store` refuses it. The
            # status was `"PASS"` with a detail that said otherwise, and the
            # detail is never read back: the next run on the identical tree
            # served a cached green for a gate whose own result this run
            # counted as a failure. `Result.exit_code` treats FLAKY as failing
            # deliberately; storing it as a pass undid that on the next run, and
            # the tree had not changed — so the second run was *cleaner* than
            # the first for no reason but repetition.
            cache.store(
                cache_dir,
                root,
                gate,
                cache.Entry(
                    "",
                    gate.name,
                    "FLAKY",
                    f"flaky (passed on attempt {attempts})",
                    elapsed,
                    _utcnow(),
                ),
                reads,
                gate_env,
                full=cache_full,
                scope=cache_scope,
            )
        return Result(
            gate.name,
            "FLAKY",
            elapsed,
            log=log,
            attempts=attempts,
            detail=f"failed ({first_failure}) then passed on attempt {attempts}",
            start_offset=offset,
            inputs=inputs,
            requirements=resolved,
            timeout_source=timeout_source,
            timeout_seconds=timeout,
        )
    if timed_out:
        excused = _quarantine(gate)
        say(
            f"  QUARANTINED {gate.name} (timeout after {timeout:.0f}s, excused until {excused})"
            if excused
            else f"  FAIL  {gate.name} (timeout after {timeout:.0f}s)"
        )
        say(f"        log: {log}")
        _emit(
            events,
            {
                "event": "fail",
                "gate": gate.name,
                "seconds": elapsed,
                "timed_out": True,
                "quarantined_until": excused,
                "tail": redact_log(_tail(log)),
            },
            sink=sink,
        )
        return Result(
            gate.name,
            "FAIL",
            elapsed,
            log=log,
            attempts=attempts,
            detail=f"timeout after {timeout:.0f}s",
            timed_out=True,
            start_offset=offset,
            quarantined_until=excused,
            inputs=inputs,
            requirements=resolved,
            timeout_source=timeout_source,
            timeout_seconds=timeout,
        )
    if returncode == 0:
        say(f"  PASS  {gate.name} ({elapsed:.1f}s)")
        _emit(events, {"event": "pass", "gate": gate.name, "seconds": round(elapsed, 3)}, sink=sink)
        if cache_dir is not None and root is not None:
            cache.store(
                cache_dir,
                root,
                gate,
                cache.Entry("", gate.name, "PASS", "", elapsed, _utcnow()),
                reads,
                gate_env,
                full=cache_full,
                scope=cache_scope,
            )
        return Result(
            gate.name,
            "PASS",
            elapsed,
            log=log,
            attempts=attempts,
            start_offset=offset,
            inputs=inputs,
            requirements=resolved,
            timeout_source=timeout_source,
            timeout_seconds=timeout,
        )

    # A breach is a fact about the gate's behaviour, not about the tree, and it
    # is not deferrable. The whole reason to declare an exit alphabet is that a
    # tool which starts exiting 2 must stop reading as a pass; a quarantine that
    # excused the breach would restore exactly that reading, one date at a time.
    breach = bool(gate.exits) and returncode not in gate.exits
    excused = "" if breach else _quarantine(gate)
    # The status stays FAIL — the gate did fail, and a report that says otherwise
    # is the skip-reported-as-pass failure with a date on it. What the quarantine
    # changes is the exit code and the attention it demands.
    if breach:
        # Named as a contract breach rather than as an ordinary failure, because
        # the two send the operator to different places. `exit 2` on a gate that
        # declared `[0, 1]` is a config problem the gate hit, not a defect in the
        # tree — and reading it as "the tree is broken" is how a tool that starts
        # exiting 2 gets triaged as a code failure for a week.
        say(
            f"  FAIL  {gate.name} (exit {returncode}, outside the declared "
            f"exits {list(gate.exits)}, {elapsed:.1f}s)"
        )
    elif excused:
        say(f"  QUARANTINED {gate.name} (exit {returncode}, excused until {excused})")
    else:
        say(f"  FAIL  {gate.name} (exit {returncode}, {elapsed:.1f}s)")
    say(f"        log: {log}")
    tail = redact_log(_tail(log))
    if tail:
        say("        " + "\n        ".join(tail.splitlines()))
    _emit(
        events,
        {
            "event": "fail",
            "gate": gate.name,
            "seconds": round(elapsed, 3),
            "exit": returncode,
            "quarantined_until": excused,
            "contract_breach": breach,
            "tail": tail,
        },
        sink=sink,
    )
    return Result(
        gate.name,
        "FAIL",
        elapsed,
        log=log,
        attempts=attempts,
        detail=(
            f"exit {returncode} outside declared exits {list(gate.exits)}"
            if breach
            else f"exit {returncode}"
        ),
        start_offset=offset,
        quarantined_until=excused,
        contract_breach=breach,
        timeout_source=timeout_source,
        timeout_seconds=timeout,
        inputs=inputs,
        requirements=resolved,
    )


def _attempt(
    command: str,
    gate_env: dict[str, str],
    project: Project,
    log: Path,
    timeout: float,
    cancel: Event | None = None,
    gate_stdin: int | None = None,
) -> tuple[int, bool, bool]:
    """Run the command once. Returns `(returncode, timed_out, cancelled)`.

    Extracted so the retry loop above reads as policy rather than as process
    management, and so the timeout/process-group-kill pair exists in exactly one
    place. A second copy of it is how one path gets the kill and the other keeps
    the grandchild.

    `cancel` is an operator's stop, from a live view. It gets the same
    process-group kill as a timeout and for the same reason: gates run through
    `shell=True`, so killing the direct child leaves the real work running
    against whatever the gate was using. The two are reported apart — a timeout
    is the gate overrunning its own bound, a cancel is a person deciding to stop
    — because the operator's next move differs.

    `gate_stdin` is where the gate's standard input comes from. `None` inherits,
    which is what every non-interactive run does. An interactive view passes
    `subprocess.DEVNULL`, because that view is itself reading keystrokes from the
    terminal: measured on this platform, a gate whose stdin is the terminal's
    tty blocks in `read` until something kills it, and with a view reading the
    same descriptor the two race for the operator's keys.
    """
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=project.source.parent if project.source else None,
            stdin=gate_stdin,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=gate_env,
            # Its own session, so a timeout can signal the whole tree the gate
            # spawned rather than just the shell.
            start_new_session=True,
        )
        cancelled = False
        try:
            if cancel is None:
                returncode = proc.wait(timeout=timeout)
            else:
                returncode = _wait_cancellable(proc, timeout, cancel)
                cancelled = cancel.is_set()
            timed_out = False
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.wait()
            returncode, timed_out = -9, True
        if cancelled:
            # Killed before it finished, so its return code is whatever the
            # signal produced — -9 — and reporting that as the gate's own exit
            # would send the operator looking for a crash that did not happen.
            _kill_group(proc)
            proc.wait()
            returncode = -9
    return returncode, timed_out, cancelled


#: How often a cancellable wait re-checks the operator's stop. Short enough that
#: the view responds while the operator is still looking at it, long enough that
#: the check is not itself the load.
CANCEL_POLL = 0.1


def _wait_cancellable(proc: subprocess.Popen, timeout: float, cancel: Event) -> int:
    """Wait for a gate, returning early when the operator stops the run.

    `Popen.wait` cannot be interrupted by an event, so this polls. The deadline
    is honoured from the same start instant, so a cancelled-capable wait does
    not extend the gate's own timeout — the bound the gate declared still means
    what it meant.
    """
    deadline = time.monotonic() + timeout
    while True:
        if cancel.is_set():
            return -9
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            return proc.wait(timeout=min(CANCEL_POLL, remaining))
        except subprocess.TimeoutExpired:
            continue


def _utcnow() -> str:
    from datetime import datetime

    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_run_id(root: Path | None) -> str:
    """`<utc-stamp>-<tree-hash>`, so two runs never share a directory.

    The tree hash — not the commit — is the identity of what was verified: a
    run on a dirty tree verified something no commit describes.
    """
    from datetime import datetime

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{tree_hash(root)}"


def prepare_run_dir(run_dir: Path) -> None:
    """Create a run directory and make it safe to hold gate output.

    Shared with `falsify.py`, which writes the same two things into the same
    directory — a scratch log and the falsification ledger. Two writers to one
    directory that each set up their own ignore rule and their own permissions
    is how the second one ends up without them: `--falsify` created
    `.ci-runs/falsify/` with `mkdir` alone, so its scratch log was neither
    ignored nor owner-only, and it holds exactly the gate output the rule is
    about.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    # Gate logs hold whatever the gate printed, which for a failing suite can
    # include credential material. The run dir is the tool's own, so it states
    # its own ignore rule rather than relying on every project's `.gitignore`.
    ignore = run_dir / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    _harden(run_dir)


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


def commit_hash(root: Path | None) -> str:
    """The full HEAD commit, or `""` outside a repository or before the first.

    Recorded beside `tree_hash` rather than folded into it. The tree digest is
    the identity that matters to a *run* — it folds in uncommitted edits, so a
    run on a dirty tree verifies something no commit describes — but a
    cross-repository requirement (`requires.py`) pins a *commit*, and a digest
    that mixes the commit with the working-tree status cannot be matched by one.
    The two answer different questions and both are needed: `tree_hash` for
    "which bytes did this run see", `commit_hash` for "which commit was this".
    """
    if root is None:
        return ""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return head.stdout.strip() if head.returncode == 0 else ""


def tree_hash(root: Path | None) -> str:
    """A digest of the tracked working tree, or `nogit` when it cannot be read.

    **Both commands must succeed.** The digest is `sha256(HEAD + porcelain)`, and
    a `git status` that *failed* has empty stdout — so hashing it produces the
    digest of a clean tree at that HEAD, byte for byte. A repository whose index
    is unreadable (a stale `index.lock`, a bad permission, a corrupt index) then
    reports a *dirty* tree as clean, and every reader of this value treats the
    two as the same tree: `attest` emits a statement naming a tree that does not
    exist, and `replay` accepts a manifest recorded on a different tree as a
    replay of the one checked out now.

    The failure is silent because the output is a plausible hex string — nothing
    downstream can tell it from a real digest, which is why the check has to be
    here. `nogit` is the module's existing word for "no digest", and both
    readers already refuse it: `attest` raises, `replay` notes that the tree
    cannot be checked. Refusing to name a tree is recoverable; naming the wrong
    one is not.
    """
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
    # `status.returncode` too, not only `head`'s. Checking one of two commands
    # whose outputs are both hashed is the "one of the two spellings" defect:
    # the guard covers the command whose failure is loud and misses the one
    # whose failure is an empty string that hashes like a clean tree.
    if head.returncode != 0 or status.returncode != 0:
        return "nogit"
    digest = hashlib.sha256()
    digest.update(head.stdout.strip().encode())
    digest.update(status.stdout.encode())
    return digest.hexdigest()[:8]


def _emit(enabled: bool, event: dict, sink=None) -> None:
    """One JSON object per line, for a watcher.

    The stdout is already line-buffered (`cli.py`), which was added so a
    redirected run reports progress; this makes the output worth consuming by
    something other than a human.

    `sink` receives the same dict, for a live view that renders it rather than
    printing it. It is called even when `enabled` is false, because the two are
    different consumers: `--events` writes a machine-readable stream to stdout,
    while the view draws on stderr, and a run may want either, both, or neither.
    """
    if enabled:
        print(json.dumps(event, sort_keys=True), flush=True)
    if sink is not None:
        sink(event)


def write_manifest(
    run: Run,
    project: Project,
    config: Path,
    *,
    expires_after_days: int | None = None,
) -> Path | None:
    """Record what produced this run's verdict, beside its logs.

    "Which code produced this green" is unanswerable without it — and the
    identity that matters is the tree, not the commit, because a run on a dirty
    tree verified something no commit describes.

    `expires_after_days` records the date after which this manifest's claims
    must not be reused. It is the producer's own bound, checked by consumers
    (a cross-repo requirement refuses expired evidence), because a claim about
    a tree is only as good as how recently anyone looked.
    """
    if not run.run_dir:
        return None
    from datetime import UTC, datetime, timedelta

    expires = ""
    if expires_after_days is not None:
        expires = (datetime.now(UTC) + timedelta(days=expires_after_days)).date().isoformat()
    manifest = {
        **run.as_dict(project.project, str(config)),
        "tree": tree_hash(project.source.parent if project.source else None),
        # The commit, beside the tree rather than instead of it. A requirement
        # in another repository pins a commit, and the tree digest folds in the
        # working-tree status, so a dirty run and a clean one at the same commit
        # have different trees. Both are recorded; they answer different
        # questions and a reader needs to know which one it is comparing.
        "commit": commit_hash(project.source.parent if project.source else None),
        "config_sha256": _file_digest(config),
        "env": {k: _redact_env(k, v) for k, v in sorted(project.env.items())},
        # Additive and defaulted: old manifests lack it, and a reader treats
        # absence as "no declared expiry" rather than as expired.
        "expires": expires,
    }
    path = run.run_dir / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _observed_digest(reads: tuple[str, ...]) -> str:
    """sha256 of the sorted observed read paths, or `""` when there are none.

    The digest records *which* paths keyed the result, not what they contained
    (the key covers the contents); a manifest that says "keyed on 3 observed
    reads" can be checked against a trace without re-reading the tree.
    """
    if not reads:
        return ""
    joined = "\n".join(sorted(set(reads)))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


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
    unexcused = [r for r in run.failed if not r.quarantined_until]
    line = f"  {len(run.passed)} passed, {len(unexcused)} failed, {len(run.skipped)} skipped"
    if run.quarantined:
        line += f", {len(run.quarantined)} quarantined"
    if run.cached:
        line += f", {len(run.cached)} cached"
    if run.flaky:
        line += f", {len(run.flaky)} flaky"
    if run.unstable:
        line += f", {len(run.unstable)} unstable"
    print(line)
    if run.cached:
        # Named individually, because "3 cached" is a number and the operator
        # needs to know *which* three did not actually run.
        print("  CACHED (not verified in this run — unchanged inputs since an earlier run):")
        for result in run.cached:
            print(f"    - {result.name}: {result.detail}")
    if run.flaky:
        print("  FLAKY (failed first, passed on retry — not a clean pass):")
        for result in run.flaky:
            print(f"    - {result.name}: {result.detail}")
    if run.unstable:
        print("  UNSTABLE (--repeat: the gate disagreed with itself — not a pass):")
        for result in run.unstable:
            print(f"    - {result.name}: {result.detail}")
    if run.quarantined:
        print("  QUARANTINED (failed, excused until the date shown — fix or it fails again):")
        for result in run.quarantined:
            print(f"    - {result.name} ({result.detail}) until {result.quarantined_until}")
    if unexcused:
        print("  FAILED:")
        for result in run.failed:
            if result.quarantined_until:
                continue
            if result.contract_breach:
                # Its own line, not a `[NEW]`/`[KNOWN]` label: the gate did not
                # disagree with the tree, it returned a code it said it never
                # would, and the history's failure classifier would compare it
                # against earlier tree-failures it has nothing in common with.
                print(
                    f"    - {result.name} ({result.detail})"
                    "  [CONTRACT — the gate returned a code outside its declared `exits`]"
                )
                continue
            if result.cancelled:
                # Same reasoning as the breach above: nothing was learned about
                # the tree, so a `[NEW]`/`[KNOWN]` label would be the history
                # classifier comparing this against failures it did not observe.
                print(
                    f"    - {result.name} ({result.detail})"
                    "  [CANCELLED — stopped from the live view, so nothing was verified]"
                )
                continue
            label = _classify(history_dir, run, result)
            timeout_note = ""
            if result.timed_out and result.timeout_seconds:
                src = result.timeout_source or "default"
                timeout_note = f" [timeout={result.timeout_seconds:g}s ({src})]"
            print(f"    - {result.name} ({result.detail}){timeout_note}{label}")
    if run.skipped:
        print("  SKIPPED (not counted as passes):")
        for result in run.skipped:
            print(f"    - {result.name}: {result.reason}")
    # Timing, when the run was parallel enough for it to mean something. A
    # sequential run's critical path is just its sum, which the pass line
    # already implies.
    if run.finished and run.started:
        from .critical import analyze, render

        report = analyze(run.results, run.wall_seconds())
        timing = render(report)
        if timing:
            print(timing)
    if history_dir is not None and gates:
        _report_unproven(history_dir, gates)
        _warn_slow(history_dir, run, gates)
    print("=" * 60)


def _classify(history_dir: Path | None, run: Run, result: Result) -> str:
    if history_dir is None:
        return ""
    from .history import failure_text, seen_before

    detail = failure_text(result.detail, result.log)
    if seen_before(history_dir, result.name, detail, exclude_run=run.run_id):
        return "  [KNOWN — same failure as an earlier run]"
    return "  [NEW — not seen in this history]"


def _warn_slow(history_dir: Path, run: Run, gates: tuple = ()) -> None:
    """Gates on this run that are far slower than their own history.

    Reported *after* the run rather than used to abort it. A timeout derived
    from a p95 fires on ordinary variance the first time the machine is busy,
    and a timeout that fires wrongly is a timeout that gets disabled — which
    costs the bound entirely. A warning costs nothing when it is wrong.
    """
    from .history import slow_gates

    slow = slow_gates(history_dir)
    if slow:
        print(f"  SLOWER THAN USUAL ({len(slow)}):")
        for name, stats in sorted(slow.items()):
            print(
                f"    - {name}: {stats['latest']:.1f}s vs p95 {stats['p95']:.1f}s "
                f"({stats['factor']:.1f}x)"
            )

    # F46, the predictive half: what the current numbers imply for the next run
    # against a declared bound. A gate already at 90% of its timeout is one
    # about to start failing for a reason unrelated to the change under test.
    by_name = {g.name: g for g in gates}
    for result in run.results:
        gate = by_name.get(result.name)
        if gate is None or gate.timeout is None or not result.seconds or result.timed_out:
            continue
        used = result.seconds / gate.timeout
        if used > SLOW_FRACTION:
            # One decimal on the bound: `:.0f` renders a 0.6s timeout as "1s",
            # which misstates the very number the operator is being asked to
            # change.
            print(
                f"    ! {result.name} used {used * 100:.0f}% of its "
                f"{gate.timeout:g}s timeout — raise it or speed the gate up"
            )


def _report_unproven(history_dir: Path, gates: tuple) -> None:
    from .ledger import unproven

    stale = unproven(gates, history_dir)
    if stale:
        shown = ", ".join(stale[:5]) + ("..." if len(stale) > 5 else "")
        print(f"  UNPROVEN ({len(stale)}): {shown}")
        print("    These gates have never been shown to fail. `llocal-ci --falsify`.")
