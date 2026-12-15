#!/usr/bin/env python3
"""Assemble docs/pfct/architecture.html - the standalone architecture dossier.

Reads the inventory (explanations, dimensioning, dispositions) and the rendered
diagram SVGs, and writes one self-contained HTML file: inline CSS, inline SVG,
system fonts, no scripts and no network references. Run with a Python that has
PyYAML (the system python3 here does); this is a docs builder, not a runtime
dependency of the tool.

Usage: python3 docs/pfct/tools/build_dossier.py
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import yaml  # pyright: ignore[reportMissingModuleSource]

ROOT = Path(__file__).resolve().parents[3]
PFCT = ROOT / "docs" / "pfct"

CSS = """
:root { --fg: #1d1d1f; --muted: #5b5b60; --bg: #fdfdfc; --card: #f4f4f2; --accent: #7a4a2b; --rule: #d8d8d4; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #e8e8e4; --muted: #a0a0a0; --bg: #161615; --card: #1f1f1e; --accent: #e0a878; --rule: #333330; }
}
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 72rem; padding: 1.5rem 1.25rem 4rem; background: var(--bg); color: var(--fg);
  font: 16px/1.55 -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
h1 { font-size: 1.7rem; line-height: 1.2; margin: 0 0 .25rem; }
h2 { font-size: 1.3rem; margin: 2.5rem 0 .5rem; border-bottom: 1px solid var(--rule); padding-bottom: .3rem; }
h3 { font-size: 1.05rem; margin: 1.25rem 0 .4rem; color: var(--accent); }
.sub { color: var(--muted); margin: 0 0 1rem; }
nav.toc { background: var(--card); border-radius: .5rem; padding: .75rem 1rem; }
nav.toc ol { margin: .25rem 0; padding-left: 1.25rem; }
nav.toc a { color: inherit; }
p, li { max-width: 68ch; }
dl.explain dt { font-weight: 600; margin-top: .6rem; }
dl.explain dd { margin: .1rem 0 0 0; color: var(--muted); max-width: 68ch; }
figure { margin: 1rem 0; padding: 1rem; background: var(--card); border-radius: .5rem; overflow-x: auto; }
figure svg { max-width: 100%; height: auto; display: block; margin: 0 auto; }
figcaption { color: var(--muted); font-size: .9rem; margin-top: .5rem; }
table { border-collapse: collapse; width: 100%; font-size: .9rem; margin: .5rem 0; }
th, td { text-align: left; padding: .3rem .5rem; border-bottom: 1px solid var(--rule); vertical-align: top; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .88em; }
.adr { background: var(--card); border-radius: .5rem; padding: .75rem 1rem; margin: .75rem 0; }
.adr h3 { margin-top: 0; }
footer { margin-top: 3rem; color: var(--muted); font-size: .85rem; }
@media print { body { max-width: none; } figure { break-inside: avoid; } }
"""

ADRS = [
    (
        "ADR-1: file-based evidence store, not a database",
        "The manifest, cache, trust record, traces and falsify ledger are JSON/JSONL files under .ci-runs/. "
        "A database would add a service to install, a migration to manage and a connection to guard - to store "
        "documents that are written once and read by path. Rejected: SQLite (a dependency-shaped choice for a "
        "tool whose readers are already file-based glob/JSON code); a server database (worse). "
        "Reversal trigger: cross-run queries become slow enough at real history sizes that a manifest walk costs "
        "more than a second.",
    ),
    (
        "ADR-2: standard library first, cryptography optional",
        "Everything except Ed25519 signing runs on the stdlib. Hand-rolling Ed25519 was rejected explicitly: "
        "unaudited arithmetic between a manifest and its claim is worse than an optional dependency. "
        "Reversal trigger: a stdlib API for Ed25519 appears, or a second feature needs a third-party primitive.",
    ),
    (
        "ADR-3: named result states instead of a boolean",
        "PASS, CACHED, FLAKY, UNSTABLE, SKIP, QUARANTINED are distinct states and none folds into PASS. A boolean "
        "is simpler to render and lies by exactly the amount the tool exists to avoid. Rejected: a single success "
        "flag with a reason string (the reason is not machine-branchable). "
        "Reversal trigger: none - this is the product's invariant.",
    ),
    (
        "ADR-4: gates are entry-point plugins",
        "uses = \"name\" resolves through the llocal_ci.gates entry-point group to `python -m <module> --project-root ... --config ...`. "
        "A hardcoded dict was rejected: it is a second registry that drifts, and it means only this repository can ship a gate. "
        "Reversal trigger: a gate needs in-process access the subprocess contract cannot give.",
    ),
    (
        "ADR-5: shell execution with process groups",
        "Gates are shell commands (shell=True) started in their own session, killed by process group on timeout/cancel. "
        "Rejected: argv splitting (gates are user-authored shell, pipes included). The cost is that the direct child "
        "is a shell, which is why the group kill exists. Reversal trigger: none foreseen.",
    ),
    (
        "ADR-6: a custom in-toto predicate, not SLSA",
        "The attestation is an in-toto Statement with predicate type https://llocal-ci.dev/gates/v1. The SLSA "
        "provenance predicate describes builds, and a test-suite run is not one; a consumer's SLSA policy would "
        "accept a statement whose fields mean something else. Rejected: masquerading as SLSA for compatibility. "
        "Reversal trigger: a standard test-run predicate is published.",
    ),
]


def split_explains(text: str) -> list[tuple[str, str]]:
    """`Purpose: ... Shows: ...` -> [(label, body)], one pair per labelled part."""
    out: list[tuple[str, str]] = []
    for label in ("Purpose", "How to read", "Shows", "Evidence", "Unknown", "So what"):
        match = re.search(rf"{label}: (.*?)(?=\s(?:{'|'.join(['Purpose', 'How to read', 'Shows', 'Evidence', 'Unknown', 'So what'])}): |$)", text)
        if match and match.group(1).strip():
            out.append((label, match.group(1).strip()))
    return out


def inline_svg(path: Path, prefix: str) -> str:
    body = path.read_text(encoding="utf-8")
    body = re.sub(r"<\?xml[^>]*\?>", "", body).strip()
    # A self-contained dossier: strip any external reference a renderer emitted.
    body = re.sub(r"@import\s+url\([^)]*\);?", "", body)
    # Mermaid numbers its ids from scratch in every render (`my-svg`, node
    # ids, ...), so six inline diagrams would repeat ids and break anchors and
    # `url(#...)` references. Namespace every id, and its references, per
    # diagram. Longest first so a prefix of another id cannot half-match.
    ids = sorted(set(re.findall(r'(?<![\w-])id="([^"]+)"', body)), key=len, reverse=True)
    for value in ids:
        body = body.replace(f'id="{value}"', f'id="{prefix}-{value}"')
        body = body.replace(f'href="#{value}"', f'href="#{prefix}-{value}"')
        body = body.replace(f"url(#{value})", f"url(#{prefix}-{value})")
    return body


def bar_chart(rows: list[dict], limit: int = 12) -> str:
    rows = sorted(rows, key=lambda r: -int(r["sloc"]))[:limit]
    width, row_h, left = 640, 22, 220
    height = row_h * len(rows) + 10
    peak = max(int(r["sloc"]) for r in rows) or 1
    parts = [
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="lines of code by component">',
        f'<title>Lines of code by component (top {len(rows)})</title>',
    ]
    for i, row in enumerate(rows):
        y = i * row_h + 4
        w = int((width - left - 20) * int(row["sloc"]) / peak)
        label = html.escape(str(row["component"]))
        parts.append(f'<text x="0" y="{y + 14}" font-size="12" fill="currentColor">{label}</text>')
        parts.append(f'<rect x="{left}" y="{y + 2}" width="{w}" height="14" rx="3" fill="var(--accent)" opacity="0.75"/>')
        parts.append(f'<text x="{left + w + 6}" y="{y + 14}" font-size="12" fill="currentColor">{int(row["sloc"])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def main() -> int:
    inventory = yaml.safe_load((PFCT / "architecture-inventory.yaml").read_text(encoding="utf-8"))
    diagrams = inventory.get("diagrams") or []
    components = inventory.get("components") or []
    dimensioning = inventory.get("dimensioning") or []
    dispositions = inventory.get("dispositions_summary") or {}

    out: list[str] = []
    out.append("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">")
    out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    out.append("<title>llocal-ci - architecture dossier</title>")
    out.append(f"<style>{CSS}</style></head><body>")
    out.append("<h1>llocal-ci - architecture dossier</h1>")
    out.append(
        f'<p class="sub">Current-state model, measured {html.escape(str(inventory.get("measured_at", "")))}. '
        f'Tools: {html.escape(str(inventory.get("tools", "")))}. Generated by docs/pfct/tools/build_dossier.py '
        "from docs/pfct/architecture-inventory.yaml and the rendered diagrams.</p>"
    )
    out.append('<nav class="toc"><strong>Contents</strong><ol>')
    out.append('<li><a href="#summary">What this system is, in one page</a></li>')
    for d in diagrams:
        out.append(f'<li><a href="{html.escape(str(d["dossier_anchor"]))}">{html.escape(str(d["id"]))} - {html.escape(str(d["kind"]))} diagram</a></li>')
    out.append('<li><a href="#components-table">Component inventory and dispositions</a></li>')
    out.append('<li><a href="#dimensioning">Dimensioning</a></li>')
    out.append('<li><a href="#decisions">Decision records</a></li>')
    out.append('<li><a href="#gaps">Gaps and unknowns</a></li>')
    out.append("</ol></nav>")

    out.append('<h2 id="summary">What this system is, in one page</h2>')
    out.append(
        "<p><code>llocal-ci</code> is one CLI process that reads a declarative <code>ci.toml</code>, "
        "selects gates, executes them as shell subprocesses in their own sessions (after trust, DSN guard and "
        "optional kernel sandbox), and records a manifest of what actually happened. It has no database, no "
        "service, and no network surface except a loopback web view and the gate commands themselves. Its "
        "durable state is files under <code>.ci-runs/</code> plus an optional shared cache directory.</p>"
    )
    out.append(
        "<p>The architecture's shape is a hub and two kernels: <code>runner.py</code> is the hub between "
        "execution, cache, guard and sandbox; <code>config.py</code> (in-degree 22) and <code>history.py</code> "
        "(19) are kernels imported almost everywhere; <code>cli.py</code> is the god component (out-degree 29, "
        "<code>main()</code> 1746 lines) that orchestrates everything and is the one decomposition candidate.</p>"
    )

    for d in diagrams:
        anchor = str(d["dossier_anchor"]).lstrip("#")
        out.append(f'<h2 id="{html.escape(anchor)}">{html.escape(str(d["id"]))} - {html.escape(str(d["kind"]))} diagram</h2>')
        svg = inline_svg(ROOT / "docs" / "pfct" / str(d["svg"]), str(d["id"]))
        out.append(f'<figure>{svg}<figcaption>Source: <code>{html.escape(str(d["source"]))}</code> (Mermaid), rendered with mmdc.</figcaption></figure>')
        out.append('<dl class="explain">')
        for label, body in split_explains(str(d.get("explains", ""))):
            out.append(f"<dt>{html.escape(label)}</dt><dd>{html.escape(body)}</dd>")
        evidence = d.get("evidence") or []
        if evidence:
            out.append("<dt>Source evidence</dt><dd>" + ", ".join(f"<code>{html.escape(str(e))}</code>" for e in evidence) + "</dd>")
        out.append("</dl>")

    out.append('<h2 id="components-table">Component inventory and dispositions</h2>')
    out.append("<table><tr><th>id</th><th>component</th><th>paths</th><th>disposition</th><th>why</th></tr>")
    for c in components:
        out.append(
            f"<tr><td>{html.escape(str(c['id']))}</td><td>{html.escape(str(c['name']))}</td>"
            f"<td><code>{html.escape(', '.join(str(x) for x in c.get('paths') or []))}</code></td>"
            f"<td>{html.escape(str(c['disposition']))}</td><td>{html.escape(str(c['disposition_evidence']))}</td></tr>"
        )
    out.append("</table>")
    out.append(
        '<p>Summary: '
        + "; ".join(f"{k}: {', '.join(v) if v else 'none'}" for k, v in dispositions.items())
        + ".</p>"
    )

    out.append('<h2 id="dimensioning">Dimensioning</h2>')
    out.append(f"<figure>{bar_chart(dimensioning)}<figcaption>Physical lines per component (comments and blanks included), from ast-based measurement on 2026-12-13.</figcaption></figure>")
    out.append("<table><tr><th>component</th><th>lines</th><th>largest function</th><th>coupling in/out</th><th>churn</th><th>test adjacency</th></tr>")
    for row in dimensioning:
        coupling = row.get("coupling") or {}
        out.append(
            f"<tr><td>{html.escape(str(row['component']))}</td><td>{html.escape(str(row['sloc']))}</td>"
            f"<td><code>{html.escape('; '.join(str(x) for x in row.get('largest_functions') or []))}</code></td>"
            f"<td>{html.escape(str(coupling.get('in', '')))}/{html.escape(str(coupling.get('out', '')))}</td>"
            f"<td>{html.escape(str(row.get('churn_hotspot', '')))}</td><td>{html.escape(str(row.get('test_adjacency', '')))}</td></tr>"
        )
    out.append("</table>")

    out.append('<h2 id="decisions">Decision records</h2>')
    for title, body in ADRS:
        out.append(f'<div class="adr"><h3>{html.escape(title)}</h3><p>{html.escape(body)}</p></div>')

    out.append('<h2 id="gaps">Gaps and unknowns</h2><ul>')
    out.append("<li>No complexity tool for Python was installed, so function spans from <code>ast</code> stand in for cyclomatic complexity. Recorded, not remedied by installation.</li>")
    out.append("<li>Dynamic imports are seen by the AST walk, but their runtime condition is not modelled.</li>")
    out.append("<li>Gate commands' own external dependencies are invisible by design; the context diagram stops at the shell.</li>")
    out.append("<li>There is no retention policy for <code>.ci-runs/</code>; nothing prunes old runs.</li>")
    out.append("<li>No trial accounts were run for competing products in this session; competitor behaviour is documented from their docs, not observed.</li>")
    out.append("</ul>")

    out.append("<footer>Generated from the inventory; edit the YAML or the .mmd sources, then regenerate. No network references, no scripts.</footer>")
    out.append("</body></html>")
    target = PFCT / "architecture.html"
    target.write_text("\n".join(out), encoding="utf-8")
    print(f"wrote {target.relative_to(ROOT)} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
