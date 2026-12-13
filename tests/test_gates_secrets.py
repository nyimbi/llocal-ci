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

import pytest

from llocal_ci.gates.secrets import (
    _DECLARATION_FILES,
    ScanError,
    _tracked_tree,
    scan,
)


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


# ── D7: a missing scanner is a message, not a traceback ─────────────────────


def test_an_explicit_binary_that_does_not_exist_is_a_scan_error(tmp_path, monkeypatch):
    """`GITLEAKS_BIN` was trusted, so the failure surfaced as a
    `FileNotFoundError` from `subprocess.run` — an `OSError` escaping past every
    `except ScanError`. The operator got a traceback in the log where the design
    promised install instructions, and a gate whose failure output is a
    traceback trains the operator to stop reading gate output."""
    monkeypatch.setenv("GITLEAKS_BIN", str(tmp_path / "absent"))
    with pytest.raises(ScanError) as exc:
        scan(tmp_path, tmp_path / "cfg.toml")
    assert "not an executable file" in str(exc.value)
    assert "brew install gitleaks" in str(exc.value)


def test_a_binary_that_is_not_executable_is_a_scan_error(tmp_path, monkeypatch):
    """A permission bit lost in a checkout is the same failure one step later."""
    target = tmp_path / "gitleaks"
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o644)
    monkeypatch.setenv("GITLEAKS_BIN", str(target))
    with pytest.raises(ScanError) as exc:
        scan(tmp_path, tmp_path / "cfg.toml")
    assert "not an executable file" in str(exc.value)


def test_a_binary_that_cannot_be_executed_is_a_scan_error(tmp_path, monkeypatch):
    """An executable file of the wrong architecture, or with a bad interpreter
    line, raises `OSError` from `run` itself — before any exit code exists."""
    target = tmp_path / "gitleaks"
    target.write_text("not an executable format at all\n", encoding="utf-8")
    target.chmod(0o755)
    monkeypatch.setenv("GITLEAKS_BIN", str(target))
    with pytest.raises(ScanError) as exc:
        scan(tmp_path, tmp_path / "cfg.toml")
    assert "could not run" in str(exc.value)


def test_the_gate_main_reports_it_as_a_config_error(tmp_path, monkeypatch, capsys):
    """Exit 2 and one line, not a traceback — the gate's own contract."""
    from llocal_ci.gates import secrets as module

    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 5\n[secrets]\ncanaries = []\npaths = ["."]\n',
        encoding="utf-8",
    )
    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(tmp_path / "absent"))
    assert module.main(["--project-root", str(tmp_path), "--config", str(config)]) == 2
    out = capsys.readouterr().out
    assert "ERROR:" in out and "Traceback" not in out


# ── a report whose findings cannot be read ──────────────────────────────────


def _fake_gitleaks(tmp_path: Path, report_body: str) -> Path:
    """A stand-in binary that writes the report and exits 0.

    `scan` asks gitleaks for JSON at a path it chooses and then reads it, so the
    only way to put a chosen report in front of the reader is to be the tool
    that writes it.
    """
    fake = tmp_path / "fake-gitleaks"
    fake.write_text(
        "#!/bin/sh\n"
        "while [ $# -gt 0 ]; do\n"
        '  if [ "$1" = "--report-path" ]; then shift; out="$1"; fi\n'
        "  shift\n"
        "done\n"
        f"cat > \"$out\" <<'JSONEOF'\n{report_body}\nJSONEOF\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


@pytest.mark.parametrize(
    "body",
    [
        "[1, 2, 3]",  # an entry that is not an object
        '[{"RuleID": "x"}]',  # an object with no File
        '["a.py"]',  # an entry that is a string
        '[{"File": 5}]',  # a File that is not a path
        '[{"File": ""}]',  # a File that names nothing
    ],
)
def test_a_finding_that_names_no_file_is_a_scan_error(tmp_path, monkeypatch, body):
    """A dropped finding is a secret reported clean.

    `f["File"]` was subscripted unguarded, so each of these raised
    `TypeError`/`KeyError` out of `scan` — which every caller catches only as
    `ScanError` — and reached `main` as exit **1**, "the tree is broken". The
    alternative a reader reaches for is to skip the unreadable entry, and for a
    secrets gate that is the one thing it may not do: the scan found something
    and the report cannot say where. Refuse the report.
    """
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_gitleaks(tmp_path, body)))
    with pytest.raises(ScanError) as exc:
        scan(tmp_path, tmp_path / "cfg.toml")
    assert "names no file" in str(exc.value)


