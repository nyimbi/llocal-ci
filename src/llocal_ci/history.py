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
        """Passes over runs the gate actually executed.

        The denominator is `observed`, not `passes + failures`. An `UNSTABLE`
        result is a run the gate executed and did not agree with itself on, and
        it was in `observed` but not here — so ten passes and ten unstable runs
        reported a 100% pass rate for a gate that agreed with itself half the
        time, and `health()` called it healthy. `observed`'s own docstring says
        it is "the denominator for every rate below"; this was the one that was
        not.
        """
        return self.passes / self.observed if self.observed else 0.0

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
        # Two situations, and the sentence has to say which. "Every result was
        # cached or skipped" is a claim about results, and a gate that appears in
        # no manifest has none — `--health` on a fresh run directory printed it
        # for every gate. The verdict is the same either way; the reason is what
        # a reader acts on, and telling them to look for cached results in an
        # empty directory is a search with nothing at the end of it.
        if history is None:
            reasons.append(
                "never observed: no manifest under the run directory records "
                "this gate, so there is no evidence either way"
            )
        else:
            reasons.append(
                "never observed: every result was cached or skipped, so there is "
                "no evidence the gate works"
            )
        points -= 40
    else:
        if _is_placeholder(gate.run):
            reasons.append(f"placeholder command ({gate.run.strip()!r}) — it cannot fail")
            points -= 40
            hollow = True
        if history.observed >= 20 and not history.failures and not history.flakes and not proven:
            # `not history.unstable` too. Ten passes and ten unstable runs is
            # "passed all 20" only if disagreeing with yourself counts as
            # passing, and the sentence is read as evidence the gate is at least
            # exercised. It is not: an unstable run is one the gate could not
            # make up its mind about.
            if history.unstable:
                reasons.append(
                    f"{history.passes} of {history.observed} runs passed and "
                    f"{history.unstable} were unstable — the gate disagreed with "
                    "itself on the majority of what it ran, and has no "
                    "falsification proof"
                )
            else:
                reasons.append(
                    f"passed all {history.observed} runs it executed and has no falsification "
                    "proof — passing is equally consistent with checking nothing"
                )
            points -= 40
            covered_proof = True
        # `1 - pass_rate` is the share of executed runs that were not a clean
        # pass: failures, flakes and unstable runs together, since `pass_rate`'s
        # denominator is now `observed`. `flake_rate` is a subset of that, so
        # `max` combines them without double-counting — a gate that fails half
        # the time and one that flakes half the time are equally uninformative.
        rate = max(history.flake_rate, 1.0 - history.pass_rate)
        if history.observed >= 5 and rate > 0.1:
            reasons.append(
                f"{rate * 100:.0f}% of {history.observed} runs were not a clean pass "
                "(a failure, a flake, or an unstable run) — the verdict is noise"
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


def _cause_line(text: str, detail: str = "") -> str:
    """The one line of a failure's text that names the defect.

    A signature needs the whole tail, because the whole tail is what makes two
    failures distinguishable. A *reader* needs one line, and the first line of
    a 4 KB tail is usually the middle of a dot-run. Prefer the last line that
    names a failing test — pytest's `FAILED path::test`, ruff's `Would reformat`
    — and fall back to the last non-empty line, which is the summary
    (`1 failed, 963 passed`) or the gate's own last word.

    `detail` is the manifest's one-line reason (`exit 1`), which `failure_text`
    prefixes onto the same line as the log's first line. It is not part of the
    cause, so it is removed before the prefix match — otherwise a one-line log
    (`exit 1 Would reformat: tests/x.py`) fails the `Would reformat:` test and
    the row falls back to the summary, which names no file.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if detail:
        stripped = detail.strip()
        lines = [
            line[len(stripped) :].strip() if line.startswith(stripped) else line for line in lines
        ]
        lines = [line for line in lines if line]
    for line in reversed(lines):
        if line.startswith(("FAILED ", "ERROR ", "Would reformat:", "MISSING ", "STALE ")):
            return line
    if not lines:
        # The whole text was the detail (`boom`). Returning it is better than
        # showing an empty cause; the detail is all the gate said.
        return detail.strip()
    return lines[-1]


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


#: Bytes of a gate's log read for the signature, from the **tail**.
#:
#: The tail, not the head: a pytest log begins with one dot per passing test,
#: so the first 4 KB of a 1000-test run is `..........` and signs every failure
#: in that suite identically. The summary — `FAILED tests/x.py::test_y`,
#: `1 failed, 963 passed` — is the last thing written, and it is the only part
#: that names the defect.
SIGNATURE_LOG_BYTES = 4096


def _log_text(raw: object) -> str:
    """The tail of the log a manifest entry points at, or `""`.

    Never raises: a manifest can name a log that has since been pruned, and a
    history command that dies on a missing file is worse than one that signs
    the entry by its detail alone.
    """
    if not raw or not isinstance(raw, str | Path):
        return ""
    try:
        with Path(raw).open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - SIGNATURE_LOG_BYTES))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def failure_text(detail: str, log: object) -> str:
    """What a failure is signed by: its detail and the *content* of its log.

    Not the log's path. A manifest records the log as
    `<run-dir>/<gate>.log`, and the run dir is `<utc-stamp>-<tree-hash>` — a
    value unique by construction. Signing the path therefore made every
    failure a signature of its own: this repository's own history held seven
    `exit 1` failures in seven runs and seven distinct signatures, so `[KNOWN]`
    could not be printed and `--clusters` reported seven causes where there
    were four gates.

    The content is what distinguishes them. `detail` is only `exit 1` for a
    gate that failed by exiting, so the log is the sole signal a signature can
    carry — and dropping the path without adding it would merge every failure
    of a gate into one cluster, which is the same defect with the sign flipped.
    """
    return f"{detail or ''} {_log_text(log)}".strip()


def seconds_of(entry: dict) -> float | None:
    """A gate entry's recorded duration, or `None` when it cannot be read.

    Every consumer of a manifest turns `entry["seconds"]` into a float, and a
    manifest is a file anything can write. A duration recorded as a string — by
    a hand-edit, a foreign producer, or a version that wrote it differently —
    raised `ValueError: could not convert string to float` out of `load`, which
    is the reader behind `--history`, `--cost`, `--metrics` and `--timeouts`.
    `main` reports an escaping exception as exit **1**, "a gate failed, the tree
    is broken", for a stray field.

    `None`, not `0.0`. A gate that exits instantly records a real `0.0`, so a
    zero sentinel would make an unreadable duration indistinguishable from a
    measurement — and `durations` is what `--timeouts` samples from, where a
    fabricated zero reads as a very fast gate. Absence is not a measurement, so
    it has its own value and each caller says what it does with it: the totals
    add nothing (`or 0.0`), and `durations` skips it.
    """
    value = entry.get("seconds")
    if isinstance(value, bool):  # `True` is an `int`; it is not a duration
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def stamp_of(manifest: dict) -> str:
    """A manifest's own clock, as a string, or `""` when it cannot be read.

    A stamp is a string field that eight sites read and two of them *sort* on:
    `_manifests` orders the run history by it and `requires` picks the newest
    pinned run by it. A manifest recording `"started": 20260102` — a number, a
    hand-edit, a foreign producer — made the tuple key
    `(int, str)` against a neighbour's `(str, str)` and raised
    `TypeError: '<' not supported between instances of 'int' and 'str'` out of
    `_manifests`, which is the reader behind `load`, `cost`, `metrics`, `blame`,
    `attest` and `requires`. `main` reports an escaping exception as exit **1**,
    "a gate failed, the tree is broken", for a stray field.

    `""` rather than a coerced `str(value)`. An unreadable stamp sorts first,
    which is the rule this function's caller already states — unknown age is not
    recent — and `str(20260102)` would silently claim a year-2026 timestamp for
    a value that is not one, putting the run in the wrong place in the history
    the ordering exists to establish.
    """
    for key in ("finished", "started"):
        value = manifest.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def gate_rows(manifest: dict) -> list[dict]:
    """The `gates` entries of a manifest that are actually entries.

    Every reader of a manifest walks `manifest.get("gates", [])` and then calls
    `.get` on each element, and a manifest is a file on disk that anything can
    write. `["a string", 42]` is a legal value for that key and every one of
    those readers raised `AttributeError` on it — ten places, each guarding a
    different subset of the same three shapes (not a dict, no `gates`, a `gates`
    element that is not a dict). One reader, here, is the only way they stay
    consistent; a guard re-derived at each call site is a guard that drifts.

    A non-dict entry is dropped rather than refused: a manifest is evidence, and
    a malformed entry is one piece of evidence that cannot be read, which is the
    same reading `_manifests` takes for a file it cannot parse.

    An entry whose `name` is not a non-empty string is dropped for the same
    reason, and this is the fourth shape in the same family. The entry is a
    mapping and its identity is not: `{"name": [1, 2]}` raised
    `TypeError: unhashable type: 'list'` from `load`'s `setdefault`, and
    `{"name": 42}` — hashable, so it passed — reached `sorted()` and raised
    `'<' not supported between instances of 'str' and 'int'` in
    `propose_dependencies` and `clusters`. Both escape `main` as exit **1**.

    Dropped, not coerced. `str(42)` would invent a gate named `"42"` and report
    history for one that was never declared, which is a worse answer than
    saying this entry could not be read — the same reason `_inputs` returns
    `None` rather than `[]` for a gate that declares no `touches`.
    """
    entries = manifest.get("gates")
    if not isinstance(entries, list):
        return []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]
    ]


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
        # A manifest that parses is not a manifest that is an object. `[1,2,3]`
        # and `"a string"` are both valid JSON, and `row.setdefault` on either
        # raised `AttributeError` out of the *central* manifest reader — which
        # `load`, `cost`, `metrics`, `blame`, `attest` and `requires` all sit on,
        # so one malformed file in the run directory took down every reader at
        # once, on the ordinary path, with nothing catching it. Two of this
        # function's siblings (`report._newest_run`, `replay._runs`) already
        # guard this exact shape; the reader they both should have shared did
        # not, and the guard is worth more here than in either of them.
        if not isinstance(row, dict):
            continue
        row.setdefault("_path", str(path))
        out.append(row)
    # A manifest with no stamp sorts first: unknown age is not recent.
    out.sort(key=lambda row: (stamp_of(row), row["_path"]))
    return out


def unreadable_manifests(run_dir: Path) -> list[str]:
    """Run ids whose manifest is there but cannot be read as one.

    The reader above drops these, and dropping them is right — a damaged file
    must not take down `--health`, `--cost` and `--metrics` at once. What was
    wrong is that it dropped them *silently*, so every count derived from the
    reader is a count of the readable runs presented as a count of the runs.
    `llocal_ci_run_runs_total 3` over a directory holding five runs, two of them
    corrupt, is a sample size a dashboard scrapes as fact.

    This is the same distinction the rest of the tool already draws between an
    absence and a measurement: an empty run directory genuinely has no runs, and
    a directory full of damaged manifests does not. Callers print this beside
    their numbers rather than folding it in, because the number itself is still
    the best available answer — it is only the *labelling* that was false.
    """
    if not run_dir.is_dir():
        return []
    out: list[str] = []
    for path in sorted(run_dir.glob("*/manifest.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            out.append(path.parent.name)
            continue
        if not isinstance(row, dict):
            out.append(path.parent.name)
    return out


def load(run_dir: Path) -> dict[str, GateHistory]:
    """Per-gate history from every manifest under `run_dir`, oldest first."""
    history: dict[str, GateHistory] = {}
    for manifest in _manifests(run_dir):
        when = stamp_of(manifest)
        for entry in gate_rows(manifest):
            name = entry.get("name", "")
            if not name:
                continue
            gate = history.setdefault(name, GateHistory(name))
            gate.runs += 1
            status = entry.get("status")
            # Every status the gate *executed* contributes its duration, not
            # only PASS. A gate that fails every run is exactly the gate whose
            # runtime you need a bound on, and recording durations only on PASS
            # gave it a fabricated `0.00s` median while `--timeouts` reported
            # "fewer than 10 observed runs" for a gate with fifty of them. The
            # sample is what the run took, whatever the run concluded.
            if status in EXECUTED:
                seconds = seconds_of(entry)
                if seconds is not None:
                    gate.durations.append(seconds)
            if status == "PASS":
                gate.passes += 1
                gate.last_pass = when
            elif status == "FAIL":
                gate.failures += 1
                gate.last_fail = when
                sig = signature(failure_text(entry.get("detail", ""), entry.get("log")))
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
        for entry in gate_rows(manifest):
            if entry.get("name") == gate and entry.get("status") == "FAIL":
                if signature(failure_text(entry.get("detail", ""), entry.get("log"))) == sig:
                    return True
    return False


#: How many failures of one cause before it is called chronic. One failure in
#: one run satisfies "failed in every run it appeared in" vacuously, and the
#: honest reading of that is "this gate is failing right now" — D24's `NEW`.
MIN_CHRONIC = 2

#: The statuses that mean the gate actually ran. Named once because three
#: readers need the same set — `observed` counts them, `clusters` uses them as
#: the denominator for "chronic", and `predict_failures` uses them as the
#: denominator for a failure rate. Three copies of this tuple is three places
#: for a new status to be added to two of them.
EXECUTED = ("PASS", "FAIL", "FLAKY", "UNSTABLE")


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


def clusters(run_dir: Path, *, gate: str | set[str] = "") -> list[Cluster]:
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

    `gate` takes a name or a set of names, so one filter serves both the
    `--only one-gate` reading and the repeated `--only a --only b` one.
    """
    only = {gate} if isinstance(gate, str) else set(gate)
    # The default is `""`, and `{""}` is truthy — it would filter every gate
    # out. An empty name means no filter, in either spelling.
    only.discard("")
    grouped: dict[tuple[str, str], list[tuple[str, str, str, str]]] = {}
    observed: dict[str, set[str]] = {}
    for manifest in _manifests(run_dir):
        run_id = manifest.get("run_id") or manifest["_path"]
        when = stamp_of(manifest)
        for entry in gate_rows(manifest):
            name = entry.get("name", "")
            if not name or (only and name not in only):
                continue
            # The same statuses `GateHistory.observed` counts. A cached result
            # says the inputs were unchanged, which is a fact about the tree
            # rather than about the gate; counting it as an observation would
            # make a cause look intermittent in proportion to how little the
            # gate ran.
            if entry.get("status") in EXECUTED:
                observed.setdefault(name, set()).add(run_id)
            if entry.get("status") != "FAIL":
                continue
            detail = str(entry.get("detail", "") or "")
            rendered = failure_text(detail, entry.get("log"))
            grouped.setdefault((name, signature(rendered)), []).append(
                (run_id, when, detail, rendered)
            )

    out: list[Cluster] = []
    for (name, sig), hits in grouped.items():
        runs = tuple(dict.fromkeys(run_id for run_id, _, _, _ in hits))
        stamps = [when for _, when, _, _ in hits if when]
        causes: list[str] = []
        for _, _, detail, rendered in hits:
            text = normalise(_cause_line(rendered, detail))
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


def propose_dependencies(run_dir: Path, *, min_support: int = MIN_SUPPORT) -> list[Edge]:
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
        for entry in gate_rows(manifest):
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


#: The minimum number of *failed* runs in which a gate's declared inputs moved
#: before "this input set predicts failure" is worth saying. Below this, one bad
#: day and one file touched on it produce a rule, and a warning that fires on
#: noise is a warning the operator learns to skip — which costs the true ones.
#: Deliberately the same number as `MIN_SUPPORT`: both answer "is there enough
#: evidence to say this out loud", and two thresholds for one question would
#: drift apart.
MIN_PREDICTION_SUPPORT = MIN_SUPPORT


@dataclass(frozen=True)
class Prediction:
    """A gate the current diff suggests is about to fail, and the evidence."""

    gate: str
    #: Failed runs in which one of the gate's declared input globs moved.
    failed: int
    #: Runs in which one of those globs moved, failed or not.
    moved: int
    #: The sentence the operator reads, naming the globs individually: "something
    #: in this gate's inputs changed" is not actionable and "you touched
    #: `services/auth/**`" is. Carried as prose rather than as a `touched` tuple
    #: beside it, because the tuple was written and never read — the report
    #: interpolated these same globs into this string, so a separate field only
    #: gave the same fact two homes and one of them a docstring promising a use
    #: it did not have.
    reason: str

    @property
    def rate(self) -> float:
        """The share of moving runs that failed. The whole basis of the claim."""
        return self.failed / self.moved if self.moved else 0.0


def predict_failures(
    run_dir: Path,
    gates: tuple[Gate, ...],
    changed: list[str],
    *,
    min_support: int = MIN_PREDICTION_SUPPORT,
) -> list[Prediction]:
    """Gates whose declared inputs the diff moved and that failed when they moved.

    This is F46, and it is the *pre-run* half: the answer is available before a
    single gate has started, from the diff and the history alone. The post-run
    observation that a gate used most of its timeout is a different mechanism —
    it reports from the clock after the fact and cannot warn anybody.

    The rule is a conditional frequency, not a correlation coefficient, because
    the sample is a handful of runs and a coefficient on eight points is a
    number with a decimal point pretending to be a measurement. "In the last
    seven runs where `services/auth/**` changed, this gate failed five times" is
    a claim an operator can check against their own memory of the week, which is
    what makes it usable.

    The three conditions that keep it honest:

    * a glob must have **moved at least `min_support` times in failed runs**, or
      the rule is one bad afternoon;
    * the failure rate must exceed `MIN_PREDICTION_RATE`, so a gate that fails
      1 time in 20 when its inputs move is not announced every time they do;
    * a gate that declares no `touches` has no rule, because its inputs are
      unknown rather than empty — the same distinction `cache.fingerprint`
      draws, and collapsing it would make every undeclared gate look like a
      perfect predictor of nothing.

    The denominator is runs in which the gate **executed**, which is the same
    status set `clusters` counts as observed. A gate that did not run cannot
    testify that its inputs were safe: a CACHED result verified an earlier tree,
    a SKIP verified nothing, and counting either as a run where the inputs
    turned out fine dilutes the rate until no rule survives — the wrong
    direction, since it hides the predictor rather than inventing one.
    """
    if not changed:
        return []

    # Which of each gate's globs the current diff matches. `globs.matches`, not
    # `fnmatch`: the two disagree on `**`, and the cache resolves these same
    # declarations with `root.glob`. This comment used to claim the two agreed
    # "closely enough" — they do not, and a gate whose `src/**/*.py` matched a
    # changed `src/keep.py` in its cache key was read here as untouched.
    from .globs import matches as glob_matches

    candidates: dict[str, tuple[str, ...]] = {}
    for gate in gates:
        if not gate.touches:
            continue
        hit = tuple(
            sorted({p for p in gate.touches if any(glob_matches(f, (p,)) for f in changed)})
        )
        if hit:
            candidates[gate.name] = hit
    if not candidates:
        return []

    # Replay the history once, recording per run: which of each candidate's
    # globs moved, and whether the gate failed.
    moved_runs: dict[str, int] = {}
    failed_runs: dict[str, int] = {}
    for manifest in _manifests(run_dir):
        files = manifest.get("changed")
        # A manifest written before F46 has no `changed` key, and a full run
        # records an empty one. Both are "the input set is not recorded", and
        # reading either as "no file moved" would turn every older run into
        # evidence that moving inputs are safe — the direction that hides a
        # predictor rather than inventing one, which is why the skip is here and
        # not a `files = files or []`.
        if not isinstance(files, list) or not files:
            continue
        for entry in gate_rows(manifest):
            name = entry.get("name")
            if name not in candidates:
                continue
            if entry.get("status") not in EXECUTED:
                continue
            globs = candidates[name]
            if not any(glob_matches(str(f), globs) for f in files):
                continue
            moved_runs[name] = moved_runs.get(name, 0) + 1
            if entry.get("status") == "FAIL":
                failed_runs[name] = failed_runs.get(name, 0) + 1

    out: list[Prediction] = []
    for name, globs in sorted(candidates.items()):
        failed = failed_runs.get(name, 0)
        moved = moved_runs.get(name, 0)
        if failed < min_support or not moved:
            continue
        rate = failed / moved
        if rate < MIN_PREDICTION_RATE:
            continue
        out.append(
            Prediction(
                gate=name,
                failed=failed,
                moved=moved,
                reason=(
                    f"{', '.join(globs)} moved in {moved} recorded run(s) and this gate "
                    f"failed in {failed} of them"
                ),
            )
        )
    out.sort(key=lambda p: (-p.rate, -p.failed, p.gate))
    return out


#: The share of input-moving runs that must have failed before a prediction is
#: announced. Half is the honest floor for "more often than not"; below it the
#: warning is a coin flip with a justification attached, and an operator who
#: follows coin flips stops reading the warning.
MIN_PREDICTION_RATE = 0.5


def recorded_runs(run_dir: Path) -> int:
    """How many manifests the history holds. The denominator of every claim
    made from it, and the number that turns "this gate fails when its inputs
    move" into something a reader can weigh."""
    return len(_manifests(run_dir))


def prediction_report(predictions: list[Prediction], *, recorded: int, unreadable: int = 0) -> str:
    """The predictions as an operator reads them, with the sample named.

    `recorded` is the denominator the frequencies were computed over, and
    `unreadable` is how many manifests in that history could not be read. A
    conditional frequency is only as good as the sample behind it, and a
    denominator with holes in it that the reader cannot see is the same false
    confidence as a count that omits what it dropped.
    """
    if not predictions:
        return ""
    lines = [
        f"  LIKELY TO FAIL ({len(predictions)}) — from the diff and {recorded} run(s) of history:"
    ]
    for item in predictions:
        lines.append(f"    - {item.gate}: {item.reason} ({item.rate * 100:.0f}%)")
    lines.append(
        "    A conditional frequency over a handful of runs is not causation. Run them "
        "deliberately, or re-run when the diff is smaller."
    )
    if unreadable:
        lines.append(
            f"    {unreadable} manifest(s) in that history could not be read, so the "
            f"denominator is {recorded} readable run(s) of more."
        )
    return "\n".join(lines)
