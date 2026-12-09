"""JUnit / SARIF exports: projections of recorded runs, not a second truth.

Both formats are rendered from the run's own manifest — the same file
`--report`, `--metrics`, and `--attest` read — so an export cannot claim a
result the run did not record. Statuses keep their identity: a CACHED gate is
a pass *with* its `llocal_ci.status` property, a QUARANTINED gate is a skip
*with* its dates, and nothing that is not a plain pass is rendered as one.

Redaction applies exactly where the terminal path applies it: log tails pass
through `runner.redact_log`, and no credential-shaped string reaches an
export.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .history import gate_rows
from .report import _resolve_log, _tail
from .runner import redact_log

#: Lines of a failing log carried into an export. The terminal path shows a
#: tail; an export shows the same tail, redacted, and says nothing else.
TAIL_LINES = 20


class ExportError(Exception):
    """A named run-id or manifest that cannot be read or exported."""


def load_run(run_dir: Path, run_id: str) -> tuple[dict[str, Any], str]:
    """The manifest for `run_id` (or the newest readable run), as a dict."""
    from .report import ReportError, latest

    if run_id == "latest":
        try:
            resolved = latest(run_dir)
        except ReportError as exc:
            raise ExportError(str(exc)) from exc
    else:
        resolved = run_id
    path = run_dir / resolved / "manifest.json"
    if not path.is_file():
        raise ExportError(f"no manifest for run {resolved!r} under {run_dir}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExportError(f"cannot read the manifest for run {resolved!r}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ExportError(f"the manifest for run {resolved!r} is not an object")
    return manifest, resolved


def _log_tail(run_dir: Path, row: dict[str, Any], lines: int = TAIL_LINES) -> str:
    """The redacted tail of a gate's recorded log, or `""` when absent."""
    log = row.get("log")
    if not log:
        return ""
    path = _resolve_log(run_dir, str(log))
    text, _total, _cut = _tail(path, lines)
    return redact_log(text) if text else ""


def _status(row: dict[str, Any]) -> str:
    return str(row.get("status", ""))


def _quarantined(row: dict[str, Any]) -> bool:
    return bool(row.get("quarantined_until"))


def render_junit(manifest: dict[str, Any], run_dir: Path, *, run_id: str = "") -> str:
    """The run as JUnit XML (Jenkins/xUnit compatible).

    Status mapping, per the tool's decision record: PASS renders bare; CACHED
    and FLAKY render as passes carrying their `llocal_ci.status` property (a
    plain pass would misreport them); UNSTABLE and FAIL render as failures
    (FAIL with a type naming its cause); SKIP renders as skipped; QUARANTINED
    renders as skipped carrying its dates. `errors` stays 0: a contract breach
    or a cancellation is a failure of the gate, reported as one, not an
    infrastructure error of the suite.
    """
    rows = gate_rows(manifest)
    tests = len(rows)
    failures = sum(1 for r in rows if _status(r) in ("FAIL", "UNSTABLE"))
    skipped = sum(1 for r in rows if _status(r) == "SKIP" or _quarantined(r))
    time = round(sum(float(r.get("seconds", 0) or 0) for r in rows), 3)

    props = {
        "run_id": run_id,
        "commit": str(manifest.get("commit", "")),
        "tree": str(manifest.get("tree", "")),
        "config": str(manifest.get("config", "")),
        "exit_code": str(manifest.get("exit_code", "")),
    }
    lines = [
        f'<testsuites name="llocal-ci" tests="{tests}" failures="{failures}" '
        f'errors="0" skipped="{skipped}" time="{time}">'
    ]
    lines.append(
        f"  <testsuite name={quoteattr(str(manifest.get('project', 'project')))} "
        f'tests="{tests}" failures="{failures}" errors="0" skipped="{skipped}" time="{time}">'
    )
    lines.append("    <properties>")
    for key, value in props.items():
        lines.append(f"      <property name={quoteattr(key)} value={quoteattr(value)}/>")
    lines.append("    </properties>")

    for row in rows:
        name = str(row.get("name", ""))
        status = _status(row)
        seconds = round(float(row.get("seconds", 0) or 0), 3)
        lines.append(
            f"    <testcase name={quoteattr(name)} "
            f"classname={quoteattr(str(manifest.get('project', 'project')))} "
            f'time="{seconds}">'
        )
        children = _junit_children(row, run_dir, status)
        lines.extend(children)
        lines.append("    </testcase>")

    lines.append("  </testsuite>")
    lines.append("</testsuites>")
    return "\n".join(lines) + "\n"


