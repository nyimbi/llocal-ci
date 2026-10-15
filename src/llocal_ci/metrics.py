"""Export the run history as metrics, so CI health is a time series.

A terminal table answers "is this gate healthy" for the moment it is printed,
and the failure this module exists for is the one nobody is looking at: a suite
that got four times slower over three months, a flake rate that climbed from
zero to one in ten. Both are invisible in any single run and obvious in a
series, and a series needs an exporter.

The format is Prometheus' text exposition format, chosen because it is a plain
text contract: it needs no client library, it is diffable in a repository, and
`curl` is enough to check it. An OpenTelemetry exporter would pull a dependency
into a tool whose whole install is one file, for a format that is a superset of
what a counter and a gauge already express.

Three rules decide the content, and each is the tool's philosophy applied to a
metric:

* **A metric is named for the question it answers**, and every label set that
  could mislead is either absent or documented. `llocal_ci_gate_runs_total`
  counts executions; a cached result is not one, so it is not in that counter —
  a gate cached four hundred times must not look well-exercised.
* **Nothing is exported as a pass rate.** A rate computed here would be a second
  implementation of `history.pass_rate`, and the two would drift. The counts go
  out and the rate is the query's business.
* **An absent series is not a zero.** A gate with no observations emits no
  `llocal_ci_gate_pass_rate` sample rather than a `0`, because a zero rate and
  an unmeasured gate are the same number and opposite findings.

The exposition is written to a file or to stdout; nothing here starts a server.
The tool's contract is a command that exits, and a daemon is a different
program.
"""

from __future__ import annotations

from pathlib import Path

from .history import GateHistory, _manifests, load, unreadable_manifests

#: The metric namespace. Prefixed so it cannot collide with whatever else is
#: scraped from the same host, and stable because a renamed metric silently
#: becomes a new series with no history.
PREFIX = "llocal_ci"

_HELP = {
    "gate_runs_total": "Runs in which the gate was observed (not cached, not skipped).",
    "gate_pass_total": "Observations whose verdict was PASS.",
    "gate_fail_total": "Observations whose verdict was FAIL.",
    "gate_flake_total": "Gates that failed and then passed on a retry.",
    "gate_unstable_total": "Repeated runs in which the gate disagreed with itself.",
    "gate_cached_total": "Results served from the cache. A claim about an earlier tree.",
    "gate_quarantined_total": "Failures excused by an unexpired quarantine.",
    "gate_duration_seconds": "Observed gate duration.",
    "gate_pass_rate": "passes / observed, or absent when the gate was never observed.",
    "gate_flake_rate": "flakes / observed, or absent when the gate was never observed.",
    "run_runs_total": "Recorded runs under the run directory.",
}


