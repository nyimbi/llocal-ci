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

from .config import Gate

#: Lines that differ between two runs of the same failure and carry no signal.
_NOISE = (
    # `\b` after the seconds fails when the next character is `Z` or a digit —
    # both are word characters, so there is no boundary and the whole pattern
    # silently does not match. A normaliser that does not normalise is worse
    # than none: it reports every recurrence as new.
    re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
    re.compile(r"\b0x[0-9a-fA-F]{6,}\b"),  # addresses
    # Durations, split by whether the log spells the unit. With a unit it is
    # unambiguously a duration and any precision normalises: the original
    # `\d+\.\d{3,}` required three decimals, and pytest prints two (`0.12s`),
    # so the pattern written to stop a duration splitting one defect in two
    # matched almost nothing it was written for. A normaliser that does not
    # normalise is worse than none — it reports every recurrence as new.
    re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s)\b"),
    # Bare high-precision floats, kept as they were. Not widened to two
    # decimals on purpose: without a unit, `3.14` is a value under test rather
    # than a duration, and normalising it would merge two different assertion
    # failures into one cluster and report one cause where there are two.
    re.compile(r"\b\d+\.\d{3,}\b"),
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
    #: Retried passes. A flake is not a failure — the gate passed — so it is
    #: counted apart from both, or a gate that flakes 5% of the time reads as
    #: 100% healthy and there is nothing to quarantine (D27) on the evidence.
    flakes: int = 0
    #: Results served from the cache. Also not a run of the gate: a suite that
    #: was cached 400 times and run twice has two samples, and a "has not failed
    #: in 400 runs" suspicion built on 402 runs is built on nothing.
    cached: int = 0
    quarantined: int = 0
    #: `--repeat` runs where the gate disagreed with itself. Counted apart from
    #: both a pass and a failure: the gate *did* run, so it belongs in the
    #: denominator, and it did not agree with itself, so it is not a pass. The
    #: two facts are what make the stability fraction meaningful.
    unstable: int = 0
    durations: list[float] = field(default_factory=list)
    last_pass: str = ""
    last_fail: str = ""
    last_flake: str = ""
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

    @property
    def observed(self) -> int:
        """Runs in which the gate actually executed: not cached, not skipped.

        The denominator for every rate below. A cached result says the inputs
        were unchanged, which is a fact about the tree rather than about the
        gate, and folding it into the denominator makes a gate look
        well-exercised in proportion to how little it ran.
        """
        return self.passes + self.failures + self.flakes + self.unstable

    @property
    def flake_rate(self) -> float:
        return self.flakes / self.observed if self.observed else 0.0

    def health(self) -> str:
        """One word for the CLI table. The scored form is `score()`."""
        if not self.observed:
            return "never-run" if not self.runs else "never-run (all cached)"
        # Order matters: a gate with one failure in one run has a pass rate of
        # 0.0 and would otherwise be filed as "flaky", which is a different
        # finding — flaky means it passes sometimes.
        if not self.passes:
            return "always-fails"
        if self.pass_rate < 0.9 or self.flake_rate > 0.1:
            return "flaky"
        if self.failures or self.flakes:
            return "intermittent"
        return "healthy"


#: A gate whose command is a bare `true`, `echo`, or `:` verifies nothing, so
#: passing is not evidence about anything. Listed rather than guessed at: this
#: is the shape a placeholder gate has, and a gate with a real command is never
#: matched by accident.
_PLACEHOLDER = re.compile(r"^\s*(?:true|:|echo\b[^;|&]*)\s*$")


@dataclass(frozen=True)
class Assessment:
    """What a gate's history says about whether it is worth its runtime."""

    gate: str
    score: int  # 0-100
    verdict: str
    reasons: tuple[str, ...]


def _is_placeholder(run: str) -> bool:
    return bool(_PLACEHOLDER.match(run or ""))


