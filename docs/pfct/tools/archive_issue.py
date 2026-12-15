#!/usr/bin/env python3
"""Archive one GitHub issue (body + comments) as a research source.

User-authored issue threads are the closest thing to user voice this run can
get: they are the users' own words about the product, not a vendor's summary.
Written to docs/research/sources/raw/<id>.json and md/<id>.md, like every other
source.

Usage: archive_issue.py <source-id> <owner/repo> <number>
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCES = ROOT / "docs" / "research" / "sources"


def gh(*args: str) -> str:
    done = subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"gh api {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    sid, repo, number = sys.argv[1], sys.argv[2], sys.argv[3]
    issue = json.loads(gh(f"repos/{repo}/issues/{number}"))
    comments = json.loads(gh(f"repos/{repo}/issues/{number}/comments"))
    payload = {"issue": issue, "comments": comments}

    raw_dir, md_dir = SOURCES / "raw", SOURCES / "md"
    raw_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{sid}.json"
    body = json.dumps(payload, indent=2)
    raw_path.write_text(body, encoding="utf-8")

    lines = [
        f"# {issue.get('title', '')}",
        "",
        f"GitHub issue {repo}#{number}, opened by {issue.get('user', {}).get('login', '')} "
        f"on {issue.get('created_at', '')}, state {issue.get('state', '')}.",
        "",
        "## Issue body",
        "",
        issue.get("body") or "(empty)",
    ]
    for index, comment in enumerate(comments, 1):
        lines += [
            "",
            f"## Comment {index} - {comment.get('user', {}).get('login', '')} "
            f"({comment.get('created_at', '')})",
            "",
            comment.get("body") or "(empty)",
        ]
    md_path = md_dir / f"{sid}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"{sid}: raw {raw_path.relative_to(ROOT)} ({len(body)} bytes)")
    print(f"{sid}: md  {md_path.relative_to(ROOT)}")
    print(f"{sid}: sha256 {hashlib.sha256(body.encode()).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
