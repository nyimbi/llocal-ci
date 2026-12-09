"""A gate declares the exit codes it may return, and the runner holds it to them.

Without the contract, every non-zero code is the same event: the tree is broken.
That reading is wrong for a whole class of codes. A tool that exits `2` on a
config problem, a suite that exits `3` for "skipped internally", a linter that
exits `2` for "I could not parse this file" — each is the gate reporting that it
did not do what it declared, and each was indistinguishable from a real finding.

The contract is declared per gate because there is no default alphabet to infer:
`2` means a config error in `ruff` and "no tests collected" in `pytest`, so the
tool cannot know without being told. Declaring nothing keeps the old behaviour,
which is why this is additive.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llocal_ci.config import ConfigError, Gate, load

HEAD = 'project = "d"\nschema_version = 6\n'


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(body, encoding="utf-8")
    return path


def _run(tmp_path: Path, body: str, *flags: str) -> tuple[int, str]:
    import subprocess

    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    config = _write(tmp_path, body)
    code = main(["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r"), *flags])
    return code, ""


# ── the declaration is validated ────────────────────────────────────────────


def test_the_key_needs_schema_six(tmp_path):
    """A config declaring 5 and using `exits` would have the contract dropped by
    an older build and run with the alphabet the operator was replacing."""
    path = _write(
        tmp_path,
        'project = "d"\nschema_version = 5\n[[gates]]\nname = "g"\nrun = "true"\nexits = [0, 1]\n',
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "exits" in str(exc.value)


def test_an_empty_alphabet_is_refused(tmp_path):
    """It declares a gate that can never succeed, which reads as a declaration
    rather than as the typo it is."""
    path = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\nexits = []\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "exits" in str(exc.value) and "never succeed" in str(exc.value)


def test_a_boolean_is_not_an_exit_code(tmp_path):
    """`bool` is an `int` in Python, so `exits = [true]` would silently mean
    `[1]`. The same trap `retries` guards against."""
    path = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\nexits = [true]\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "integers" in str(exc.value)


def test_a_repeated_code_is_refused(tmp_path):
    path = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\nexits = [0, 0]\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "repeats" in str(exc.value)


def test_zero_is_not_required(tmp_path):
    """A gate may assert that a service is *down*. Requiring `0` would make that
    unwritable rather than merely unusual."""
    path = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "false"\nexits = [1]\n')
    assert load(path).gates[0].exits == (1,)


def test_an_absent_key_keeps_the_old_behaviour(tmp_path):
    path = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\n')
    assert load(path).gates[0].exits == ()


# ── the contract is enforced ────────────────────────────────────────────────


def test_a_code_inside_the_alphabet_is_an_ordinary_failure(tmp_path):
    """`1` declared and `1` returned is a gate that looked at the tree and found
    something. It is not a breach, and labelling it one would send the operator
    to the config instead of to the code."""
    code, _ = _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "exit 1"\ntier = "fast"\nexits = [0, 1]\n',
    )
    assert code == 1


def test_a_code_outside_the_alphabet_is_a_breach(tmp_path, capsys):
    code, _ = _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "exit 2"\ntier = "fast"\nexits = [0, 1]\n',
    )
    out = capsys.readouterr().out
    assert code == 1, "a breach still fails the run"
    assert "CONTRACT" in out
    assert "outside the declared exits" in out


def test_the_manifest_records_the_breach(tmp_path):
    """A JSON consumer must be able to tell the two failures apart, or the
    machine-readable report says the tree is broken for a config problem."""
    import json

    _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "exit 2"\ntier = "fast"\nexits = [0, 1]\n',
    )
    manifest = json.loads(
        sorted((tmp_path / "r").glob("**/manifest.json"))[-1].read_text(encoding="utf-8")
    )
    assert manifest["gates"][0]["contract_breach"] is True


def test_a_breach_is_not_quarantined(tmp_path):
    """A quarantine that excused a breach would restore exactly the reading the
    contract exists to end: a tool that starts exiting 2 on a config problem,
    read as a pass, one date at a time."""
    import datetime

    soon = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()
    code, _ = _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "good"\nrun = "true"\ntier = "fast"\n'
        '[[gates]]\nname = "g"\nrun = "exit 2"\ntier = "fast"\nexits = [0, 1]\n'
        f'quarantine_until = "{soon}"\n',
    )
    assert code == 1


def test_a_breach_is_not_retried(tmp_path):
    """A config error is deterministic. Retrying it buys two more identical
    failures and the same log, and the retry loop exists for the gate that
    failed for a reason that will not repeat."""
    code, _ = _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "echo try >> t.txt; exit 2"\ntier = "fast"\n'
        "exits = [0, 1]\nretries = 3\n",
    )
    tries = (tmp_path / "t.txt").read_text(encoding="utf-8").count("try")
    assert code == 1 and tries == 1, f"ran {tries} times"


def test_an_undeclared_alphabet_retries_as_before(tmp_path):
    """The control: with no contract, `exit 2` is an ordinary failure and the
    retry loop's behaviour is unchanged."""
    _run(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "echo try >> t.txt; exit 2"\ntier = "fast"\n'
        "retries = 3\n",
    )
    tries = (tmp_path / "t.txt").read_text(encoding="utf-8").count("try")
    assert tries == 4, f"ran {tries} times, expected the original 4"