def score(gate: Gate, history: GateHistory | None, *, proven: bool) -> Assessment:
    """Score one gate out of 100, with the reasons for the number.

    The reasons are the deliverable, not the score: a bare number invites tuning
    the number. Five findings, each of which is a reason to look at the gate:

    * **never-observed** — every result was cached or skipped. The gate has no
      evidence either way, and a run that reports it as fine is reporting a
      cached claim as a verification.
    * **never-failed** — it passed every time it ran, and no `falsify` proof
      exists. Passing 400 times is equally consistent with a gate that checks
      nothing; only a watched failure distinguishes them.
    * **placeholder** — the command is `true` or an `echo`. It cannot fail.
    * **flaky** — a flake rate or failure rate that makes the gate's verdict
      noise rather than signal.
    * **stale-proof** — a proof exists but the declaration changed since, which
      is `unproven`'s finding stated as a score.
    * **contract** — `proves` claims a category the command does not name, or
      restates it (`contract.py`). A wording defect, weighted below the rest so
      it cannot bury a gate that genuinely cannot fail.

    A gate that is `always-fails` is *not* penalised for failing: a failing gate
    is a working gate with a broken tree, and scoring it down would rank it below
    a gate that checks nothing.
    """
    reasons: list[str] = []
    points = 100
    # Whether the "never failed" finding already covers the missing proof. Both
    # facts are one finding when they coincide, and listing them twice reads as
    # two problems where there is one.
    covered_proof = False
    # The verdict names the worst finding rather than being read off the score.
    # A placeholder command cannot fail — that is a fact, not an inference — and
    # a score that merely ranks it low would let it sit beside a gate with one
    # flake and read as the same kind of problem.
    hollow = False

    if history is None or not history.observed:
        reasons.append(
            "never observed: every result was cached or skipped, so there is no "
            "evidence the gate works"
        )
        points -= 40
    else:
        if _is_placeholder(gate.run):
            reasons.append(f"placeholder command ({gate.run.strip()!r}) — it cannot fail")
            points -= 40
            hollow = True
        if history.observed >= 20 and not history.failures and not history.flakes and not proven:
            reasons.append(
                f"passed all {history.observed} runs it executed and has no falsification "
                "proof — passing is equally consistent with checking nothing"
            )
            points -= 40
            covered_proof = True
        # The pass rate's denominator excludes flakes, so the two rates are
        # disjoint and `max` is the honest combination: a gate that fails half
        # the time and one that flakes half the time are equally uninformative.
        rate = max(history.flake_rate, 1.0 - history.pass_rate)
        if history.observed >= 5 and rate > 0.1:
            reasons.append(
                f"{rate * 100:.0f}% of {history.observed} runs were a flake or a failure "
                "— the verdict is noise"
            )
            points -= 25
    if not proven and not covered_proof:
        reasons.append("unproven: never watched failing, or the declaration changed since")
        points -= 15

    # The contract check is a different question from the history — it is about
    # the gate's *declaration* — but `--health` is where an operator is already
    # reading a verdict per gate, and a `proves` that names a category the
    # command does not is a gate whose stated purpose is not its behaviour.
    # A light penalty on purpose: the finding is a wording defect, not evidence
    # the gate is hollow, and ranking it with a placeholder would bury the gates
    # that genuinely cannot fail.
    from . import contract

    for finding in contract.findings(gate):
        reasons.append(finding)
        points -= 10

    score_value = max(0, points)
    if hollow:
        verdict = "hollow"
    elif score_value >= 85 and not reasons:
        verdict = "trusted"
    elif score_value >= 70:
        verdict = "acceptable"
    else:
        verdict = "suspect"
    return Assessment(gate.name, score_value, verdict, tuple(reasons))


def normalise(detail: str) -> str:
    """Strip what differs between two runs of the same failure.

    Split out from `signature` because a digest cannot be read: `--clusters`
    shows one example per group, and the readable form is the thing that lets an
    operator disagree with the grouping. A hash-only report asks them to trust a
    number, which is the same failure as a gate whose evidence is an exit code.
    """
    text = detail or ""
    for pattern in _NOISE:
        text = pattern.sub("<n>", text)
    return " ".join(text.split())


