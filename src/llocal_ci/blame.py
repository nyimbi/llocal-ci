"""Who last touched the lines a gate named, and in which commit.

A failing gate hands the operator a path, a line number and a diff. The next
question is the one the report cannot answer — *who changed this, when, and
what did they say they were doing* — and answering it by hand is a `git blame`,
a `git log`, and a `git show` per line, which nobody does for four lines on a
gate they did not write.

The mapping is narrow on purpose. `git blame` is run **only over the paths the
gate's own log names**, never over the gate's `touches` set: the log is what
the gate was actually reacting to, and a gate declaring twenty files while
failing on one would otherwise produce twenty blames of which nineteen are
noise dressed as evidence. A line that no log line points at is not attributed,
and the report says how many were dropped rather than implying it saw them all.

**A dirty line is not blamed.** `git blame` reports an uncommitted line as the
all-zero object id with the author `Not Committed Yet`. That is the single most
useful answer the command can give here — the line that breaks the gate is
very often the one the operator has not committed — and it must not be
formatted as a commit hash, because a report that prints `0000000` beside real
short hashes invites the reader to look it up. It gets its own row.

**Paths are resolved, and the resolution is checked.** Gates run at the project
root, but a gate that runs `cd services/api && pytest` prints `tests/test_x.py`
— relative to a directory the config never mentions. Blaming that against the
root attributes nothing, and guessing which of several same-named files was
meant attributes the wrong one, which is worse than attributing none. So a path
that is not at the root is matched against the tracked files by suffix, and used
**only when exactly one file matches**. Two matches is an ambiguity the report
names; zero is a finding about the config, since a gate failing in a file that
does not exist is a different problem from a gate failing in one that does.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import Gate

#: The formats a compiler, linter or test runner prints a location in, tried in
#: order. Each is anchored on a line number and requires a path-shaped token
#: before it, which is what keeps a bare `assert 2 == 3` from being read as
#: `file "2", line 3`.
_PATTERNS = (
    # `path/to/file.py:12` and `path/to/file.py:12:5` — the dominant form, from
    # pytest, ruff, pyright, gcc, eslint, mypy.
    re.compile(r"^\s*([\w./@+-]+\.[A-Za-z0-9_]+):(\d+)(?::\d+)?[:\s]"),
    # `  File "/abs/or/rel/path.py", line 12, in <module>` — a traceback.
    re.compile(r'^\s*File "([^"]+)", line (\d+)'),
    # `path/to/file.py(12): error C1234` — MSVC and some older toolchains.
    re.compile(r"^\s*([\w./@+-]+\.[A-Za-z0-9_]+)\((\d+)\)"),
    # `--> path/to/file.py:12:5` — rustc, and the `-->` form other tools copied.
    re.compile(r"^\s*-->\s*([\w./@+-]+\.[A-Za-z0-9_]+):(\d+)"),
)

#: A location with a file but no line. `git blame` cannot attribute a line
#: that was never named, but "the log names a file and nothing to point at"
#: is a different finding from "the log names no file at all", and the two
#: call for different next steps. ruff's older form is the observed case.
_FILE_ONLY = (re.compile(r"^\s*Would reformat:\s*([\w./@+-]+\.[A-Za-z0-9_]+)\s*$"),)

#: Lines to search before giving up. A gate that has printed ten thousand lines
#: of a data table before failing has its location either near the top (the
#: first error) or near the bottom (the last), and neither is served by reading
#: all of it into memory to run four regexes.
MAX_LOG_LINES = 20_000

#: Distinct files to blame. Each one is a `git blame` over the whole file, and a
#: gate failing inside a generated file with ten thousand hits should not turn
#: the report into ten thousand subprocesses.
MAX_FILES = 12

#: Lines to attribute per file. The first few are the ones a reader acts on; the
#: rest are counted.
MAX_LINES_PER_FILE = 8


@dataclass(frozen=True)
class Site:
    """One location a gate's log pointed at."""

    path: str
    line: int
    #: The log line that named it, trimmed. Kept so the report can show what the
    #: gate said without re-reading the log, and so a reader can tell a real
    #: error line from a `note:` that merely mentions a path.
    text: str = ""


