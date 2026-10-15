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


def _compile(pattern: str) -> re.Pattern[str]:
    """A regex for one glob, with `Path.glob`'s `**` semantics.

    `**` as a whole segment matches zero or more segments (`(?:[^/]+/)*`), which
    is what makes `src/**/*.py` match `src/keep.py`. `**` inside a segment is a
    plain `*`. A trailing `/**` also matches the directory itself and everything
    under it — `src/**` matches `src/a.py` and `src/a/b.py`, which is how the
    operator reads a declaration naming a directory.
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
        segment = "".join(
            "[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch)
            for ch in part
        )
        out.append(segment + ("" if last else "/"))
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
