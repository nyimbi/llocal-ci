"""The scan for DSNs a gate discovers, rather than the ones it is handed.

The jurisdiction rule under test is "a string the code will connect with", not
"a string that looks like a DSN". Every test below is a boundary of that rule,
and each boundary was a false positive before it was a rule.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llocal_ci.discover import ScanError, find_dsns, scan
from llocal_ci.guard import database_name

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
        {"t.py": (f'OLD = "{PROD}"  # ci-dsn-ok: refused input\nNEW = "{PROD}"\n')},
    )
    findings = scan(root, project="wakili")
    assert [f.line for f in findings] == [2]


# ── shape handling ──────────────────────────────────────────────────────────


def test_trailing_punctuation_is_not_part_of_the_dsn():
    assert find_dsns('x = "postgresql://u@h:5432/db",') == ["postgresql://u@h:5432/db"]


def test_the_scheme_is_case_insensitive():
    """RFC 3986 makes it so, and `urlsplit` folds it, so the driver does too.

    The guard resolves the database from a case-folded scheme while the scanner
    matched one spelling, so `POSTGRESQL://u@h:5432/wakili` was a connection to a
    protected database that the scan could not see. The same defect as the driver
    suffix above, one scheme down.
    """
    for dsn in (
        "POSTGRESQL://u:p@h:5432/wakili",
        "PostgreSQL://u:p@h:5432/wakili",
        "postgresql+ASYNC://u:p@h:5432/wakili",
    ):
        assert find_dsns(f'x = "{dsn}"') == [dsn], dsn


def test_a_bracketed_ipv6_authority_is_not_cut_short():
    """libpq accepts `@[::1]:5432/db`; excluding `[` cut the match at the `@`.

    The result was `postgresql://u:p@` — a DSN naming no database, so
    `database_name` returned `""` and the finding was never raised. Verified by
    connecting: `psql "postgresql://u:p@[::1]:5432/wakili"` reaches the server
    and fails on the role, which is past the point of parsing the DSN.
    """
    dsn = "postgresql://u:p@[::1]:5432/wakili"
    assert find_dsns(f'x = "{dsn}"') == [dsn]
    assert database_name(find_dsns(f'x = "{dsn}"')[0]) == "wakili"


def test_a_bracketed_ipv6_dsn_is_refused_by_the_scan(tmp_path):
    """The boundary that matters: not that it parses, but that it refuses."""
    root = _repo(tmp_path, {"t.py": 'DB = "postgresql://u:p@[::1]:5432/wakili"\n'})
    findings = scan(root, project="wakili")
    assert [f.database for f in findings] == ["wakili"]


def test_an_uppercase_scheme_dsn_is_refused_by_the_scan(tmp_path):
    root = _repo(tmp_path, {"t.py": 'DB = "POSTGRESQL://u:p@h:5432/wakili"\n'})
    assert [f.database for f in scan(root, project="wakili")] == ["wakili"]


def test_a_driver_suffix_is_part_of_the_scheme():
    """`postgresql+asyncpg://` is a DSN, and it is the one an async app writes.

    Every case in this file used the bare spelling, which is why a pattern
    requiring `://` right after the scheme reported clean against a repo whose
    test modules all defaulted to `postgresql+asyncpg://…/wakili` — a production
    restore. The bare spelling is the rare one here; a guard correct on the rare
    spelling and blind to the common one is worse than no guard, because it
    reports clean.
    """
    for dsn in (
        "postgresql+asyncpg://u:p@h:5432/db",
        "postgresql+psycopg://u:p@h:5432/db",
        "mysql+aiomysql://u:p@h:3306/db",
    ):
        assert find_dsns(f'x = "{dsn}"') == [dsn], dsn


def test_a_driver_suffix_dsn_names_its_database(tmp_path):
    """The scan must *find* it, and the finding must name the protected db."""
    root = _repo(
        tmp_path,
        {"tests/test_x.py": 'DB = "postgresql+asyncpg://u:p@localhost:5432/wakili"\n'},
    )
    findings = scan(root, project="wakili")
    assert [f.line for f in findings] == [1]
    assert "wakili" in findings[0].dsn


def test_a_truncated_file_still_gets_scanned(tmp_path):
    """A file that does not parse is still a file a shell could read.

    Falling back to the text scan keeps the gap closed; a `SyntaxError` that
    silently skipped the file would be a hole in the shape of a caution.
    """
    root = _repo(tmp_path, {"broken.py": f'def f(:\n    DB = "{PROD}"\n'})
    assert len(scan(root, project="wakili")) == 1


def test_no_git_repository_is_not_an_error(tmp_path):
    """Outside a repo there is nothing tracked, so there is nothing to scan.

    The control for the refusal below: the scan's jurisdiction is "a string the
    code will connect with", and a plain directory is a supported place to run
    the CLI. Refusing here would be a gate scoped wider than its subject.
    """
    (tmp_path / "m.py").write_text(f'DB = "{PROD}"\n', encoding="utf-8")
    assert scan(tmp_path, project="wakili") == []


# ── a scan that could not run is not a scan that found nothing ───────────────


def test_an_unreadable_candidate_is_refused_not_skipped(tmp_path):
    """`chmod 000` on the leaking file turned exit 2 into exit 0.

    The file is tracked, is a candidate by suffix, and cannot be read — so its
    contents are unknown, which is not the same as "no DSN here". Skipping it
    made the guard blind in proportion to the operator's permissions, and it
    failed in the clean direction: fewer files read, fewer findings, pass.
    """
    root = _repo(tmp_path, {"leak.py": f'DB = "{PROD}"\n'})
    (root / "leak.py").chmod(0o000)
    try:
        with pytest.raises(ScanError) as exc:
            scan(root, project="wakili")
        assert "leak.py" in str(exc.value)
    finally:
        (root / "leak.py").chmod(0o644)


def test_a_broken_index_is_not_an_empty_tree(tmp_path):
    """Inside a work tree, a failing `git ls-files` is a set that was not seen.

    `_tracked` returned `[]` on any non-zero exit, so a corrupt `.git/index` in
    a tree full of leaking files produced the same result as a clean one. The
    empty answer is reserved for the case that genuinely has no tracked files.
    """
    root = _repo(tmp_path, {"leak.py": f'DB = "{PROD}"\n'})
    index = root / ".git" / "index"
    index.write_bytes(b"not an index")
    with pytest.raises(ScanError) as exc:
        scan(root, project="wakili")
    assert "work tree" in str(exc.value)


def test_an_unreadable_candidate_is_refused_at_the_cli_boundary(tmp_path, capsys):
    """Exit 2, not 0, and not 1.

    Left unguarded the `ScanError` escaped `main` and was reported as exit 1 —
    "a gate failed, the tree is broken" — sending the operator to their gates
    for a permissions problem. The reproduction this test pins: readable file
    gave exit 2, `chmod 000` on the same file gave exit **0**.
    """
    from llocal_ci.cli import main

    root = _repo(
        tmp_path,
        {
            "ci.toml": (
                'project = "wakili"\n'
                '[[gates]]\nname = "touch"\nrun = "touch ran.txt"\ntier = "fast"\n'
            ),
            "leak.py": f'DB = "{PROD}"\n',
        },
    )
    config = root / "ci.toml"
    assert main(["--config", str(config)]) == 2  # readable: the finding is reported

    (root / "leak.py").chmod(0o000)
    try:
        assert main(["--config", str(config)]) == 2
        assert "leak.py" in capsys.readouterr().err
    finally:
        (root / "leak.py").chmod(0o644)
    assert not (root / "ran.txt").exists()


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


# ── an env fallback the runner overrides is not a connection ───────────────


_FALLBACKS = {
    "setdefault": f'import os\nos.environ.setdefault("DATABASE_URL", "{PROD}")\n',
    "get": f'import os\nDB = os.environ.get("DATABASE_URL", "{PROD}")\n',
    "getenv": f'import os\nDB = os.getenv("DATABASE_URL", "{PROD}")\n',
    "multiline": f'import os\nos.environ.setdefault(\n    "DATABASE_URL",\n    "{PROD}",\n)\n',
}


@pytest.mark.parametrize("shape", sorted(_FALLBACKS))
def test_a_fallback_for_an_exported_variable_is_not_refused(tmp_path, shape):
    """Under the runner the read returns the exported value; the default is dead."""
    root = _repo(tmp_path, {"tests/test_x.py": _FALLBACKS[shape]})
    assert scan(root, project="wakili", exported=frozenset({"DATABASE_URL"})) == []


@pytest.mark.parametrize("shape", sorted(_FALLBACKS))
def test_a_fallback_for_an_unexported_variable_is_refused(tmp_path, shape):
    """The control: with nothing exported the default is what the gate connects with."""
    root = _repo(tmp_path, {"tests/test_x.py": _FALLBACKS[shape]})
    assert len(scan(root, project="wakili")) == 1
    other = frozenset({"OTHER_URL"})
    assert len(scan(root, project="wakili", exported=other)) == 1


def test_the_exemption_covers_only_the_default(tmp_path):
    """A literal elsewhere on the same file is still a connection."""
    body = f'import os\nos.environ.setdefault("DATABASE_URL", "{PROD}")\nDB2 = "{PROD}"\n'
    root = _repo(tmp_path, {"tests/test_x.py": body})
    findings = scan(root, project="wakili", exported=frozenset({"DATABASE_URL"}))
    assert [f.line for f in findings] == [3]


def test_a_computed_variable_name_is_not_a_fallback(tmp_path):
    """The scan cannot tell which variable `os.environ.get(name, d)` reads."""
    body = f'import os\nname = "DATABASE_URL"\nDB = os.environ.get(name, "{PROD}")\n'
    root = _repo(tmp_path, {"tests/test_x.py": body})
    assert len(scan(root, project="wakili", exported=frozenset({"DATABASE_URL"}))) == 1


def test_the_cli_exempts_a_fallback_for_a_project_env_variable(tmp_path, capsys):
    """End to end: `[env]` exports the variable, so the run is not refused."""
    from llocal_ci.cli import main

    root = _repo(
        tmp_path,
        {
            "tests/test_x.py": _FALLBACKS["setdefault"],
            "ci.toml": (
                'project = "wakili"\nschema_version = 14\n'
                '[env]\nDATABASE_URL = "postgresql://u:p@localhost:5432/wakili_ci"\n'
                '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
            ),
        },
    )
    code = main(["--config", str(root / "ci.toml"), "--list"])
    assert code == 0, capsys.readouterr()