def _escape(value: str) -> str:
    """A label value, escaped per the exposition format.

    A gate name is arbitrary text from a config file, and an unescaped quote or
    backslash produces an exposition Prometheus rejects — the whole scrape
    fails, not just that series, so a gate called `it's` would take down every
    other metric on the host.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _sample(name: str, labels: dict[str, str], value: float | int | str) -> str:
    """One sample line. `value` may be a pre-formatted string.

    A rate is rendered with a fixed number of decimals, and `str(0.1)` is
    `0.1` while `f"{0.1:.6f}"` is `0.100000` — a series whose precision changes
    between scrapes is a series a dashboard renders as a sawtooth. Formatting at
    the call site and passing the text keeps that decision where the number is
    understood.
    """
    if labels:
        rendered = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(labels.items()))
        return f"{PREFIX}_{name}{{{rendered}}} {value}"
    return f"{PREFIX}_{name} {value}"


def _block(name: str, kind: str, samples: list[str]) -> list[str]:
    if not samples:
        return []
    return [f"# HELP {PREFIX}_{name} {_HELP[name]}", f"# TYPE {PREFIX}_{name} {kind}", *samples]


def _gauges(history: dict[str, GateHistory]) -> list[str]:
    """One family per fact, rather than one family with a `kind` label.

    A `kind="pass"` label would make every rate a query over a filtered sum and
    would let a typo in the label produce an empty series that reads as zero.
    Separate families make the wrong query a *missing* metric, which is loud.
    """
    lines: list[str] = []
    #: count metric -> attribute on GateHistory
    counters = (
        ("gate_runs_total", "observed"),
        ("gate_pass_total", "passes"),
        ("gate_fail_total", "failures"),
        ("gate_flake_total", "flakes"),
        ("gate_unstable_total", "unstable"),
        ("gate_cached_total", "cached"),
        ("gate_quarantined_total", "quarantined"),
    )
    for metric, attribute in counters:
        samples = [
            _sample(metric, {"gate": name}, getattr(gate, attribute))
            for name, gate in sorted(history.items())
        ]
        lines.extend(_block(metric, "counter", samples))

    durations = [
        _sample("gate_duration_seconds", {"gate": name}, round(value, 6))
        for name, gate in sorted(history.items())
        for value in gate.durations
    ]
    lines.extend(_block("gate_duration_seconds", "gauge", durations))

    # The rates are emitted only where there is something to divide by. A gate
    # with no observation gets no sample rather than a 0.0 — a zero rate and an
    # unmeasured gate are the same number and opposite findings, and a dashboard
    # cannot tell them apart after the fact.
    for metric, attribute in (("gate_pass_rate", "pass_rate"), ("gate_flake_rate", "flake_rate")):
        samples = [
            _sample(metric, {"gate": name}, f"{getattr(gate, attribute):.6f}")
            for name, gate in sorted(history.items())
            if gate.observed
        ]
        lines.extend(_block(metric, "gauge", samples))
    return lines


def _runs(run_dir: Path) -> list[str]:
    """How many runs are recorded, which is what says whether the rest is thin.

    A flake rate over two runs and one over two hundred are the same metric name
    and different evidence, and nothing else in the exposition carries the
    sample count that distinguishes them.

    Counted through the same reader the series come from, so an unreadable
    manifest is not a run. A glob count would report a sample size larger than
    the samples — a scrape that says "two hundred runs" over series built from
    one, which is the wrong kind of confidence in exactly the way this tool
    exists to refuse.

    The dropped ones are still named, in a comment line beside the sample. The
    count is the best available answer and stays a number; a directory with five
    runs and two damaged manifests scraped `3` as though three were all there
    were, and a monitoring system has no other place to learn otherwise.
    """
    recorded = len(_manifests(run_dir))
    lines = _block("run_runs_total", "counter", [_sample("run_runs_total", {}, recorded)])
    unreadable = unreadable_manifests(run_dir)
    if unreadable:
        lines.append(
            f"# {len(unreadable)} manifest(s) under {run_dir} could not be read and "
            "are not counted above: " + ", ".join(sorted(unreadable))
        )
    return lines


def render(run_dir: Path) -> str:
    """The whole exposition, as text. Never empty and never a partial scrape.

    A run directory with no history produces the run counter and nothing else,
    which is a valid and honest scrape: the gate metrics are absent because no
    gate has been observed, not because the exporter failed.
    """
    history = load(run_dir)
    lines = _runs(run_dir) + _gauges(history)
    if not history:
        lines.append(
            f"# no gate history under {run_dir} yet, so no per-gate series is exported"
        )
    return "\n".join(lines) + "\n"


def write(run_dir: Path, destination: Path | None) -> int:
    """Render to `destination`, or to stdout when it is None. Returns 0.

    Exit 0 even with no history: a scrape of an empty series set is a successful
    scrape. Exiting non-zero here would make a monitoring system treat a fresh
    checkout as a broken exporter, which is the shape of alarm that gets muted.
    """
    text = render(run_dir)
    if destination is None:
        print(text, end="")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    return 0
