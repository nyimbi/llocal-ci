"""Trend/regression summary over recorded run history.

Read-only: answers "did this get worse since the last known-good point" without
running gates and without reading config. It reads the same manifests
`--history` reads and derives rates from the manifest's own gate rows, so a
trend cannot claim a result the run did not record.

Windowing (fixed by plan):
- A = runs since `last-green` (the runs after the most recent exit_code==0 run),
  or the last N runs, or runs since a named run id.
- B = the previous window of the same size.
- No history => exit 3 with a truthful message.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .history import _manifests, gate_rows, seconds_of


class TrendError(Exception):
    """A trend question that cannot be answered from the history on disk."""


def _exit_code(manifest: dict) -> int | None:
    value = manifest.get("exit_code")
    return value if isinstance(value, int) else None


def _run_id(manifest: dict) -> str:
    rid = manifest.get("run_id")
    if isinstance(rid, str) and rid:
        return rid
    path = manifest.get("_path", "")
    return Path(str(path)).parent.name if path else ""


def _parse_since(value: str) -> str | int:
    if value == "last-green":
        return "last-green"
    if value.isdigit():
        n = int(value)
        if n <= 0:
            raise TrendError("--since N must be a positive integer")
        return n
    return value


def _windows(
    manifests_newest_first: list[dict], since: str | int
) -> tuple[list[dict], list[dict], dict[str, Any]]:
    """Return (A, B, window_meta). Both windows are newest-first lists."""
    if not manifests_newest_first:
        raise TrendError("no history to trend: there are no readable manifests")

    if since == "last-green":
        # A = runs after the most recent green run. The green run itself is the
        # baseline boundary (excluded from A, like "since"). If no green exists,
        # A is the whole history (there is no known-good baseline).
        green_index = None
        for i, manifest in enumerate(manifests_newest_first):
            if _exit_code(manifest) == 0:
                green_index = i
                break
        if green_index is None:
            window_a = list(manifests_newest_first)
            baseline = None
        else:
            window_a = list(manifests_newest_first[:green_index])
            baseline = _run_id(manifests_newest_first[green_index])
        size = len(window_a)
        rest = manifests_newest_first[green_index + 1 :] if green_index is not None else []
        window_b = list(rest[:size]) if size else []
        meta = {
            "since": "last-green",
            "baseline_run_id": baseline,
            "size_a": len(window_a),
            "size_b": len(window_b),
        }
        return window_a, window_b, meta

    if isinstance(since, int):
        n = since
        window_a = list(manifests_newest_first[:n])
        window_b = list(manifests_newest_first[n : n + len(window_a)])
        meta = {
            "since": n,
            "baseline_run_id": None,
            "size_a": len(window_a),
            "size_b": len(window_b),
        }
        return window_a, window_b, meta

    # run id
    wanted = str(since)
    index = None
    for i, manifest in enumerate(manifests_newest_first):
        if _run_id(manifest) == wanted:
            index = i
            break
    if index is None:
        raise TrendError(f"no run named {wanted!r} in the readable history")
    # A = runs newer than the named run (excluding it), like "since that run".
    window_a = list(manifests_newest_first[:index])
    size = len(window_a)
    # B = the named run plus the (size-1) runs before it, same-sized baseline.
    window_b = (
        list(manifests_newest_first[index : index + size])
        if size
        else [manifests_newest_first[index]]
    )
    meta = {
        "since": wanted,
        "baseline_run_id": wanted,
        "size_a": len(window_a),
        "size_b": len(window_b),
    }
    return window_a, window_b, meta


def _gate_stats(manifests: list[dict]) -> dict[str, dict[str, Any]]:
    """Per-gate rates/durations over a window (newest-first manifests)."""
    counts: dict[str, dict[str, int]] = {}
    durations: dict[str, list[float]] = {}
    for manifest in manifests:
        for entry in gate_rows(manifest):
            name = entry.get("name", "")
            if not isinstance(name, str) or not name:
                continue
            row = counts.setdefault(
                name,
                {
                    "runs": 0,
                    "pass": 0,
                    "fail": 0,
                    "flake": 0,
                    "unstable": 0,
                    "skip": 0,
                    "cached": 0,
                },
            )
            row["runs"] += 1
            status = str(entry.get("status", ""))
            key = {
                "PASS": "pass",
                "FAIL": "fail",
                "FLAKY": "flake",
                "UNSTABLE": "unstable",
                "SKIP": "skip",
                "CACHED": "cached",
            }.get(status)
            if key:
                row[key] += 1
            seconds = seconds_of(entry)
            if seconds is not None and status in ("PASS", "FAIL", "FLAKY", "UNSTABLE"):
                durations.setdefault(name, []).append(seconds)
    out: dict[str, dict[str, Any]] = {}
    for name, row in counts.items():
        observed = row["pass"] + row["fail"] + row["flake"] + row["unstable"]
        series = sorted(durations.get(name, []))
        median = series[len(series) // 2] if series else 0.0
        if len(series) >= 5:
            p95 = series[min(len(series) - 1, int(len(series) * 0.95))]
        else:
            p95 = series[-1] if series else 0.0
        out[name] = {
            "name": name,
            "runs": row["runs"],
            "observed": observed,
            "pass_rate": (row["pass"] / observed) if observed else 0.0,
            "fail_rate": (row["fail"] / observed) if observed else 0.0,
            "flake_rate": (row["flake"] / observed) if observed else 0.0,
            "unstable_rate": (row["unstable"] / observed) if observed else 0.0,
            "median_seconds": median,
            "p95_seconds": p95,
            "failures": row["fail"],
        }
    return out


def build(run_dir: Path, *, since: str = "last-green") -> dict[str, Any]:
    """Compute the trend document. Raises TrendError on bad input/no history."""
    wanted = _parse_since(since)
    manifests = _manifests(run_dir)  # oldest-first
    manifests_newest = list(reversed(manifests))
    window_a, window_b, window_meta = _windows(manifests_newest, wanted)
    a = _gate_stats(window_a)
    b = _gate_stats(window_b)
    names = sorted(set(a) | set(b))
    gates: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for name in names:
        empty = {
            "pass_rate": 0.0,
            "fail_rate": 0.0,
            "flake_rate": 0.0,
            "unstable_rate": 0.0,
            "median_seconds": 0.0,
            "p95_seconds": 0.0,
            "observed": 0,
            "failures": 0,
        }
        sa = a.get(name, empty)
        sb = b.get(name, empty)
        keys = (
            "observed",
            "pass_rate",
            "fail_rate",
            "flake_rate",
            "unstable_rate",
            "median_seconds",
            "p95_seconds",
        )
        row = {
            "name": name,
            "window_a": {k: sa[k] for k in keys},
            "window_b": {k: sb[k] for k in keys},
            "delta": {
                "pass_rate": sa["pass_rate"] - sb["pass_rate"],
                "fail_rate": sa["fail_rate"] - sb["fail_rate"],
                "flake_rate": sa["flake_rate"] - sb["flake_rate"],
                "unstable_rate": sa["unstable_rate"] - sb["unstable_rate"],
                "median_seconds": sa["median_seconds"] - sb["median_seconds"],
                "p95_seconds": sa["p95_seconds"] - sb["p95_seconds"],
            },
        }
        gates.append(row)
        # Regressions (explicit, per plan):
        # - new failures (fail in A, no fail in B)
        if sa["failures"] > 0 and sb["failures"] == 0 and sa["observed"] > 0:
            regressions.append(
                {
                    "gate": name,
                    "kind": "new_failure",
                    "message": f"{name} failed in window A but not in window B",
                }
            )
        # - flaky increase > 0.1 absolute
        if (sa["flake_rate"] - sb["flake_rate"]) > 0.1:
            rise = (sa["flake_rate"] - sb["flake_rate"]) * 100
            regressions.append(
                {
                    "gate": name,
                    "kind": "flake_rate",
                    "message": f"{name} flake rate rose by {rise:.0f} percentage points",
                }
            )
        # - p95 duration increase > 25% and absolute > 2s
        delta_p95 = sa["p95_seconds"] - sb["p95_seconds"]
        baseline = sb["p95_seconds"]
        if sa["p95_seconds"] > baseline * 1.25 and delta_p95 > 2.0 and baseline > 0:
            regressions.append(
                {
                    "gate": name,
                    "kind": "slower_p95",
                    "message": (
                        f"{name} p95 rose from {sb['p95_seconds']:.1f}s to {sa['p95_seconds']:.1f}s"
                    ),
                }
            )
    return {
        "kind": "trend",
        "exit_code": 0,
        "window": window_meta,
        "gates": gates,
        "regressions": regressions,
    }


def render(doc: dict[str, Any]) -> str:
    window = doc.get("window", {})
    lines = [
        "trend since "
        f"{window.get('since')!s} (A={window.get('size_a', 0)} runs, "
        f"B={window.get('size_b', 0)} runs)",
    ]
    baseline = window.get("baseline_run_id")
    if baseline:
        lines.append(f"baseline: {baseline}")
    regs = doc.get("regressions", [])
    if regs:
        lines.append("regressions:")
        for item in regs:
            lines.append(f"  - {item['message']}")
    else:
        lines.append("regressions: none detected")
    lines.append("")
    lines.append(
        f"{'gate':24} {'passA':>7} {'passB':>7} {'dPass':>7} {'p95A':>8} {'p95B':>8} {'dP95':>8}"
    )
    for row in doc.get("gates", []):
        a = row["window_a"]
        b = row["window_b"]
        d = row["delta"]
        lines.append(
            f"{row['name']:24} {a['pass_rate'] * 100:>6.0f}% "
            f"{b['pass_rate'] * 100:>6.0f}% {d['pass_rate'] * 100:>+6.0f}% "
            f"{a['p95_seconds']:>7.2f}s {b['p95_seconds']:>7.2f}s "
            f"{d['p95_seconds']:>+7.2f}s"
        )
    return "\n".join(lines)
