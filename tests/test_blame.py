"""Blame-aware failure mapping: which commit last touched the failing lines.

`git blame` is a real subprocess against a real repository, so the tests build
one. The properties that make the report trustworthy rather than merely
plausible:

* an **uncommitted** line is reported as uncommitted, never as a commit hash —
  the all-zero object id is the most useful answer `git blame` gives here and
  printing it as `0000000` beside real short hashes invites a lookup that finds
  nothing;
* a path is blamed only when it resolves to **exactly one** tracked file: a
  suffix that matches two files is a `cd` in the gate's `run`, not a coin flip
  to be guessed;
* the report distinguishes "I found no location in the log" from "I found
  locations and none resolved" — different findings about different things;
* a gate that wrote no log is a reason, not a crash.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.blame import (
    MAX_LINES_PER_FILE,
    latest_log,
    map_failure,
    report,
    sites,
)
from llocal_ci.config import Gate


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)
    return proc.stdout


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    return root


def _commit(root: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD").strip()


def _gate(name: str = "unit") -> Gate:
    return Gate(name=name, run="pytest", tier="fast")


def _log(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "gate.log"
    path.write_text(text, encoding="utf-8")
    return path


# --- the parser ------------------------------------------------------------


def test_the_dominant_path_colon_line_form_is_parsed(tmp_path):
    text = "tests/test_x.py:12:5: error: something\n"
    found = sites(text)
    assert [(s.path, s.line) for s in found] == [("tests/test_x.py", 12)]


def test_a_traceback_file_line_form_is_parsed():
    text = '  File "/abs/pkg/mod.py", line 88, in run\n    raise ValueError\n'
    found = sites(text)
    assert [(s.path, s.line) for s in found] == [("/abs/pkg/mod.py", 88)]


def test_the_arrow_form_is_parsed():
    text = "error[E0308]: mismatched types\n  --> src/main.rs:42:9\n"
    found = sites(text)
    assert [(s.path, s.line) for s in found] == [("src/main.rs", 42)]


def test_the_paren_form_is_parsed():
    text = "src/win.c(77): error C2143: syntax error\n"
    found = sites(text)
    assert [(s.path, s.line) for s in found] == [("src/win.c", 77)]


def test_an_assertion_is_not_read_as_a_location():
    """`assert 2 == 3` has a number and a colon is common in a tail; requiring a
    path-shaped token before the line number is what keeps it out."""
    found = sites("E   assert 2 == 3\nE    +  where 2 = len('ab')\n")
    assert found == []


def test_a_duration_is_not_read_as_a_location():
    assert sites("1 failed, 4 passed in 0.12s\n") == []


def test_the_same_location_is_reported_once_in_log_order():
    text = "a.py:1: first\nb.py:2: second\na.py:1: again\n"
    found = sites(text)
    assert [(s.path, s.line) for s in found] == [("a.py", 1), ("b.py", 2)]


def test_the_named_line_is_kept_so_the_report_can_show_what_the_gate_said():
    found = sites("pkg/mod.py:9: AssertionError: expected 3\n")
    assert "AssertionError" in found[0].text


# --- resolution ------------------------------------------------------------


def test_a_root_relative_path_is_blamed(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"pkg/mod.py": "one\ntwo\nthree\n"}, "add mod")
    mapping = map_failure(_gate(), root, _log(tmp_path, "pkg/mod.py:2: boom\n"))
    assert [b.path for b in mapping.blames] == ["pkg/mod.py"]
    assert mapping.blames[0].resolved


def test_a_path_relative_to_a_cd_is_resolved_by_its_unique_suffix(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"services/api/tests/test_x.py": "a\nb\n"}, "add nested")
    mapping = map_failure(_gate(), root, _log(tmp_path, "tests/test_x.py:1: boom\n"))
    assert [b.path for b in mapping.blames] == ["services/api/tests/test_x.py"]


def test_an_ambiguous_suffix_is_refused_rather_than_guessed(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"a/tests/test_x.py": "1\n", "b/tests/test_x.py": "1\n"}, "both")
    mapping = map_failure(_gate(), root, _log(tmp_path, "tests/test_x.py:1: boom\n"))
    assert mapping.blames == []
    assert mapping.ambiguous
    assert "ambiguous" in mapping.ambiguous[0]


def test_a_path_matching_no_tracked_file_is_named_as_unresolved(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"real.py": "1\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "ghost.py:1: boom\n"))
    assert mapping.unresolved == ["ghost.py"]
    assert mapping.ambiguous == []


def test_a_log_with_no_location_says_so_rather_than_blaming_nothing(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"real.py": "1\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "Killed\n"))
    assert mapping.blames == []
    assert "no file and line" in mapping.reason


def test_a_log_whose_paths_all_fail_to_resolve_says_that_instead(tmp_path):
    """Two different findings: nothing was named, versus things were named and
    none of them is in the tree. The second is a config problem."""
    root = _repo(tmp_path)
    _commit(root, {"real.py": "1\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "ghost.py:1: boom\n"))
    assert mapping.blames == []
    assert "could be resolved" in mapping.reason


def test_a_missing_log_is_a_reason_not_a_crash(tmp_path):
    root = _repo(tmp_path)
    mapping = map_failure(_gate(), root, None)
    assert mapping.reason == "the gate wrote no log to read"


def test_an_unreadable_log_is_a_reason_not_a_crash(tmp_path):
    root = _repo(tmp_path)
    mapping = map_failure(_gate(), root, tmp_path / "does-not-exist.log")
    assert "cannot read" in mapping.reason


# --- attribution -----------------------------------------------------------


def test_the_commit_that_touched_the_line_is_named(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"pkg/mod.py": "one\n"}, "first")
    second = _commit(root, {"pkg/mod.py": "one\ntwo\n"}, "add the second line")
    mapping = map_failure(_gate(), root, _log(tmp_path, "pkg/mod.py:2: boom\n"))
    blame = mapping.blames[0]
    assert blame.commit == second[:12]
    assert blame.summary == "add the second line"
    assert blame.author == "T"


def test_an_earlier_line_blames_an_earlier_commit(tmp_path):
    """The point of the feature: two lines of one file, two different commits."""
    root = _repo(tmp_path)
    first = _commit(root, {"pkg/mod.py": "one\n"}, "first")
    _commit(root, {"pkg/mod.py": "one\ntwo\n"}, "second")
    mapping = map_failure(_gate(), root, _log(tmp_path, "pkg/mod.py:1: boom\n"))
    assert mapping.blames[0].commit == first[:12]


def test_an_uncommitted_line_is_reported_as_uncommitted_not_as_a_hash(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"pkg/mod.py": "one\n"}, "first")
    (root / "pkg/mod.py").write_text("one\ntwo\n", encoding="utf-8")
    mapping = map_failure(_gate(), root, _log(tmp_path, "pkg/mod.py:2: boom\n"))
    blame = mapping.blames[0]
    assert blame.dirty
    assert blame.commit == ""
    assert blame.resolved
    assert "UNCOMMITTED" in report(mapping)


def test_the_report_groups_lines_under_the_commit_that_touched_them(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"pkg/mod.py": "one\ntwo\n"}, "both lines")
    mapping = map_failure(_gate(), root, _log(tmp_path, "pkg/mod.py:1: a\npkg/mod.py:2: b\n"))
    rendered = report(mapping)
    assert rendered.count("both lines") == 1
    assert "pkg/mod.py:1" in rendered and "pkg/mod.py:2" in rendered


def test_only_the_lines_the_log_named_are_blamed(tmp_path):
    """A file of a thousand lines with one failing line is one blame entry, not
    a thousand — the log is the jurisdiction, not the file."""
    root = _repo(tmp_path)
    _commit(root, {"big.py": "\n".join(str(n) for n in range(500)) + "\n"}, "big")
    mapping = map_failure(_gate(), root, _log(tmp_path, "big.py:250: boom\n"))
    assert len(mapping.blames) == 1
    assert mapping.blames[0].line == 250


def test_lines_past_the_per_file_cap_are_not_blamed(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"big.py": "\n".join(str(n) for n in range(100)) + "\n"}, "big")
    text = "\n".join(f"big.py:{n}: boom" for n in range(1, 100)) + "\n"
    mapping = map_failure(_gate(), root, _log(tmp_path, text))
    assert len(mapping.blames) == MAX_LINES_PER_FILE


def test_files_past_the_file_cap_are_named_as_dropped(tmp_path):
    root = _repo(tmp_path)
    files = {f"m{i}.py": "x\n" for i in range(6)}
    _commit(root, files, "six")
    text = "\n".join(f"m{i}.py:1: boom" for i in range(6)) + "\n"
    mapping = map_failure(_gate(), root, _log(tmp_path, text), max_files=2)
    assert len(mapping.dropped) == 4
    assert "cap" in report(mapping)


def test_a_blame_failure_on_one_file_does_not_lose_the_others(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"good.py": "x\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "good.py:1: a\nignored.py:1: b\n"))
    assert any(b.resolved for b in mapping.blames)


def test_the_file_the_log_named_first_sorts_first(tmp_path):
    root = _repo(tmp_path)
    _commit(root, {"z.py": "x\n", "a.py": "y\n"}, "two")
    mapping = map_failure(_gate(), root, _log(tmp_path, "z.py:1: first\na.py:1: second\n"))
    assert mapping.blames[0].path == "z.py"


# --- the newest failing log -------------------------------------------------


def _manifest(run_dir: Path, run_id: str, gates: list[dict], finished: str) -> None:
    import json

    directory = run_dir / run_id
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(
        json.dumps({"run_id": run_id, "finished": finished, "gates": gates}),
        encoding="utf-8",
    )


def test_the_newest_failing_log_is_the_one_mapped(tmp_path):
    """Not the newest `.log` on disk: a name is not a time, and a gate that
    passed in the newest run has no failure to explain."""
    root = _repo(tmp_path)
    _commit(root, {"pkg/mod.py": "one\ntwo\n"}, "one")
    run_dir = tmp_path / "runs"
    old = tmp_path / "old.log"
    old.write_text("pkg/mod.py:1: old\n", encoding="utf-8")
    new = tmp_path / "new.log"
    new.write_text("pkg/mod.py:2: new\n", encoding="utf-8")
    _manifest(
        run_dir,
        "20260101T000000-aaa",
        [{"name": "unit", "status": "FAIL", "log": str(old)}],
        "2026-01-01T00:00:00",
    )
    _manifest(
        run_dir,
        "20260102T000000-bbb",
        [{"name": "unit", "status": "FAIL", "log": str(new)}],
        "2026-01-02T00:00:00",
    )
    found = latest_log(run_dir, "unit")
    assert found == new
    mapping = map_failure(_gate(), root, found)
    assert mapping.blames[0].line == 2


def test_a_gate_that_only_passed_has_no_failing_log(tmp_path):
    run_dir = tmp_path / "runs"
    _manifest(
        run_dir,
        "20260101T000000-aaa",
        [{"name": "unit", "status": "PASS", "log": "/nowhere.log"}],
        "2026-01-01T00:00:00",
    )
    assert latest_log(run_dir, "unit") is None


def test_an_empty_history_has_no_failing_log(tmp_path):
    assert latest_log(tmp_path / "nothing", "unit") is None


def test_a_file_named_without_a_line_is_not_reported_as_naming_nothing(tmp_path):
    """A formatter names what to change, not where, and that is a finding.

    The old branch said "the log names no file and line this reader
    recognises" for a log whose first line is a file path. The operator reading
    that looks for a crash that printed nothing; the actual answer is that the
    tool reports files and there is no line to blame.
    """
    root = _repo(tmp_path)
    _commit(root, {"real.py": "1\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "Would reformat: src/llocal_ci/ui.py\n"))
    assert mapping.blames == []
    assert "no file and line" not in mapping.reason
    assert "1 file(s) but no line number" in mapping.reason
    assert "src/llocal_ci/ui.py" in mapping.reason


def test_a_log_with_neither_a_file_nor_a_line_still_says_that(tmp_path):
    """The control: the file-only branch must not swallow the no-location case."""
    root = _repo(tmp_path)
    _commit(root, {"real.py": "1\n"}, "one")
    mapping = map_failure(_gate(), root, _log(tmp_path, "Killed\n"))
    assert "no file and line" in mapping.reason
