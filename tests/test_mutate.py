"""`--mutate` asks which classes of defect a gate can detect at all.

`--falsify` proves a gate responds to one mutation a human wrote. That is a
statement about a specific patch, and a gate can be written to fail on exactly
that patch and nothing else. This asks the broader question, the classical way:
mutate the files the gate declares it `touches`, run the gate against each
mutant, and count what it killed.

The recorded incident this answers is 24 unreachable endpoints behind a green
suite whose only test asserted the routes were *registered*. "The suite passes"
and "the suite can detect this class of defect" are different claims, and only
the second one is coverage.

Four rules keep the measurement honest, and each is a way the naive version
lies. A mutant that does not parse is killed by the interpreter, not the gate,
so it is discarded and never counted. A rewrite that changes nothing is not a
mutation. The jurisdiction is the gate's own `touches`, because mutating the
whole tree reports survivors that were never the gate's business. And a
campaign that generated no mutants is "nothing measured", never "clean".
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.config import Gate, load
from llocal_ci.mutate import (
    OPERATORS,
    Campaign,
    Mutant,
    _candidates,
    _rewrite_between,
    _segment,
    campaign,
    mutants_for,
    report,
)

HEAD = 'project = "d"\nschema_version = 6\n'

SOURCE = """def classify(value):
    if value is None:
        return "none"
    if value > 10:
        return "big"
    return "small"


def both(a, b):
    return a and b


def same(a, b):
    return a == b
