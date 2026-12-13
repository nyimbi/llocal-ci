#!/usr/bin/env python3
"""Write one archived source's extract: chosen passages quoted from its markdown.

The PFCT research gate requires, per source, an extract with at least two
quoted passages totalling 300 characters and a locator for each (RESEARCH.md).
Each passage is located by a prefix and copied *verbatim* from the stored
markdown (whitespace-normalised, which is how the gate compares them too), so
the extract can never quote text the archive does not contain. A passage is cut
at a sentence boundary near 400 characters.

Usage: write_extract.py <id> "<text at the start of passage 1>" "<passage 2>" ...
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "docs" / "research" / "sources"
WINDOW = 400


def passage(markdown: str, prefix: str) -> tuple[str, str] | None:
    """The quoted passage and its locator, or None when the text is absent."""
    flat = " ".join(markdown.split())
    start = flat.find(prefix)
    if start < 0:
        return None
    window = flat[start : start + WINDOW]
    cut = window.rfind(". ")
    if cut >= 120:
        window = window[: cut + 1]
    line = flat.count("\n", 0, start) + 1
    return window.strip(), f"markdown, whitespace-normalised text starting at character {start} (line {line})"


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__, file=sys.stderr)
        return 2
    sid, prefixes = sys.argv[1], sys.argv[2:]
    md = (SOURCES / "md" / f"{sid}.md").read_text(encoding="utf-8")
    chosen = []
    for prefix in prefixes:
        found = passage(md, prefix)
        if found is None:
            print(f"no passage at {prefix!r}", file=sys.stderr)
            return 1
        chosen.append(found)
    out = [f"# Extract: {sid}", "", "Quoted verbatim from the stored markdown of this source.", ""]
    for quote, locator in chosen:
        out += [f"> {quote}", "", f"- locator: {locator}", ""]
    (SOURCES / f"{sid}.md").write_text("\n".join(out), encoding="utf-8")
    total = sum(len(q) for q, _ in chosen)
    print(f"{sid}: {len(chosen)} passage(s), {total} chars quoted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