@dataclass(frozen=True)
class Blame:
    """The commit that last touched one line, or the fact that none did."""

    path: str
    line: int
    #: Empty when the line is uncommitted — see `dirty`.
    commit: str = ""
    author: str = ""
    when: str = ""
    summary: str = ""
    #: True when `git blame` reported the line as not yet committed. A distinct
    #: field rather than an empty commit, because "uncommitted" is an answer and
    #: "we could not find out" is not.
    dirty: bool = False
    #: Non-empty when the line could not be attributed at all.
    reason: str = ""

    @property
    def resolved(self) -> bool:
        return self.dirty or bool(self.commit)


@dataclass
class Mapping:
    """Everything the log named, and what could be said about it."""

    gate: str
    sites: list[Site] = field(default_factory=list)
    blames: list[Blame] = field(default_factory=list)
    #: Paths the log named that no tracked file matches.
    unresolved: list[str] = field(default_factory=list)
    #: Paths that matched more than one tracked file. Not merged into
    #: `unresolved`: "I cannot find it" and "I found two of it" call for
    #: different next steps, and the second is often a `cd` in the gate's `run`.
    ambiguous: list[str] = field(default_factory=list)
    #: Files dropped for exceeding `MAX_FILES`.
    dropped: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def commits(self) -> list[Blame]:
        """The distinct commits, newest first, with the lines each touched."""
        seen: dict[str, Blame] = {}
        for entry in self.blames:
            if entry.commit and entry.commit not in seen:
                seen[entry.commit] = entry
        return sorted(seen.values(), key=lambda b: b.when, reverse=True)

    @property
    def dirty(self) -> list[Blame]:
        return [b for b in self.blames if b.dirty]


def sites(text: str, *, limit: int = MAX_LOG_LINES) -> list[Site]:
    """Every location named in a gate's log, in the order it named them.

    Ordered rather than set-deduplicated: the first site is usually the cause
    and the rest are the cascade, and a report that sorts them loses that.
    """
    found: list[Site] = []
    seen: set[tuple[str, int]] = set()
    for index, raw in enumerate(text.splitlines()):
        if index >= limit:
            break
        stripped = raw.strip()
        if not stripped:
            continue
        for pattern in _PATTERNS:
            match = pattern.match(raw)
            if not match:
                continue
            path, number = match.group(1), int(match.group(2))
            key = (path, number)
            if key in seen:
                break
            seen.add(key)
            found.append(Site(path, number, stripped[:160]))
            break
    return found


def files_only(text: str, *, limit: int = MAX_LOG_LINES) -> list[str]:
    """Files the log named without a line number, in log order, deduplicated.

    These cannot be blamed — `git blame` answers a question about a line, and
    the log did not ask one. They are collected anyway because the report has
    to tell "the gate named nothing" from "the gate named files and no lines":
    the first is a failure with no location, the second is a formatter's
    report, and an operator reading the wrong one looks in the wrong place.
    """
    found: list[str] = []
    for index, raw in enumerate(text.splitlines()):
        if index >= limit:
            break
        for pattern in _FILE_ONLY:
            match = pattern.match(raw)
            if match and match.group(1) not in found:
                found.append(match.group(1))
    return found


def tracked(root: Path) -> list[str]:
    """Every path git knows about, relative to `root`.

    Read once per run rather than per path: a gate failing inside a loop can
    name a hundred files, and a `git ls-files` each would be a hundred history
    walks for one report.
    """
    proc = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return []
    return [name for name in proc.stdout.split("\0") if name]


def _resolve(root: Path, path: str, known: list[str]) -> tuple[Path | None, str]:
    """The file a log path names, and a reason when it is ambiguous.

    Root-relative first, which is the common case. Otherwise a suffix match
    against the tracked files, accepted only when exactly one file matches:
    `tests/test_x.py` under a gate that `cd`-ed into `services/api` is
    unambiguous when only one such file exists, and a coin flip when two do.
    """
    candidate = Path(path)
    if candidate.is_absolute():
        return (candidate, "") if candidate.is_file() else (None, "")
    direct = root / candidate
    if direct.is_file():
        return direct, ""
    matches = [name for name in known if name == path or name.endswith("/" + path)]
    if len(matches) == 1:
        return root / matches[0], ""
    if len(matches) > 1:
        return None, f"ambiguous: {len(matches)} tracked files end in {path!r}"
    return None, ""