"""


def _gate(run: str = "true", **kw) -> Gate:
    return Gate(name="g", run=run, tier="fast", **kw)


# ── the operator set ────────────────────────────────────────────────────────


def test_the_operators_generate_sites():
    found = [m for m, _ in _candidates(SOURCE, "x.py")]
    kinds = {m.operator for m in found}
    assert kinds == set(OPERATORS), kinds
    assert len(found) >= 6


def test_a_mutant_actually_changes_the_source():
    """A rewrite that rewrites nothing is not a mutation, and counting it as a
    kill would inflate the score on a gate that runs `true`."""
    for mutant, text in _candidates(SOURCE, "x.py"):
        assert text != SOURCE, mutant.describe()
        assert mutant.before != mutant.after or mutant.operator == "return"


def test_a_comparison_is_rewritten_to_its_opposite():
    found = {m.before: m for m, _ in _candidates(SOURCE, "x.py")}
    assert "==" in found and found["=="].after == "!="
    assert ">" in found and found[">"].after == "<="


def test_is_not_is_read_as_one_token():
    """`is not` matched as `is` would produce `is not None` -> `is not not None`,
    which is a syntax error the interpreter kills rather than the gate."""
    src = "def f(a):\n    return a is not None\n"
    mutants = [m for m, _ in _candidates(src, "x.py") if m.operator == "compare"]
    assert len(mutants) == 1, [m.describe() for m in mutants]
    assert mutants[0].before == "is not" and mutants[0].after == "is"


def test_a_word_operator_does_not_match_inside_an_identifier():
    """`in` inside `print` and `is` inside `isinstance` are not operators, and
    rewriting them produces a file the interpreter kills."""
    src = "def f(a):\n    print(isinstance(a, int))\n    return a in b\n"
    mutants = [m for m, _ in _candidates(src, "x.py") if m.operator == "compare"]
    assert [m.before for m in mutants] == ["in"], [m.describe() for m in mutants]


def test_a_chained_comparison_is_skipped():
    """`a < b < c` has two operator tokens in one span; picking one would make
    the mutant describe a change it did not make."""
    src = "def f(a, b, c):\n    return a < b < c\n"
    assert [m for m, _ in _candidates(src, "x.py") if m.operator == "compare"] == []


def test_a_bare_return_none_is_not_mutated():
    """The rewrite would be `return None` -> `return None`: no change, and a
    mutant that changes nothing measures nothing."""
    src = "def f():\n    return None\n"
    assert [m for m, _ in _candidates(src, "x.py") if m.operator == "return"] == []


def test_a_file_that_does_not_parse_yields_no_sites():
    assert _candidates("def f(:\n", "x.py") == []


def test_two_sites_on_one_line_are_distinct_mutants():
    """`return a == b` puts a `compare` and a `return` on one line, and
    `return c == d` puts two `compare`s there. A key without the column
    addresses both with one value, so the campaign applies the first rewrite
    twice — counting one site twice and never testing the other."""
    src = "def f(a, b, c, d):\n    return c == d if a == b else c\n"
    found = [m for m, _ in _candidates(src, "x.py")]
    compares = [m for m in found if m.operator == "compare"]
    assert len(compares) == 2, [m.describe() for m in compares]
    assert len(set(compares)) == 2, "identity must include the column"
    assert {m.col for m in compares} != {compares[0].col}


def test_a_multibyte_prefix_does_not_shift_the_rewrite():
    """`col_offset` is a UTF-8 *byte* offset and a `str` is indexed by
    character, so a naive slice lands mid-token on any line holding non-ASCII."""
    src = 'def f(a):\n    return a == "héllo wörld" and a\n'
    mutants = {m.operator: text for m, text in _candidates(src, "x.py")}
    assert 'return a != "héllo wörld" and a' in mutants["compare"]
    assert 'return a == "héllo wörld" or a' in mutants["bool"]


# ── the jurisdiction ────────────────────────────────────────────────────────


def test_a_gate_with_no_touches_cannot_be_mutation_tested(tmp_path):
    """There is no set of files whose mutation it has agreed to notice.
    Mutating the whole tree instead reports survivors that were never its
    business, and the operator learns to read the report as noise."""
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    mutants, reason = mutants_for(tmp_path, _gate())
    assert mutants == []
    assert "declares no `touches`" in reason
    assert "cannot be mutation-tested" in reason


def test_touches_that_match_nothing_is_not_clean(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    mutants, reason = mutants_for(tmp_path, _gate(touches=("nothing/**/*.py",)))
    assert mutants == []
    assert "no Python file matches" in reason


def test_touches_with_no_operator_site_is_not_clean(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    mutants, reason = mutants_for(tmp_path, _gate(touches=("a.py",)))
    assert mutants == []
    assert "no site under" in reason
    assert "not clean" in reason


def test_only_the_gates_declared_files_are_mutated(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "b.py").write_text(SOURCE, encoding="utf-8")
    mutants, _ = mutants_for(tmp_path, _gate(touches=("a.py",)))
    assert {m.path for m in mutants} == {"a.py"}


# ── the budget is deterministic ─────────────────────────────────────────────


def test_the_budget_truncates_the_same_window_every_time(tmp_path):
    """A campaign whose selection depends on glob order scores differently on an
    unchanged tree, and a score that moves is not a measurement."""
    for name in ("b.py", "a.py", "c.py"):
        (tmp_path / name).write_text(SOURCE, encoding="utf-8")
    first, _ = mutants_for(tmp_path, _gate(touches=("*.py",)), budget=5)
    second, _ = mutants_for(tmp_path, _gate(touches=("*.py",)), budget=5)
    assert [m.describe() for m in first] == [m.describe() for m in second]
    assert len(first) == 5
    assert [m.path for m in first] == sorted(m.path for m in first), "sorted by path"


def test_a_budget_larger_than_the_candidate_set_returns_them_all(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    all_sites, _ = mutants_for(tmp_path, _gate(touches=("a.py",)), budget=10_000)
    assert len(all_sites) == len(_candidates(SOURCE, "a.py"))


# ── the campaign ────────────────────────────────────────────────────────────


def _campaign(tmp_path: Path, run: str, *, budget: int = 3) -> Campaign:
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    config = tmp_path / "ci.toml"
    config.write_text(
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n', encoding="utf-8"
    )
    project = load(config)
    return campaign(
        project,
        _gate(run=run, touches=("a.py",)),
        tmp_path,
        tmp_path / "r",
        budget=budget,
    )


def test_a_gate_that_checks_nothing_kills_nothing(tmp_path):
    """The finding the module exists for: a gate that passes on every mutant is
    a gate that detects none of these classes of defect."""
    result = _campaign(tmp_path, "true")
    assert result.tested, "the campaign must have run something"
    assert result.score == 0.0
    assert len(result.survivors) == len(result.tested)


def test_a_gate_that_fails_on_the_pristine_tree_is_not_a_perfect_score(tmp_path):
    """The score is killed over tested, and `killed` is `exit != 0` — so a gate
    that fails on the *unmutated* copy kills every mutant and scores 100%.

    The scratch copy drops `.venv`, `node_modules` and `.git`, which is exactly
    what a gate needs to build its environment, so a working gate can fail there
    for a reason that has nothing to do with the mutation. Without a control run
    the tool cannot tell "the gate detected the mutation" from "the gate could
    not run at all", and it reports the second as the strongest possible result.
    A gate that fails on every input is the one gate whose mutation score means
    nothing, and it used to read as the best one.
    """
    result = _campaign(tmp_path, "false")
    assert result.reason, "a gate that fails on the pristine tree is unmeasurable"
    assert "unmutated scratch tree" in result.reason
    assert result.tested == []
    assert result.score == 0.0, "unmeasurable is not a perfect score"
    assert "UNTESTED" in report([result])
    assert "mutant(s) killed" not in report([result]), "no score line for an unmeasured gate"


def test_the_control_run_is_recorded_for_the_operator(tmp_path):
    """The refusal names a log, and the log has to be there to read."""
    result = _campaign(tmp_path, "echo 'the gate cannot run here' >&2; exit 127")
    assert result.reason
    control = tmp_path / "r" / "control.log"
    assert control.is_file(), "the control run's output must be readable"
    assert "the gate cannot run here" in control.read_text(encoding="utf-8")


def test_a_gate_that_actually_checks_the_source_discriminates(tmp_path):
    """A real measurement is neither 0% nor 100%. This gate exercises one
    function, so it kills the mutants inside that function and survives the
    ones in the two it never calls — which is exactly the shape of a coverage
    statement rather than a verdict about the gate as a whole.

    `import a` would *not* discriminate here: the operators rewrite semantics
    and every mutant still parses, so an import-only gate kills nothing. That
    is a true finding about an import-only gate, not a defect in the campaign.
    """
    result = _campaign(
        tmp_path, "python3 -c \"import a; assert a.classify(11) == 'big'\"", budget=8
    )
    assert len(result.tested) == len(_candidates(SOURCE, "a.py")[:8])
    assert 0.0 < result.score < 1.0, result.score
    survivors = {o.mutant.line for o in result.survivors}
    assert survivors, "the unreached functions must survive"
    assert 4 not in survivors, "the `>` the gate exercises must be killed"


def test_mutations_do_not_compound(tmp_path):
    """A second mutant applied on top of a first measures the pair. Each is
    applied to the pristine file and the file is restored after."""
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    config = tmp_path / "ci.toml"
    config.write_text(
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n', encoding="utf-8"
    )
    project = load(config)
    campaign(project, _gate(run="true", touches=("a.py",)), tmp_path, tmp_path / "r", budget=4)
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == SOURCE


def test_a_mutant_the_interpreter_cannot_parse_is_not_a_kill(tmp_path):
    """Counting those is how a mutation score reaches 100% on a gate that runs
    `true`. Forced by making every site's rewrite unparseable."""
    import llocal_ci.mutate as module

    original = module._candidates

    def broken(source, path):
        return [(Mutant("compare", path, 1, 0, "==", "!="), "def f(:\n")]

    module._candidates = broken
    try:
        result = _campaign(tmp_path, "true")
    finally:
        module._candidates = original
    assert result.tested == [], "a discarded mutant is not a tested one"
    assert len(result.outcomes) == 1 and result.outcomes[0].discarded
    assert "does not parse" in result.outcomes[0].detail
    assert result.score == 0.0, "nothing tested is not a perfect score"


