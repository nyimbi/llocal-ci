"""What a gate actually read, as opposed to what it declared it reads.

`touches` is a guess the operator writes by hand, and it is the input to two
other features: the cache is keyed on the content of the declared globs, and
`--coverage` infers blind spots from two gates whose declared inputs never move
together. Both are only as good as the declaration, and a declaration is a
statement of intent written before anyone watched the gate run. A gate that
declares `touches = ["src/**"]` and also reads `alembic.ini` is cached across a
change to `alembic.ini`, and the miss is silent — the run reports `CACHED`, and
`CACHED` is honest about being a claim about an earlier tree, but the operator
believes it means the same tree's inputs.

Observing the opens is the difference between a checker and a guess. This module
does it in two ways, and says which one produced the answer, because they are
not equally good:

**`strace`/`dtruss` — a real trace.** Every `open`/`openat` the gate and its
children make. Needs `ptrace` on Linux or root/`dtrace` privileges on macOS. On
this machine neither is available unprivileged: `fs_usage` refuses with "'fs_usage'
must be run as root", `dtruss` with "DTrace requires additional privileges", and
`sudo` wants a password. So the tracer is *offered* and its output *parsed*, and
a machine where it cannot run reports that rather than reporting an empty set.

**A directory snapshot — unprivileged, and weaker.** The mtimes and sizes of
every file under the repository, before and after. Anything whose stamp moved
was written, and anything read is *not* detected. That asymmetry is the point:
it answers "what did this gate change" and cannot answer "what did it read".
Reporting it as the read set would be a confident wrong answer, so the two are
kept in separate fields and the report names which was observed.

**Why the weak one is still worth having.** A gate that writes outside its
declared inputs is a defect regardless of what it reads — it means two runs of
the same tree are not the same run, and the second one is contaminated by the
first. `writes` catches that, unprivileged, on every platform, today.

**The declared set is never replaced by the observed one.** A gate that reads a
file only on the branch where a test fails will not have read it on a green run,
and a cache keyed on the observed set would then serve a green result for the
tree that fails. The observation is *reported* — as a discrepancy against the
declaration — and only `--cache-on-observed` makes it the key, per gate, by
declaration. The default stays the declaration, because the declaration is a
superset by intent and a superset is the safe direction for a cache.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

#: How the inputs were observed. Named, because the report must say which.
DECLARED = "declared"
TRACED = "traced"
SNAPSHOT = "snapshot"
NONE = "none"

#: Directories never worth walking. A venv is 30,000 files of other people's
#: code, and a snapshot that includes it takes longer than the gate it is
#: timing. `.ci-runs` is here for correctness rather than speed: the run dir is
#: written *while* the gate runs, so walking it makes every gate look like it
#: wrote its own log. `attribute.py` keeps a narrower set of its own
#: (`_SKIPPED`) because it copies a tree rather than walking one. A comment here
#: once claimed `discover.py` and the coverage check shared this set — neither
#: defines any skip set, so the claim named code that does not exist.
_SKIP = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".ci-runs",
        "dist",
        "build",
        ".next",
        ".turbo",
        "target",
        ".tox",
        "site-packages",
    }
)

#: Trace tools, in the order they are tried, and the arguments that make each
#: follow children and emit one line per syscall. A tool that is present but
#: unprivileged is detected at run time from its own output, not assumed.
_TRACERS = (
    ("strace", ["-f", "-e", "trace=open,openat,creat", "-o", "{out}"]),
    ("dtruss", ["-f", "-t", "open,open_nocancel,creat", "-o", "{out}"]),
)

#: An absolute path in a trace line, from either tool's format. `strace` writes
#: `openat(AT_FDCWD, "/x/y", O_RDONLY) = 3` and `dtruss` writes
#: `open("/x/y\0", 0x0, 0x1B6) = 3`. One pattern covers both: a quoted absolute
#: path, stopping at the closing quote.
_PATH = re.compile(r'"(/[^"]*)"')

#: Flags that mean the file was opened for writing, in either tool's output.
_WRITE_FLAGS = re.compile(r"O_WRONLY|O_RDWR|O_CREAT|O_APPEND|O_TRUNC|\b0x[0-9A-Fa-f]*[123]\b")

#: Failures in a trace are not reads. `openat(...) = -1 ENOENT` is a gate
#: probing for a file that is not there, and counting it as an input means a
#: gate's input set grows with every optional path it looks for.
_FAILED = re.compile(r"=\s*-1\b")


class ObserveError(Exception):
    """The observation cannot be made, with the reason named.

    `ran` records whether the command was executed before the failure, and it
    decides whether the caller may run it again.

    The two branches are told apart by the tracer's *output file*, which is what
    was measured rather than reasoned about: `dtruss` without the DTrace
    entitlement prints "DTrace requires additional privileges", exits 1, and
    creates no output file — and it never execs the command. So no file means
    the command did not run, and the snapshot fallback must run it. A file that
    exists but is empty means the tracer got far enough to create its output,
    so the command ran, and running it again would execute a gate twice — which
    for a gate that writes to a database is a different observation of a
    different world.
    """

    def __init__(self, reason: str, *, ran: bool = False) -> None:
        super().__init__(reason)
        self.ran = ran


@dataclass(frozen=True)
class Snapshot:
    """Every file's stamp under a root, keyed by repo-relative path.

    Not *tracked* files: `_walk` skips `_SKIP` by directory name and never asks
    git, so an untracked or ignored tree that is not in that set is walked too.
    The docstring said "tracked" and the code never checked, which is a claim a
    reader would rely on and a snapshot does not honour.
    """

    root: Path
    stamps: dict[str, tuple[int, int]]

    @classmethod
    def take(cls, root: Path) -> Snapshot:
        stamps: dict[str, tuple[int, int]] = {}
        for path in _walk(root):
            try:
                info = path.stat()
            except OSError:
                continue  # a file that vanished mid-walk is not an input
            stamps[_relative(path, root)] = (info.st_mtime_ns, info.st_size)
        return cls(root=root, stamps=stamps)

    def changed(self, after: Snapshot) -> list[str]:
        """Paths whose content or stamp moved, plus anything created or removed."""
        out = []
        for name, stamp in self.stamps.items():
            other = after.stamps.get(name)
            if other is None:
                out.append(name)
            elif other != stamp:
                out.append(name)
        for name in after.stamps:
            if name not in self.stamps:
                out.append(name)
        return sorted(set(out))


@dataclass(frozen=True)
class Observation:
    """What was seen of one gate's file access."""

    gate: str
    method: str = NONE
    #: Paths the gate opened for reading. Empty under `snapshot`, which cannot
    #: see reads at all — and the report says which method produced this.
    reads: tuple[str, ...] = ()
    #: Paths created or modified. Available under both methods.
    writes: tuple[str, ...] = ()
    #: Why there is no trace, when there is not one.
    why: str = ""
    #: What the gate declared, for the discrepancy check.
    declared: tuple[str, ...] = ()

    def observed(self) -> tuple[str, ...]:
        """Everything this observation is evidence about."""
        return tuple(sorted(set(self.reads) | set(self.writes)))

    def can_see_reads(self) -> bool:
        return self.method == TRACED


