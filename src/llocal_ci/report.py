"""Render a recorded run as a self-contained HTML document.

A terminal summary is evidence for the person who watched the run. Attaching it
to a pull request needs an artifact, and the difference is not cosmetic: a
reviewer reading "3 failed" has to take the reporter's word, while a document
with the failing gate's output in it does not.

Four rules, each a way a report like this goes wrong:

**Self-contained.** One file, no stylesheet link, no font, no CDN, no script. A
report that fetches anything is a report that renders as unstyled text the day
the URL rots — and a CI artifact is read years after it was written, which is
exactly when a CDN link is dead.

**Escaped.** A log is arbitrary bytes from a failing suite, and a test that
prints `<script>` is a test that prints a script. Unescaped, that document
executes whatever the log says in the browser of whoever opens it — including
the reviewer who was sent the link. Every interpolation goes through `html.escape`.

**Redacted.** The same `redact_log` the terminal path uses. A failing suite
prints its own config, and a report is the artifact most likely to be pasted
into a bug report, so the credential that would have gone to scrollback would
here go somewhere durable.

**Honest about being a view.** Logs are tails, not the whole log, and the report
says so with the path and the line count. A report that silently truncates
teaches its reader to trust a document that is missing the line they needed.
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

from .history import gate_rows, seconds_of, stamp_of
from .runner import redact_log

#: How much of each log to embed. The failing line is almost always near the
#: end, and a report that inlines a 200 MB log is a report nobody can open.
TAIL_LINES = 60

#: Statuses that read as a problem and get the attention colour.
_BAD = frozenset({"FAIL", "UNSTABLE"})
#: Statuses that are not a pass and not a failure. Rendered in a third colour,
#: because folding them into either one is the failure this tool exists to catch.
_NEUTRAL = frozenset({"SKIP", "CACHED", "FLAKY", "QUARANTINED"})
#: The one status that is a pass. Enumerated so that everything else — including
#: a status this build has never heard of — falls through to neutral.
_PASS = frozenset({"PASS"})

_CSS = """
:root { color-scheme: light dark; --bg:#fff; --fg:#1a1a1a; --muted:#666;
        --line:#e0e0e0; --pass:#0a7b34; --fail:#b3261e; --warn:#8a6100;
        --panel:#f7f7f7; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#16181c; --fg:#e8e8e8; --muted:#9aa0a6; --line:#33373d;
          --pass:#5bd07f; --fail:#ff6b5e; --warn:#e0b341; --panel:#1e2126; }
}
* { box-sizing: border-box; }
body { margin:0 auto; padding:2rem 1rem; max-width:60rem; background:var(--bg);
       color:var(--fg); font:15px/1.55 ui-monospace, SFMono-Regular, Menlo,
       Consolas, monospace; }
h1 { font-size:1.3rem; margin:0 0 .25rem; }
h2 { font-size:1rem; margin:2rem 0 .5rem; border-bottom:1px solid var(--line);
     padding-bottom:.3rem; }
.sub { color:var(--muted); margin:0 0 1.5rem; font-size:.85rem; }
table { border-collapse:collapse; width:100%; margin:0 0 1rem; }
th, td { text-align:left; padding:.35rem .5rem; border-bottom:1px solid var(--line);
         vertical-align:top; }
th { color:var(--muted); font-weight:600; font-size:.8rem;
     text-transform:uppercase; letter-spacing:.04em; }
td.num { text-align:right; white-space:nowrap; }
.pass { color:var(--pass); font-weight:600; }
.fail { color:var(--fail); font-weight:600; }
.muted { color:var(--muted); }
.warn { color:var(--warn); font-weight:600; }
pre { background:var(--panel); border:1px solid var(--line); border-radius:4px;
      padding:.6rem .75rem; overflow-x:auto; white-space:pre-wrap;
      word-break:break-word; margin:.25rem 0 0; font-size:.82rem; }