def signature(detail: str) -> str:
    """A stable digest of a failure, so "the same failure" is decidable.

    A raw stack trace differs between two runs of the same defect — a timestamp,
    an absolute temp path, a pid, a duration — so comparing them literally
    reports every recurrence as new, and the operator learns to ignore the
    classification.
    """
    return hashlib.sha256(normalise(detail).encode("utf-8")).hexdigest()[:12]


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
            elif status == "FLAKY":
                gate.flakes += 1
                gate.last_flake = when
            elif status == "UNSTABLE":
                gate.unstable += 1
            elif status == "CACHED":
                gate.cached += 1
            else:
                gate.skips += 1
            # A quarantined failure is a FAIL whose entry *also* carries the
            # expiry. Counted in both places on purpose: "did it fail" and "was
            # it excused" are different questions, and collapsing them loses
            # whichever one the reader needed.
            if entry.get("quarantined_until"):
                gate.quarantined += 1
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


#: How many failures of one cause before it is called chronic. One failure in
#: one run satisfies "failed in every run it appeared in" vacuously, and the
#: honest reading of that is "this gate is failing right now" — D24's `NEW`.
MIN_CHRONIC = 2


@dataclass(frozen=True)
class Cluster:
    """One recurring cause, with the runs it appeared in.

    `count` and `runs` are kept apart on purpose: 40 failures of one cause across
    3 runs is a chronic problem, and 40 across 40 runs is one that never got
    fixed. A single count cannot say which, and it is the one an operator would
    act on.
    """

    gate: str
    signature: str
    count: int
    runs: tuple[str, ...]
    #: Runs in which the gate actually executed — not cached, not skipped. The
    #: denominator `chronic` needs, and the reason it is carried here rather
    #: than inferred: `count` is a number of log entries, and a retried gate
    #: writes two of them in one run.
    observed: int
    first_seen: str
    last_seen: str
    causes: tuple[str, ...]

    @property
    def chronic(self) -> bool:
        """Failed in every run the gate was observed in, more than once.

        The dividing line is a `chronic` cause, which no amount of re-running
        fixes, versus a recurring one, which is usually an unfixed defect that
        comes and goes. Both deserve a look; only the first makes "run it again"
        pointless.

        Two floors, and both are load-bearing. The denominator is *runs*, not
        entries: a gate retried twice inside one run writes two failing entries,
        and `len(runs) == count` would call that chronic while a genuinely
        chronic cause across five runs read as intermittent. And `count >= 2`,
        because a cause seen once satisfies "failed in every run it appeared in"
        vacuously — 1 of 1 — and the honest reading of that is "this gate is
        failing right now", which is D24's `NEW`, not a chronic problem. A
        predicate that reports a first occurrence as chronic makes the word
        mean nothing, and it is the one the operator acts on by not re-running.
        """
        return self.count >= MIN_CHRONIC and self.observed > 0 and len(self.runs) == self.observed