# ── the declaration is visible before the run ───────────────────────────────


def test_verbose_list_shows_the_alphabet(tmp_path, capsys):
    from llocal_ci.cli import main

    config = _write(
        tmp_path,
        HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\nexits = [0, 1, 2]\n',
    )
    assert main(["--config", str(config), "--list", "--verbose"]) == 0
    out = capsys.readouterr().out
    assert "exits    0, 1, 2" in out


def test_a_gate_with_no_alphabet_shows_no_line(tmp_path, capsys):
    """The line is a declaration, and a gate that made none has none to show."""
    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    assert main(["--config", str(config), "--list", "--verbose"]) == 0
    assert "exits" not in capsys.readouterr().out


def test_the_gate_dataclass_defaults_to_no_contract():
    assert Gate(name="g", run="true", tier="fast").exits == ()


# ── the document agrees with `$?` ────────────────────────────────────────────
#
# Both are read by the same wrapper — `$?` to decide, the document to report —
# so a disagreement between them is a script taking one action and logging
# another. Neither test below needs a helper: the CLI runs in-process and the
# document is on stdout.


def test_an_empty_selection_is_three_in_the_document_and_the_shell(tmp_path, capsys):
    """`--tier e2e` selects nothing here. It exited `1` with `"exit_code": 0` in
    the document — two answers to one question, and the document's was the
    optimistic one.

    `3` is what the tool's own table says: nothing failed, and nothing was
    verified. The constant's docstring already named "the selection was empty"
    as that case while `exit_code()` returned 0 for it.

    Canary: restore `self.results and` in `Run.exit_code` and this fails.
    """
    import json

    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    code = main(["--config", str(config), "--tier", "e2e", "--json"])
    document = json.loads(capsys.readouterr().out)
    assert code == 3, "an empty selection is not a pass and not a failure"
    assert document["exit_code"] == code, "$? and the document must agree"


def test_a_tier_typo_is_a_config_error_and_not_a_broken_tree(tmp_path, capsys):
    """`--tier nonsense` exited `1` with a raw traceback.

    `1` is the tool's own code for "a gate failed, the tree is broken", so a
    wrapper reading it goes looking for a failure that does not exist — the same
    misdirection the empty selection gave, from a different cause. The tier
    expression is resolved one line below `config.load`, which already answers
    `2` for a malformed config, and `--only nope` already answered `2` for the
    identical mistake. The message was fine; the exit code was not.

    Canary: move `project.tier(...)` back outside the `try` and this fails with
    a traceback.
    """
    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    assert main(["--config", str(config), "--tier", "nonsense"]) == 2
    err = capsys.readouterr().err
    assert "nonsense" in err
    assert "fast" in err, "the message must name the tiers that do exist"
    assert "Traceback" not in err