details { margin:.35rem 0; }
summary { cursor:pointer; }
.note { background:var(--panel); border-left:3px solid var(--warn);
        padding:.6rem .75rem; margin:1rem 0; font-size:.85rem; }
dl { display:grid; grid-template-columns:max-content 1fr; gap:.2rem 1rem;
     margin:0; font-size:.85rem; }
dt { color:var(--muted); }
dd { margin:0; overflow-wrap:anywhere; }
"""


def _e(value: object) -> str:
    """Escape for HTML text. Every interpolation goes through this.

    A log tail is arbitrary bytes from a failing suite. A test that prints
    `<script>alert(1)</script>` is a test that prints a script, and an
    unescaped report runs it in the browser of whoever was sent the link.
    """
    return html.escape(str(value), quote=True)


def _status_class(status: str) -> str:
    """The CSS class for a status, defaulting to **neutral**, never to pass.

    The default was `pass`, so `ERROR`, a typo, or the empty string rendered in
    the same green as a verified gate. A status this build does not recognise is
    the one case where the colour must not assert anything: the whole document
    exists to separate "verified" from everything else, and an unknown word
    landing on the green side is that separation failing in the one place a
    reader scans first.
    """
    if status in _BAD:
        return "fail"
    if status in _PASS:
        return "pass"
    return "warn"


def _resolve_log(run_dir: Path, log: str) -> Path:
    """Where a recorded log path points, from a run directory that has moved.

    A log is recorded as `str(r.log)`, which is relative whenever the run was
    invoked with a relative `--run-dir` — `.ci-runs/r1/a.log`, the natural
    spelling. Resolving that against `run_dir` doubles the prefix
    (`.ci-runs/.ci-runs/r1/a.log`) and every gate's output is dropped, which is
    the report silently missing the line the reader came for.

    So a relative path is tried against the run directory's *parent* first — the
    directory the run was actually invoked from — then against the run directory
    itself, then left as-is so the caller reports it missing rather than
    resolving to something else. Absolute paths, and run directories that have
    not moved, are unaffected.
    """
    path = Path(log)
    if path.is_absolute():
        return path
    for candidate in (run_dir.parent / path, run_dir / path):
        if candidate.exists():
            return candidate
    return run_dir / path


def _tail(path: Path, lines: int = TAIL_LINES) -> tuple[str, int, bool]:
    """The last `lines` of a log, its total line count, and whether it was cut.

    The count and the flag exist so the report can say what it is not showing.
    A report that silently truncates teaches its reader to trust a document that
    is missing the line they needed.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            window: list[str] = []
            total = 0
            for line in handle:
                total += 1
                window.append(line)
                if len(window) > lines:
                    del window[0]
    except OSError:
        return "", 0, False
    return "".join(window), total, total > len(window)


def _duration(entry: dict) -> str:
    """A gate's recorded duration, or a word saying there is not one.

    `seconds_of` answers `None` for a value it cannot read, and the old
    `or 0.0` turned that into `0.00s` — a measurement the manifest does not
    contain. A zero is the one duration that means something specific here (the
    gate exited instantly), so substituting it for an unreadable field states
    the opposite of what is known.
    """
    seconds = seconds_of(entry)
    return "not recorded" if seconds is None else f"{float(seconds):.2f}s"


