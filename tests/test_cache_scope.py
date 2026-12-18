"""The shared cache's scope: one store, many checkouts, never two projects.

The default cache is per user, so it spans projects. The key therefore has to
name the project, or identical gate text and identical inputs in two projects
would serve one project's verdict to the other. Two checkouts of the *same*
project must still share, which is the point of a shared store.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci import cache
from llocal_ci.cache import Entry
from llocal_ci.config import Gate


def _repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    return root


def _gate() -> Gate:
    return Gate("unit", "pytest -q", "fast", touches=("src/**",))


def test_two_projects_never_share_a_shared_key(tmp_path):
    root = _repo(tmp_path / "repo")
    one = cache.key(root, _gate(), full=True, scope="project-one")
    two = cache.key(root, _gate(), full=True, scope="project-two")
    assert one is not None and two is not None and one != two


def test_two_checkouts_of_one_project_share_a_shared_key(tmp_path):
    first = _repo(tmp_path / "a")
    second = _repo(tmp_path / "b")
    assert cache.key(first, _gate(), full=True, scope="demo") == cache.key(
        second, _gate(), full=True, scope="demo"
    )


def test_the_local_key_is_unchanged_by_the_scope(tmp_path):
    root = _repo(tmp_path / "repo")
    assert cache.key(root, _gate()) == cache.key(root, _gate(), scope="demo")


def test_a_shared_entry_is_not_served_to_another_project(tmp_path):
    root = _repo(tmp_path / "repo")
    store = tmp_path / "store"
    entry = Entry("", "unit", "PASS", "", 1.0, "now")
    cache.store(store, root, _gate(), entry, full=True, scope="project-one")
    assert cache.lookup(store, root, _gate(), full=True, scope="project-one") is not None
    assert cache.lookup(store, root, _gate(), full=True, scope="project-two") is None


def test_the_shared_store_is_created_owner_only(tmp_path):
    root = _repo(tmp_path / "repo")
    store = tmp_path / "store"
    cache.store(store, root, _gate(), Entry("", "unit", "PASS", "", 1.0, "now"), full=True)
    entries = store / cache.ENTRIES_DIR
    assert entries.is_dir()
    assert (entries.stat().st_mode & 0o777) == 0o700
    assert (store.stat().st_mode & 0o777) == 0o700
    # And the entry itself is readable JSON under the full key.
    files = list(entries.glob("*.json"))
    assert len(files) == 1 and len(files[0].stem) == 64
    assert json.loads(files[0].read_text())["status"] == "PASS"