def test_a_rewrite_that_changes_nothing_is_discarded(tmp_path):
    import llocal_ci.mutate as module

    original = module._candidates

    def noop(source, path):
        return [(Mutant("compare", path, 1, 0, "==", "=="), source)]

    module._candidates = noop
    try:
        result = _campaign(tmp_path, "true")
    finally:
        module._candidates = original
    assert result.tested == []
    assert "changed nothing" in result.outcomes[0].detail


# ── the report ──────────────────────────────────────────────────────────────


def test_an_untested_gate_is_never_reported_as_clean():
    result = Campaign("g", (), reason="declares no `touches`")
    text = report([result])
    assert "UNTESTED g" in text
    assert "Untested is not the same as tested and clean" in text


def test_a_campaign_that_measured_nothing_is_not_a_pass():
    """Zero sites must not print a score. `0%` reads as "the gate killed none of
    the mutants it was tested against", which is a measurement; there was none."""
    text = report([Campaign("g", ())])
    assert "UNTESTED g" in text
    assert "produced no outcome at all" in text
    assert "0%" not in text, "a score printed for zero sites reads as a measurement"


def test_the_report_prints_the_surviving_site_and_its_rewrite():
    """A survivor is either a hole in the gate or an equivalent mutant, and the
    line and rewrite are what let a human tell them apart by reading four lines
    rather than by re-running anything."""
    result = Campaign(
        "g",
        (module_outcome(),),
    )
    text = report([result])
    assert "SURVIVED" in text
    assert "a.py:3:8 compare: '==' -> '!='" in text
    assert "equivalent mutant" in text


def module_outcome():
    from llocal_ci.mutate import Outcome

    return Outcome(Mutant("compare", "a.py", 3, 8, "==", "!="), False, "SURVIVED")


def test_a_discarded_mutant_is_reported_and_not_counted_as_a_kill():
    from llocal_ci.mutate import Outcome

    result = Campaign(
        "g",
        (
            Outcome(Mutant("compare", "a.py", 1, 0, "==", "!="), False, "does not parse", True),
            Outcome(Mutant("compare", "a.py", 2, 0, "==", "!="), True, "killed (exit 1)"),
        ),
    )
    text = report([result])
    assert "1 discarded" in text
    assert "100%" in text, "one tested, one killed"
    assert "not counted as kills" in text