def _gate_rows(data: dict, run_dir: Path) -> list[str]:
    rows: list[str] = []
    for entry in gate_rows(data):
        status = str(entry.get("status", ""))
        detail = entry.get("detail") or entry.get("reason") or ""
        rows.append(
            "<tr>"
            f'<td>{_e(entry.get("name", ""))}</td>'
            f'<td class="{_status_class(status)}">{_e(status)}</td>'
            f'<td class="num">{_e(_duration(entry))}</td>'
            f"<td>{_e(detail)}</td>"
            "</tr>"
        )
        log = entry.get("log")
        if not log:
            continue
        path = _resolve_log(run_dir, str(log))
        tail, total, cut = _tail(path)
        if not tail:
            # No output to show, and *why* is two different facts. The row is
            # kept and the absence named, because this module's own use case is
            # "a CI artifact read years after it was written": an archived or
            # copied run directory has log paths that no longer resolve, and
            # dropping the block left a FAIL row with no output and nothing
            # saying output exists but is missing.
            #
            # A path that does not exist and a path that cannot be read are not
            # the same claim, and one message covered both. An unreadable log
            # fell to a bare `continue` — no block at all — so the reader
            # concluded the gate printed nothing, while the message that *does*
            # mention unreadability printed for the file that is simply absent.
            reason = (
                f"log not found at {_e(log)} — it was recorded but is not readable "
                "from here"
                if not path.exists()
                else f"log at {_e(log)} exists but could not be read — the output is "
                "recorded and this document cannot show it"
            )
            rows.append(
                f'<tr><td colspan="4"><details><summary>{_e(entry.get("name", ""))} output'
                f'</summary><div class="muted">{reason}</div></details></td></tr>'
            )
            continue
        shown = redact_log(tail)
        note = (
            f'<div class="muted">showing the last {TAIL_LINES} of {total} lines — '
            f"full log: {_e(log)}</div>"
            if cut
            else f'<div class="muted">{total} line(s) — {_e(log)}</div>'
        )
        rows.append(
            f'<tr><td colspan="4"><details><summary>{_e(entry.get("name", ""))} output'
            f"</summary>{note}<pre>{_e(shown)}</pre></details></td></tr>"
        )
    return rows


def _count(counts: dict, key: str) -> str:
    """`"3 passed"`, or `"passed: not recorded"` when the manifest has no count.

    A manifest with no `counts` key rendered "0 passed · 0 failed · 0 skipped"
    beside a FAIL row. Zero is a measurement; the absence of one is not, and
    printing it as zero is the same substitution this tool refuses everywhere
    else. A foreign producer or an older format is exactly when this happens.
    """
    value = counts.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{key}: not recorded"
    return f"{value} {key}"


def render(run_dir: Path, run_id: str) -> str:
    """The whole document for one recorded run, or for the latest.

    Read from the manifest rather than from a live `Run`, so the report is
    reproducible for any run in the history — including one whose process ended
    hours ago, which is when somebody actually wants to look at it.
    """
    if run_id in ("", "latest"):
        run_id = latest(run_dir)
    manifest = run_dir / run_id / "manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReportError(f"cannot read {manifest}: {exc}") from exc
    # A manifest that parses is not a manifest that is an object. `[1,2,3]` is
    # valid JSON and `data.get` on it raised `AttributeError` out of the CLI as
    # a traceback, which `main` reports as exit **1** — the tool's own code for
    # "a gate failed, the tree is broken". A malformed manifest is a fact about
    # the run directory, not about the tree, and it is a `ReportError` like the
    # unreadable case one line up.
    if not isinstance(data, dict):
        raise ReportError(
            f"{manifest} is not a manifest: it parses as {type(data).__name__}, "
            "not an object. Delete the run or re-run it."
        )

    counts = data.get("counts")
    counts = counts if isinstance(counts, dict) else {}
    gates = data.get("gates", [])
    # The run's own changed-file list, from the manifest. This used to call
    # `_changed_files(root)` and read the working tree *now*, which is a fact
    # about the renderer's checkout and not about the run: a run recorded on a
    # dirty tree rendered after the change was committed printed no note at all,
    # and a run recorded clean rendered after any later edit printed "This run
    # verified a dirty tree" for a run that verified nothing of the kind. A
    # report is read months later, which is exactly when the two diverge.
    recorded = data.get("changed")
    changed = [str(f) for f in recorded] if isinstance(recorded, list) else []

    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_e(data.get('project') or 'run')} — llocal-ci {_e(run_id)}</title>",
        f"<style>{_CSS}</style>",
        "</head><body>",
        f"<h1>{_e(data.get('project') or 'run')} — {_e(run_id)}</h1>",
        f'<p class="sub">exit {_e(data.get("exit_code", ""))} · '
        f"{_e(_count(counts, 'passed'))} · {_e(_count(counts, 'failed'))} · "
        f"{_e(_count(counts, 'skipped'))} · {_e(len(gates))} gate(s)</p>",
        "<h2>What produced this</h2>",
        "<dl>",
        f"<dt>tree</dt><dd>{_e(data.get('tree', ''))}</dd>",
        f"<dt>config</dt><dd>{_e(data.get('config', ''))} "
        f"({_e(data.get('config_sha256', ''))})</dd>",
        f"<dt>started</dt><dd>{_e(data.get('started', ''))}</dd>",
        f"<dt>finished</dt><dd>{_e(data.get('finished', ''))}</dd>",
        "</dl>",
    ]
    if data.get("env"):
        parts.append("<h2>Declared environment (credentials masked)</h2><dl>")
        for key, value in sorted(data["env"].items()):
            parts.append(f"<dt>{_e(key)}</dt><dd>{_e(value)}</dd>")
        parts.append("</dl>")
    if changed:
        parts.append(
            f'<div class="note">This run verified a <strong>dirty tree</strong>: '
            f"{_e(len(changed))} file(s) were uncommitted when it ran. The tree "
            f"hash {_e(data.get('tree', ''))} is the identity of what was "
            "verified, not a commit.</div>"
        )
        parts.append("<h2>Changed files</h2><pre>" + _e("\n".join(changed)) + "</pre>")

    parts.append("<h2>Gates</h2>")
    parts.append(
        "<table><thead><tr><th>gate</th><th>status</th><th>time</th>"
        "<th>detail</th></tr></thead><tbody>"
    )
    parts.extend(_gate_rows(data, run_dir))
    parts.append("</tbody></table>")
    parts.append(
        '<p class="sub">Logs are tails. This document is a view of the evidence, '
        "not the evidence: the run directory holds the full logs and the manifest "
        "this was rendered from.</p>"
    )
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


