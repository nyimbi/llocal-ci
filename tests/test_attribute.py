"""Failure attribution: which changed file makes the gate fail.

The search is experimental, so its tests are experiments too: a real repository,
a real gate, and real probes. The properties under test are the ones that make
the answer trustworthy rather than plausible:

* both endpoints are confirmed before anything is narrowed — a bisect over an
  unverified premise searches for the answer to a question nobody asked;
* the empty-subset endpoint proves the scratch tree can run the gate at all, so
  a missing interpreter is reported as a broken mechanism rather than as a
  cause;
* a failure that needs files from both halves is reported as spanning them,
  never resolved to one half arbitrarily;
* a deleted file is named as unsearchable rather than silently dropped.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.attribute import DEFAULT_PROBES, attribute, report
from llocal_ci.config import Gate, Project


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    """A committed base tree. `ci.toml` is committed with it: the tests write it
    after the base commit otherwise, and an untracked config is a changed file
    the search would rightly try to bisect over."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    (root / "ci.toml").write_text("", encoding="utf-8")
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _project(root: Path, gate: Gate) -> Project:
    return Project(project="demo", gates=(gate,), source=root / "ci.toml")


#: The gate fails iff `bad.py` says BAD. `cat` on the other files is not needed:
#: the search only ever asks the gate about the tree it was handed.
_CHECK = "grep -q BAD bad.py && exit 1 || exit 0"


