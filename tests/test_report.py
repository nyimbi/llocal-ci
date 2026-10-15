"""The HTML report: a terminal summary is for the person who watched the run.

Attaching evidence to a pull request needs an artifact. Four rules, each a way
a report like this goes wrong, and each pinned here: self-contained (a CI
artifact is read years after it was written, which is when a CDN link is dead),
escaped (a log is arbitrary bytes and a test that prints `<script>` prints a
script), redacted (a report is the artifact most likely to be pasted into a bug
report, so a credential here goes somewhere durable), and honest about being a
tail rather than the whole log.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.report import ReportError, render, write


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    return run_dir


def _manifest(run_dir: Path, run_id: str, gates: list, **extra) -> Path:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "project": "d",
                "started": "2026-01-01T00:00:00Z",
                "finished": "2026-01-01T00:00:02Z",
                "exit_code": 1,
                "tree": "abc12345",
                "config": "ci.toml",
                "config_sha256": "deadbeef",
                "counts": {"passed": 1, "failed": 1, "skipped": 0},
                "gates": gates,
                **extra,
            }
        ),
        encoding="utf-8",
    )
    return path


def _gate(name: str, status: str, **extra) -> dict:
    return {"name": name, "status": status, "seconds": 1.25, **extra}


def _log(run_dir: Path, run_id: str, name: str, body: str) -> Path:
    path = run_dir / run_id / f"{name}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


# ── self-contained ──────────────────────────────────────────────────────────


def test_the_document_fetches_nothing(tmp_path):
    """A report that links a stylesheet is a report that renders as unstyled
    text the day the URL rots — and a CI artifact is read years later, which is
    exactly when a CDN link is dead."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    document = render(run_dir, "r1")
    assert "<style>" in document
    for scheme in ("http://", "https://", "//cdn", "<script", "<link"):
        assert scheme not in document, f"{scheme} would make the report fetch"


def test_the_document_is_complete_html(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    document = render(run_dir, "r1")
    assert document.startswith("<!doctype html>")
    assert document.rstrip().endswith("</html>")
    assert '<meta charset="utf-8">' in document
    assert 'name="viewport"' in document, "read on a phone, where a report gets triaged"


def test_it_reads_the_manifest_not_a_live_run(tmp_path):
    """So it is reproducible for any run in the history, including one whose
    process ended hours ago — which is when somebody wants to look at it."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "old", [_gate("alpha-gate", "FAIL")], started="2020-01-01T00:00:00Z")
    _manifest(run_dir, "new", [_gate("beta-gate", "PASS")], started="2026-01-01T00:00:00Z")
    old = render(run_dir, "old")
    assert "alpha-gate" in old and "beta-gate" not in old


# ── escaped ─────────────────────────────────────────────────────────────────


def test_a_script_in_a_log_does_not_execute(tmp_path):
    """A log is arbitrary bytes from a failing suite. A test that prints
    `<script>alert(1)</script>` is a test that prints a script, and an
    unescaped report runs it in the browser of whoever was sent the link."""
    run_dir = _run_dir(tmp_path)
    _log(run_dir, "r1", "a", "before <script>alert(1)</script> after")
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(run_dir / "r1" / "a.log"))])
    document = render(run_dir, "r1")
    assert "<script" not in document
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in document


def test_a_script_in_a_gate_name_does_not_execute(tmp_path):
    """The gate name is arbitrary text from a config file, and it reaches the
    document as a heading and a summary label as well as a table cell."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("<img src=x onerror=alert(1)>", "PASS")])
    document = render(run_dir, "r1")
    assert "<img" not in document
    assert "&lt;img" in document


def test_a_script_in_the_environment_does_not_execute(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(
        run_dir,
        "r1",
        [_gate("a", "PASS")],
        env={"DATABASE_URL": "postgresql://u@h/db", "TRICK": "<script>x</script>"},
    )
    document = render(run_dir, "r1")
    assert "<script" not in document
    assert "&lt;script&gt;x&lt;/script&gt;" in document


def test_a_quote_in_a_label_is_escaped(tmp_path):
    """`html.escape(quote=True)`: an attribute value built from a gate name is
    how a quote escapes its attribute and becomes markup."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate('a" onload="x', "PASS")])
    document = render(run_dir, "r1")
    assert 'onload="x"' not in document
    assert "&quot;" in document


# ── redacted ────────────────────────────────────────────────────────────────


def test_a_credential_in_a_log_is_masked(tmp_path):
    """A failing suite prints its own config, and a report is the artifact most
    likely to be pasted into a bug report — so a credential that would have gone
    to scrollback would here go somewhere durable."""
    run_dir = _run_dir(tmp_path)
    _log(run_dir, "r1", "a", "DATABASE_URL=postgresql://u:hunter2@h/db\nboom")
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(run_dir / "r1" / "a.log"))])
    document = render(run_dir, "r1")
    assert "hunter2" not in document
    assert "u:***@h/db" in document


def test_a_declared_env_credential_is_masked(tmp_path):
    """The manifest already redacts these at write time; this asserts the report
    does not undo it by reading some other field."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")], env={"DATABASE_URL": "***"})
    assert "***" in render(run_dir, "r1")


