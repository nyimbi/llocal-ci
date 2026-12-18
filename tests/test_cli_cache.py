"""Which cache store an invocation uses.

Precedence is the whole contract: `--local-cache` > `--cache-dir` > config
`cache_dir` > the per-user default. The default is what makes reuse the normal
case across runs and checkouts; the opt-outs are what make it inspectable.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from llocal_ci.cli import _cache_store, _default_cache_dir
from llocal_ci.config import Project


def _project(tmp_path: Path, cache_dir: str = "") -> Project:
    source = tmp_path / "ci.toml"
    source.write_text("", encoding="utf-8")
    return Project("demo", (), source=source, cache_dir=cache_dir)


def _args(**kw) -> argparse.Namespace:
    base: dict = {"cache_dir": None, "local_cache": False}
    base.update(kw)
    return argparse.Namespace(**base)


def test_the_default_is_the_per_user_store(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert _cache_store(_args(), _project(tmp_path), tmp_path / "ci.toml") == (
        tmp_path / "xdg" / "llocal-ci"
    )


def test_the_default_falls_back_to_dot_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert _default_cache_dir() == tmp_path / "home" / ".cache" / "llocal-ci"


def test_computing_the_default_creates_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    _default_cache_dir()
    assert not (tmp_path / "xdg").exists(), "a read-only mode must not write"


def test_the_flag_beats_the_config(tmp_path):
    flag = tmp_path / "flag"
    project = _project(tmp_path, cache_dir=str(tmp_path / "config"))
    assert _cache_store(_args(cache_dir=str(flag)), project, tmp_path / "ci.toml") == flag


def test_the_config_beats_the_default(tmp_path):
    project = _project(tmp_path, cache_dir=str(tmp_path / "configured"))
    assert _cache_store(_args(), project, tmp_path / "ci.toml") == tmp_path / "configured"


def test_local_cache_beats_everything(tmp_path):
    project = _project(tmp_path, cache_dir=str(tmp_path / "configured"))
    args = _args(cache_dir=str(tmp_path / "flag"), local_cache=True)
    assert _cache_store(args, project, tmp_path / "ci.toml") is None


def test_a_relative_path_resolves_against_the_config_directory(tmp_path):
    project = _project(tmp_path)
    config = tmp_path / "sub" / "ci.toml"
    config.parent.mkdir()
    config.write_text("", encoding="utf-8")
    expected = (config.parent / "cache").resolve()
    assert _cache_store(_args(cache_dir="cache"), project, config) == expected