def clusters(run_dir: Path, *, gate: str = "") -> list[Cluster]:
    """Group failures across the history by normalised cause (D23).

    The per-run view can say "this gate failed". It cannot say whether that is
    the fortieth time the same defect came back or the first time a new one
    arrived, and those call for different responses — one is a regression to
    chase, the other is a known problem that was never fixed. Collapsing them
    needs the whole history and a signature that survives a timestamp.

    Grouped by `(gate, signature)`, not by signature alone: the same assertion
    text in two different suites is two different problems, and merging them
    would report one cause where there are two.

    Sorted by count, descending, so the cause that costs the most attention is
    first. `causes` holds up to three *distinct* rendered examples: three
    identical strings say nothing the count did not.
    """
    grouped: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    observed: dict[str, set[str]] = {}
    for manifest in _manifests(run_dir):
        run_id = manifest.get("run_id") or manifest["_path"]
        when = manifest.get("finished") or manifest.get("started") or ""
        for entry in manifest.get("gates", []):
            name = entry.get("name", "")
            if not name or (gate and name != gate):
                continue
            # The same statuses `GateHistory.observed` counts. A cached result
            # says the inputs were unchanged, which is a fact about the tree
            # rather than about the gate; counting it as an observation would
            # make a cause look intermittent in proportion to how little the
            # gate ran.
            if entry.get("status") in ("PASS", "FAIL", "FLAKY", "UNSTABLE"):
                observed.setdefault(name, set()).add(run_id)
            if entry.get("status") != "FAIL":
                continue
            rendered = f"{entry.get('detail','')} {entry.get('log','')}".strip()
            grouped.setdefault((name, signature(rendered)), []).append((run_id, when, rendered))

    out: list[Cluster] = []
    for (name, sig), hits in grouped.items():
        runs = tuple(dict.fromkeys(run_id for run_id, _, _ in hits))
        stamps = [when for _, when, _ in hits if when]
        causes: list[str] = []
        for _, _, rendered in hits:
            text = normalise(rendered)
            if text and text not in causes:
                causes.append(text)
            if len(causes) == 3:
                break
        out.append(
            Cluster(
                gate=name,
                signature=sig,
                count=len(hits),
                runs=runs,
                observed=len(observed.get(name, ())),
                first_seen=min(stamps) if stamps else "",
                last_seen=max(stamps) if stamps else "",
                causes=tuple(causes),
            )
        )
    # Most failures first, then by gate and signature so the output is stable
    # across runs — an unstable order makes two reports of the same history
    # undiffable, which is how a chronic cause gets missed.
    out.sort(key=lambda c: (-c.count, c.gate, c.signature))
    return out


#: How many observed durations before a derived timeout is offered at all.
#: Below this the p99 *is* the max, so the bound would be set by whichever
#: single run happened to be slowest and would fire on the next one — the
#: spurious-fire failure that gets a timeout disabled rather than tuned.
MIN_TIMEOUT_SAMPLES = 10

#: Headroom over the p99, as a multiple. 1.5 gives a gate that normally runs at
#: the p99 a third of its budget in reserve, so a busier machine does not trip
#: it, while a genuine hang still trips well before the 30-minute default.
TIMEOUT_HEADROOM = 1.5

#: The derived bound is never offered below this. A gate that takes 0.2s does
#: not want a 0.3s timeout: process startup on a loaded machine varies by more
#: than that, and a timeout that fires on scheduler noise is one nobody keeps.
MIN_DERIVED_TIMEOUT = 10.0


def suggested_timeouts(run_dir: Path) -> dict[str, dict[str, float]]:
    """A bound per gate derived from its own durations (F45).

    A fixed 30-minute default is wrong in both directions at once: a gate that
    takes two seconds hangs for half an hour before anyone hears about it, and a
    suite that legitimately takes forty minutes is killed every run — which is
    the state in which a timeout gets raised to infinity, or the gate gets
    deleted, and the bound is lost entirely.

    Derived from the **p99 plus headroom**, not the mean: a timeout exists for
    the tail, and a bound set on the average fires on ordinary variance the
    first time the machine is busy. `p95_seconds` is the wrong input for the
    same reason — a gate that exceeds its own p95 one run in twenty would trip a
    p95-derived bound one run in twenty.

    Offered, not imposed. `suggested_timeouts` reports what the history
    supports; the runner only uses it where the gate declared nothing, so a
    hand-written `timeout` is never second-guessed by a number computed from a
    history the operator may have a reason to distrust.
    """
    out: dict[str, dict[str, float]] = {}
    for name, gate in load(run_dir).items():
        durations = gate.durations
        if len(durations) < MIN_TIMEOUT_SAMPLES:
            continue
        ordered = sorted(durations)
        p99 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))]
        suggested = max(MIN_DERIVED_TIMEOUT, round(p99 * TIMEOUT_HEADROOM, 1))
        out[name] = {
            "suggested": suggested,
            "p99": p99,
            "samples": float(len(durations)),
            "max": ordered[-1],
        }
    return out