# ── honest about being a tail ───────────────────────────────────────────────


def test_a_truncated_log_says_so(tmp_path):
    """A report that silently truncates teaches its reader to trust a document
    that is missing the line they needed."""
    run_dir = _run_dir(tmp_path)
    body = "".join(f"line {n}\n" for n in range(200))
    _log(run_dir, "r1", "a", body)
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(run_dir / "r1" / "a.log"))])
    document = render(run_dir, "r1")
    assert "showing the last 60 of 200 lines" in document
    assert "full log:" in document
    assert "line 199" in document, "the end is what matters"
    assert "line 0\n" not in document


def test_a_short_log_is_not_labelled_truncated(tmp_path):
    run_dir = _run_dir(tmp_path)
    _log(run_dir, "r1", "a", "one\ntwo\n")
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(run_dir / "r1" / "a.log"))])
    document = render(run_dir, "r1")
    assert "showing the last" not in document
    assert "2 line(s)" in document


def test_the_document_says_it_is_a_view(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    document = render(run_dir, "r1")
    assert "not the evidence" in document


# ── what it carries ─────────────────────────────────────────────────────────


def test_every_status_is_rendered(tmp_path):
    """CACHED, FLAKY, UNSTABLE and QUARANTINED must appear as themselves. A
    report that folded them into pass or fail would be the summary that stops
    meaning anything, in a document that outlives the terminal."""
    run_dir = _run_dir(tmp_path)
    _manifest(
        run_dir,
        "r1",
        [
            _gate("a", "PASS"),
            _gate("b", "FAIL"),
            _gate("c", "SKIP"),
            _gate("d", "CACHED"),
            _gate("e", "FLAKY"),
            _gate("f", "UNSTABLE"),
            _gate("g", "FAIL", quarantined_until="2026-12-31"),
        ],
    )
    document = render(run_dir, "r1")
    for status in ("PASS", "FAIL", "SKIP", "CACHED", "FLAKY", "UNSTABLE"):
        assert f">{status}<" in document, status
    assert 'class="fail">FAIL<' in document
    assert 'class="warn">CACHED<' in document, "neither a pass nor a failure"


def test_a_dirty_tree_is_called_out(tmp_path):
    """The note describes the *run's* tree, taken from the manifest's record.

    This test used to dirty the working tree *after* the run and assert the
    note appeared — which is the defect, pinned: it made the note a claim about
    the renderer's checkout rather than about the run. A run recorded on a dirty
    tree and rendered after the change was committed printed no note at all, and
    a run recorded clean and rendered after any later edit printed "This run
    verified a dirty tree" for a run that verified nothing of the kind. A report
    is read months later, which is when the two always disagree.
    """
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")], changed=["tracked.txt", "src/x.py"])
    document = render(run_dir, "r1")
    assert "dirty tree" in document
    assert "tracked.txt" in document
    assert "src/x.py" in document


def test_a_run_recorded_clean_is_not_called_dirty_by_a_later_edit(tmp_path):
    """The inverse, and the one the old code got backwards.

    A clean run rendered after the operator edited a file must not claim the run
    verified a dirty tree: the edit happened after the run, and the report is
    about the run.
    """
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / "tracked.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", "tracked.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    run_dir = _run_dir(root)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])  # recorded clean: no `changed`
    (root / "tracked.txt").write_text("edited after the run\n", encoding="utf-8")
    assert "dirty tree" not in render(run_dir, "r1")


def test_a_clean_tree_is_not_called_out(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    assert "dirty tree" not in render(run_dir, "r1")


def test_a_gate_log_that_cannot_be_read_is_named_not_dropped(tmp_path):
    """A report read from an archived run directory has log paths that no longer
    resolve — the module's own stated use case. Dropping the block left a FAIL
    row with no output and nothing saying output exists but is missing, so the
    reader concludes the gate printed nothing.
    """
    run_dir = _run_dir(tmp_path)
    _manifest(
        run_dir,
        "r1",
        [_gate("a", "FAIL", log=str(tmp_path / "gone" / "a.log"))],
    )
    document = render(run_dir, "r1")
    assert "log not found at" in document
    assert "gone/a.log" in document


def test_a_log_that_exists_but_cannot_be_read_is_named_not_dropped(tmp_path):
    """The block was dropped entirely, so the reader concluded the gate printed
    nothing — a false claim, and the *opposite* of the module's own rule.

    A path that is absent and a path that cannot be read are two different
    facts, and one message covered both: "log not found at … it was recorded but
    is not readable from here" printed for the file that is simply gone, while
    the file that is genuinely unreadable fell to a bare `continue` and got no
    note at all. Reproduced before the fix: readable log → 2 rows, absent → 2
    rows with the note, unreadable → **1 row**, no note.
    """
    run_dir = _run_dir(tmp_path)
    log = _log(run_dir, "r1", "a", "the gate output\n")
    log.chmod(0o000)
    try:
        # Recorded the way the runner records it: relative to the run dir's
        # parent, which is what `_resolve_log` resolves against.
        _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(log.relative_to(tmp_path)))])
        document = render(run_dir, "r1")
        assert "could not be read" in document
        assert "log not found" not in document
    finally:
        log.chmod(0o644)