def test_a_well_formed_report_still_reads(tmp_path, monkeypatch):
    """The refusals must not have swallowed the case they were guarding."""
    body = '[{"File": "src/a.py", "RuleID": "generic"}, {"File": "b.env"}]'
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_gitleaks(tmp_path, body)))
    assert scan(tmp_path, tmp_path / "cfg.toml") == {"a.py", "b.env"}


# ── the binary and the scan's honest failures ──────────────────────────────


def test_the_binary_is_found_on_path(monkeypatch):
    from llocal_ci.gates import secrets as module

    monkeypatch.delenv("GITLEAKS_BIN", raising=False)
    monkeypatch.setattr(module.shutil, "which", lambda tool: "/usr/local/bin/gitleaks")
    assert module._binary() == "/usr/local/bin/gitleaks"


def test_a_missing_binary_is_a_scan_error_not_a_skip(monkeypatch):
    from llocal_ci.gates import secrets as module

    monkeypatch.delenv("GITLEAKS_BIN", raising=False)
    monkeypatch.setattr(module.shutil, "which", lambda tool: None)
    with pytest.raises(ScanError, match="gitleaks not found"):
        module._binary()


def _fake_binary(tmp_path: Path, script: str) -> Path:
    fake = tmp_path / "fake-gitleaks"
    fake.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_a_non_reporting_exit_code_is_a_scan_error(tmp_path, monkeypatch):
    fake = _fake_binary(tmp_path, "exit 2\n")
    monkeypatch.setenv("GITLEAKS_BIN", str(fake))
    with pytest.raises(ScanError, match="exited 2"):
        scan(tmp_path, tmp_path / "cfg.toml")


def test_a_run_that_writes_no_report_is_a_scan_error(tmp_path, monkeypatch):
    fake = _fake_binary(tmp_path, "exit 0\n")
    monkeypatch.setenv("GITLEAKS_BIN", str(fake))
    with pytest.raises(ScanError, match="wrote no report"):
        scan(tmp_path, tmp_path / "cfg.toml")


def test_a_report_that_is_not_json_is_a_scan_error(tmp_path, monkeypatch):
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_gitleaks(tmp_path, "{not json")))
    with pytest.raises(ScanError, match="not JSON"):
        scan(tmp_path, tmp_path / "cfg.toml")


def test_a_report_that_is_not_an_array_is_a_scan_error(tmp_path, monkeypatch):
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_gitleaks(tmp_path, '{"File": "a.py"}')))
    with pytest.raises(ScanError, match="not a JSON array"):
        scan(tmp_path, tmp_path / "cfg.toml")


# ── the tracked tree ───────────────────────────────────────────────────────


def test_a_non_git_tree_cannot_be_staged(tmp_path):
    with pytest.raises(ScanError, match="not a git repository"):
        _tracked_tree(tmp_path)


def test_a_tracked_file_deleted_from_the_worktree_is_skipped(tmp_path):
    _repo(tmp_path)
    (tmp_path / "app.py").unlink()
    staging = _tracked_tree(tmp_path)
    try:
        assert not (staging / "app.py").exists()
    finally:
        import shutil

        shutil.rmtree(staging, ignore_errors=True)


# ── the [secrets] table ────────────────────────────────────────────────────


