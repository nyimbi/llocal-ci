"""Mutate the code a gate claims to watch, and see whether the gate notices.

`--falsify` proves a gate responds to *one* mutation a human wrote by hand. That
is a statement about a specific patch, and it is the strongest evidence the tool
had — but a gate can be written so that it fails on exactly that patch and on
nothing else. This module asks the broader question: **which classes of defect
can this gate detect at all?**

The mechanism is the classical one. Take the files a gate declares it `touches`,
generate small semantic mutations of them, run the gate against each mutant in a
scratch copy, and count how many it killed. A gate that kills none is a gate
that checks nothing, whatever its `proves` line says. The recorded incident this
answers is Wakili's 24 unreachable `/ops/*` endpoints behind a green suite whose
only test asserted the routes were *registered*.

Four rules keep the measurement honest, and each one is a way the naive version
lies:

* **A mutant that does not parse is discarded, never counted as killed.** The
  interpreter kills it, not the gate. Counting those is how a mutation score
  reaches 100% on a gate that runs `true`.
* **A mutant that leaves the file byte-identical is not a mutation.** The
  operator set is defined by a text rewrite, and a rewrite that rewrites nothing
  measures nothing.
* **The jurisdiction is the gate's own `touches`.** A gate that declares no
  inputs cannot be mutation-tested, because there is no set of files whose
  mutation it has agreed to notice. Mutating the whole tree instead would report
  survivors that were never the gate's business, and the operator would learn to
  read the report as noise.
* **A campaign that generated no mutants is "nothing measured", not "clean".**
  The tool's own defect class, and the reason the CLI exits `3` rather than `0`
  when the operator set finds no site.

What a survivor means is a question, not a verdict. Mutation testing has always
had *equivalent mutants* — a rewrite that changes the text and not the meaning —
and a survivor is either a hole in the gate or one of those. The report names
the file, the line, and the rewrite, so the question can be answered by reading
four lines rather than by re-running anything.

Determinism is a design constraint, not a nicety: candidates are sorted by
position and truncated to a budget, so "mutant 3 of 12" addresses the same site
on every machine and in every run.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import sandbox
from .config import Gate, Project
from .runner import DEFAULT_TIMEOUT, GuardedRefusal, _kill_group, gate_environment

#: How many mutants a gate is tested against, unless overridden. A budget
#: rather than "all of them" because the candidate set for a real source tree is
#: in the thousands and a mutation campaign is one gate run per mutant. Twelve
#: is enough to separate "kills everything" from "kills nothing", which is the
#: question; it is not enough to rank two working gates against each other, and
#: the report says so rather than implying a precision it does not have.
DEFAULT_BUDGET = 12

#: The operator set. Each is a *class* of defect, so the report can say which
#: kind a gate is blind to rather than only that it is blind.
OPERATORS = ("compare", "bool", "return")

#: Comparison rewrites, longest token first so `is not` is not read as `is`.
_COMPARISONS: tuple[tuple[str, str], ...] = (
    ("is not", "is"),
    ("not in", "in"),
    ("==", "!="),
    ("!=", "=="),
    ("<=", ">"),
    (">=", "<"),
    ("<", ">="),
    (">", "<="),
    ("is", "is not"),
    ("in", "not in"),
)

_BOOLS = (("and", "or"), ("or", "and"))


@dataclass(frozen=True)
class Mutant:
    """One rewrite, addressed by where it lands and what it changes.

    The column is part of the identity, not decoration. `if a == b: return c == d`
    puts two `compare` mutants on one line with the same operator and the same
    before/after pair, so a `(path, line, operator)` key addresses both of them
    with one value — and the campaign would then apply the first rewrite twice,
    counting one site twice and never testing the other.
    """

    operator: str
    path: str
    line: int
    col: int
    before: str
    after: str

    def describe(self) -> str:
        where = f"{self.path}:{self.line}:{self.col}"
        return f"{where} {self.operator}: {self.before!r} -> {self.after!r}"


@dataclass(frozen=True)
class Outcome:
    mutant: Mutant
    killed: bool
    detail: str
    discarded: bool = False


@dataclass(frozen=True)
class Campaign:
    gate: str
    outcomes: tuple[Outcome, ...]
    #: Why the campaign has nothing to report — no `touches`, no Python under
    #: them, or no site the operators matched. An empty tuple of outcomes with
    #: an empty reason is "everything was killed", which is the one reading this
    #: must never give to "nothing ran".
    reason: str = ""

    @property
    def tested(self) -> list[Outcome]:
        return [o for o in self.outcomes if not o.discarded]

    @property
    def survivors(self) -> list[Outcome]:
        return [o for o in self.tested if not o.killed]

    @property
    def score(self) -> float:
        """Killed over tested, or `0.0` when nothing was tested."""
        tested = self.tested
        return len([o for o in tested if o.killed]) / len(tested) if tested else 0.0


def _char_index(lines: list[str], lineno: int, col: int) -> int:
    """The character offset of a `(line, col)` pair from the `ast`.

    `col_offset` is a **UTF-8 byte** offset while a Python `str` is indexed by
    character, so a line holding a non-ASCII character puts the two out of step
    and a naive slice lands mid-identifier. Decoding the byte prefix is what
    makes the rewrite land where the parser said it did.
    """
    if not 1 <= lineno <= len(lines):
        raise IndexError(f"line {lineno} is outside a {len(lines)}-line file")
    prefix = sum(len(line) for line in lines[: lineno - 1])
    head = lines[lineno - 1][:col].encode("utf-8")[:col]
    return prefix + len(head.decode("utf-8", "ignore"))


def _segment(source: str, start: tuple[int, int], end: tuple[int, int]) -> tuple[int, int]:
    """The character span between two `ast` positions, as `(lo, hi)`."""
    lines = source.splitlines(keepends=True)
    lo = _char_index(lines, *start)
    hi = _char_index(lines, *end)
    return lo, hi


def _rewrite_between(
    source: str, start: tuple[int, int], end: tuple[int, int], table: tuple[tuple[str, str], ...]
) -> tuple[str, str] | None:
    """Replace the first operator token in a span: `(before, after)`, or None.

    The span is the text between two sub-expressions — `a == b` gives `" == "` —
    so the operator is found by matching the table against that text rather than
    against the whole file, which would rewrite some unrelated occurrence.
    """
    lo, hi = _segment(source, start, end)
    window = source[lo:hi]
    for before, after in table:
        # Word-boundary matching for the word operators, so `in` does not match
        # inside `print` and `is` does not match inside `isinstance`.
        pattern = (
            rf"(?<![\w.]){re.escape(before)}(?![\w.])"
            if before.isalpha() or " " in before
            else re.escape(before)
        )
        match = re.search(pattern, window)
        if match:
            return before, window[: match.start()] + after + window[match.end() :]
    return None


def _candidates(source: str, path: str) -> list[tuple[Mutant, str]]:
    """Every rewrite the operators can make in one file, with its new text."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []  # a file this build cannot parse is not one it can mutate

    out: list[tuple[Mutant, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and node.ops and node.comparators:
            # Only single-comparison forms. `a < b < c` has two operator tokens
            # and one span, and picking the wrong one would make the mutant
            # describe a change it did not make.
            if len(node.ops) == 1 and len(node.comparators) == 1:
                span = (
                    (node.left.end_lineno or node.lineno, node.left.end_col_offset or 0),
                    (node.comparators[0].lineno, node.comparators[0].col_offset),
                )
                found = _rewrite_between(source, *span, _COMPARISONS)
                if found and found[0] != found[1]:
                    out.append(
                        (
                            Mutant(
                                "compare",
                                path,
                                node.lineno,
                                node.left.end_col_offset or 0,
                                found[0].strip(),
                                found[1].strip(),
                            ),
                            _apply_span(source, span, found[1]),
                        )
                    )
        elif isinstance(node, ast.BoolOp) and len(node.values) >= 2:
            span = (
                (node.values[0].end_lineno or node.lineno, node.values[0].end_col_offset or 0),
                (node.values[1].lineno, node.values[1].col_offset),
            )
            found = _rewrite_between(source, *span, _BOOLS)
            if found:
                out.append(
                    (
                        Mutant(
                            "bool",
                            path,
                            node.lineno,
                            node.values[0].end_col_offset or 0,
                            found[0],
                            found[1].strip(),
                        ),
                        _apply_span(source, span, found[1]),
                    )
                )
        elif isinstance(node, ast.Return) and node.value is not None:
            if isinstance(node.value, ast.Constant) and node.value.value is None:
                continue  # already `return None`; the rewrite would be a no-op
            span = (
                (node.lineno, node.col_offset),
                (node.end_lineno or node.lineno, node.end_col_offset or 0),
            )
            out.append(
                (
                    Mutant(
                        "return",
                        path,
                        node.lineno,
                        node.col_offset,
                        "return <value>",
                        "return None",
                    ),
                    _apply_span(source, span, "return None"),
                )
            )
    return out


def _apply_span(source: str, span, replacement: str) -> str:
    lo, hi = _segment(source, *span)
    return source[:lo] + replacement + source[hi:]


def mutants_for(
    root: Path, gate: Gate, *, budget: int = DEFAULT_BUDGET
) -> tuple[list[Mutant], str]:
    """The mutants this gate will be tested against, and why there are none.

    The order is deterministic — files sorted by path, sites by position — so
    the budget truncates the same candidates on every machine. A campaign whose
    selection depends on `glob` order is one whose score moves between runs on
    an unchanged tree, and a moving score is not a measurement.
    """
    if not gate.touches:
        return [], (
            "declares no `touches`, so there is no set of files whose mutation it "
            "has agreed to notice. A gate with no declared jurisdiction cannot be "
            "mutation-tested — only guessed at."
        )
    files: list[Path] = []
    for pattern in gate.touches:
        files.extend(p for p in root.glob(pattern) if p.is_file() and p.suffix == ".py")
    files = sorted(set(files))
    if not files:
        return [], (
            f"declares `touches` {list(gate.touches)} and no Python file matches them, "
            "so there is nothing to mutate."
        )

    found: list[tuple[Mutant, str]] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = str(path.relative_to(root))
        found.extend(_candidates(source, rel))
    if not found:
        return [], (
            f"no site under `touches` {list(gate.touches)} matches any operator in "
            f"{', '.join(OPERATORS)}. The gate is untested by mutation, not clean."
        )

    # Sorting by (path, line, operator) makes the budget a stable window rather
    # than a race between whatever `ast.walk` happened to yield first.
    found.sort(key=lambda pair: (pair[0].path, pair[0].line, pair[0].col, pair[0].operator))
    return [mutant for mutant, _ in found[:budget]], ""


def _run_gate(project: Project, gate: Gate, root: Path, log: Path) -> int:
    env = gate_environment(project, gate)
    plan = sandbox.plan(gate, project.source.parent if project.source else None)
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            plan.command,
            shell=True,
            cwd=root,
            stdout=handle,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        try:
            return proc.wait(timeout=gate.timeout or DEFAULT_TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.wait()
            return -9


def campaign(
    project: Project,
    gate: Gate,
    source_root: Path,
    run_dir: Path,
    *,
    budget: int = DEFAULT_BUDGET,
) -> Campaign:
    """Run the gate against each mutant and count what it killed."""
    mutants, reason = mutants_for(source_root, gate, budget=budget)
    if reason:
        return Campaign(gate.name, (), reason)

    # Created here rather than left to the caller. `campaigns()` did it, and
    # `campaign()` is the public entry point — so a direct call wrote its logs
    # into a directory that did not exist and died on the first mutant with a
    # `FileNotFoundError` that names the log, not the missing directory.
    run_dir.mkdir(parents=True, exist_ok=True)
    worktree = Path(tempfile.mkdtemp(prefix=f"llocal-ci-mutate-{gate.name}-"))
    try:
        shutil.copytree(
            source_root,
            worktree / "tree",
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", "node_modules", ".ci-runs", "__pycache__"
            ),
        )
        tree = worktree / "tree"
        # The control run: the gate on the *unmutated* copy, before any rewrite.
        # The score is "killed over tested", and `killed` is `exit != 0` — so a
        # gate that fails on the pristine scratch tree kills every mutant and
        # scores 100%. The scratch copy drops `.venv`, `node_modules` and
        # `.git`, and that is exactly the tree a gate needs to build its
        # environment from, so a perfectly good gate fails there for a reason
        # that has nothing to do with the mutation. Without this run the tool
        # cannot tell "the gate detected the mutation" from "the gate could not
        # run at all", and it reports the second as the strongest possible
        # result. The campaign is unmeasurable, not perfect.
        try:
            baseline = _run_gate(project, gate, tree, run_dir / "control.log")
        except GuardedRefusal as exc:
            # The guard refuses this gate's datastore, so the campaign cannot
            # run at all. A reason rather than an exception: the caller reads
            # `Campaign.reason` and prints it, and an exception escaping to
            # `main` would be reported as exit **1**, "the tree is broken",
            # for a configuration the runner had already declined.
            return Campaign(gate.name, (), f"the guard refused this gate: {exc}")
        # `!= 0`, matching the kill predicate below exactly. `gate.exits` must
        # not enter here: the runner treats a code *inside* the declared
        # alphabet as an ordinary FAIL, never a PASS, and `killed` is `code !=
        # 0` — so a gate that exits 1 on the pristine tree kills every mutant
        # too, and excusing that here would reopen the hole this run closes.
        if baseline != 0:
            return Campaign(
                gate.name,
                (),
                f"the gate does not pass on the unmutated scratch tree "
                f"(exit {baseline}), so every mutant would be counted as killed. "
                f"Read {run_dir / 'control.log'}; a gate that cannot run in the "
                "copy scores 100% and has measured nothing.",
            )
        outcomes: list[Outcome] = []
        for index, mutant in enumerate(mutants):
            target = tree / mutant.path
            original = target.read_text(encoding="utf-8")
            _, mutated = next(
                (pair for pair in _candidates(original, mutant.path) if pair[0] == mutant),
                (None, ""),
            )
            if not mutated:
                # The site moved between the scan and the rewrite — the file was
                # edited mid-campaign. Reported as discarded rather than as a
                # kill, because a mutant that was never applied is a mutant that
                # was never tested.
                outcomes.append(
                    Outcome(mutant, False, "discarded: the rewrite no longer applies", True)
                )
                continue
            if mutated == original:
                outcomes.append(
                    Outcome(mutant, False, "discarded: the rewrite changed nothing", True)
                )
                continue
            try:
                # A mutant the interpreter cannot parse is killed by the
                # interpreter, not by the gate, and counting it is how a
                # mutation score reaches 100% on a gate that runs `true`.
                ast.parse(mutated)
            except SyntaxError:
                outcomes.append(
                    Outcome(mutant, False, "discarded: the mutant does not parse", True)
                )
                continue
            target.write_text(mutated, encoding="utf-8")
            try:
                code = _run_gate(project, gate, tree, run_dir / f"mutant-{index + 1}.log")
            finally:
                # Restored from the original text, so mutations never compound:
                # a second mutant applied on top of a first measures the pair.
                target.write_text(original, encoding="utf-8")
            outcomes.append(
                Outcome(
                    mutant,
                    code != 0,
                    f"killed (exit {code})" if code != 0 else "SURVIVED — the gate did not notice",
                )
            )
        return Campaign(gate.name, tuple(outcomes))
    finally:
        shutil.rmtree(worktree, ignore_errors=True)


def campaigns(
    project: Project,
    gates: tuple[Gate, ...],
    source_root: Path,
    run_dir: Path | None = None,
    *,
    budget: int = DEFAULT_BUDGET,
) -> list[Campaign]:
    run_dir = run_dir or source_root / ".ci-runs" / "mutate"
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"mutation-testing {len(gates)} gate(s), up to {budget} mutant(s) each")
    return [campaign(project, gate, source_root, run_dir, budget=budget) for gate in gates]


def report(results: list[Campaign]) -> str:
    """The campaign as prose, never reading "nothing measured" as "clean"."""
    if not results:
        return "no gate was selected. Nothing was mutation-tested."
    lines: list[str] = []
    measured = 0
    for result in results:
        # `not result.tested` rather than `result.reason`: a campaign with no
        # outcomes and no stated reason is an anomaly, not a measurement, and a
        # report that prints "0%" for it reads as a score of zero over sites
        # that were never generated.
        if result.reason or not result.tested:
            lines.append(
                f"UNTESTED {result.gate}: "
                f"{result.reason or 'the campaign produced no outcome at all'}"
            )
            continue
        measured += 1
        tested = result.tested
        lines.append(
            f"{result.score * 100:5.0f}%  {result.gate}: "
            f"{len(tested) - len(result.survivors)}/{len(tested)} mutant(s) killed"
        )
        for outcome in result.survivors:
            lines.append(f"        SURVIVED  {outcome.mutant.describe()}")
        discarded = [o for o in result.outcomes if o.discarded]
        if discarded:
            lines.append(
                f"        {len(discarded)} discarded (did not parse, or the rewrite "
                "changed nothing) — not counted as kills"
            )
    lines.append("")
    if not measured:
        lines.append(
            "no gate was mutation-tested. Untested is not the same as tested and "
            "clean, and this report will not read as a pass."
        )
        return "\n".join(lines)
    blind = [r for r in results if not r.reason and not r.tested]
    if blind:
        lines.append(f"{len(blind)} gate(s) generated no usable mutant — nothing measured.")
    survivors = sum(len(r.survivors) for r in results)
    if survivors:
        lines.append(
            f"{survivors} mutant(s) survived. Each is either a class of defect the "
            "gate does not detect or an equivalent mutant that changes the text and "
            "not the meaning; the line and the rewrite are printed so the two can be "
            "told apart by reading four lines."
        )
    else:
        lines.append(
            f"every mutant was killed by {measured} gate(s). This says the gates "
            "detect these operators, not that they detect everything — the budget is "
            f"{DEFAULT_BUDGET} sites per gate, chosen to separate 'kills everything' "
            "from 'kills nothing' rather than to rank two working gates."
        )
    return "\n".join(lines)
