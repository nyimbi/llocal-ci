"""The secrets gate must scan the tree without flagging its own declaration.

`ci.toml` declares the canaries, and a positive canary is a
production-password shape *by design* — that is what proves the custom rule
works. Scanning the declaration therefore flags it and fails every run for
every project using this gate. A gate that cannot pass is indistinguishable
from no gate, so the declaration file is excluded in the tool.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.gates.secrets import _DECLARATION_FILES, _tracked_tree


def _repo(tmp_path: Path) -> Path:
    """A git repo with one real file and one declaration file."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "app.py").write_text("print('hello')\n")
    (tmp_path / "ci.toml").write_text(
        '[[secrets.canaries]]\nname = "pw"\n'
        "body = 'DATABASE_URL = \"postgresql://u:Secret-2026@db.example.io:5432/app\"'\n"
        "flag = true\n"
    )
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def test_the_declaration_file_is_not_staged_for_scanning(tmp_path):
    """The staged tree keeps real files and drops the declaration.

    Asserted against `_tracked_tree`, not the constant: the exclusion is a
    line in the staging loop, and a test of the set alone would still pass if
    that line were removed.
    """
    root = _repo(tmp_path)
    staging = _tracked_tree(root)
    try:
        assert (staging / "app.py").is_file(), "a real file must be scanned"
        assert not (staging / "ci.toml").exists(), (
            "the declaration holds a secret-shaped canary by design and must not "
            "be scanned, or every run fails on the gate's own fixture"
        )
    finally:
        import shutil

        shutil.rmtree(staging, ignore_errors=True)


def test_the_declaration_set_names_ci_toml():
    assert "ci.toml" in _DECLARATION_FILES
