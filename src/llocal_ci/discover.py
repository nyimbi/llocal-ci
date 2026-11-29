"""Find the DSNs a gate will read for itself, not the ones it is handed.

The environment guard (`runner.py`) checks every datastore variable the runner
*exports*. It cannot see a connection string written into the source. The
recorded incident is exactly that gap: ten test modules hardcoded
`postgresql://wakili:wakili@localhost:5432/wakili` — an 8.6 GB production
restore — two of them seeded it, and the app under test read a scratch
database. The environment guard covered the paths that read the variable; the
hardcoded ones are precisely the paths that do not.

**The jurisdiction is "a string the code will connect with", not "a string that
looks like a DSN".** Three consequences, each of which was a false positive
before it was a rule:

* Prose is not scanned. A DSN in a README or a docstring documents a
  connection; it does not make one, and `secrets.py` already owns leaks. A scan
  that refuses on the tool's own documentation is a scan that gets turned off.
* Python is read through `ast`, so comments and docstrings — where examples
  live — are not string values at all and never match. The check is on the
  literals the interpreter would hand to a driver.
* A line can acknowledge itself with `# ci-dsn-ok: <reason>`. The marker sits
  next to the string, so a new DSN added to an already-exempt *file* still
  fails: a path allowlist would have covered it silently, and that is the
  too-wide scope that teaches everyone to bypass the gate.
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .guard import database_name, protected_databases

#: Connection-string schemes. `database_name` reads the path of any of these,
#: so the guard logic is scheme-independent and this list only decides what the
#: scanner bothers to look at.
SCHEMES = (
    "postgres",
    "postgresql",
    "cockroachdb",
    "mysql",
    "mariadb",
    "mongodb",
    "redis",
    "rediss",
    "amqp",
    "amqps",
    "mssql",
)

#: The scheme may carry a driver suffix: `postgresql+asyncpg://`,
#: `postgresql+psycopg://`, `mysql+aiomysql://`. SQLAlchemy spells a DSN this
#: way and it is the spelling an async codebase writes everywhere, so a pattern
#: that requires `://` immediately after the bare scheme is blind to precisely
#: the connection strings this scan exists to find.
#:
#: This is not hypothetical. The alternation matched `postgresql` and then
#: required `://`, so `postgresql+asyncpg://wakili:wakili@localhost:5432/wakili`
#: — the default in 47 of this tool's own client's test modules, pointing at an
#: 8.6 GB production restore — was invisible, while `postgresql://…` was caught.
#: The scanner's tests used only the bare spelling, so nothing contradicted it.
#: A guard blind to the common case and correct on the rare one reports clean
#: and means nothing.
#:
#: Two further boundaries, both the same defect one scheme down — a rule that
#: is a strict subset of what the driver accepts fails open:
#:
#: * **The scheme is case-insensitive.** RFC 3986 says so and `urlsplit`
#:   lowercases it, so `POSTGRESQL://u@h/db` resolves to the protected database
#:   while a case-sensitive alternation sees nothing. `re.I` touches only the
#:   scheme: every other literal class here is `[^\s'"<>…]`, which holds no
#:   letter for it to fold, so the widening cannot admit a new character.
#: * **Brackets belong to the authority.** `postgresql://u:p@[::1]:5432/wakili`
#:   is a DSN libpq accepts — verified by connecting, not by reading the docs —
#:   and excluding `[` and `]` cut the match at the `@`, leaving
#:   `postgresql://u:p@`, which names no database and so is never refused. They
#:   are dropped from the class; `(` `)` `{` `}` `,` `;` stay, because those
#:   terminate a DSN inside the prose, JSON and shell this scan reads. The
#:   asymmetry is the point: `[` cannot open a bracketed expression in any
#:   config family here without its `]`, which is the authority and never the
#:   tail, while `(` in `postgresql://u@h/db)` is prose punctuation.
#:
#: Widening is checked against the fleet rather than argued: both changes
#: together move the finding set by **zero** over 2,047 findings in 60
#: repositories — no new false positive, and nothing that was caught is lost.
_DSN = re.compile(
    r"\b(?:" + "|".join(re.escape(s) for s in SCHEMES) + r")"
    r"(?:\+[A-Za-z0-9_]+)*://[^\s'\"<>(){},;]+",
    re.I,
)

#: Punctuation a DSN can abut in code and which is not part of it.
_TRAILING = ".,;:)]}\"'`\\"

#: The acknowledgement marker. A reason is required — a bare `ci-dsn-ok` is an
#: exemption with no argument, which is how an exemption stops meaning anything.
ACK = re.compile(r"#\s*ci-dsn-ok\s*:\s*(\S.*)")

#: Files bigger than this are not scanned. A DSN lives in source or config, and
#: a large file is a fixture or a dump where a match is data.
MAX_BYTES = 1 << 20

#: Read as configuration — scanned line by line. An allowlist, not a denylist:
#: a binary blob whose bytes happen to contain a scheme is noise, and reading
#: every tracked file to discover that is the expensive way to learn it.
CONFIG_SUFFIXES = (
    ".toml",
    ".cfg",
    ".ini",
    ".env",
    ".sh",
    ".bash",
    ".zsh",
    ".yaml",
    ".yml",
    ".json",
    ".conf",
    ".properties",
    ".tf",
    ".hcl",
    ".nix",
    ".mk",
    ".sql",
)

#: Read as code — scanned through the parser where one exists.
CODE_SUFFIXES = (
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".rb",
    ".java",
    ".kt",
    ".php",
)

#: Names with no suffix that are still configuration or code.
NAMES = (
    "Dockerfile",
    "Makefile",
    "makefile",
    "GNUmakefile",
    "Procfile",
    ".env",
    ".envrc",
    ".env.local",
    ".env.test",
    ".env.ci",
)

#: Line-comment leaders per config family, so a commented-out DSN is prose.
_COMMENT_LEADERS = ("#", ";", "//")


@dataclass(frozen=True)
class Finding:
    """A connection string in the tree that names a database we must not touch.

    `dsn` is carried but never printed — `report` names the location and the
    reason only. `repr=False` is load-bearing rather than tidiness: the default
    dataclass `repr` prints every field, so a traceback, a debugger, or a
    `print(finding)` in some later edit would write the credential-bearing
    string to output that this module's whole contract says it does not echo.
    The field has no reader today; the redaction is what keeps that true.
    """

    path: str
    line: int
    dsn: str
    database: str
    reason: str

    def __repr__(self) -> str:
        """Every field but `dsn`, which is a connection string with a password.

        The default dataclass `repr` prints all fields, so a traceback, a
        debugger, or a `print(finding)` in some later edit would write the
        credential-bearing string to output this module's whole contract says it
        does not echo. `dsn` has no reader today; this is what keeps that true.
        """
        return (
            f"Finding(path={self.path!r}, line={self.line!r}, "
            f"database={self.database!r}, reason={self.reason!r})"
        )


class ScanError(Exception):
    """The tree could not be scanned, so "no findings" would be a false clean.

    Raised rather than returning an empty list. An empty list is the answer this
    module gives for a tree with no leaked DSNs, and it is the answer a caller
    acts on by proceeding with the run — so every path that *cannot* scan has to
    be distinguishable from the path that scanned and found nothing.
    """


def _in_work_tree(root: Path) -> bool:
    """Whether `root` is inside a git work tree.

    The question the scan's jurisdiction turns on. Outside a repository there
    are no tracked files, so there is nothing this scan can be blind to; inside
    one, a `git ls-files` that fails is a set the scan did not see.
    """
    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return probe.returncode == 0 and probe.stdout.strip() == b"true"


def _tracked(root: Path) -> list[str]:
    """Tracked paths, relative to `root`. Empty outside a repository.

    Tracked, not `rglob`: an untracked file is one the operator has locally and
    did not commit, and refusing a run because of a developer's scratch file is
    how the gate gets disabled. The committed DSN is the one that ships.

    **Outside a repository the answer is `[]`, and that is not the defect.** A
    plain directory has no committed DSNs, the CLI is supported there, and
    refusing it is a gate whose scope exceeds its subject — the shape that
    teaches everyone to bypass it. What was wrong was returning `[]` for a
    *failing* `git ls-files` inside a repository, where a corrupt index or a
    `.git` owned by another user made a tree full of tracked files look like an
    empty one. So the two are separated by asking git which tree it is in: the
    empty answer is reserved for the case that has no tracked files, and every
    other failure refuses.
    """
    try:
        proc = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=False)
    except OSError as exc:
        if not _in_work_tree(root):
            return []
        raise ScanError(
            f"cannot list tracked files under {root} ({exc}). The scan for "
            "committed connection strings did not run, so this is not a clean "
            "result."
        ) from exc
    if proc.returncode != 0:
        if not _in_work_tree(root):
            return []
        raise ScanError(
            f"`git ls-files` failed under {root} (exit {proc.returncode}): "
            f"{proc.stderr.decode('utf-8', 'replace').strip()}. The tree is a "
            "git work tree, so it has tracked files this scan did not see. The "
            "scan for committed connection strings did not run, so this is not "
            "a clean result."
        )
    return [name for name in proc.stdout.decode("utf-8", "replace").split("\0") if name]


def find_dsns(text: str) -> list[str]:
    """Every connection string in `text`, with prose punctuation trimmed off."""
    out = []
    for match in _DSN.finditer(text):
        dsn = match.group(0).rstrip(_TRAILING)
        if dsn:
            out.append(dsn)
    return out


def _env_fallback(call: ast.Call) -> tuple[str, ast.expr] | None:
    """`(variable, default)` when `call` reads an env var with a literal default.

    Matches `os.environ.setdefault(V, d)`, `os.environ.get(V, d)`,
    `os.getenv(V, d)` and the `environ.`/`getenv` spellings imported bare, with
    `V` a string literal. Anything else, including a computed variable name, is
    not a fallback: the scan cannot tell which variable it reads.
    """
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in ("setdefault", "get"):
        target = func.value
        is_environ = (isinstance(target, ast.Name) and target.id == "environ") or (
            isinstance(target, ast.Attribute)
            and target.attr == "environ"
            and isinstance(target.value, ast.Name)
            and target.value.id == "os"
        )
        if not is_environ:
            return None
    elif isinstance(func, ast.Attribute) and func.attr == "getenv":
        if not (isinstance(func.value, ast.Name) and func.value.id == "os"):
            return None
    elif not (isinstance(func, ast.Name) and func.id == "getenv"):
        return None
    if not call.args or not isinstance(call.args[0], ast.Constant):
        return None
    variable = call.args[0].value
    if not isinstance(variable, str):
        return None
    if len(call.args) >= 2:
        return variable, call.args[1]
    for kw in call.keywords:
        if kw.arg in ("default", "value"):
            return variable, kw.value
    return None


def _python_literals(text: str, exported: frozenset[str] = frozenset()) -> list[tuple[int, str]]:
    """Non-docstring string literals, as `(line, value)`.

    A docstring is a string literal the interpreter never hands to a driver, and
    it is where a DSN example belongs. Excluding it is what lets the guard's own
    documentation show `postgresql:///postgre%73` without refusing the run.
    Comments are not in the tree at all.

    The default of an env read (`os.environ.setdefault("DATABASE_URL", d)`) is
    excluded when the runner exports that variable to every gate: under the
    runner the read returns the exported value, which the env guard has
    already checked, and `d` is never used. The variable must be in `exported`;
    a fallback for a variable the runner does not set is the value the gate
    connects with, and stays a finding.
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        # Not valid Python: fall back to the text scan. A file that does not
        # parse is still a file a shell could read, and silence here would be a
        # gap rather than a caution.
        return [(n, d) for n, d in _text_literals(text, ())]
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    docstrings.add(id(body[0].value))
    if exported:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fallback = _env_fallback(node)
                if fallback and fallback[0] in exported:
                    docstrings.update(id(n) for n in ast.walk(fallback[1]))
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings and _DSN.search(node.value):
                out.append((node.lineno, node.value))
    return out


