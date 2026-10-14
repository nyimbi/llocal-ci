"""Content-addressed caching, retries, and the two statuses that are not PASS.

The design rule under test is one sentence: a cache hit is `CACHED` and a
retried pass is `FLAKY`, and neither is ever counted as a pass. Collapsing
either into PASS is how a suite reports green for something that did not
happen — a result from an earlier tree, or a gate that failed before it passed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llocal_ci import observe
from llocal_ci.cache import lookup, store, key
from llocal_ci.config import Gate


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, body in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return tmp_path


def _gate(**kw) -> Gate:
    base = {"name": "g", "run": "true", "tier": "fast"}
    return Gate(**{**base, **kw})


# ── the key ─────────────────────────────────────────────────────────────────


def test_a_gate_with_no_declared_inputs_is_never_cached(tmp_path):
    """An undeclared input is one the tool must not assume unchanged."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert key(root, _gate()) is None


def test_identical_content_hashes_the_same(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    assert key(root, gate) == key(root, gate)


def test_a_touched_but_identical_file_still_hits(tmp_path):
    """Content, not mtime: a checkout that rewrites every mtime would
    otherwise miss the cache every single time."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    before = key(root, gate)
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")  # same bytes
    assert key(root, gate) == before


def test_changed_content_misses(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    before = key(root, gate)
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert key(root, gate) != before


def test_the_command_is_part_of_the_key(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    assert key(root, _gate(touches=("src/**",), run="a")) != key(
        root, _gate(touches=("src/**",), run="b")
    )


def test_the_env_is_part_of_the_key(tmp_path):
    """A gate run against a different database has not been verified by the
    earlier result, however identical the source is."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    one = _gate(touches=("src/**",), env={"DATABASE_URL": "postgresql://h/a_test"})
    two = _gate(touches=("src/**",), env={"DATABASE_URL": "postgresql://h/b_test"})
    assert key(root, one) != key(root, two)


def test_a_gate_whose_globs_match_nothing_is_not_cached(tmp_path):
    """A glob typo must not make every gate look unchanged."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert key(root, _gate(touches=("nope/**",))) is None


def test_a_falsify_gate_is_not_cached(tmp_path):
    """It asks whether the gate *can* fail, which a previous run cannot answer."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",), falsify={"file": "src/a.py"})
    assert key(root, gate) is None


# ── the store ───────────────────────────────────────────────────────────────


def test_a_stored_result_is_served_under_the_same_inputs(tmp_path):
    from llocal_ci.cache import Entry

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    gate = _gate(touches=("src/**",))
    store(cache_dir, root, gate, Entry("", "g", "PASS", "", 1.5, "2026-01-01T00:00:00Z"))
    hit = lookup(cache_dir, root, gate)
    assert hit is not None and hit.status == "PASS"


def test_a_cached_failure_is_served_as_a_failure(tmp_path):
    """A known-broken gate is exactly as broken on an unchanged tree."""
    from llocal_ci.cache import Entry

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    gate = _gate(touches=("src/**",))
    store(cache_dir, root, gate, Entry("", "g", "FAIL", "exit 1", 0.2, "now"))
    hit = lookup(cache_dir, root, gate)
    assert hit is not None and hit.status == "FAIL"


def test_a_skip_is_never_stored(tmp_path):
    """A skip is a fact about this machine, not about the tree."""
    from llocal_ci.cache import Entry

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    store(cache_dir, root, _gate(touches=("src/**",)), Entry("", "g", "SKIP", "", 0.0, "now"))
    assert lookup(cache_dir, root, _gate(touches=("src/**",))) is None


def test_a_corrupt_entry_does_not_fail_the_run(tmp_path):
    from llocal_ci.cache import _path

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _path(cache_dir, "g").write_text("{not json", encoding="utf-8")
    assert lookup(cache_dir, root, _gate(touches=("src/**",))) is None


# ── the statuses, end to end ────────────────────────────────────────────────


def _run(tmp_path: Path, body: str, *flags: str) -> int:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(
        ["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r"), *flags]
    )


COUNTED = (
    'project = "d"\nschema_version = 4\n'
    '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
    'touches = ["src/**"]\ntier = "fast"\n'
)


def test_a_cached_gate_does_not_run_again(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    assert _run(root, COUNTED) == 0
    assert _run(root, COUNTED) == 0
    assert (root / "n.txt").read_text().count("x") == 1


def test_no_cache_forces_the_rerun(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    _run(root, COUNTED)
    _run(root, COUNTED, "--no-cache")
    assert (root / "n.txt").read_text().count("x") == 2


def test_editing_a_touched_file_invalidates_the_cache(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    _run(root, COUNTED)
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    _run(root, COUNTED)
    assert (root / "n.txt").read_text().count("x") == 2


# ── the key, over observed inputs ───────────────────────────────────────────


def test_an_observed_key_is_not_the_declared_key(tmp_path):
    """The two are different questions: "did anything I declared change" and
    "did anything I actually read change". A gate keyed on the declaration is
    re-run for a change to a file it never opened."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n", "docs/b.md": "b\n"})
    gate = _gate(touches=("src/**", "docs/**"), cache_on_observed=True)
    declared = key(root, _gate(touches=("src/**", "docs/**")))
    assert declared != key(root, gate, reads=("src/a.py",))


def test_an_observed_key_differs_from_the_declared_key_on_identical_inputs(tmp_path):
    """The collision the two key spaces would otherwise have. A gate declaring
    `src/**` that matches exactly the one file it reads produces the same
    material either way, so flipping `cache_on_observed` on would silently
    serve an entry produced under the declaration — a key that did not change
    when the question did."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    plain = _gate(touches=("src/**",))
    opted = _gate(touches=("src/**",), cache_on_observed=True)
    assert key(root, plain) != key(root, opted, reads=("src/a.py",))


def test_an_observed_key_ignores_an_unread_declared_file(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n", "docs/b.md": "b\n"})
    gate = _gate(touches=("src/**", "docs/**"), cache_on_observed=True)
    before = key(root, gate, reads=("src/a.py",))
    (root / "docs" / "b.md").write_text("changed\n", encoding="utf-8")
    assert key(root, gate, reads=("src/a.py",)) == before


def test_an_observed_key_follows_a_read_file(tmp_path):
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    before = key(root, gate, reads=("src/a.py",))
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert key(root, gate, reads=("src/a.py",)) != before


def test_a_gate_not_opted_in_ignores_the_observation_entirely(tmp_path):
    """The default stays the declaration, because the declaration is a superset
    by intent and a superset is the safe direction for a cache."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    assert key(root, gate, reads=("src/a.py",)) == key(root, gate)


def test_an_opted_in_gate_with_no_observation_is_not_cached(tmp_path):
    """An unobserved gate is exactly the "I do not know what this reads" case,
    and the safe answer for that is to run it."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    assert key(root, gate, reads=()) is None


def test_an_observed_input_that_vanished_is_not_cached(tmp_path):
    """A recorded read set naming a file that is now gone is a read set from a
    tree that no longer exists. Hashing it as unchanged is the failure."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    assert key(root, gate, reads=("src/gone.py",)) is None


def test_an_observed_key_is_stable_across_read_order(tmp_path):
    """A trace reports opens in the order the gate made them, which is not a
    property of the tree. A key that changed with it would miss every time."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n", "src/b.py": "y = 2\n"})
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    assert key(root, gate, reads=("src/a.py", "src/b.py")) == key(
        root, gate, reads=("src/b.py", "src/a.py")
    )


def test_observed_keying_needs_touches(tmp_path):
    """The observed set is the narrower of the two, and the declaration is what
    bounds it. Without one the gate would be cached on whatever it happened to
    open on its first run."""
    root = _repo(tmp_path, {})
    from llocal_ci.config import ConfigError, load

    (root / "ci.toml").write_text(
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        "cache_on_observed = true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(root / "ci.toml")
    assert "cache_on_observed" in str(exc.value)
    assert "touches" in str(exc.value)


def test_cache_on_observed_must_be_a_bool(tmp_path):
    from llocal_ci.config import ConfigError, load

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    (root / "ci.toml").write_text(
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        'touches = ["src/**"]\ncache_on_observed = "yes"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(root / "ci.toml")
    assert "must be true or false" in str(exc.value)


def test_a_gate_opted_in_without_an_observation_says_so(tmp_path, capsys):
    """Named, not silently uncached: a gate that re-runs every time should say
    why, rather than letting the operator infer it from the absent speed-up."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ncache_on_observed = true\ntier = "fast"\n'
    )
    assert _run(root, body) == 0
    assert "no recorded trace" in capsys.readouterr().err
    assert (root / "n.txt").read_text().count("x") == 1


def test_an_observed_gate_is_cached_across_an_unread_declared_change(tmp_path):
    """The whole point, end to end: the declared glob covers `docs/**`, the
    observation says the gate never opened it, and a change there is served
    from the cache instead of re-running a gate it cannot affect."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n", "docs/b.md": "b\n"})
    run_dir = root / "r"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / observe.OBSERVATIONS_NAME).write_text(
        json.dumps(
            [
                {
                    "gate": "counted",
                    "method": "traced",
                    "reads": ["src/a.py"],
                    "writes": [],
                    "why": "",
                }
            ]
        ),
        encoding="utf-8",
    )
    body = (
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**", "docs/**"]\ncache_on_observed = true\ntier = "fast"\n'
    )
    assert _run(root, body) == 0
    (root / "docs" / "b.md").write_text("changed\n", encoding="utf-8")
    assert _run(root, body) == 0
    assert (root / "n.txt").read_text().count("x") == 1


FLAKY = (
    'project = "d"\nschema_version = 4\n'
    '[[gates]]\nname = "flappy"\n'
    'run = "echo t >> t.txt; test $(wc -l < t.txt) -ge 2"\n'
    "retries = 2\ntier = \"fast\"\n"
)


def test_a_gate_that_passes_on_retry_is_flaky_not_pass(tmp_path, capsys):
    """The retry makes a flaky suite survivable; the status stops it being
    invisible. Exiting 0 here is how a flake gets averaged into green."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert _run(root, FLAKY) == 1
    out = capsys.readouterr().out
    assert "FLAKY" in out
    assert "1 passed" not in out


def test_allow_flaky_opts_out_of_the_non_zero_exit(tmp_path):
    """The opt-in is per-invocation and explicit, never a project default
    nobody remembers setting."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert _run(root, FLAKY, "--allow-flaky") == 0


def test_a_gate_without_retries_that_fails_stays_failed(tmp_path):
    body = (
        'project = "d"\nschema_version = 4\n'
        '[[gates]]\nname = "broken"\nrun = "false"\ntier = "fast"\n'
    )
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert _run(root, body) == 1


def test_retries_must_be_a_non_negative_integer(tmp_path):
    import pytest

    from llocal_ci.config import ConfigError, load

    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 4\n'
        '[[gates]]\nname = "g"\nrun = "true"\nretries = -1\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "retries" in str(exc.value)


# ── fail-fast ───────────────────────────────────────────────────────────────


FAIL_FAST = (
    'project = "d"\nschema_version = 4\n'
    '[[gates]]\nname = "boom"\nrun = "false"\ntier = "fast"\n'
    '[[gates]]\nname = "after"\nrun = "echo ran > after.txt"\n'
    'tier = "fast"\ndepends_on = ["boom"]\n'
)


def test_fail_fast_does_not_start_a_later_wave(tmp_path):
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert _run(root, FAIL_FAST, "--fail-fast") == 1
    assert not (root / "after.txt").exists()


def test_without_fail_fast_the_later_wave_runs(tmp_path):
    """The default is exhaustive: the full picture is what the operator wants
    from a pre-push run, and a fast no is what `--fail-fast` is for."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    assert _run(root, FAIL_FAST) == 1
    assert (root / "after.txt").exists()


def test_fail_fast_reports_what_it_did_not_run(tmp_path, capsys):
    """A gate that did not run must not be silent: an unlisted gate reads as
    one that passed."""
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    _run(root, FAIL_FAST, "--fail-fast")
    out = capsys.readouterr().out
    assert "after" in out and "fail-fast" in out