def _junit_children(row: dict[str, Any], run_dir: Path, status: str) -> list[str]:
    out: list[str] = []
    props: dict[str, str] = {}
    if _quarantined(row):
        props["llocal_ci.status"] = "QUARANTINED"
        props["llocal_ci.quarantined_until"] = str(row.get("quarantined_until", ""))
    if status == "CACHED":
        props["llocal_ci.status"] = "CACHED"
        props["llocal_ci.cached_from"] = str(row.get("cached_from", ""))
    elif status == "FLAKY":
        props["llocal_ci.status"] = "FLAKY"
        props["llocal_ci.attempts"] = str(row.get("attempts", 1))

    if props:
        out.append("      <properties>")
        for key, value in props.items():
            out.append(f"        <property name={quoteattr(key)} value={quoteattr(value)}/>")
        out.append("      </properties>")

    if status == "SKIP":
        reason = str(row.get("reason", "")) or "skipped"
        out.append(f"      <skipped message={quoteattr(reason)}/>")
        return out
    if _quarantined(row):
        until = str(row.get("quarantined_until", ""))
        reason = str(row.get("reason", ""))
        message = f"QUARANTINED until {until}" + (f": {reason}" if reason else "")
        out.append(f"      <skipped message={quoteattr(message)}/>")
        return out
    if status == "UNSTABLE":
        detail = str(row.get("detail", "")) or "repeated runs disagreed"
        out.append(f'      <failure message="UNSTABLE" type="unstable">{escape(detail)}</failure>')
        return out
    if status == "FAIL":
        reason = str(row.get("reason", "")) or str(row.get("detail", "")) or "failed"
        kind = "fail"
        if row.get("timed_out"):
            kind = "timeout"
        if row.get("contract_breach"):
            kind = "contract_breach"
        if row.get("cancelled"):
            kind = "cancelled"
        out.append(
            f"      <failure message={quoteattr(reason)} type={quoteattr(kind)}>"
            f"{escape(reason)}</failure>"
        )
        tail = _log_tail(run_dir, row)
        if tail:
            out.append(f"      <system-err>{escape(tail)}</system-err>")
        return out
    if status == "CACHED" or status == "FLAKY":
        # A pass that is not a plain pass carries its note in the log.
        note = row.get("reason") or row.get("cached_from") or status
        out.append(f"      <system-out>{escape(str(note))}</system-out>")
        return out
    # PASS: bare.
    return out


#: The rule vocabulary SARIF consumers map against. The five gate rules are
#: the ones a recorded run can source; the advisory codes (contract proves,
#: coverage, guard) belong to `--doctor`'s vocabulary and are not emitted by
#: an export, because the manifest does not record them and an export must
#: not claim evidence the run did not keep.
SARIF_RULES = (
    ("llocal-ci/gate/fail", "A gate failed: the tree is broken at this run."),
    ("llocal-ci/gate/unstable", "Repeated runs of the gate disagreed; the run fails."),
    ("llocal-ci/gate/skip", "The gate was skipped for an unmet need; never a pass."),
    ("llocal-ci/gate/contract-breach", "The gate exited a code it did not declare."),
    ("llocal-ci/gate/quarantined", "The gate failed but is excused until a date."),
)

#: Where SARIF levels come from, per the decision record: errors for what
#: fails the run, warnings for what is excused or advisory.
_LEVELS = {
    "FAIL": "error",
    "UNSTABLE": "error",
    "SKIP": "warning",
}


def render_sarif(manifest: dict[str, Any], run_dir: Path, *, run_id: str = "") -> str:
    """The run as SARIF 2.1.0: one result per non-pass gate, locations omitted.

    Locations are omitted because the manifest records no file/line for a
    failure, and a fabricated location is a claim the evidence does not make.
    A plain PASS produces no result; CACHED/FLAKY produce none either, their
    properties living in the JUnit export where consumers ask for them.
    """
    rows = gate_rows(manifest)
    results: list[dict[str, Any]] = []
    for row in rows:
        status = _status(row)
        if _quarantined(row):
            rule = "llocal-ci/gate/quarantined"
            level = "warning"
            text = f"{row.get('name')}: quarantined until {row.get('quarantined_until')}"
        elif status == "FAIL":
            if row.get("contract_breach"):
                rule = "llocal-ci/gate/contract-breach"
            else:
                rule = "llocal-ci/gate/fail"
            level = "error"
            text = f"{row.get('name')}: {row.get('reason') or row.get('detail') or 'failed'}"
        elif status == "UNSTABLE":
            rule = "llocal-ci/gate/unstable"
            level = "error"
            text = f"{row.get('name')}: repeated runs disagreed"
        elif status == "SKIP":
            rule = "llocal-ci/gate/skip"
            level = "warning"
            text = f"{row.get('name')}: skipped: {row.get('reason') or 'unmet need'}"
        else:
            continue  # PASS/CACHED/FLAKY: no SARIF result, by design
        results.append(
            {
                "ruleId": rule,
                "level": level,
                "message": {"text": text},
            }
        )

    doc = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "llocal-ci",
                        "informationUri": "https://github.com/opencode-ai/llocal-ci",
                        "version": str(run_id),
                        "rules": [
                            {"id": rid, "shortDescription": {"text": desc}}
                            for rid, desc in SARIF_RULES
                        ],
                    }
                },
                "results": results,
            }
        ],
    }
    return json.dumps(doc, indent=2) + "\n"


def write(doc: str, destination: Path | None) -> int:
    """Write an export to `destination`, or stdout when it is None."""
    if destination is None:
        print(doc, end="")
        return 0
    destination.write_text(doc, encoding="utf-8")
    return 0