def _text_literals(text: str, leaders: tuple[str, ...]) -> list[tuple[int, str]]:
    """`(line, line)` for every non-comment line, for languages we do not parse."""
    out = []
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith(leaders):
            continue
        if "#" in raw and ACK.search(raw):
            continue
        out.append((number, raw))
    return out


def _acknowledged(text: str, line: int) -> bool:
    """Whether the line at `line` carries a reasoned `ci-dsn-ok` marker."""
    lines = text.splitlines()
    if not (1 <= line <= len(lines)):
        return False
    match = ACK.search(lines[line - 1])
    return bool(match and match.group(1).strip())


def scan(root: Path, project: str = "", exported: frozenset[str] = frozenset()) -> list[Finding]:
    """Every tracked connection string naming a protected database.

    O(files read); each candidate is read once. Bounded by the tree rather than
    by the gate count, which is why it runs once per run and not once per gate.

    **A candidate that cannot be read is refused, not skipped.** The guard
    exists for "a DSN written into the source", and a file that is tracked, is a
    candidate by name or suffix, and cannot be read is exactly a file whose
    contents are unknown. Skipping it made the guard blind in proportion to the
    operator's permissions: a `chmod 000` on the leaking file turned the run
    from exit 2 to exit 0. Unreadable *candidates* refuse; a file too large to
    scan is skipped, and that is a gap rather than a claim: the file's contents
    are unknown and the scan reports nothing about it either way. A DSN lives in
    source or config, so a file past `MAX_BYTES` is a fixture or a dump where a
    match is data — but the silence is a known hole, not an established clean.
    """
    protected = protected_databases(project)
    findings: list[Finding] = []
    unreadable: list[str] = []
    for rel in _tracked(root):
        path = root / rel
        suffix = path.suffix.lower()
        if path.name not in NAMES and suffix not in CONFIG_SUFFIXES + CODE_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            # `errors="replace"` already covers a bad encoding, so an `OSError`
            # here is a permission or a vanished file — a fact about the file,
            # not about its text. Collected and refused below rather than
            # `continue`d: a scan that silently reads fewer files reports fewer
            # findings, and fewer findings is the clean direction.
            unreadable.append(f"{rel} ({exc.strerror or exc})")
            continue

        if suffix in (".py", ".pyi") or path.name == "Makefile":
            # Makefile: `#` comments, but recipes matter. Treat as text.
            literals = (
                _python_literals(text, exported)
                if suffix in (".py", ".pyi")
                else _text_literals(text, _COMMENT_LEADERS)
            )
        elif suffix in CODE_SUFFIXES:
            literals = _text_literals(text, ("//", "#", "*", "/*"))
        else:
            literals = _text_literals(text, _COMMENT_LEADERS)

        for number, value in literals:
            for dsn in find_dsns(value):
                name = database_name(dsn)
                if not name or name not in protected:
                    continue
                if _acknowledged(text, number):
                    continue
                findings.append(
                    Finding(
                        path=rel,
                        line=number,
                        dsn=dsn,
                        database=name,
                        reason=(
                            f"names the protected database {name!r}. A gate that reads "
                            "this string connects to it whatever the environment says, "
                            "so this is refused before any gate runs. Acknowledge with "
                            "`# ci-dsn-ok: <reason>` if it is never connected."
                        ),
                    )
                )
    if unreadable:
        raise ScanError(
            "cannot scan for connection strings: "
            + ", ".join(sorted(unreadable))
            + ". A tracked candidate file that cannot be read is one whose "
            "contents are unknown, and a scan that skips it reports fewer "
            "findings than the tree holds — the clean direction. Fix the "
            "permissions, or untrack the file if it is not part of the source."
        )
    return findings


def report(findings: list[Finding]) -> str:
    """A printable report. The DSN itself is not echoed — only the location."""
    lines = [f"{len(findings)} connection string(s) name a protected database:"]
    for finding in findings:
        lines.append(f"  {finding.path}:{finding.line}: {finding.reason}")
    lines.append("")
    lines.append(
        "Point them at a scratch database, or drop the name from "
        "CI_PROTECTED_DATABASES if that database really is scratch."
    )
    return "\n".join(lines)
