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

from llocal_ci import cache, observe
from llocal_ci.cache import key, lookup, store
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


def test_an_entry_that_is_not_an_object_does_not_fail_the_run(tmp_path):
    """The corrupt-entry test above covers the file that does not parse.

    `[1, 2, 3]`, `null` and `42` do parse, and `row.get` on any of them raised
    `AttributeError` out of the runner's ordinary path — where `main` reports an
    escaping exception as exit **1**, "a gate failed, the tree is broken", for a
    corrupt cache file. An unreadable entry is no entry, which is the stance the
    parse guard already takes.

    Canary: drop the `isinstance(row, dict)` guard and this raises.
    """
    from llocal_ci.cache import _path

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    for body in ("[1, 2, 3]", "null", "42", '"a string"'):
        _path(cache_dir, "g").write_text(body, encoding="utf-8")
        assert lookup(cache_dir, root, _gate(touches=("src/**",))) is None, body


# ── the statuses, end to end ────────────────────────────────────────────────


def _run(tmp_path: Path, body: str, *flags: str) -> int:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r"), *flags])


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


# ── the key, over the environment the gate runs in ──────────────────────────


def test_the_project_env_is_part_of_the_key(tmp_path):
    """A project that repoints its database changes what the gate verified
    without touching the gate. A key blind to that serves a PASS from the old
    database for a tree nobody tested against the new one."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    assert key(root, gate, env={"DATABASE_URL": "postgresql:///devdb"}) != key(
        root, gate, env={"DATABASE_URL": "postgresql:///otherdb"}
    )


def test_the_effective_env_is_what_keys_not_the_declaration(tmp_path):
    """`gate.env` is the gate's own declaration; the effective env also carries
    the project's `[env]` defaults, which is where a `DATABASE_URL` usually
    lives. Keying on the declaration alone is the defect."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    gate = _gate(touches=("src/**",))
    assert key(root, gate, env={"DATABASE_URL": "postgresql:///a"}) != key(
        root, gate, env={"DATABASE_URL": "postgresql:///b"}
    )


def test_a_changed_project_env_invalidates_a_stored_result(tmp_path):
    """End to end, through the runner: the gate runs, the project's env moves,
    and the gate runs again rather than being served the earlier verdict."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[env]\nDATABASE_URL = "{dsn}"\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    assert _run(root, body.format(dsn="postgresql://u:p@localhost:5432/devdb")) == 0
    assert _run(root, body.format(dsn="postgresql://u:p@localhost:5432/otherdb")) == 0
    assert (root / "n.txt").read_text().count("x") == 2


def test_an_unchanged_project_env_still_hits(tmp_path):
    """The other direction, or the fix would be "never cache anything"."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[env]\nDATABASE_URL = "postgresql://u:p@localhost:5432/devdb"\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    assert _run(root, body) == 0
    assert _run(root, body) == 0
    assert (root / "n.txt").read_text().count("x") == 1


def test_the_guard_runs_before_the_cache_is_consulted(tmp_path, monkeypatch):
    """The ordering the comment above the check already claimed and the code did
    not do. The guard reads `CI_PROTECTED_DATABASES` from the ambient
    environment, which is not in the cache key — so with the cache checked
    first, an operator who tightens the denylist is answered with the cached
    PASS the guard exists to refuse.

    A cached green that a refusal would have blocked is the tool's own defect
    class: green, and verifying nothing.
    """
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[env]\nDATABASE_URL = "postgresql://u:p@localhost:5432/stagingdb"\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    # Run once with `stagingdb` unprotected: the gate passes and is cached.
    monkeypatch.delenv("CI_PROTECTED_DATABASES", raising=False)
    assert _run(root, body) == 0

    # Now the operator protects it. Same config, same inputs, same key — and
    # the guard must refuse rather than serve the cached PASS.
    monkeypatch.setenv("CI_PROTECTED_DATABASES", "postgres,stagingdb")
    assert _run(root, body) == 1
    assert (root / "n.txt").read_text().count("x") == 1


def test_every_verdict_bearing_field_is_in_the_key(tmp_path):
    """The class, not the instance. Three separate defects came from listing the
    key's fields by hand — the effective env, `denies`, and `exits` — and each
    was found only by asking what else was missing. This asks the question once:
    every `Gate` field that is not explicitly verdict-neutral must move the key.
    """
    import dataclasses

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    base = _gate(touches=("src/**",))
    for f in dataclasses.fields(Gate):
        if f.name in cache._VERDICT_NEUTRAL:
            continue
        # A value of the right shape that differs from the default.
        if f.name == "falsify":
            changed = {"file": "a.py", "find": "x", "replace": "y"}
        elif isinstance(f.default, tuple):
            changed = ("zzz",)
        elif isinstance(f.default, bool):
            changed = not f.default
        elif isinstance(f.default, int | float):
            changed = (f.default or 0) + 1
        elif isinstance(f.default, str):
            changed = (f.default or "") + "zzz"
        else:
            changed = "zzz"
        overrides: dict[str, object] = {"touches": ("src/**",)}
        overrides[f.name] = changed
        other = _gate(**overrides)  # type: ignore[arg-type]
        assert key(root, base) != key(root, other), f"`{f.name}` is not in the key"


def test_a_denies_change_invalidates_the_cache(tmp_path):
    """Removing a confinement must not be served the verdict from when the gate
    was confined. A cached PASS for a gate that would now reach the network is
    a green that describes a run nobody performed."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    assert _run(root, body + 'denies = ["network"]\n') == 0
    assert _run(root, body) == 0
    assert (root / "n.txt").read_text().count("x") == 2


def test_an_exits_change_invalidates_the_cache(tmp_path):
    """A gate that declared `[0, 1]` and now declares `[0]` is a different
    contract, and the earlier PASS was produced under the looser one."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    assert _run(root, body + "exits = [0, 1]\n") == 0
    assert _run(root, body) == 0
    assert (root / "n.txt").read_text().count("x") == 2


def test_a_verdict_neutral_field_does_not_invalidate_the_cache(tmp_path):
    """The other direction. A field that provably cannot change the verdict must
    not cause a re-run, or the cache is defeated by editing a comment field."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    body = (
        'project = "d"\nschema_version = 10\n'
        '[[gates]]\nname = "counted"\nrun = "echo x >> n.txt"\n'
        'touches = ["src/**"]\ntier = "fast"\n'
    )
    assert _run(root, body + 'proves = "one thing"\n') == 0
    assert _run(root, body + 'proves = "another thing"\n') == 0
    assert (root / "n.txt").read_text().count("x") == 1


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
    'retries = 2\ntier = "fast"\n'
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


FLAKY_CACHED = (
    'project = "d"\nschema_version = 4\n'
    '[[gates]]\nname = "flappy"\n'
    'run = "echo t >> t.txt; test $(wc -l < t.txt) -ge 2"\n'
    'touches = ["src/**"]\nretries = 2\ntier = "fast"\n'
)


def test_a_flaky_observation_is_not_stored_as_a_pass(tmp_path, capsys):
    """A retried pass is stored as FLAKY, so the cache refuses it and the next
    run re-runs the gate.

    Stored as `"PASS"` — which it was, with a `detail` saying "flaky" that
    nothing reads back — the second run on the *identical* tree is served a
    cached green for a gate the first run exited **1** on. `Result.exit_code`
    counts FLAKY as a failure deliberately; the cache undid that on the next
    run, so the tree got cleaner for no reason but repetition. The assertion is
    therefore that run 2 is *not* `CACHED`, not that it reaches any particular
    verdict: what is wrong is serving an earlier run's green, and the fixture's
    counter file decides the verdict either way.
    """
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    assert _run(root, FLAKY_CACHED) == 1
    capsys.readouterr()
    assert _run(root, FLAKY_CACHED) == 0
    out = capsys.readouterr().out
    assert "CACHED" not in out
    # Re-run, not served: the gate's own side effect happened twice.
    assert (root / "t.txt").read_text().count("t") == 3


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
        'project = "d"\nschema_version = 4\n[[gates]]\nname = "g"\nrun = "true"\nretries = -1\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "retries" in str(exc.value)


# ── fail-fast ───────────────────────────────────────────────────────────────


FAIL_FAST = (
    'project = "d"\nschema_version = 4\n'
    '[[gates]]\nname = "boom"\nrun = "false"\ntier = "fast"\n'
    '[[gates]]\nname = "after"\nrun = "echo ran > after.txt"\ntier = "fast"\n'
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


# ── P2-I2: observed-cache safety ────────────────────────────────────────────


def test_a_stored_observed_entry_pins_its_read_set(tmp_path):
    """The entry records which observed paths keyed it, so a lookup can pin
    the key's inputs rather than trusting a key that merely agrees."""
    from llocal_ci.cache import Entry

    root = _repo(tmp_path, {"src/a.py": "x = 1\n", "src/b.py": "y = 2\n"})
    cache_dir = tmp_path / "cache"
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    store(cache_dir, root, gate, Entry("", "g", "PASS", "", 1.0, "now"), reads=("src/a.py",))
    hit = lookup(cache_dir, root, gate, reads=("src/a.py",))
    assert hit is not None
    # A different observed read set misses, even where the declaration matches.
    assert lookup(cache_dir, root, gate, reads=("src/b.py",)) is None
    assert lookup(cache_dir, root, gate, reads=("src/a.py", "src/b.py")) is None


def test_an_old_entry_without_the_digest_field_misses(tmp_path):
    """A pre-field entry is re-run, not trusted: missing provenance reads as
    no provenance, which is the safe direction for an observed cache."""
    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    gate = _gate(touches=("src/**",), cache_on_observed=True)
    # Write an entry the old way: no observed_paths_digest field.
    wanted = key(root, gate, ("src/a.py",), None)
    assert wanted is not None
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / cache._path(cache_dir, gate.name).name).write_text(
        json.dumps(
            {
                "key": wanted,
                "gate": "g",
                "status": "PASS",
                "detail": "",
                "seconds": 1.0,
                "when": "now",
            }
        ),
        encoding="utf-8",
    )
    assert lookup(cache_dir, root, gate, reads=("src/a.py",)) is None


def test_a_declaration_keyed_entry_is_unaffected_by_the_field(tmp_path):
    """The digest field is "" for declaration-keyed gates, and their lookups
    pass through it unchanged."""
    from llocal_ci.cache import Entry

    root = _repo(tmp_path, {"src/a.py": "x = 1\n"})
    cache_dir = tmp_path / "cache"
    gate = _gate(touches=("src/**",))
    store(cache_dir, root, gate, Entry("", "g", "PASS", "", 1.0, "now"))
    assert lookup(cache_dir, root, gate) is not None


def test_shared_cache_dir_uses_full_key_and_atomic_entries(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("x", encoding="utf-8")
    gate = Gate("lint", "true", "fast", touches=("a.txt",))
    shared = tmp_path / "shared"

    cache.store(shared, root, gate, cache.Entry("", gate.name, "PASS", "ok", 0.1, "t"), full=True)
    files = list((shared / "entries").glob("*.json"))
    assert len(files) == 1
    assert len(files[0].stem) == 64

    hit = cache.lookup(shared, root, gate, full=True)
    assert hit is not None and hit.status == "PASS"

    # corrupt/partial is ignored (reader sees miss)
    bad = shared / "entries" / ("0" * 64 + ".json")
    bad.write_text("{broken", encoding="utf-8")
    other = Gate("other", "true", "fast", touches=("a.txt",))
    assert cache.lookup(shared, root, other, full=True) is None


def test_run_uses_shared_cache_dir_and_records_source(tmp_path: Path, monkeypatch):
    from llocal_ci.cli import main

    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "ci.toml").write_text(
        """schema_version = 16
project = "demo"
cache_dir = "shared-cache"

[[gates]]
name = "ok"
run = "python3 -c 'print(1)'"
tier = "fast"
touches = ["src/**/*.py"]
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(root)
    assert main(["--config", "ci.toml", "--run-dir", ".ci-runs"]) == 0
    assert main(["--config", "ci.toml", "--run-dir", ".ci-runs"]) == 0
    manifests = sorted((root / ".ci-runs").glob("*/manifest.json"))
    data = json.loads(manifests[-1].read_text())
    gate = data["gates"][0]
    assert gate["status"] == "CACHED"
    assert gate["cache_source"] == "shared"