def test_a_single_culprit_is_implicated_and_the_rest_cleared(tmp_path):
    root = _repo(tmp_path, {"bad.py": "OK\n", "other.py": "OK\n", "third.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "other.py").write_text("changed\n", encoding="utf-8")
    (root / "third.py").write_text("changed\n", encoding="utf-8")

    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.conclusive, result.reason
    assert result.implicated == ("bad.py",)
    assert set(result.cleared) == {"other.py", "third.py"}


def test_a_change_that_does_not_fail_the_gate_is_not_attributed(tmp_path):
    """The premise of the whole search. If the tree passes with every changed
    file applied there is no regression in this diff, and narrowing anyway would
    manufacture a culprit out of an environment problem."""
    root = _repo(tmp_path, {"bad.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("still fine\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert not result.conclusive
    assert "not in this diff" in result.reason


def test_a_gate_that_already_fails_at_the_base_is_refused(tmp_path):
    """`base` is claimed to be a revision where the gate passes. Checking it is
    what keeps the search from narrowing a pre-existing failure to whichever
    file the halving happened to land on."""
    root = _repo(tmp_path, {"bad.py": "BAD\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD and worse\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert not result.conclusive
    assert "does not pass at" in result.reason
    assert result.failed_at_base, "the gate was observed failing at the base"
    assert "already failing at" in report(result)
    assert "failing since" not in report(result)


def test_the_report_does_not_claim_a_failure_it_did_not_observe(tmp_path):
    """The heading is a claim, and it was the same claim for every outcome.

    `--attribute` headed each result `failing since <base>` — including a gate
    that passes with the whole diff applied (so it is not failing since
    anything) and a diff that could not be computed (so no probe ran). The
    operator reading the first line was told the failure predates the change in
    both cases, which is the opposite of what the body said.
    """
    root = _repo(tmp_path, {"bad.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("still fine\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    text = report(result)
    assert not result.failed_at_base
    assert "not in this diff" in result.reason
    assert "failing since" not in text, text
    assert "no failure to attribute" in text
    assert "NOT ATTRIBUTED" in text


def test_a_cause_needing_both_halves_is_reported_as_spanning_them(tmp_path):
    """Neither half alone reproduces the failure, so no single file is
    implicated. Returning a half anyway would be a coin flip presented as an
    attribution, which is worse than saying the cause spans both."""
    root = _repo(tmp_path, {"a.py": "OK\n", "b.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "a.py").write_text("BAD\n", encoding="utf-8")
    (root / "b.py").write_text("BAD\n", encoding="utf-8")
    # Fails only when both carry BAD.
    gate = Gate(
        name="check",
        run="grep -q BAD a.py && grep -q BAD b.py && exit 1 || exit 0",
        tier="fast",
    )
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.implicated == ("a.py", "b.py")
    assert "both halves" in result.reason


def test_the_probe_logs_are_kept_for_reading(tmp_path):
    """Every probe is a real run and its log is the evidence for the claim. A
    search whose probes are discarded asks the operator to trust the conclusion
    without the output that produced it."""
    root = _repo(tmp_path, {"bad.py": "OK\n", "other.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "other.py").write_text("x\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    run_dir = tmp_path / "runs"
    attribute(_project(root, gate), gate, root, run_dir, base=base)
    logs = sorted(run_dir.glob("probe-*.log"))
    assert len(logs) >= 3, "the two endpoints and at least one narrowing probe"


def test_the_endpoint_probes_come_first_and_are_recorded(tmp_path):
    root = _repo(tmp_path, {"bad.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.probes[0].files == (), "the empty subset is probed first"
    assert not result.probes[0].failed, "and it must pass, or the search refuses"
    assert result.probes[1].files == ("bad.py",), "then the full change"
    assert result.probes[1].failed


def test_a_deleted_file_is_named_rather_than_silently_dropped(tmp_path):
    """A file the change removes cannot be applied onto the base tree. Dropping
    it without a word would make the implicated set look complete while a whole
    file is missing from the question."""
    root = _repo(tmp_path, {"bad.py": "OK\n", "gone.py": "here\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "gone.py").unlink()
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.implicated == ("bad.py",)
    assert "deleted file" in result.reason
    assert "gone.py" in result.reason


def test_a_new_file_is_absent_from_a_probe_that_excludes_it(tmp_path):
    """A file added by the change is not in the base tree. A probe that omits it
    must have it *absent*, not left over from the previous probe — otherwise
    every later probe measures the union of everything probed so far.

    Four files on purpose, so the halving probes `(c, new)` and then `(c,)`:
    the second must have removed the new file. Without the removal it still
    carries it, the gate still fails, and the search blames `c.py` — a wrong
    file named with full confidence.
    """
    root = _repo(tmp_path, {"a.py": "x\n", "b.py": "x\n", "c.py": "x\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_text("changed\n", encoding="utf-8")
    (root / "new.py").write_text("added\n", encoding="utf-8")
    # Fails iff the new file is present, so only subsets containing it fail.
    gate = Gate(name="check", run="[ -f new.py ] && exit 1 || exit 0", tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.conclusive, result.reason
    assert result.implicated == ("new.py",)
    assert set(result.cleared) == {"a.py", "b.py", "c.py"}


def test_a_timeout_is_a_failure_for_the_purpose_of_the_search(tmp_path):
    """A gate that hangs under the change has told you the change matters. The
    kill is the process *group*, so the next probe does not race a stray
    `sleep`."""
    root = _repo(tmp_path, {"bad.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    gate = Gate(
        name="check", run="grep -q BAD bad.py && sleep 30 || exit 0", tier="fast", timeout=1
    )
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    assert result.implicated == ("bad.py",)
    assert result.probes[1].detail == "timed out"


def test_a_diff_that_cannot_be_computed_is_refused_not_assumed(tmp_path):
    root = tmp_path / "notarepo"
    root.mkdir()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base="nope")
    assert not result.conclusive
    assert "cannot compute a diff" in result.reason


def test_the_report_states_the_claim_the_operator_acts_on(tmp_path):
    root = _repo(tmp_path, {"bad.py": "OK\n", "other.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "other.py").write_text("x\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base)
    text = report(result)
    assert "fails iff bad.py carries the change" in text
    assert "other.py" in text, "the cleared file is stated, not left implicit"
    assert "probe(s), each a real run" in text


def test_the_report_says_not_attributed_rather_than_printing_an_empty_claim(tmp_path):
    root = tmp_path / "notarepo"
    root.mkdir()
    gate = Gate(name="check", run="true", tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base="nope")
    assert "NOT ATTRIBUTED" in report(result)


def test_a_probe_budget_of_zero_still_checks_both_endpoints(tmp_path):
    """The budget bounds the *search*, not the premise. Refusing before the
    endpoints are confirmed would report "nothing searched" for a change set
    that was never even established to contain the failure."""
    root = _repo(tmp_path, {"bad.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    gate = Gate(name="check", run=_CHECK, tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base, budget=0)
    assert result.conclusive
    assert result.implicated == ("bad.py",)
    assert len(result.probes) == 2, "endpoints only, no halving"
    assert DEFAULT_PROBES == 8


def test_a_file_outside_the_probe_budget_is_not_reported_as_cleared(tmp_path):
    """Only files the search *varied* can be cleared.

    `cleared` was `candidates not implicated` plus `truncated`, and `truncated`
    is the files past the budget — the ones no probe ever applied. The report
    then said "f3.txt made no difference" and "f3.txt was outside the probe
    budget and was not searched" in the same output, about a file that kept its
    changed content in every tree the gate saw. A reader who notices the
    contradiction stops believing the block that carries the answer.
    """
    root = _repo(tmp_path, {"f1.txt": "OK\n", "f2.txt": "OK\n", "f3.txt": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "f1.txt").write_text("BAD\n", encoding="utf-8")
    (root / "f2.txt").write_text("X\n", encoding="utf-8")
    (root / "f3.txt").write_text("Y\n", encoding="utf-8")
    gate = Gate(name="check", run="grep -q BAD f1.txt && exit 1 || exit 0", tier="fast")
    result = attribute(_project(root, gate), gate, root, tmp_path / "runs", base=base, budget=1)
    assert result.implicated == ("f1.txt",)
    assert "f2.txt" in result.cleared, "f2 was probed alone and passed"
    assert "f3.txt" not in result.cleared, "f3 was never applied in any probe"
    # Named where it belongs instead, so the file is not silently forgotten.
    assert "outside the probe budget" in result.reason
    text = report(result)
    assert "f3.txt" not in text.split("caveat:")[0]


# ── the CLI boundary ────────────────────────────────────────────────────────


def test_the_cli_returns_two_when_nothing_could_be_attributed(tmp_path, capsys):
    """A search that established nothing is a finding about the question, not
    about the tree, and a wrapper reading `$?` must be able to tell them
    apart from a successful attribution."""
    from llocal_ci.cli import main

    root = _repo(tmp_path, {"bad.py": "OK\n"})
    (root / "ci.toml").write_text(
        'project = "d"\nschema_version = 11\n'
        '[[gates]]\nname = "check"\n'
        'run = "grep -q BAD bad.py && exit 1 || exit 0"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--config",
                str(root / "ci.toml"),
                "--trust",
                "--attribute",
                "HEAD",
                "--run-dir",
                str(tmp_path / "runs"),
            ]
        )
        == 2
    )
    assert "NOT ATTRIBUTED" in capsys.readouterr().out


def test_the_cli_attributes_a_real_regression(tmp_path, capsys):
    from llocal_ci.cli import main

    root = _repo(tmp_path, {"bad.py": "OK\n", "other.py": "OK\n"})
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    (root / "bad.py").write_text("BAD\n", encoding="utf-8")
    (root / "other.py").write_text("x\n", encoding="utf-8")
    (root / "ci.toml").write_text(
        'project = "d"\nschema_version = 11\n'
        '[[gates]]\nname = "check"\n'
        'run = "grep -q BAD bad.py && exit 1 || exit 0"\ntier = "fast"\n',
        encoding="utf-8",
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "config")
    assert (
        main(
            [
                "--config",
                str(root / "ci.toml"),
                "--trust",
                "--attribute",
                base,
                "--run-dir",
                str(tmp_path / "runs"),
            ]
        )
        == 0
    )
    assert "fails iff bad.py" in capsys.readouterr().out


def test_attribute_refuses_a_dsn_the_ordinary_run_refuses(tmp_path):
    """The third of the three modes that built their environment with
    `build_env` alone. A refusal folded into `Probe.failed` would attribute the
    failure to whichever files the probe happened to apply — a finding about the
    diff invented from a finding about the configuration."""
    import pytest

    from llocal_ci.attribute import AttributionError

    root = _repo(tmp_path, {"f1.txt": "a\n", "f2.txt": "b\n"})
    (root / "f1.txt").write_text("a-broken\n", encoding="utf-8")
    (root / "f2.txt").write_text("b2\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "change")
    gate = Gate(name="g", run="! grep -q a-broken f1.txt", tier="fast")
    project = Project(
        project="demo",
        gates=(gate,),
        source=root / "ci.toml",
        env={"DATABASE_URL": "postgresql://u:pw@db.internal/"},
    )
    with pytest.raises(AttributionError, match="guard refused"):
        attribute(project, gate, root, tmp_path / "probes", base="HEAD~1", budget=2)