def timeout_for(
    run_dir: Path, gate: Gate, default: float, *, enabled: bool = True
) -> tuple[float, str]:
    """The bound to run `gate` under, and where the number came from.

    Three sources, and the order is the design: a declared `timeout` wins
    outright — it is a statement about the gate that no history overrides — then
    a derived bound when the history supports one, then the default.

    The returned reason is not decoration. A bound whose origin is unknown is
    one nobody can argue with, and "your gate was killed after 12s because its
    own p99 is 8s" is a sentence an operator can act on.
    """
    if gate.timeout is not None:
        return gate.timeout, "declared"
    if not enabled:
        return default, "default"
    stats = suggested_timeouts(run_dir).get(gate.name)
    if stats is None or stats["suggested"] >= default:
        # A derived bound larger than the default would *loosen* the bound the
        # tool already applies, which is the wrong direction for a number
        # computed from a history that may simply be a record of past hangs.
        return default, "default"
    return stats["suggested"], (
        f"derived: p99 {stats['p99']:.1f}s over {int(stats['samples'])} runs "
        f"× {TIMEOUT_HEADROOM:g} headroom"
    )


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


#: The minimum number of runs in which B failed before a `depends_on` edge is
#: proposed. With two runs, "B only ever failed when A did" is a coincidence; the
#: suggestion has to be supported by evidence, and a suggestion made on noise is
#: one the operator learns to ignore — which costs the true ones too.
MIN_SUPPORT = 5


@dataclass(frozen=True)
class Edge:
    """A proposed `depends_on`, with the evidence and the reason it is a guess."""

    gate: str
    depends_on: str
    support: int
    total: int
    reason: str


def propose_dependencies(
    run_dir: Path, *, min_support: int = MIN_SUPPORT
) -> list[Edge]:
    """Propose `depends_on` edges from observed co-failures (D28).

    The inference is asymmetric on purpose. An edge `B depends_on A` is proposed
    when **every** run in which B failed is also a run in which A failed, and A
    failed in at least one run where B did not. That second condition is what
    makes the edge directional: it separates "A's failure causes B's" from the
    two gates failing independently at the same rate, which co-failure alone
    cannot distinguish.

    It is still a *proposal*. Correlation over a handful of runs cannot establish
    causation, and the honest output says so — `reason` names the count, so the
    operator can see the sample the claim rests on rather than being handed a
    conclusion.
    """
    failed_in: dict[str, set[str]] = {}
    for manifest in _manifests(run_dir):
        run_id = manifest.get("run_id") or manifest["_path"]
        for entry in manifest.get("gates", []):
            if entry.get("status") == "FAIL" and entry.get("name"):
                failed_in.setdefault(entry["name"], set()).add(run_id)

    edges: list[Edge] = []
    for gate, runs in sorted(failed_in.items()):
        if len(runs) < min_support:
            continue
        for other, other_runs in sorted(failed_in.items()):
            if other == gate:
                continue
            if not runs <= other_runs:
                continue
            if other_runs == runs:
                # Each failed in exactly the same runs. Direction is undecidable
                # from this data, and an edge chosen arbitrarily would be a
                # coin flip presented as an inference.
                continue
            edges.append(
                Edge(
                    gate=gate,
                    depends_on=other,
                    support=len(runs),
                    total=len(other_runs),
                    reason=(
                        f"{gate} failed in {len(runs)} runs, all of which also failed "
                        f"{other}; {other} failed in {len(other_runs)} runs without {gate} "
                        "— a shared cause reads the same way"
                    ),
                )
            )
    # Strongest first, then alphabetical so the output is stable across runs.
    edges.sort(key=lambda e: (-e.support, e.gate, e.depends_on))
    return edges
