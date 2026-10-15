"""One answer to "does this path fall under this glob".

A gate's `touches` is a set of globs, and four separate places ask what they
cover: the cache keys on the *content* of the files they match, the selector
decides which gates a diff can affect, `--observe` reports reads outside them,
and history names the glob a change hit. All four must give the same answer, or
the tool disagrees with itself about a gate's own jurisdiction.

They did not. `cache._inputs` resolved the globs with `root.glob(pattern)` while
the other three used `fnmatch`, and the two differ on `**`. `Path.glob` reads
`**/` as "zero or more directories", so `src/**/*.py` matches `src/keep.py`;
`fnmatch` reads `**` as a single `*`, so it does not. A gate declaring
`touches = ["src/**/*.py"]` therefore had its file's content in its cache key —
and was *skipped* by the selector when that file changed, because the selector
could not see the match. The run printed "1 gate(s) unaffected", ran the rest,
and exited **0**: the gate that owns the edited file was dropped and the run
read clean.

`matches` is that one answer. It reproduces `Path.glob`'s semantics without
touching the filesystem, because the selector asks about paths that may not
exist yet — a deleted file, a path from a diff — and `Path.glob` can only answer
about what is on disk.
"""

from __future__ import annotations

import re

_CACHE: dict[str, re.Pattern[str]] = {}


def _class_end(part: str, start: int) -> int | None:
    """The index of the `]` closing the class opened at `start`, or `None`.

    A `]` immediately after the `[` (or after a leading `!`) is a literal
    member, not the close — that is what glob reads, and it is the only way to
    put a `]` in a class. No close means no class: glob reads a bare `[` as an
    ordinary character, so `a[1.py` is a filename rather than a malformed
    pattern.
    """
    index = start + 1
    if index < len(part) and part[index] == "!":
        index += 1
    if index < len(part) and part[index] == "]":
        index += 1
    while index < len(part) and part[index] != "]":
        index += 1
    return index if index < len(part) else None


def _class(body: str) -> str:
    """One `[...]` body as a regex class, matching a single non-`/` character.

    A negated class excludes `/` as well as its own members. The segments are
    joined by literal `/` in the compiled pattern, so a class that could match a
    separator would let `src/[!a]*.py` cross into a subdirectory that glob would
    never descend into.
    """
    negated = body.startswith("!")
    if negated:
        body = body[1:]
    out: list[str] = []
    for ch in body:
        if ch == "-":
            # A range separator, as glob reads it. Escaping it would turn
            # `[a-z]` into the three literal characters `a`, `-`, `z`.
            out.append("-")
        elif ch in "^[]\\":
            # `^` negates in regex and `[` opens a nested class, but glob reads
            # both as ordinary members.
            out.append("\\" + ch)
        else:
            out.append(re.escape(ch))
    inner = "".join(out)
    return f"[^{inner}/]" if negated else f"[{inner}]"


def _segment(part: str) -> str:
    """One glob segment as regex. `*` and `?` never match `/`."""
    out: list[str] = []
    index = 0
    while index < len(part):
        ch = part[index]
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            end = _class_end(part, index)
            if end is None:
                out.append(re.escape(ch))
            else:
                out.append(_class(part[index + 1 : end]))
                index = end
        else:
            out.append(re.escape(ch))
        index += 1
    return "".join(out)


def _compile(pattern: str) -> re.Pattern[str]:
    """A regex for one glob, with `Path.glob`'s `**` semantics.

    `**` as a whole segment matches zero or more segments (`(?:[^/]+/)*`), which
    is what makes `src/**/*.py` match `src/keep.py`. `**` inside a segment is a
    plain `*`. A trailing `/**` also matches the directory itself and everything
    under it — `src/**` matches `src/a.py` and `src/a/b.py`, which is how the
    operator reads a declaration naming a directory.

    `[abc]`, `[a-z]` and `[!abc]` are classes, because `Path.glob` reads them as
    classes. Every other character used to be `re.escape`d, so `src/[ab]*.py`
    looked for a file whose name *begins with a literal bracket*: it matched
    nothing, the selector dropped the gate owning the changed file, and the run
    exited 0 having verified less than it claimed — the same failure the `**`
    divergence in this module's docstring describes, reached by another
    spelling.
    """
    cached = _CACHE.get(pattern)
    if cached is not None:
        return cached
    parts = pattern.split("/")
    out: list[str] = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        if part == "**":
            # Zero or more whole segments. The trailing form also swallows
            # everything beneath, including files at any depth.
            out.append(".*" if last else "(?:[^/]+/)*")
            continue
        out.append(_segment(part) + ("" if last else "/"))
    compiled = re.compile("^" + "".join(out) + "$")
    _CACHE[pattern] = compiled
    return compiled


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    """Whether `path` is covered by any of `patterns`.

    A directory-prefix rule is included: `src/**` and `src` are two spellings of
    the same intent, and a checker that understands one of them is the bug
    wearing the gate's clothes. A declaration naming a directory covers what is
    under it.
    """
    if not patterns:
        return False
    for pattern in patterns:
        if _compile(pattern).match(path):
            return True
        # A pattern naming a directory, with or without a trailing `/*` or `/**`,
        # covers the directory and everything beneath it.
        prefix = pattern.rstrip("/*")
        if prefix and (path == prefix or path.startswith(prefix + "/")):
            return True
    return False