@dataclass
class Discrepancy:
    """One difference between what a gate declared and what it was seen to do."""

    gate: str
    #: `undeclared-read`, `undeclared-write`, or `declared-but-unread`.
    kind: str
    path: str
    note: str = ""

    def line(self) -> str:
        return (
            f"  {self.kind:20} {self.gate:24} {self.path}{' — ' + self.note if self.note else ''}"
        )


def _ignored(root: Path) -> frozenset[str]:
    """Top-level names git ignores under `root`, or an empty set.

    A snapshot that walks an ignored tree attributes whatever else is writing
    there to the gate that happened to be running. Measured: a `--observe` run
    reported `undeclared-write … .zvec-grep/locks/daemon.json` against the
    `tests` gate, and that file is a code-search daemon's lock — 95 of the 183
    paths walked were that daemon's index, none of it this repo's source.

    Empty on any failure, and empty is the safe direction: it means "walk
    everything `_SKIP` allows", which reports more rather than fewer writes. A
    walker that pruned more than it should would be a snapshot that sees less
    than it claims, which is the defect this function exists to remove.
    """
    proc = subprocess.run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return frozenset()
    return frozenset(line.strip().rstrip("/") for line in proc.stdout.splitlines() if line.strip())


def _walk(root: Path):
    ignored = _ignored(root)
    for base, dirs, files in os.walk(root):
        here = Path(base)
        keep = []
        for d in dirs:
            if d in _SKIP:
                continue
            # Compared as a repo-relative path, not as a bare name. `ls-files`
            # reports `a/b/` for a nested ignored directory, so a name-only
            # check prunes the top level and walks straight into every nested
            # one — the same "one of two spellings" miss the selector had.
            try:
                rel = str((here / d).relative_to(root))
            except ValueError:
                rel = d
            if rel not in ignored:
                keep.append(d)
        dirs[:] = keep
        for name in files:
            yield here / name


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return str(path)