# ── the CLI ─────────────────────────────────────────────────────────────────


def _cli(tmp_path: Path, body: str, *flags: str) -> int:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(["--config", str(config), *flags])


def test_the_cli_exits_three_when_nothing_was_measured(tmp_path, capsys):
    """The tool's own defect class. A campaign that generated no mutant must
    not exit 0 — "nothing ran" and "everything was killed" must not share an
    exit code."""
    code = _cli(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\ntouches = ["nothing/**"]\n',
        "--mutate",
    )
    assert code == 3
    out = capsys.readouterr().out
    assert "UNTESTED g" in out
    assert "Untested is not the same as tested and clean" in out


def test_the_cli_exits_zero_when_a_campaign_measured_something(tmp_path, capsys):
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    code = _cli(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\ntouches = ["a.py"]\n',
        "--mutate",
        "--mutants",
        "2",
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "0%" in out and "SURVIVED" in out


def test_the_cli_budget_is_honoured(tmp_path):
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    body = HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\ntouches = ["a.py"]\n'
    _cli(tmp_path, body, "--mutate", "--mutants", "2")
    logs = sorted((tmp_path / ".ci-runs" / "mutate").glob("mutant-*.log"))
    assert len(logs) == 2, [p.name for p in logs]


def test_mutate_does_not_demand_a_trusted_config(tmp_path):
    """It runs the gate, but as a read-only mode it reports before the trust
    gate would refuse, so an operator can find out what a gate misses."""
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    assert (
        _cli(
            tmp_path,
            HEAD + '[[gates]]\nname = "g"\nrun = "echo hi"\ntier = "fast"\ntouches = ["a.py"]\n',
            "--mutate",
            "--mutants",
            "1",
        )
        == 0
    )


def test_a_campaign_is_bounded_by_the_gate_timeout(tmp_path):
    """A mutant that hangs the gate holds the campaign forever, and the report
    is the deliverable. `_run_gate` bounds it the same way the runner does.

    The gate must pass on the *pristine* tree and hang only on the mutant, or
    the control run refuses the campaign before any mutant is applied — a gate
    that hangs on every input is unmeasurable, which is the finding above. This
    one exits 0 while the source still reads `if value is None:` and sleeps once
    the first mutant (`is` -> `is not`) has rewritten it.
    """
    (tmp_path / "a.py").write_text(SOURCE, encoding="utf-8")
    config = tmp_path / "ci.toml"
    config.write_text(
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n', encoding="utf-8"
    )
    project = load(config)
    result = campaign(
        project,
        _gate(
            run="grep -q 'if value is None:' a.py && exit 0; sleep 30",
            touches=("a.py",),
            timeout=0.5,
        ),
        tmp_path,
        tmp_path / "r",
        budget=1,
    )
    assert result.tested and result.score == 1.0, "a timed-out mutant is a kill"


# ── the segment helper ──────────────────────────────────────────────────────


def test_segment_round_trips_a_known_span():
    src = "ab == cd\n"
    assert _segment(src, (1, 0), (1, 2)) == (0, 2)
    assert _segment(src, (1, 6), (1, 8)) == (6, 8)


def test_rewrite_between_finds_the_token_in_the_window_only():
    """The window is what makes the rewrite land on the operator the parser
    named rather than on the first occurrence in the file."""
    src = "a == b\nc == d\n"
    assert _rewrite_between(src, (1, 0), (1, 1), (("==", "!="),)) is None
    found = _rewrite_between(src, (1, 1), (1, 5), (("==", "!="),))
    assert found == ("==", " != "), "the window is what the operator was matched in"


def test_subprocess_is_available():
    """The campaign shells out to run gates; a test module that cannot is a
    test module reporting on a machine it never used."""
    assert subprocess.run(["true"], check=False).returncode == 0


def test_mutate_refuses_a_dsn_the_ordinary_run_refuses(tmp_path):
    """The twin of the `--falsify` case. All three "prove the gate can fail"
    modes built their environment with `build_env` and called `subprocess`
    directly, so all three executed gates the ordinary run declines."""
    from llocal_ci.config import Project

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "ci.toml").write_text("", encoding="utf-8")
    (root / "m.py").write_text("def f(a, b):\n    return a == b\n", encoding="utf-8")
    marker = tmp_path / "ran.txt"
    gate = Gate(name="g", run=f"printf leaked > {marker}", tier="fast", touches=("m.py",))
    project = Project(
        project="demo",
        gates=(gate,),
        source=root / "ci.toml",
        env={"DATABASE_URL": "postgresql://u:pw@db.internal/"},
    )
    result = campaign(project, gate, root, tmp_path / "mutants")
    assert result.outcomes == ()
    assert "guard refused" in result.reason
    assert not marker.exists(), "the gate ran against a datastore the guard refused"
