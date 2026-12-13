#!/usr/bin/env python3
"""Fetch one research source, keep the raw document and a clean markdown copy.

Used by the PFCT research step: every source is archived (raw + markdown +
sha256) so a reviewer can check each claim without the web (see RESEARCH.md).
The extract with quoted passages is written separately, by hand, from the
markdown this produces.

Usage: archive_source.py <id> <url> [--md]
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "docs" / "research" / "sources"

# Chrome that makes a stored page count as a page dump rather than a passage.
NAV_MARKERS = ("Log in", "Get Started", "Cookie", "Subscribe", "Menu", "Light mode")


class _Text(HTMLParser):
    """Visible text as paragraphs: block tags break, inline tags do not."""

    BLOCK = {
        "p", "div", "li", "ul", "ol", "section", "article", "header", "footer",
        "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "table", "tr",
        "td", "th", "br", "hr", "nav", "aside", "main", "details", "summary",
    }
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "form"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n\n")
        if tag in ("h1", "h2", "h3", "h4"):
            self.parts.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_markdown(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    text = "".join(parser.parts)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            continue
        if any(marker in line for marker in NAV_MARKERS) and len(line) < 80:
            continue  # navigation chrome, not content
        if line.startswith("Skip to"):
            continue
        lines.append(line)
    # Collapse the marker lines added by block tags: one blank line between blocks.
    out: list[str] = []
    for line in lines:
        if out and out[-1] == "" and line == "":
            continue
        out.append(line)
    return "\n\n".join(x for x in "\n".join(out).split("\n\n") if x.strip()) + "\n"


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    sid, url = sys.argv[1], sys.argv[2]
    as_markdown = "--md" in sys.argv[3:]
    raw_dir, md_dir = SOURCES / "raw", SOURCES / "md"
    raw_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)

    suffix = ".md" if as_markdown else ".html"
    raw_path = raw_dir / f"{sid}{suffix}"
    fetched = subprocess.run(
        ["curl", "-fsSL", "--max-time", "60", url], check=False, capture_output=True
    )
    if fetched.returncode != 0 or not fetched.stdout:
        print(f"fetch failed: {url}", file=sys.stderr)
        return 1
    raw_path.write_bytes(fetched.stdout)
    body = fetched.stdout.decode("utf-8", errors="replace")
    markdown = body if as_markdown else html_to_markdown(body)
    md_path = md_dir / f"{sid}.md"
    md_path.write_text(markdown, encoding="utf-8")
    digest = hashlib.sha256(fetched.stdout).hexdigest()
    print(f"{sid}: raw {raw_path.relative_to(ROOT)} ({len(fetched.stdout)} bytes)")
    print(f"{sid}: md  {md_path.relative_to(ROOT)} ({len(markdown)} bytes)")
    print(f"{sid}: sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