def tracer() -> tuple[str, list[str]] | None:
    """The first available trace tool, or None.

    Availability is `which`, not a capability probe: whether the tool can
    actually attach is discovered from its own output when it runs, because a
    probe that runs the tracer twice costs twice as much as finding out once.
    """
    for name, args in _TRACERS:
        if shutil.which(name):
            return name, args
    return None


def parse_trace(text: str, root: Path) -> tuple[list[str], list[str]]:
    """Reads and writes out of a trace's output, as repo-relative paths.

    Three exclusions, each a way the naive parse reports a read that did not
    happen: a failed open (`= -1`), a path outside the repository, and the
    trace file itself, which the tracer opens and writes and which would then
    appear as an input of every gate ever traced.
    """
    reads: set[str] = set()
    writes: set[str] = set()
    base = root.resolve()
    for line in text.splitlines():
        if _FAILED.search(line):
            continue
        found = _PATH.search(line)
        if not found:
            continue
        raw = found.group(1).replace("\\0", "")
        path = Path(raw)
        if not path.is_absolute():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved == base or base not in resolved.parents:
            continue
        name = str(resolved.relative_to(base))
        if name.startswith(".ci-runs"):
            continue
        # A write flag anywhere on the line. `strace` puts them in the argument
        # list, `dtruss` as the second positional; one regex covers both, and a
        # false positive here costs a spurious discrepancy rather than a silent
        # miss.
        (writes if _WRITE_FLAGS.search(line) else reads).add(name)
    return sorted(reads), sorted(writes)


