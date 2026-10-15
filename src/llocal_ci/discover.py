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

_DSN = re.compile(
    r"\b(?:" + "|".join(re.escape(s) for s in SCHEMES) + r")://[^\s'\"<>()\[\]{},;]+"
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
    ".toml", ".cfg", ".ini", ".env", ".sh", ".bash", ".zsh", ".yaml", ".yml",
    ".json", ".conf", ".properties", ".tf", ".hcl", ".nix", ".mk", ".sql",
)

#: Read as code — scanned through the parser where one exists.
CODE_SUFFIXES = (
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs",
    ".rb", ".java", ".kt", ".php",
)

#: Names with no suffix that are still configuration or code.
NAMES = (
    "Dockerfile", "Makefile", "makefile", "GNUmakefile", "Procfile",
    ".env", ".envrc", ".env.local", ".env.test", ".env.ci",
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


def _tracked(root: Path) -> list[str]:
    """Tracked paths, relative to `root`. Empty outside a repository.

    Tracked, not `rglob`: an untracked file is one the operator has locally and
    did not commit, and refusing a run because of a developer's scratch file is
    how the gate gets disabled. The committed DSN is the one that ships.
    """
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=False
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    return [name for name in proc.stdout.decode("utf-8", "replace").split("\0") if name]


def find_dsns(text: str) -> list[str]:
    """Every connection string in `text`, with prose punctuation trimmed off."""
    out = []
    for match in _DSN.finditer(text):
        dsn = match.group(0).rstrip(_TRAILING)
        if dsn:
            out.append(dsn)
    return out


def _python_literals(text: str) -> list[tuple[int, str]]:
    """Non-docstring string literals, as `(line, value)`.

    A docstring is a string literal the interpreter never hands to a driver, and
    it is where a DSN example belongs. Excluding it is what lets the guard's own
    documentation show `postgresql:///postgre%73` without refusing the run.
    Comments are not in the tree at all.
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
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    docstrings.add(id(body[0].value))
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


def scan(root: Path, project: str = "") -> list[Finding]:
    """Every tracked connection string naming a protected database.

    O(files read); each candidate is read once. Bounded by the tree rather than
    by the gate count, which is why it runs once per run and not once per gate.
    """
    protected = protected_databases(project)
    findings: list[Finding] = []
    for rel in _tracked(root):
        path = root / rel
        suffix = path.suffix.lower()
        if path.name not in NAMES and suffix not in CONFIG_SUFFIXES + CODE_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if suffix in (".py", ".pyi") or path.name == "Makefile":
            # Makefile: `#` comments, but recipes matter. Treat as text.
            literals = (
                _python_literals(text)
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