def test_an_unusable_run_directory_is_a_config_error(tmp_path, capsys, monkeypatch):
    """`--run-dir` on an unwritable path exited `1` with a traceback.

    Five modes create the run directory — the run itself, `--observe`,
    `--falsify`, `--sign` and `--mutate` — and every one of them let the
    `OSError` from `mkdir` escape `main`. A mistyped path, a read-only mount and
    a full disk are all the same mistake, and all three reported "a gate failed,
    the tree is broken": the tool's own definition of `1`, which sends a wrapper
    looking for a failure that does not exist. It is part of the invocation, so
    it is `2`.

    Canary: delete the `run_dir.mkdir` probe and this raises out of `main`.
    """
    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    monkeypatch.setattr(Path, "mkdir", _refuse_mkdir)

    assert main(["--config", str(config), "--trust", "--run-dir", str(tmp_path / "x")]) == 2
    err = capsys.readouterr().err
    assert "run directory" in err and "--run-dir" in err
    assert "Traceback" not in err


def test_a_read_only_query_is_not_refused_for_an_unwritable_run_dir(tmp_path, capsys, monkeypatch):
    """The other side of the bound above, and the reason the probe is scoped.

    `--history` answers a question about the run directory rather than adding to
    it, so an unwritable one is not a reason to refuse it: it says "no history"
    and exits `0`, which is true. A probe applied to every mode would have
    turned a working read-only query into a config error — a check scoped wider
    than its jurisdiction, which is how a check teaches people to bypass it.
    """
    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    monkeypatch.setattr(Path, "mkdir", _refuse_mkdir)

    assert main(["--config", str(config), "--run-dir", str(tmp_path / "x"), "--history"]) == 0
    assert "no history" in capsys.readouterr().out


def _refuse_mkdir(self, *args, **kwargs):
    """Every `mkdir` fails, as it would on a read-only mount."""
    raise OSError(30, "Read-only file system")


def test_an_unproven_gate_escalates_both_the_shell_and_the_document(tmp_path, capsys):
    """Under `require_falsification` the run is fine and the exit is `2`. The
    escalation happened *after* the document was printed, so `--json` published
    `"exit_code": 0` for a run the shell saw as 2 — a wrapper would report
    success for a run the tool refused.

    Canary: drop the `code=code` argument at the `--json` call site.
    """
    import json

    from llocal_ci.cli import main

    config = _write(
        tmp_path,
        'project = "d"\nschema_version = 12\nrequire_falsification = true\n'
        '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n',
    )
    code = main(["--config", str(config), "--json"])
    document = json.loads(capsys.readouterr().out)
    assert code == 2, "the unproven gate is the finding"
    assert document["exit_code"] == code, "$? and the document must agree"


def test_an_all_cached_run_is_zero_and_the_docstring_says_so(tmp_path):
    """The exit table's `0` and the constant's comment disagreed, and the
    comment was the wrong one.

    `EXIT_NOTHING_VERIFIED`'s comment named "every result came from the cache"
    as that case, while `exit_code()` has always counted `self.cached` as
    verified — a cache hit is keyed on the exact input hash, so it is a claim
    about *this* tree. README's exit table, which is the contract a wrapper
    reads, says `0` is "every selected gate passed, was cached, or was
    quarantined". An unchanged re-run is exit `0`, and the run summary's own
    line — "not verified in this run" — is what tells the operator it did no
    work, which is a fact about the run and not about the tree.

    Pinned here because the two halves are in different files: a wrapper author
    reading the comment would treat `0` as "a gate verified something", and
    nothing else in the suite would notice the drift.
    """
    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    body = HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\ntouches = ["*.py"]\n'
    config = _write(tmp_path, body)
    assert main(["--config", str(config)]) == 0, "the first run passes"
    assert main(["--config", str(config)]) == 0, (
        "a cache hit is a claim about this tree, and the table calls it 0"
    )


