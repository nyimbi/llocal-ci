"""Read the run history: what failed, whether it is new, and how healthy a gate is.

Every run writes `.ci-runs/<id>/manifest.json`. That directory is the only
durable thing this tool produces, and until now nothing read it back — "did this
get slower", "is this a new failure or the same one again", "when did this gate
last pass" were all unanswerable, and the failing run's log was destroyed by the
re-run you did to read it.

Two classification rules matter and both are the tool's own philosophy applied
to failures rather than counts:

* **A failure is `KNOWN` only if its signature appeared before.** Anything else
  is `NEW`, and `NEW` is what deserves attention. Normalising the signature is
  what makes "the same failure" a decidable question: a stack trace with a
  timestamp and an absolute path in it is a different string every run.
* **A gate with no falsification record is `UNPROVEN`.** A gate that has never
  been watched failing is not evidence it can fail, and this is where that
  becomes visible on an ordinary run rather than on a deliberate `--falsify`.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

#: Lines that differ between two runs of the same failure and carry no signal.
_NOISE = (
    # `\b` after the seconds fails when the next character is `Z` or a digit —
    # both are word characters, so there is no boundary and the whole pattern
    # silently does not match. A normaliser that does not normalise is worse
    # than none: it reports every recurrence as new.
    re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
    re.compile(r"\b0x[0-9a-fA-F]{6,}\b"),  # addresses
    re.compile(r"\b\d+\.\d{3,}s?\b"),  # durations
    # The leading group must be optional: `/tmp/x` has no component before
    # `/tmp`, so requiring one made this match nothing at all.
    re.compile(r"(?:/[\w.\-]+)*/(?:tmp|private/var|var/folders)/\S+"),
    re.compile(r"\.py:\d+"),  # line numbers move
    re.compile(r"\b\d{5,}\b"),  # pids, ports, large counts
)


@dataclass
class GateHistory:
    name: str
    runs: int = 0
    passes: int = 0
    failures: int = 0
    skips: int = 0
    durations: list[float] = field(default_factory=list)
    last_pass: str = ""
    last_fail: str = ""
    signatures: list[str] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        ran = self.passes + self.failures
        return self.passes / ran if ran else 0.0

    @property
    def p95_seconds(self) -> float:
        """The 95th percentile duration, or 0 with too few samples to mean one.

        A percentile from three samples is not a percentile, and using it to set
        a timeout would make the timeout fire on ordinary variance — which is
        how a timeout gets disabled rather than tuned.
        """
        if len(self.durations) < 5:
            return 0.0
        ordered = sorted(self.durations)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]

    @property
    def median_seconds(self) -> float:
        return statistics.median(self.durations) if self.durations else 0.0

    def health(self) -> str:
        if not self.runs:
            return "never-run"
        # Order matters: a gate with one failure in one run has a pass rate of
        # 0.0 and would otherwise be filed as "flaky", which is a different
        # finding — flaky means it passes sometimes.
        if not self.passes:
            return "always-fails"
        if self.pass_rate < 0.9:
            return "flaky"
        if self.failures:
            return "intermittent"
        return "healthy"


def signature(detail: str) -> str:
    """A stable digest of a failure, so "the same failure" is decidable.

    A raw stack trace differs between two runs of the same defect — a timestamp,
    an absolute temp path, a pid, a duration — so comparing them literally
    reports every recurrence as new, and the operator learns to ignore the
    classification.
    """
    text = detail or ""
    for pattern in _NOISE:
        text = pattern.sub("<n>", text)
    text = " ".join(text.split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _manifests(run_dir: Path) -> list[dict]:
    """Every manifest under `run_dir`, oldest first **by its own clock**.

    Sorted on the manifest's `finished`/`started` stamp rather than on the
    directory name. Run directories happen to be timestamped so the two orders
    coincide today, but "latest" is read as `durations[-1]` by the regression
    check below, and a path sort makes that mean "last by directory name" —
    which is wrong the moment a run directory is named anything else, and was
    measurably wrong for a seeded history. A reader that depends on an
    unstated coincidence between a name and a time is one refactor from being
    silently wrong.
    """
    if not run_dir.is_dir():
        return []
    out = []
    for path in sorted(run_dir.glob("*/manifest.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        row.setdefault("_path", str(path))
        out.append(row)
    # A manifest with no stamp sorts first: unknown age is not recent.
    out.sort(key=lambda row: (row.get("finished") or row.get("started") or "", row["_path"]))
    return out


def load(run_dir: Path) -> dict[str, GateHistory]:
    """Per-gate history from every manifest under `run_dir`, oldest first."""
    history: dict[str, GateHistory] = {}
    for manifest in _manifests(run_dir):
        when = manifest.get("finished") or manifest.get("started") or ""
        for entry in manifest.get("gates", []):
            name = entry.get("name", "")
            if not name:
                continue
            gate = history.setdefault(name, GateHistory(name))
            gate.runs += 1
            status = entry.get("status")
            if status == "PASS":
                gate.passes += 1
                gate.last_pass = when
                if entry.get("seconds"):
                    gate.durations.append(float(entry["seconds"]))
            elif status == "FAIL":
                gate.failures += 1
                gate.last_fail = when
                sig = signature(f"{entry.get('detail','')} {entry.get('log','')}")
                gate.signatures.append(sig)
            else:
                gate.skips += 1
    return history


def seen_before(run_dir: Path, gate: str, detail: str, *, exclude_run: str = "") -> bool:
    """Whether this failure signature appeared in an earlier run.

    `exclude_run` skips the manifest of the run being classified, or every
    failure would be its own precedent and nothing would ever be `NEW`.
    """
    sig = signature(detail)
    for manifest in _manifests(run_dir):
        if exclude_run and manifest.get("run_id") == exclude_run:
            continue
        for entry in manifest.get("gates", []):
            if entry.get("name") == gate and entry.get("status") == "FAIL":
                if signature(f"{entry.get('detail','')} {entry.get('log','')}") == sig:
                    return True
    return False


def slow_gates(run_dir: Path, factor: float = 2.0) -> dict[str, dict[str, float]]:
    """Gates whose latest duration is well above their own p95.

    A suite that got four times slower over three months and was never noticed
    is the failure this catches, at the commit that caused it.
    """
    history = load(run_dir)
    out: dict[str, dict[str, float]] = {}
    for name, gate in history.items():
        if len(gate.durations) < 6:
            continue
        # The latest sample is held out of its own baseline. Including it means
        # one slow run lifts the p95 toward itself, and a regression has to be
        # large before it can be seen — the gate would be blindest at exactly
        # the moment it is most needed.
        latest = gate.durations[-1]
        prior = GateHistory(name=name, durations=gate.durations[:-1])
        baseline = prior.p95_seconds or prior.median_seconds
        if baseline and latest > baseline * factor:
            out[name] = {"latest": latest, "p95": baseline, "factor": latest / baseline}
    return out