def _runs(lines: list[int]) -> list[tuple[int, int]]:
    """Adjacent line numbers collapsed into `(start, end)` runs.

    Fewer `-L` arguments and less porcelain output for a traceback, whose lines
    are usually contiguous.
    """
    out: list[tuple[int, int]] = []
    for number in lines:
        if out and number == out[-1][1] + 1:
            out[-1] = (out[-1][0], number)
        else:
            out.append((number, number))
    return out


def _blame_file(root: Path, path: str, lines: list[int]) -> list[Blame]:
    """Blame `lines` in `path`, one `git blame` over the ranges.

    One subprocess per file rather than per line: the porcelain output carries
    the commit's metadata once per line group, and running it per line would
    repeat the whole history walk for each.
    """
    # One `-L` per run of adjacent lines, not per line and not comma-joined:
    # git's `-L` takes a single `start,end` pair and repeats as an option, so a
    # comma-joined list is a usage error that would fail every file with two or
    # more lines and read as "this file cannot be blamed".
    args = ["git", "blame", "--porcelain", "--date=short"]
    for start, end in _runs(sorted(set(lines))):
        args += ["-L", f"{start},{end}" if start != end else f"{start},{start}"]
    args += ["--", path]
    proc = subprocess.run(args, cwd=root, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        # A path outside the repository, or a file git refuses to walk. One
        # reason for every line asked about, so the count stays honest.
        why = (proc.stderr.strip().splitlines() or ["git blame failed"])[-1]
        return [Blame(path, n, reason=why) for n in sorted(set(lines))]

    out: list[Blame] = []
    header = re.compile(r"^([0-9a-f]{40}) (\d+) (\d+)(?: (\d+))?$")
    current: dict = {}
    for raw in proc.stdout.splitlines():
        match = header.match(raw)
        if match:
            sha, final = match.group(1), int(match.group(3))
            current = {
                "sha": sha,
                # A group header carries a count of its own when several
                # consecutive lines share a commit. Read as one line, a
                # traceback of eight lines blames only the first — the report
                # would then show one line where the gate named eight.
                "span": range(final, final + int(match.group(4) or 1)),
                "author": "",
                "time": "",
                "summary": "",
                "dirty": sha.strip("0") == "",
            }
            continue
        if raw.startswith("author "):
            current["author"] = raw[7:]
        elif raw.startswith("author-time ") and not current.get("time"):
            current["time"] = raw[12:]
        elif raw.startswith("summary "):
            current["summary"] = raw[8:]
            for line in current["span"]:
                out.append(
                    Blame(
                        path,
                        line,
                        commit="" if current["dirty"] else current["sha"][:12],
                        author=current["author"],
                        when=_short_date(current["time"]),
                        summary=current["summary"],
                        dirty=current["dirty"],
                    )
                )
    if not out:
        return [Blame(path, n, reason="git blame produced no record") for n in sorted(set(lines))]
    return out


def _short_date(stamp: str) -> str:
    """An author-time epoch as `YYYY-MM-DD`, or the raw stamp if it is not one."""
    if not stamp.isdigit():
        return stamp
    import datetime

    try:
        return datetime.datetime.fromtimestamp(int(stamp), datetime.UTC).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return stamp


def map_failure(
    gate: Gate,
    root: Path,
    log: Path | None,
    *,
    max_files: int = MAX_FILES,
) -> Mapping:
    """Map a gate's log to the commits that last touched the lines it named.

    `root` is the repository root. Never raises: an unreadable log is a reason
    on the mapping, because a diagnostic that crashes on the failure it was
    asked to explain is worse than one that says it could not read.
    """
    result = Mapping(gate.name)
    if log is None:
        result.reason = "the gate wrote no log to read"
        return result
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        result.reason = f"cannot read {log}: {exc}"
        return result

    found = sites(text)
    if not found:
        named = files_only(text)
        if named:
            result.reason = (
                f"the log names {len(named)} file(s) but no line number, so there is "
                "no line to blame. This is a report about files — a formatter's "
                "`Would reformat:`, which tells you what to change and not where: "
                f"{', '.join(named[:3])}"
            )
            return result
        result.reason = (
            "the log names no file and line this reader recognises, so there is "
            "nothing to blame. The gate may be failing for a reason with no "
            "location — a timeout, a missing binary, a non-zero exit with no output"
        )
        return result
    result.sites = found

    known = tracked(root)
    by_file: dict[str, list[int]] = {}
    for site in found:
        resolved, ambiguity = _resolve(root, site.path, known)
        if resolved is None:
            bucket = result.ambiguous if ambiguity else result.unresolved
            if ambiguity and site.path not in bucket:
                bucket.append(f"{site.path} ({ambiguity})")
            elif not ambiguity and site.path not in bucket:
                bucket.append(site.path)
            continue
        try:
            rel = str(resolved.relative_to(root))
        except ValueError:
            rel = str(resolved)
        by_file.setdefault(rel, [])
        if len(by_file[rel]) < MAX_LINES_PER_FILE:
            by_file[rel].append(site.line)

    if not by_file:
        result.reason = (
            "none of the paths the log named could be resolved to a tracked file, so "
            "nothing could be blamed — check the gate's `run` for a `cd` into a "
            "subdirectory the paths are relative to"
        )
        return result

    ordered = sorted(
        by_file.items(), key=lambda item: (len(found) and _first_index(found, item[0]), item[0])
    )
    kept, over = ordered[:max_files], ordered[max_files:]
    result.dropped = [name for name, _ in over]
    for name, lines in kept:
        result.blames.extend(_blame_file(root, name, lines))
    return result


def latest_log(run_dir: Path, gate: str) -> Path | None:
    """The log of the newest recorded failure of `gate`, or `None`.

    Read from the manifest rather than from the newest `*.log` on disk: a log
    file is a name, and the newest name is not the newest run — a retried gate
    writes `-retry` logs, and a run directory can be named anything. The
    manifest carries the status, which is what decides whether there is a
    failure to explain at all.
    """
    from .history import _manifests, gate_rows

    found: Path | None = None
    for manifest in _manifests(run_dir):
        for entry in gate_rows(manifest):
            if entry.get("name") != gate or entry.get("status") != "FAIL":
                continue
            raw = entry.get("log")
            if raw:
                found = Path(raw)
    return found


def _first_index(found: list[Site], path: str) -> int:
    """Where in the log this file first appeared, so the cause sorts first."""
    for index, site in enumerate(found):
        if site.path == path or site.path.endswith(path) or path.endswith(site.path):
            return index
    return len(found)


def report(mapping: Mapping) -> str:
    """The mapping as an operator reads it."""
    head = f"{mapping.gate}: {len(mapping.sites)} location(s) named in the log"
    if mapping.reason and not mapping.blames:
        return f"{head}\n  NOT MAPPED — {mapping.reason}"

    lines = [head]
    dirty = mapping.dirty
    if dirty:
        lines.append(
            f"  {len(dirty)} line(s) are UNCOMMITTED — the failure is in work that is "
            "not in any commit:"
        )
        for entry in dirty[:MAX_LINES_PER_FILE]:
            lines.append(f"    {entry.path}:{entry.line}")
        if len(dirty) > MAX_LINES_PER_FILE:
            lines.append(f"    … and {len(dirty) - MAX_LINES_PER_FILE} more")
    commits = mapping.commits
    if commits:
        lines.append(f"  last touched by {len(commits)} commit(s), newest first:")
        by_commit: dict[str, list[Blame]] = {}
        for entry in mapping.blames:
            if entry.commit:
                by_commit.setdefault(entry.commit, []).append(entry)
        for commit in commits:
            lines.append(
                f"    {commit.commit}  {commit.when}  {commit.author}  {commit.summary[:60]}"
            )
            for entry in by_commit[commit.commit][:3]:
                lines.append(f"      {entry.path}:{entry.line}")
            if len(by_commit[commit.commit]) > 3:
                lines.append(f"      … and {len(by_commit[commit.commit]) - 3} more line(s)")
    unmapped = [b for b in mapping.blames if not b.resolved]
    if unmapped:
        lines.append(f"  {len(unmapped)} line(s) could not be attributed: {unmapped[0].reason}")
    if mapping.unresolved:
        lines.append(
            f"  {len(mapping.unresolved)} path(s) the log named match no tracked file: "
            f"{', '.join(mapping.unresolved[:3])}"
        )
    if mapping.ambiguous:
        lines.append(
            f"  {len(mapping.ambiguous)} path(s) matched more than one tracked file and "
            f"were not blamed: {'; '.join(mapping.ambiguous[:3])}"
        )
    if mapping.dropped:
        lines.append(
            f"  {len(mapping.dropped)} file(s) past the {MAX_FILES}-file cap were not blamed"
        )
    return "\n".join(lines)
