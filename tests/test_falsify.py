"""A1's contract: a declared mutation is a measurement or it is refused.

`falsify.py` proves a gate can fail by making it fail on purpose. That is only
worth anything if the proof reaches the reader that asks for it, and the two
halves of that round trip were written separately: `--falsify` recorded into
`.ci-runs/falsify/`, and every reader — `unproven`, `--health`, the run summary
— looked in `.ci-runs`. Each half was correct on its own, so nothing failed;
`--falsify` printed `PROVEN`, the ledger grew, and the next run printed
`UNPROVEN` again. With `require_falsification` set that made the condition
unsatisfiable *by the tool's own remedy*, which is the shape of defect this
whole suite is about: a mechanism that reports success while changing nothing
the reader can see.

The tests below pin the round trip rather than either end of it.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, Project, load
from llocal_ci.falsify import falsify_all
from llocal_ci.ledger import latest, unproven


def _repo(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, body in (files or {"a.py": "x = 1\n"}).items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return tmp_path


#: A gate that fails exactly when the mutation below is applied, and passes
#: otherwise. `grep -q` succeeds when it finds the string, so the `!` inverts
#: it: on the mutated tree the gate exits 1, which is what `falsify` asserts.
DETECTS = "! grep -q 'x = 2' a.py"
MUTATION = {"file": "a.py", "find": "x = 1", "replace": "x = 2"}


def _project(tmp_path: Path, gate: Gate) -> Project:
    source = tmp_path / "ci.toml"
    source.write_text("", encoding="utf-8")
    return Project(project="demo", gates=(gate,), source=source)


# ── the round trip ──────────────────────────────────────────────────────────


def test_a_recorded_proof_is_where_the_reader_looks_for_it(tmp_path):
    """The defect this file exists for.

    `--falsify` must write the ledger to the directory `unproven` reads. Tested
    as a round trip on purpose: asserting the path in each half separately is
    what let the two disagree, because both assertions passed.

    Canary: restore `source_root / ".ci-runs" / "falsify"` as `falsify_all`'s
    default and this fails — the proof lands in a subdirectory and `unproven`
    still names the gate.
    """
    root = _repo(tmp_path)
    gate = Gate(name="g", run=DETECTS, tier="fast", falsify=MUTATION)
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"

    assert falsify_all(project, (gate,), root, run_dir=run_dir) == 0
    assert unproven((gate,), run_dir) == []


def test_the_default_run_dir_is_the_projects_own(tmp_path):
    """Not a subdirectory, and not the cwd.

    `--falsify` is invoked with no `--run-dir`, and the ordinary run that
    follows it resolves the same default. A `falsify` proof under a directory
    the run does not read is a proof the run cannot see.
    """
    root = _repo(tmp_path)
    gate = Gate(name="g", run=DETECTS, tier="fast", falsify=MUTATION)
    project = _project(tmp_path, gate)

    assert falsify_all(project, (gate,), root) == 0
    assert (tmp_path / ".ci-runs" / "falsify.jsonl").is_file()
    assert unproven((gate,), tmp_path / ".ci-runs") == []


def test_a_gate_that_stays_green_is_recorded_as_unproven(tmp_path):
    """The proof is written either way. A ledger that only records successes
    cannot distinguish "proven" from "never checked"."""
    root = _repo(tmp_path)
    gate = Gate(name="g", run="true", tier="fast", falsify=MUTATION)
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"

    assert falsify_all(project, (gate,), root, run_dir=run_dir) == 1
    assert latest(run_dir)["g"].proven is False
    assert unproven((gate,), run_dir) == ["g"]


def test_a_mutation_that_does_not_apply_is_not_a_pass(tmp_path):
    """A patch that does not apply is a canary that did not run, and it looks
    exactly like a pass — so it is refused before the gate is executed."""
    root = _repo(tmp_path)
    gate = Gate(
        name="g",
        run=DETECTS,
        tier="fast",
        falsify={"file": "a.py", "find": "x = 999", "replace": "x = 2"},
    )
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"

    assert falsify_all(project, (gate,), root, run_dir=run_dir) == 1
    assert "would be a no-op" in latest(run_dir)["g"].detail


# ── the scratch log is not left world-readable ──────────────────────────────


def test_the_falsify_run_dir_is_given_the_same_hygiene_as_a_run(tmp_path):
    """It holds the same thing a run directory does: whatever a gate printed.

    `--falsify` created its directory with `mkdir` alone, so the scratch log
    was neither ignored nor owner-only while every other directory the tool
    writes gets both.
    """
    root = _repo(tmp_path)
    gate = Gate(name="g", run=DETECTS, tier="fast", falsify=MUTATION)
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"

    falsify_all(project, (gate,), root, run_dir=run_dir)
    assert (run_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert run_dir.stat().st_mode & 0o077 == 0


# ── A1's enforcement ────────────────────────────────────────────────────────


CONFIG = """project = "d"
schema_version = 12
require_falsification = {flag}
[[gates]]
name = "g"
run = "true"
tier = "fast"
"""


def test_an_unproven_gate_fails_the_run_when_required(tmp_path, capsys):
    """Exit 2, not 1.

    A gate that has never been watched failing is not a gate that failed — the
    tree is fine — so `1` would send the operator to read a log that does not
    exist. `2` is the code a wrapper already treats as not-a-tree-failure.
    """
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(CONFIG.format(flag="true"), encoding="utf-8")

    assert main(["--config", str(config)]) == 2
    err = capsys.readouterr().err
    assert "require_falsification" in err and "g" in err
    assert "--falsify" in err


def test_a_config_that_omits_the_key_does_not_require_proofs(tmp_path, capsys):
    """Off by default, and the default is the honest one: a project that has
    just adopted this tool has no proofs at all, and a check that fails every
    gate on day one is one that gets turned off on day one.

    The key is *absent* here rather than set to `false`. A test that spells the
    value out exercises the parser and never touches the default, which is the
    only thing this claim is about — and its canary would pass against a
    flipped default, which is how the first version of this test was written.

    Canary: flip `Project.require_falsification` to `True` and this fails.
    """
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )

    assert main(["--config", str(config)]) == 0
    assert "UNPROVEN" in capsys.readouterr().out


def test_the_same_project_fails_when_the_requirement_is_set(tmp_path):
    """The explicit `false` is honoured too — the pair of the test above, so a
    parser that ignored the key entirely would not pass both."""
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(CONFIG.format(flag="false"), encoding="utf-8")
    assert main(["--config", str(config)]) == 0


def test_the_requirement_is_satisfied_by_running_the_falsification(tmp_path, capsys):
    """The end-to-end claim: the tool's own remedy clears the condition.

    This is the test that was missing. Each half passed its own check, so
    nothing caught that `--falsify` wrote where no reader looked.
    """
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\nrequire_falsification = true\n'
        '[[gates]]\nname = "g"\nrun = "! grep -q \'x = 2\' a.py"\ntier = "fast"\n'
        'falsify = { file = "a.py", find = "x = 1", replace = "x = 2" }\n',
        encoding="utf-8",
    )
    _repo(tmp_path)

    assert main(["--config", str(config), "--trust", "--falsify"]) == 0
    capsys.readouterr()
    assert main(["--config", str(config)]) == 0


def test_a_broken_tree_is_not_relabelled_a_config_error(tmp_path, capsys):
    """A failing gate outranks the falsification refusal.

    The first version returned 2 unconditionally, so a run with a genuinely
    broken build reported "fix your config" — and a wrapper reading 2 as
    "not a tree failure" would ignore it. The refusal is a fact about the config
    and is printed either way; only the exit code defers, because `1` sends the
    operator to a log that exists and `2` sends them to the wrong file.

    Canary: drop the `if code == 0` guard and this returns 2.
    """
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\nrequire_falsification = true\n'
        '[[gates]]\nname = "g"\nrun = "false"\ntier = "fast"\n'
        'falsify = { file = "a.py", find = "x = 1", replace = "x = 2" }\n',
        encoding="utf-8",
    )
    _repo(tmp_path)

    assert main(["--config", str(config)]) == 1
    # The refusal is still reported — the two findings are not exclusive.
    assert "require_falsification" in capsys.readouterr().err


def test_a_non_bool_requirement_is_refused_at_load(tmp_path):
    """`require_falsification = "yes"` is truthy in Python and would read as
    enabled while the operator wrote a string. Refused rather than coerced."""
    config = tmp_path / "ci.toml"
    config.write_text(CONFIG.format(flag='"yes"'), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load(config)
    assert "require_falsification" in str(exc.value)


def test_the_key_is_refused_under_an_older_schema(tmp_path):
    """The declaration would be dropped silently by a build that predates it —
    a project would believe it required proofs and nothing would enforce it."""
    config = tmp_path / "ci.toml"
    config.write_text(
        CONFIG.format(flag="true").replace("schema_version = 12", "schema_version = 11"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(config)
    message = str(exc.value)
    assert "require_falsification" in message and "schema_version >= 12" in message


def test_falsifying_nothing_is_not_all_gates_proven(tmp_path, capsys):
    """An empty selection is not a universal claim.

    `--tier e2e` on a project with no e2e gates selects nothing, and the report
    printed "all 0 gate(s) shown to fail on their declared mutation" — vacuously
    true, read as "every gate is proven", exiting `0`. That is the reading
    `require_falsification` exists to refuse, produced by the command whose job
    is to satisfy it.

    Canary: restore the bare `return 0` before the `verdicts` check.
    """
    from llocal_ci.cli import main

    root = _repo(tmp_path)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--tier", "e2e", "--falsify"]) == 3
    out = capsys.readouterr().out
    assert "nothing was falsified" in out
    assert "all 0 gate(s)" not in out, "an empty set was reported as all proven"
    assert (root / "a.py").exists(), "the fixture must be a real repo"


# ── the guard is not a step a mode may skip ─────────────────────────────────


def test_falsify_refuses_a_dsn_the_ordinary_run_refuses(tmp_path):
    """`--falsify` built its environment with `build_env` alone and called
    `subprocess` directly, so it skipped `guard_dsn` — which lived at two sites
    inside `run_gate`. A gate the ordinary run *refuses outright* was executed
    by this mode, and the mutation report then read `PROVEN` for it.

    Reproduced before the fix: a `DATABASE_URL` naming no database made the
    ordinary run exit 1 without running the gate, and `--falsify` run it and
    write the un-redacted DSN to disk.
    """
    from llocal_ci.falsify import falsify_gate

    root = _repo(tmp_path)
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    marker = tmp_path / "ran.txt"
    gate = Gate(
        name="g",
        run=f"printf leaked > {marker}",
        tier="fast",
        falsify={"file": "a.py", "find": "x = 1", "replace": "x = 2"},
    )
    source = tmp_path / "ci.toml"
    source.write_text("", encoding="utf-8")
    project = Project(
        project="demo",
        gates=(gate,),
        source=source,
        env={"DATABASE_URL": "postgresql://u:pw@db.internal/"},
    )
    # Created, so the only thing that can stop the gate is the guard: without
    # it the run reaches the log and fails on a missing directory instead, and
    # the test would pass for a reason that has nothing to do with the guard.
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()
    verdict = falsify_gate(project, gate, root, run_dir)
    assert not verdict.falsified
    assert "guard refused" in verdict.detail
    assert not marker.exists(), "the gate ran against a datastore the guard refused"


def test_falsify_runs_the_sandboxed_command_the_runner_would(tmp_path):
    """`denies` is a claim a gate makes about itself, and `sandbox.plan` is what
    enforces it. A mode that runs `gate.run` unconfined while reporting on the
    gate is measuring a command the runner never runs — the guard's hole in the
    other control, and it was open in all three modes."""
    from llocal_ci import sandbox
    from llocal_ci.falsify import falsify_gate

    root = _repo(tmp_path)
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    gate = Gate(
        name="g",
        run="! grep -q 'x = 2' a.py",
        tier="fast",
        denies=("network",),
        falsify={"file": "a.py", "find": "x = 1", "replace": "x = 2"},
    )
    source = tmp_path / "ci.toml"
    source.write_text("", encoding="utf-8")
    project = Project(project="demo", gates=(gate,), source=source)
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()

    seen: list[str] = []
    real = sandbox.plan

    def spy(g, cwd):
        plan = real(g, cwd)
        seen.append(plan.command)
        return plan

    import llocal_ci.falsify as falsify_mod

    falsify_mod.sandbox.plan = spy
    try:
        falsify_gate(project, gate, root, run_dir)
    finally:
        falsify_mod.sandbox.plan = real
    assert seen, "the sandbox plan was never consulted, so the gate ran unconfined"


# ── a failure that proves nothing about the mutation ────────────────────────


def test_a_gate_that_fails_unmutated_is_not_reported_proven(tmp_path):
    """The control run, and the reason it has to exist.

    `--falsify` read *any* non-zero exit as "the mutation was detected". The
    shipped `secrets` gate reads the files git tracks, and the scratch worktree
    is copied without `.git`, so it exited 2 — its own config-error code, "not a
    git repository" — on a tree where the mutation was irrelevant. `--falsify`
    printed `PROVEN` and wrote a proof into the ledger for a gate that had
    detected nothing.

    A gate that cannot run in the worktree is not a gate that was proven; it is
    a gate whose proof is an artefact of the harness. Reproduced here with a
    gate that fails unconditionally.
    """
    from llocal_ci.falsify import falsify_gate

    root = _repo(tmp_path)
    gate = Gate(
        name="g",
        run="exit 2",  # fails whether or not the mutation applied
        tier="fast",
        falsify={"file": "a.py", "find": "x = 1", "replace": "x = 2"},
    )
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()

    verdict = falsify_gate(project, gate, root, run_dir)
    assert not verdict.falsified, "a gate that fails unmutated was reported PROVEN"
    assert "unmutated" in verdict.detail


def test_the_worktree_has_the_git_repository_a_gate_may_need(tmp_path):
    """A gate that reads the tracked files cannot be proven without one.

    `secrets` calls `git ls-files`, and a gate stuck at UNPROVEN forever is the
    "gate that cannot pass" defect — the pressure it creates is to stop running
    `--falsify` at all. The copy gets the repository it would have in a real
    checkout; the control run above is what catches it when it does not.
    """
    from llocal_ci.falsify import falsify_gate

    root = _repo(tmp_path)
    gate = Gate(
        name="g",
        # Reads the tracked files' *content*, which is what `secrets` does: the
        # gate needs `git ls-files` to work, and it must still be able to fail
        # on the mutation. `!` inverts grep, so this passes unmutated and exits
        # 1 once the mutation writes `x = 2`.
        run="! git ls-files -z | xargs -0 grep -q 'x = 2'",
        tier="fast",
        falsify={"file": "a.py", "find": "x = 1", "replace": "x = 2"},
    )
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()

    verdict = falsify_gate(project, gate, root, run_dir)
    assert verdict.falsified, f"the worktree had no git repository: {verdict.detail}"


def test_the_control_run_does_not_overwrite_the_mutated_log(tmp_path):
    """Two runs, two logs. A single `falsify.log` would leave the operator
    reading whichever finished last rather than the one that decided."""
    from llocal_ci.falsify import falsify_gate

    root = _repo(tmp_path)
    gate = Gate(
        name="g",
        run="! grep -q 'x = 2' a.py",
        tier="fast",
        falsify={"file": "a.py", "find": "x = 1", "replace": "x = 2"},
    )
    project = _project(tmp_path, gate)
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir()

    assert falsify_gate(project, gate, root, run_dir).falsified
    assert (run_dir / "falsify-control-g.log").is_file(), "the control run left no log"
    assert (run_dir / "falsify-g.log").is_file(), "the mutated run left no log"


def test_the_scratch_copy_leaves_the_build_output_behind(tmp_path):
    """A copy that carries `target/` is a copy nobody can afford.

    The original exclusion list named `.git`, `.venv`, `node_modules`,
    `.ci-runs` and `__pycache__` — every build *environment*, no build
    *product*. A Rust workspace's `target/` is tens of gigabytes, so `--falsify`
    copied the whole thing before running a one-second gate, and the symptom is
    a hang with no output rather than an error: the tool was working correctly
    on a tree too big to copy. The control-run message already said the scratch
    worktree has "no build output", so this was the intent with a missing list
    entry, not a different intent.

    Asserted through the shared constant rather than by running a copy, because
    what regresses is the *list*, and a 29 GB fixture is not a test.
    """
    from llocal_ci import sandbox

    for name in ("target", ".git", ".venv", "node_modules", ".ci-runs", "__pycache__"):
        assert name in sandbox.SCRATCH_EXCLUDES, f"{name} is copied into every scratch tree"

    # The three copiers must reach the one list. Two of them spelled their own
    # before this, and the disagreement is what let `target` through: fixing one
    # site would have left the other two copying it.
    #
    # Matched on the *entry point*, not on the constant's name. This assertion
    # used to look for `SCRATCH_EXCLUDES` or `_SKIPPED` in each module's source,
    # which was the same thing only while the constant was the only way in. When
    # the copiers moved to `sandbox.copy_ignore(project)` — so a project's own
    # `copy_excludes` could reach them — the spelling vanished and the gate
    # condemned three modules that were more correct than before. A gate keyed
    # on a spelling stops seeing its jurisdiction the day the code renames it.
    import inspect

    from llocal_ci import attribute, falsify, mutate

    checked = 0
    for module in (attribute, falsify, mutate):
        source = inspect.getsource(module)
        assert "copy_ignore" in source, f"{module.__name__} does not use the shared copier"
        # And nobody builds a second list beside it: `ignore_patterns` at a
        # call site is a private spelling of the shared one.
        assert "ignore_patterns" not in source, (
            f"{module.__name__} builds its own exclusion patterns"
        )
        checked += 1
    assert checked == 3, f"only {checked} copiers were checked — the walk is wrong"
