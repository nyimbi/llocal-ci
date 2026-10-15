"""Selecting gates by what a diff can affect (B11), and the two ways that
selection silently fails toward "clean".

The module's whole risk is the direction it fails in. A selection mechanism that
cannot answer its question must run *everything*, because the alternative is
reporting success for a run that selected nothing — a green result that is green
because no gate ran. Three separate ways to get that wrong, all found by
building the attribution search on top of this:

* an empty answer taken from a command that never answered;
* untracked files invisible to `git diff`, so a brand-new source file is a file
  no gate is selected for;
* a `touches` glob that matches one spelling of a path and not the other.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.config import Gate
from llocal_ci.select import affected, changed_files


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")
    (root / "tracked.py").write_text("x\n", encoding="utf-8")
    (root / "docs.md").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _head(root: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


# ── changed_files: the question, and its three failure modes ────────────────


def test_an_uncommitted_change_is_reported_when_head_is_the_base(tmp_path):
    """The defect this file exists for. `git diff --name-only <base>...HEAD`
    exits 0 with empty output when HEAD *is* `base` and the change is
    uncommitted — the ordinary state of a working tree — so the chain stopped
    at a false "nothing changed" and `--touches` selected zero gates and
    reported success."""
    root = _repo(tmp_path)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    assert changed_files(root, _head(root)) == ["tracked.py"]


def test_a_committed_change_is_reported(tmp_path):
    root = _repo(tmp_path)
    base = _head(root)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    _git(root, "commit", "-qam", "change")
    assert changed_files(root, base) == ["tracked.py"]


def test_an_untracked_file_is_reported(tmp_path):
    """`git diff` cannot see a file that was never added, so a brand-new source
    file — precisely the thing a gate should react to — was invisible and the
    gate that owns it was skipped."""
    root = _repo(tmp_path)
    (root / "brand_new.py").write_text("x\n", encoding="utf-8")
    assert changed_files(root, _head(root)) == ["brand_new.py"]


def test_an_untracked_file_alongside_a_tracked_change_is_reported(tmp_path):
    root = _repo(tmp_path)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    (root / "brand_new.py").write_text("x\n", encoding="utf-8")
    assert changed_files(root, _head(root)) == ["brand_new.py", "tracked.py"]


def test_an_unchanged_tree_is_an_empty_list_not_an_unknown(tmp_path):
    """The distinction the module turns on. An empty list means "nothing
    changed, run nothing"; `None` means "run everything". Collapsing them makes
    a docs-only commit run the whole suite."""
    root = _repo(tmp_path)
    assert changed_files(root, _head(root)) == []


def test_an_unknown_revision_is_none_not_empty(tmp_path):
    """Not a repository, or a ref that does not exist. Every caller must treat
    this as "run everything" — the alternative is a broken diff reported as a
    clean run."""
    root = _repo(tmp_path)
    assert changed_files(root, "no-such-revision") is None


def test_a_directory_that_is_not_a_repository_is_none(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert changed_files(plain, "HEAD") is None


def test_gitignored_files_are_not_reported(tmp_path):
    """An ignored file is one the project has said is not part of its source. A
    build artefact changing must not select gates, or the fast tier runs
    everything on every run."""
    root = _repo(tmp_path)
    (root / ".gitignore").write_text("build/\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "ignore")
    (root / "build").mkdir()
    (root / "build" / "out.o").write_text("x\n", encoding="utf-8")
    assert changed_files(root, _head(root)) == []


# ── affected: which gates the diff selects ─────────────────────────────────


def test_a_gate_whose_globs_match_the_diff_is_selected(tmp_path):
    root = _repo(tmp_path)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    gate = Gate(name="py", run="true", tier="fast", touches=("*.py",))
    assert [g.name for g in affected((gate,), root, _head(root))] == ["py"]


def test_a_gate_whose_globs_do_not_match_is_skipped(tmp_path):
    root = _repo(tmp_path)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    gate = Gate(name="docs", run="true", tier="fast", touches=("*.md",))
    assert affected((gate,), root, _head(root)) == ()


def test_a_gate_with_no_touches_always_runs(tmp_path):
    """An undeclared input is one the tool must not assume unchanged. The cost
    of being wrong in this direction is time; the other direction is a missed
    defect."""
    root = _repo(tmp_path)
    (root / "docs.md").write_text("edited\n", encoding="utf-8")
    gate = Gate(name="all", run="true", tier="fast")
    assert [g.name for g in affected((gate,), root, _head(root))] == ["all"]


def test_a_broken_diff_runs_every_gate(tmp_path):
    """The rule the module is built on: a selection that cannot answer its
    question runs everything. Canaried by returning `()` instead of `gates` on
    the `None` branch."""
    root = _repo(tmp_path)
    gate = Gate(name="docs", run="true", tier="fast", touches=("*.md",))
    assert [g.name for g in affected((gate,), root, "no-such-revision")] == ["docs"]


def test_a_new_file_selects_the_gate_that_owns_it(tmp_path):
    """The end-to-end shape of the untracked-file defect: without it, adding a
    source file selected nothing and the run reported a clean selection."""
    root = _repo(tmp_path)
    (root / "brand_new.py").write_text("x\n", encoding="utf-8")
    gate = Gate(name="py", run="true", tier="fast", touches=("*.py",))
    assert [g.name for g in affected((gate,), root, _head(root))] == ["py"]


def test_a_glob_matches_a_file_under_a_directory(tmp_path):
    root = _repo(tmp_path)
    base = _head(root)
    (root / "services").mkdir()
    (root / "services" / "auth.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add service")
    gate = Gate(name="svc", run="true", tier="fast", touches=("services/**",))
    assert [g.name for g in affected((gate,), root, base)] == ["svc"]


def test_a_directory_prefix_matches_without_the_double_star(tmp_path):
    """`services/**` and `services` are two spellings of the same intent, and a
    checker that understands one of them is the bug wearing the gate's
    clothes."""
    root = _repo(tmp_path)
    base = _head(root)
    (root / "services").mkdir()
    (root / "services" / "auth.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add service")
    gate = Gate(name="svc", run="true", tier="fast", touches=("services",))
    assert [g.name for g in affected((gate,), root, base)] == ["svc"]


def test_the_skip_count_is_announced(tmp_path, capsys):
    """A gate silently not run is the appearance of a verification. The count
    is what makes the selection visible rather than implicit."""
    root = _repo(tmp_path)
    (root / "tracked.py").write_text("edited\n", encoding="utf-8")
    docs = Gate(name="docs", run="true", tier="fast", touches=("*.md",))
    py = Gate(name="py", run="true", tier="fast", touches=("*.py",))
    affected((docs, py), root, _head(root))
    assert "1 gate(s) unaffected" in capsys.readouterr().out


# ── the selector and the cache must resolve one glob the same way ───────────


def test_a_double_star_directory_glob_selects_the_gate_that_owns_the_file(tmp_path):
    """`Path.glob("src/**/*.py")` matches `src/keep.py`; `fnmatch` does not.

    The cache resolved `touches` with `root.glob` while the selector used
    `fnmatch`, so a gate declaring `src/**/*.py` had the changed file's content
    in its cache key *and* was skipped by the selector when that file changed.
    The run printed "1 gate(s) unaffected", ran the rest, and exited 0 — a green
    result for the gate that owns the edited file, which never ran.
    """
    root = _repo(tmp_path)
    base = _head(root)
    (root / "src").mkdir()
    (root / "src" / "keep.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add src")
    gate = Gate(name="own", run="true", tier="fast", touches=("src/**/*.py",))
    assert [g.name for g in affected((gate,), root, base)] == ["own"]


def test_a_root_level_double_star_glob_selects_a_root_level_file(tmp_path):
    """`**/*.py` is the other spelling: `glob` matches a root-level `a.py`,
    `fnmatch` does not."""
    root = _repo(tmp_path)
    (root / "brand_new.py").write_text("x\n", encoding="utf-8")
    gate = Gate(name="py", run="true", tier="fast", touches=("**/*.py",))
    assert [g.name for g in affected((gate,), root, _head(root))] == ["py"]


def test_the_selector_agrees_with_the_cache_resolver(tmp_path):
    """One declaration, one answer. The cache resolves a `touches` glob with
    `root.glob`; the selector must call the same path matched.

    Restricted to patterns whose *intent* is a file glob. A pattern naming a
    directory (`src/**` where only `src/deep/a.py` exists) deliberately matches
    more than `glob` returns — the directory-prefix rule, pinned by
    `test_a_directory_name_covers_what_is_under_it` — so those are excluded here
    rather than asserted away.
    """
    root = _repo(tmp_path)
    (root / "src").mkdir()
    (root / "src" / "deep").mkdir()
    (root / "src" / "deep" / "a.py").write_text("x\n", encoding="utf-8")
    (root / "src" / "keep.py").write_text("x\n", encoding="utf-8")
    (root / "src" / "b1.py").write_text("x\n", encoding="utf-8")
    (root / "a.py").write_text("x\n", encoding="utf-8")
    from llocal_ci.globs import matches

    # `src/[ab]*.py` and `src/k?ep.py` are here because the first fix to this
    # divergence covered only `*` and `**`: every other character was
    # `re.escape`d, so a class looked for a file whose name begins with a
    # literal `[`. `Path.glob` reads `[ab]` as a class and found `src/b1.py`
    # while the selector found nothing — the gate owning the changed file was
    # dropped and the run read clean, which is the same failure as the `**`
    # case reached by another spelling.
    for pattern in (
        "src/**/*.py",
        "**/*.py",
        "src/*/*.py",
        "src/keep.py",
        "*.py",
        "src/[ab]*.py",
        "src/k?ep.py",
    ):
        resolved = {str(p.relative_to(root)) for p in root.glob(pattern) if p.is_file()}
        for rel in ("src/deep/a.py", "src/keep.py", "src/b1.py", "a.py"):
            assert matches(rel, (pattern,)) == (rel in resolved), (pattern, rel)