def test_a_missing_log_says_not_found_rather_than_unreadable(tmp_path):
    """The control: the two messages must not collapse back into one."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log="gone.log")])
    document = render(run_dir, "r1")
    assert "log not found" in document
    assert "could not be read" not in document


def test_an_unreadable_duration_is_not_rendered_as_zero(tmp_path):
    """`seconds_of(entry) or 0.0` printed `0.00s` for a value the manifest does
    not contain. Zero is the one duration that means something specific here —
    the gate exited instantly — so substituting it for an unreadable field
    states the opposite of what is known.
    """
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "FAIL", seconds="1.5s")])
    document = render(run_dir, "r1")
    assert "0.00s" not in document
    assert "not recorded" in document


def test_a_real_zero_duration_is_still_a_measurement(tmp_path):
    """The control: a gate that exits instantly records a real `0.0`, and the
    fix must not relabel a measurement as an absence."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS", seconds=0.0)])
    assert "0.00s" in render(run_dir, "r1")


def test_a_relative_log_path_is_resolved_from_the_run_dirs_parent(tmp_path):
    """A log is recorded as `str(r.log)`, relative whenever the run was invoked
    with a relative `--run-dir` — `.ci-runs/r1/a.log`, the natural spelling.
    Resolving that against `run_dir` doubled the prefix and every gate's output
    was dropped."""
    run_dir = _run_dir(tmp_path)
    log = _log(run_dir, "r1", "a", "the gate output\n")
    relative = log.relative_to(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "FAIL", log=str(relative))])
    document = render(run_dir, "r1")
    assert "the gate output" in document
    assert "log not found at" not in document


def test_an_unknown_status_is_not_rendered_as_a_pass(tmp_path):
    """`_status_class` defaulted to green, so `ERROR`, a typo, or `""` rendered
    in the same colour as a verified gate."""
    from llocal_ci.report import _status_class

    assert _status_class("PASS") == "pass"
    assert _status_class("FAIL") == "fail"
    for unknown in ("ERROR", "", "typo", "GREEN"):
        assert _status_class(unknown) == "warn"


def test_a_manifest_with_no_counts_says_so_rather_than_printing_zero(tmp_path):
    """Zero is a measurement. A manifest with no `counts` key rendered
    "0 passed · 0 failed · 0 skipped" beside a FAIL row."""
    run_dir = _run_dir(tmp_path)
    path = _manifest(run_dir, "r1", [_gate("a", "FAIL")])
    body = json.loads(path.read_text())
    del body["counts"]
    path.write_text(json.dumps(body), encoding="utf-8")
    document = render(run_dir, "r1")
    assert "passed: not recorded" in document
    assert "0 passed" not in document


# ── the boundaries ──────────────────────────────────────────────────────────


def test_a_missing_run_is_a_config_error(tmp_path, capsys):
    run_dir = _run_dir(tmp_path)
    assert write(run_dir, "nope", None) == 2
    assert "cannot report" in capsys.readouterr().out


def test_no_history_at_all_is_reported(tmp_path, capsys):
    assert write(tmp_path / ".ci-runs", "latest", None) == 2
    assert "no recorded run under" in capsys.readouterr().out


def test_a_corrupt_manifest_does_not_crash_latest(tmp_path, capsys):
    run_dir = _run_dir(tmp_path)
    bad = run_dir / "r1"
    bad.mkdir()
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    _manifest(run_dir, "r2", [_gate("alpha-gate", "PASS")], started="2026-01-01T00:00:00Z")
    assert "alpha-gate" in render(run_dir, "latest")