class ReportError(Exception):
    """The run cannot be read, or there is no run to read."""


def latest(run_dir: Path) -> str:
    """The newest recorded run id, or `ReportError` when there is none.

    "Newest" is decided by the recorded start stamp, which means an unreadable
    manifest cannot be placed in the order at all. Skipping it is right; the
    *silent* skip was not. A newer run whose manifest could not be read dropped
    out, so `--report` — which is what an operator reaches for when something
    went wrong — rendered the second-newest run and said nothing about the one
    they were asking for. That is the same substitution as everywhere else in
    this module: an absence presented as an answer. It is named on stderr, and
    the report still renders, because refusing to show any run because one is
    damaged is the opposite failure.
    """
    found = []
    unreadable: list[str] = []
    for path in sorted(run_dir.glob("*/manifest.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable.append(path.parent.name)
            continue
        if isinstance(data, dict):
            found.append((stamp_of(data), path.parent.name))
        else:
            unreadable.append(path.parent.name)
    if not found:
        if unreadable:
            raise ReportError(
                f"no readable run under {run_dir}: "
                + ", ".join(sorted(unreadable))
                + " hold a manifest that cannot be read"
            )
        raise ReportError(f"no recorded run under {run_dir}")
    if unreadable:
        print(
            f"warning: {len(unreadable)} run(s) under {run_dir} have an unreadable "
            f"manifest and are not in the ordering ({', '.join(sorted(unreadable))})"
            " — the run below is the newest *readable* one, which may not be the "
            "newest run.",
            file=sys.stderr,
        )
    found.sort()
    return found[-1][1]


def write(run_dir: Path, run_id: str, destination: Path | None) -> int:
    """Render one run's report to `destination`, or stdout when it is None."""
    try:
        document = render(run_dir, run_id)
    except ReportError as exc:
        print(f"cannot report: {exc}")
        return 2
    if destination is None:
        print(document, end="")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(document, encoding="utf-8")
        print(f"wrote {destination}")
    return 0