def traced(
    command: str,
    root: Path,
    *,
    timeout: float,
    gate: str = "",
    env: dict[str, str] | None = None,
) -> Observation:
    """Run `command` under a tracer and report what it opened.

    A tracer that cannot attach is a refusal naming the reason, never an empty
    read set: "the gate read nothing" and "we could not watch it" are different
    findings, and only one of them is about the gate.

    The command is a *string*, run through `sh -c`, because that is how the
    runner executes a gate — a gate's `run` may use `cd`, `&&` or a pipe. A
    tracer handed an argv list would execute a different thing than the runner
    does, and the observation would be of a command nobody wrote.
    """
    # `env` is the environment an ordinary run would give the gate. `None` is
    # the old behaviour — inherit the operator's whole environment — and it is
    # wrong for the same reason the runner filters: `--observe` is the command
    # an operator runs to *audit* what a gate can reach, so handing the gate
    # more than the run does makes the audit describe a command nobody runs. It
    # used to leak every exported credential, including the DSNs the guard
    # exists to inspect.
    chosen = tracer()
    if chosen is None:
        raise ObserveError(
            "no tracer on this machine. `strace` (Linux) or `dtruss` (macOS) is "
            "needed to observe reads; without one, only writes can be seen, and "
            "`observe_snapshot` is the fallback."
        )
    name, template = chosen
    trace_path = root / ".ci-runs" / "trace.out"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        name,
        *[a.format(out=str(trace_path)) for a in template],
        "/bin/sh",
        "-c",
        command,
    ]
    try:
        subprocess.run(
            argv,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise ObserveError(
            f"the traced command did not finish within {timeout:.0f}s", ran=True
        ) from None
    except OSError as exc:
        raise ObserveError(f"cannot run {name}: {exc}") from exc
    try:
        text = trace_path.read_text(errors="replace")
    except OSError as exc:
        # No trace file means the tracer never got as far as exec'ing the
        # command. Measured, not assumed: `dtruss` without the DTrace
        # entitlement prints "DTrace requires additional privileges" and exits
        # 1 having created nothing and run nothing. So `ran=False` — the
        # caller must run the command itself to have anything to observe.
        # Saying `ran=True` here would report an empty write set for a gate
        # nobody watched, which is the answer this module exists to refuse.
        raise ObserveError(
            f"{name} wrote no trace to {trace_path}: {exc}. It failed before "
            "running the command, so nothing was observed about it.",
            ran=False,
        ) from exc
    finally:
        trace_path.unlink(missing_ok=True)
    if not text.strip():
        # The file exists, so the tracer started and launched the command; it
        # then recorded nothing. The command ran, and running it again would
        # execute a gate twice.
        raise ObserveError(
            f"{name} produced no trace output. On macOS this means DTrace lacks "
            "the privileges to attach, which `dtruss` reports on stderr as "
            "'DTrace requires additional privileges'. The command ran untraced, "
            "so nothing was observed about it.",
            ran=True,
        )
    reads, writes = parse_trace(text, root)
    return Observation(gate=gate, method=TRACED, reads=tuple(reads), writes=tuple(writes))


def observe_snapshot(before: Snapshot, after: Snapshot, *, gate: str) -> Observation:
    """Writes only, from the difference between two directory stamps.

    Cannot see reads. That is a limitation of the method and not of the
    implementation, and it is reported as `writes` with an empty `reads` rather
    than being spread across both fields.
    """
    changed = before.changed(after)
    return Observation(
        gate=gate,
        method=SNAPSHOT,
        reads=(),
        writes=tuple(changed),
        why="a directory snapshot sees writes and cannot see reads",
    )


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    """Whether a path is covered by a gate's declared globs.

    Delegates to `globs.matches` so this module, the selector, history and the
    cache share one answer. It used `Path.match`, which disagrees with the
    cache's `root.glob` on `**`: `Path.match("src/keep.py", "src/**/*.py")` is
    False while `root.glob("src/**/*.py")` returns that file. A checker that
    reads a declaration more narrowly than the operator means it reports
    coverage gaps that are not there — and, in the selector, skips a gate that
    owns the changed file.
    """
    from .globs import matches as _matches

    return _matches(path, patterns)


def discrepancies(
    observations: list[Observation],
    declared: dict[str, tuple[str, ...]],
) -> list[Discrepancy]:
    """Where the declaration and the observation disagree.

    Three kinds, and the third is the one that costs a cache hit: a path a gate
    declared but never read means the cache is keyed on something the gate does
    not use, and the gate is re-run for changes that cannot affect it. That is
    waste rather than a defect, so it is reported and not counted as one.
    """
    out: list[Discrepancy] = []
    for observation in observations:
        patterns = declared.get(observation.gate, observation.declared)
        for path in observation.reads:
            if not matches(path, patterns):
                out.append(
                    Discrepancy(
                        observation.gate,
                        "undeclared-read",
                        path,
                        "read but not declared: the cache is keyed on the "
                        "declaration, so a change here does not invalidate it",
                    )
                )
        for path in observation.writes:
            if not matches(path, patterns):
                out.append(
                    Discrepancy(
                        observation.gate,
                        "undeclared-write",
                        path,
                        "written but not declared: two runs of the same tree are not the same run",
                    )
                )
        if observation.can_see_reads():
            for path in observation.declared:
                if not any(matches(read, (path,)) for read in observation.reads):
                    out.append(
                        Discrepancy(
                            observation.gate,
                            "declared-but-unread",
                            path,
                            "declared but never opened: waste rather than a "
                            "defect — the cache re-runs this gate for changes "
                            "that cannot affect it",
                        )
                    )
    out.sort(key=lambda d: (d.gate, d.kind, d.path))
    return out


def report(observations: list[Observation], found: list[Discrepancy]) -> str:
    """What was observed, by method, and what disagrees with the declaration."""
    if not observations:
        return (
            "no gate was observed. `--observe` runs each gate under a tracer "
            "where one is available, and under a directory snapshot otherwise; "
            "nothing ran, so there is nothing to report."
        )
    lines = [f"{'gate':24} {'method':9} {'reads':>6} {'writes':>7}  note"]
    for observation in observations:
        note = "" if observation.can_see_reads() else observation.why
        lines.append(
            f"{observation.gate:24} {observation.method:9} "
            f"{len(observation.reads):>6} {len(observation.writes):>7}  {note}"
        )
    blind = [o for o in observations if not o.can_see_reads()]
    if blind:
        lines.append("")
        lines.append(
            f"{len(blind)} gate(s) were observed by snapshot, which sees writes "
            "and cannot see reads. Their `reads` column is zero because nothing "
            "was measured, not because nothing was read — do not read it as an "
            "empty input set."
        )
    if found:
        lines.append("")
        lines.append("DISCREPANCIES AGAINST `touches`:")
        lines.extend(d.line() for d in found)
    return "\n".join(lines)


def as_json(observations: list[Observation], found: list[Discrepancy]) -> dict:
    return {
        "observations": [
            {
                "gate": o.gate,
                "method": o.method,
                "reads": list(o.reads),
                "writes": list(o.writes),
                "canSeeReads": o.can_see_reads(),
                "why": o.why,
            }
            for o in observations
        ],
        "discrepancies": [
            {"gate": d.gate, "kind": d.kind, "path": d.path, "note": d.note} for d in found
        ],
    }


def _paths(value: object) -> tuple[str, ...]:
    """A recorded read/write set, or empty when it is not a list of strings.

    `tuple(value or ())` accepted anything iterable, and a `reads` recorded as
    the *string* `"src/x.py"` became `('s','r','c',...)` — a read set of
    single-character paths that silently replaces the real one. Nothing raises:
    `cache_on_observed` then keys the cache over paths that do not exist, so the
    gate is never cached, and the trace the operator recorded to make caching
    possible is quietly discarded. A value that is not a list of strings is not
    a read set, and an unreadable observation is no observation.
    """
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def load_recorded(run_dir: Path) -> list[Observation]:
    """Observations recorded by earlier `--observe` runs, newest first.

    Written beside the manifests rather than inside them: an observation is a
    property of the machine and the tracer, and folding it into the manifest
    would make every manifest a different document depending on whether tracing
    happened to be available.
    """
    path = run_dir / OBSERVATIONS_NAME
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    # A file that parses is not a list of observations. The rows are already
    # filtered to mappings below, but a top level of `null` or `42` — valid
    # JSON, and what a truncated or hand-written file looks like — raised
    # `TypeError: 'NoneType' object is not iterable` out of the ordinary run
    # path, which `main` reports as exit **1**: "a gate failed, the tree is
    # broken", from a file in the run directory. The run directory is not the
    # tree, and the same reading as the parse failure above applies — no rows
    # that can be read means no observations.
    if not isinstance(rows, list):
        return []
    return [
        Observation(
            gate=str(row.get("gate", "")),
            method=str(row.get("method", NONE)),
            reads=_paths(row.get("reads")),
            writes=_paths(row.get("writes")),
            why=str(row.get("why", "")),
        )
        for row in rows
        if isinstance(row, dict)
    ]


OBSERVATIONS_NAME = "observed.json"


def record(run_dir: Path, observations: list[Observation]) -> Path:
    """Persist this run's observations, replacing the previous ones.

    Replaced rather than appended: an observation is a property of *this*
    machine's tracer on *this* tree, and a stale one read as current would be a
    discrepancy report about a gate's command as it was three refactors ago.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / OBSERVATIONS_NAME
    path.write_text(
        json.dumps(
            [
                {
                    "gate": o.gate,
                    "method": o.method,
                    "reads": list(o.reads),
                    "writes": list(o.writes),
                    "why": o.why,
                }
                for o in observations
            ],
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return path
