"""The scan for DSNs a gate discovers, rather than the ones it is handed.

The jurisdiction rule under test is "a string the code will connect with", not
"a string that looks like a DSN". Every test below is a boundary of that rule,
and each boundary was a false positive before it was a rule.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from llocal_ci.discover import find_dsns, scan

PROD = "postgresql://u:p@localhost:5432/wakili"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, body in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


# ── the defect the scan exists for ──────────────────────────────────────────


def test_a_hardcoded_production_dsn_is_refused(tmp_path):
    """The recorded incident: a DSN in the source, which no env guard can see."""
    root = _repo(tmp_path, {"tests/test_x.py": f'DB = "{PROD}"\n'})
    findings = scan(root, project="wakili")
    assert len(findings) == 1
    assert findings[0].path == "tests/test_x.py"
    assert findings[0].database == "wakili"


def test_a_scratch_dsn_is_not_refused(tmp_path):
    """A gate that never goes green is as useless as one that never goes red."""
    root = _repo(tmp_path, {"tests/test_x.py": 'DB = "postgresql://u@h:5432/wakili_test"\n'})
    assert scan(root, project="wakili") == []


def test_the_project_denylist_drives_it(tmp_path):
    """The same tree is clean or refused depending on what the project protects."""
    root = _repo(tmp_path, {"a.py": 'DB = "postgresql://u@h:5432/staging"\n'})
    assert scan(root, project="wakili") == []
    assert len(scan(root, project="staging")) == 1


# ── the jurisdiction boundaries ─────────────────────────────────────────────


def test_a_docstring_is_not_a_connection(tmp_path):
    """Prose documents a connection; it does not make one.

    `secrets.py` owns leaks. A scan that refuses on documentation refuses on the
    tool's own guard docstring, and a gate that fires on correct content is a
    gate that gets turned off.
    """
    root = _repo(tmp_path, {"m.py": f'"""See {PROD} for the prod DSN."""\n'})
    assert scan(root, project="wakili") == []


def test_a_comment_is_not_a_connection(tmp_path):
    root = _repo(tmp_path, {"m.py": f"# was {PROD}\nX = 1\n"})
    assert scan(root, project="wakili") == []


def test_a_configured_dsn_is_a_connection(tmp_path):
    """Outside Python there is no parser, so a config value is a connection."""
    root = _repo(tmp_path, {"ci.toml": f'[env]\nDATABASE_URL = "{PROD}"\n'})
    assert len(scan(root, project="wakili")) == 1


def test_an_untracked_file_is_not_scanned(tmp_path):
    """A developer's scratch file must not refuse the run.

    Only the committed DSN ships to every other checkout, and a scan that fails
    on local state is a scan everyone learns to bypass.
    """
    root = _repo(tmp_path, {"m.py": "X = 1\n"})
    (root / "scratch.py").write_text(f'DB = "{PROD}"\n', encoding="utf-8")
    assert scan(root, project="wakili") == []


def test_a_prose_file_is_not_scanned(tmp_path):
    """A README's example DSN is documentation, not a connection."""
    root = _repo(tmp_path, {"README.md": f"Connect with `{PROD}`.\n"})
    assert scan(root, project="wakili") == []


# ── the acknowledgement ─────────────────────────────────────────────────────


def test_a_reasoned_acknowledgement_exempts_the_line(tmp_path):
    root = _repo(
        tmp_path,
        {"t.py": f'DB = "{PROD}"  # ci-dsn-ok: the refused input, under test\n'},
    )
    assert scan(root, project="wakili") == []


def test_a_bare_acknowledgement_does_not_exempt(tmp_path):
    """An exemption with no argument is how an exemption stops meaning anything."""
    root = _repo(tmp_path, {"t.py": f'DB = "{PROD}"  # ci-dsn-ok\n'})
    assert len(scan(root, project="wakili")) == 1


def test_an_acknowledgement_does_not_cover_the_next_line(tmp_path):
    """The marker is per-line, so a new DSN in an exempt file still fails.

    A file-wide or path-wide exemption covers the next DSN silently, and that is
    the scope creep that makes a gate decorative.
    """
    root = _repo(
        tmp_path,
        {
            "t.py": (
                f'OLD = "{PROD}"  # ci-dsn-ok: refused input\n'
                f'NEW = "{PROD}"\n'
            )
        },
    )
    findings = scan(root, project="wakili")
    assert [f.line for f in findings] == [2]


# ── shape handling ──────────────────────────────────────────────────────────


def test_trailing_punctuation_is_not_part_of_the_dsn():
    assert find_dsns('x = "postgresql://u@h:5432/db",') == ["postgresql://u@h:5432/db"]


def test_a_truncated_file_still_gets_scanned(tmp_path):
    """A file that does not parse is still a file a shell could read.

    Falling back to the text scan keeps the gap closed; a `SyntaxError` that
    silently skipped the file would be a hole in the shape of a caution.
    """
    root = _repo(tmp_path, {"broken.py": f'def f(:\n    DB = "{PROD}"\n'})
    assert len(scan(root, project="wakili")) == 1


def test_no_git_repository_is_not_an_error(tmp_path):
    """Outside a repo there is nothing tracked, so there is nothing to scan."""
    (tmp_path / "m.py").write_text(f'DB = "{PROD}"\n', encoding="utf-8")
    assert scan(tmp_path, project="wakili") == []


# ── the CLI boundary ────────────────────────────────────────────────────────


def test_the_run_refuses_before_any_gate_executes(tmp_path, capsys):
    """Exit 2, with the location, and the gate never ran.

    The gate would write a file; its absence is what proves the refusal happened
    before execution rather than after.
    """
    from llocal_ci.cli import main

    root = _repo(
        tmp_path,
        {
            "ci.toml": (
                'project = "wakili"\n'
                '[[gates]]\nname = "touch"\nrun = "touch ran.txt"\ntier = "fast"\n'
            ),
            "tests/test_x.py": f'DB = "{PROD}"\n',
        },
    )
    code = main(["--config", str(root / "ci.toml")])
    assert code == 2
    assert "tests/test_x.py:1" in capsys.readouterr().err
    assert not (root / "ran.txt").exists()


def test_a_project_can_turn_the_scan_off(tmp_path, capsys):
    """`scan_dsns = false` is the escape hatch, and it is declared in the file."""
    from llocal_ci.cli import main

    root = _repo(
        tmp_path,
        {
            "ci.toml": (
                'project = "wakili"\nschema_version = 3\nscan_dsns = false\n'
                '[[gates]]\nname = "ok"\nrun = "true"\ntier = "fast"\n'
            ),
            "tests/test_x.py": f'DB = "{PROD}"\n',
        },
    )
    assert main(["--config", str(root / "ci.toml")]) == 0


def test_a_finding_does_not_print_its_own_credential(tmp_path):
    """`report` names the location and the reason, never the string.

    The field is carried so the finding can be acted on, and `repr` is where it
    escapes: the default dataclass repr prints every field, so a traceback, a
    debugger, or a `print(finding)` added later writes the password to output
    the module's contract says it does not echo. Nothing reads `dsn` today,
    which is exactly why a redaction is the only thing keeping that true.

    Canary: delete `Finding.__repr__` and this fails on the default repr.
    """
    root = _repo(tmp_path, {"t.py": f'DB = "{PROD}"\n'})
    findings = scan(root, project="wakili")
    assert findings, "the fixture must produce a finding for this to test anything"

    rendered = repr(findings[0])
    assert "p@localhost" not in rendered
    assert "postgresql://" not in rendered
    # The parts an operator acts on are still there.
    assert "t.py" in rendered and "wakili" in rendered