def test_an_unreadable_newest_run_is_not_silently_skipped(tmp_path, capsys):
    """The operator asking for the newest run is usually asking because
    something went wrong — which is also when the manifest is corrupt.

    `latest` skipped an unreadable manifest with a bare `continue`, so it
    rendered the *second*-newest run and said nothing. Reproduced: r3 newest and
    unreadable, r2 and r1 readable → `latest` returned `r1`. The report still
    renders, because showing no run at all because one is damaged is the
    opposite failure — but the substitution is named.
    """
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")], started="2026-01-01T00:00:00Z")
    _manifest(run_dir, "r2", [_gate("b", "PASS")], started="2026-01-02T00:00:00Z")
    bad = run_dir / "r3"
    bad.mkdir()
    (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")

    document = render(run_dir, "latest")
    err = capsys.readouterr().err
    assert "r3" in err and "unreadable" in err
    assert "may not be the newest run" in err
    assert "b" in document, "the newest readable run is still shown"


def test_a_corrupt_only_history_is_not_reported_as_no_history(tmp_path, capsys):
    """ "No recorded run" and "a run whose record cannot be read" are different
    facts, and only one of them means there is nothing here."""
    run_dir = _run_dir(tmp_path)
    bad = run_dir / "r1"
    bad.mkdir()
    (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")
    assert write(run_dir, "latest", None) == 2
    out = capsys.readouterr().out
    assert "no readable run" in out and "r1" in out


def test_render_raises_on_a_corrupt_manifest(tmp_path):
    run_dir = _run_dir(tmp_path)
    bad = run_dir / "r1"
    bad.mkdir()
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    try:
        render(run_dir, "r1")
    except ReportError as exc:
        assert "cannot read" in str(exc)
    else:
        raise AssertionError("a corrupt manifest must not render as an empty report")


def test_render_refuses_a_manifest_that_is_not_an_object(tmp_path):
    """`[1, 2, 3]` parses, and `data.get` on it raised `AttributeError`.

    The CLI reports an escaping exception as exit **1** — "a gate failed, the
    tree is broken" — so a stray file in the run directory sent a wrapper
    looking for a failure that does not exist. A malformed manifest is a
    `ReportError`, like the unreadable case above: the run directory is not the
    tree, and the operator's fix is to delete the run or re-run it.

    Canary: drop the `isinstance(data, dict)` guard and this raises
    `AttributeError` instead of `ReportError`.
    """
    run_dir = _run_dir(tmp_path)
    bad = run_dir / "r1"
    bad.mkdir()
    (bad / "manifest.json").write_text("[1, 2, 3]", encoding="utf-8")
    try:
        render(run_dir, "r1")
    except ReportError as exc:
        assert "not a manifest" in str(exc)
    else:
        raise AssertionError("a non-object manifest must not render as a report")


def test_a_gate_entry_that_is_not_an_object_does_not_break_the_report(tmp_path):
    """The nested shape: a `gates` list holding something that is not a gate.

    `_gate_rows` called `entry.get` on every element, so one string in the list
    took down the whole report. The entries that are mappings are still
    rendered; the ones that are not are dropped, which is what `history` does
    with the same list.
    """
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", ["a string", 42, _gate("alpha-gate", "PASS")])
    document = render(run_dir, "r1")
    assert "alpha-gate" in document


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n'
        '[[gates]]\nname = "b"\nrun = "echo boom; exit 1"\ntier = "fast"\n',
        encoding="utf-8",
    )
    return config


def test_the_cli_writes_a_report_file(tmp_path, capsys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 1
    capsys.readouterr()
    out = tmp_path / "report.html"
    assert (
        main(
            [
                "--config",
                str(config),
                "--run-dir",
                str(run_dir),
                "--report",
                str(out),
            ]
        )
        == 0
    )
    assert "wrote" in capsys.readouterr().out
    document = out.read_text(encoding="utf-8")
    assert document.startswith("<!doctype html>")
    assert "boom" in document, "the failing gate's output is the point of the artifact"


def test_the_cli_prints_to_stdout(tmp_path, capsys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 1
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--report"]) == 0
    assert capsys.readouterr().out.startswith("<!doctype html>")


def test_the_cli_takes_a_run_id(tmp_path, capsys):
    """The report is for any run in the history, not only the last one — which
    is the whole reason it reads the manifest."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 1
    capsys.readouterr()
    run_id = sorted(p.name for p in run_dir.iterdir() if p.is_dir())[0]
    out = tmp_path / "named.html"
    assert (
        main(
            [
                "--config",
                str(config),
                "--run-dir",
                str(run_dir),
                "--run-id",
                run_id,
                "--report",
                str(out),
            ]
        )
        == 0
    )
    assert run_id in out.read_text(encoding="utf-8")


def test_report_does_not_run_any_gate(tmp_path, capsys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 1
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--report"]) == 0
    assert "RUN   " not in capsys.readouterr().out