def test_a_missing_secrets_table_is_a_config_error(tmp_path):
    from llocal_ci.gates import secrets as module

    config = tmp_path / "ci.toml"
    config.write_text('project = "d"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="no \\[secrets\\] table"):
        module._from_config(tmp_path, config)


def test_the_secrets_table_defaults(tmp_path):
    from llocal_ci.gates import secrets as module

    config = tmp_path / "ci.toml"
    config.write_text(
        '[secrets]\n[[secrets.canaries]]\nname = "n"\nbody = "b"\nflag = true\n',
        encoding="utf-8",
    )
    rel, canaries, paths = module._from_config(tmp_path, config)
    assert rel == ".gitleaks.toml"
    assert paths == ["."]
    assert canaries == [module.Canary("n", "b", True)]


# ── run: canary both directions, then the tree ────────────────────────────


def _scanning_binary(tmp_path: Path) -> Path:
    """Flags any source containing PLANTED, writes an empty report otherwise."""
    return _fake_binary(
        tmp_path,
        'src=""; out=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --source) shift; src="$1";; --report-path) shift; out="$1";; esac\n'
        "  shift\n"
        "done\n"
        'match=$(grep -rl PLANTED "$src" 2>/dev/null | head -1)\n'
        'if [ -n "$match" ]; then\n'
        '  printf \'[{"File": "%s"}]\' "$match" > "$out"\n'
        "else\n"
        '  printf "[]" > "$out"\n'
        "fi\n"
        "exit 0\n",
    )


def test_run_passes_when_both_canary_directions_hold(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    _repo(tmp_path)
    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_scanning_binary(tmp_path)))
    canaries = [
        module.Canary("planted", "PLANTED", True),
        module.Canary("fixture", "harmless", False),
    ]
    assert module.run(tmp_path, ".gitleaks.toml", canaries, ["."]) == 0
    assert "all 3 secrets checks passed" in capsys.readouterr().out


def test_run_fails_when_a_planted_secret_is_not_flagged(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    _repo(tmp_path)
    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_scanning_binary(tmp_path)))
    canaries = [module.Canary("planted", "harmless", True)]
    assert module.run(tmp_path, ".gitleaks.toml", canaries, ["."]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_run_fails_when_the_real_tree_has_a_finding(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    _repo(tmp_path)
    (tmp_path / "app.py").write_text("PLANTED = 1\n", encoding="utf-8")
    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_scanning_binary(tmp_path)))
    assert module.run(tmp_path, ".gitleaks.toml", [], ["."]) == 1
    out = capsys.readouterr().out
    assert "finding(s)" in out
    assert "app.py" in out


def test_run_with_a_missing_config_is_exit_2(tmp_path, capsys):
    from llocal_ci.gates import secrets as module

    assert module.run(tmp_path, ".gitleaks.toml", [], ["."]) == 2
    assert "is missing" in capsys.readouterr().out


def test_run_reports_a_scan_error_from_a_canary_as_exit_2(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_binary(tmp_path, "exit 2\n")))
    assert module.run(tmp_path, ".gitleaks.toml", [module.Canary("n", "b", True)], ["."]) == 2
    assert "ERROR" in capsys.readouterr().out


def test_run_reports_a_non_git_tree_as_exit_2(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_scanning_binary(tmp_path)))
    assert module.run(tmp_path, ".gitleaks.toml", [], ["."]) == 2
    assert "not a git repository" in capsys.readouterr().out


def test_run_reports_a_scan_error_from_the_tree_as_exit_2(tmp_path, monkeypatch, capsys):
    from llocal_ci.gates import secrets as module

    _repo(tmp_path)
    (tmp_path / ".gitleaks.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GITLEAKS_BIN", str(_fake_binary(tmp_path, "exit 2\n")))
    assert module.run(tmp_path, ".gitleaks.toml", [], ["."]) == 2
    assert "ERROR" in capsys.readouterr().out