def test_json_is_refused_by_a_mode_that_never_runs_a_gate(tmp_path, capsys):
    """A flag that reads as applied and is not is the failure this tool refuses.

    A mode that answers a question and returns before a run exists either
    honours `--json` with a document of its own (`kind` + `exit_code`) or
    refuses it by name at `2`, like `--serve`/`--serve-live`. What it must not
    do is accept it and drop it: the wrapper parsing stdout got a table, or an
    empty document, and reported success.

    The modes whose document schema is implemented and tested honour it; the
    rest still refuse. The control is the second half: `--json` on an ordinary
    run still emits a document.
    """
    from llocal_ci.cli import main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    # No document schema yet: refused by name.
    for mode in ("--schema", "--blame", "--falsify"):
        assert main(["--config", str(config), mode, "--json"]) == 2, mode
        err = capsys.readouterr().err
        assert "--json cannot be combined with" in err, (mode, err)
        assert mode in err, (mode, err)
    # Document schema implemented: honoured, with a matching exit_code.
    kinds = {
        "--health": "health",
        "--list": "list",
        "--history": "history",
        "--cost": "cost",
        "--timeouts": "timeouts",
        "--clusters": "clusters",
    }
    for mode, kind in kinds.items():
        code = main(["--config", str(config), mode, "--json"])
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert doc["kind"] == kind, mode
        assert doc["exit_code"] == code, mode


def test_every_mode_that_returns_before_a_run_refuses_json(tmp_path, capsys):
    """The list in `main` is a list, and a list is what a new mode gets left out of.

    Every mode here answers a question and returns; each one accepted `--json`
    and dropped it. This enumerates them from the parser rather than from the
    implementation, so a mode added later that forgets the refusal fails here
    rather than shipping a flag that does nothing.
    """
    from llocal_ci.cli import _parser, main

    config = _write(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    # Every boolean flag that answers a question and returns. `--adaptive-timeouts`
    # is deliberately absent: it modifies the ordinary run rather than replacing
    # it, so `--json` there still has a document to emit.
    modes = [
        action.option_strings[0]
        for action in _parser()._actions
        if action.dest
        in {
            "schema",
            "clusters",
            "list",
            "coverage",
            "mutate",
            "recheck",
            "order",
            "blame",
            "timeouts",
            "health",
            "history",
            "cost",
            "falsify",
            "canary_guard",
        }
    ]
    assert len(modes) == 14, modes
    for mode in modes:
        code = main(["--config", str(config), mode, "--json"])
        captured = capsys.readouterr()
        if code == 2 and "--json cannot be combined with" in captured.err:
            continue  # refused by name: the control works
        # Otherwise it emitted a document of its own, and the document's
        # exit_code matches the process.
        doc = json.loads(captured.out)
        assert isinstance(doc.get("kind"), str), mode
        assert doc["exit_code"] == code, mode

    # The modes that take a value rather than being a boolean, so they cannot be
    # enumerated from the parser the same way. Each was checked by hand against
    # `--json` before this list was written; `--replay`, `--attribute` and
    # `--sign` were the three the first version of the refusal missed.
    for value_mode in (
        ["--report", str(tmp_path / "r.html")],
        ["--metrics", "-"],
        ["--verify"],
        ["--replay"],
        ["--attribute", "HEAD"],
        ["--sign"],
    ):
        assert main(["--config", str(config), *value_mode, "--json"]) == 2, value_mode
        assert "--json cannot be combined with" in capsys.readouterr().err, value_mode

    # The control: the ordinary run still emits its document. `--trust` because
    # a fresh tree has not been acknowledged, and that refusal is also exit 2 —
    # without it this assertion would pass for the trust check's reason rather
    # than the run's.
    assert main(["--config", str(config), "--trust", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["exit_code"] == 0
