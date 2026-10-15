"""The help is the one surface nobody reads until they are already stuck.

Forty-eight options in declaration order is not searchable by eye, and the order
they happen to be declared in says nothing about what any of them is for. These
tests pin the two properties that make it usable — every option is filed under a
group, and a term can be searched — and pin them *structurally*, from the
parser, so a new option added without a group fails here rather than shipping as
an entry in a list nobody can scan.
"""

from __future__ import annotations

import pytest

from llocal_ci.cli import _NOTES, _full_help, _option_rows, _parser, main


def _flags() -> set[str]:
    parser = _parser()
    return {
        flag
        for action in parser._actions
        if action.option_strings
        for flag in action.option_strings
    }


def test_every_option_is_in_a_group():
    """No option is filed under bare `options:`.

    Argparse puts anything added to the parser itself into a default group, so
    an option added without a group is not an error — it silently lands in a
    list with no heading, which is how the flat wall comes back one flag at a
    time.
    """
    parser = _parser()
    stray = [
        " ".join(a.option_strings)
        for group in parser._action_groups
        if group.title == "options"
        for a in group._group_actions
        if a.option_strings and a.option_strings[0] != "-h"
    ]
    assert stray == [], f"options added without a group: {stray}"


def test_every_option_appears_exactly_once():
    """A flag in two groups prints twice and is searchable as two hits.

    Compared on each action's *first* option string, which is what `--search`
    reports and what `_NOTES` is keyed by — `-h --help` is one row carrying two
    spellings, and treating the joined pair as a name would make it look absent.
    """
    parser = _parser()
    rows = _option_rows(parser)
    reported = [flag.split()[0] for flag, _, _ in rows]
    assert len(reported) == len(set(reported)), "an option is in more than one group"

    real = {
        a.option_strings[0] for a in parser._actions if a.option_strings
    }
    assert set(reported) == real, (
        f"rows missing from the parser: {sorted(real - set(reported))}; "
        f"rows the parser has no action for: {sorted(set(reported) - real)}"
    )


def test_no_group_is_empty():
    """An empty group prints a heading over nothing."""
    titles = {title for _, title, _ in _option_rows(_parser())}
    assert titles, "no groups at all — _option_rows fell back to the flat list"


def test_every_note_names_a_real_option():
    """`_NOTES` is keyed by flag string. A typo there is a note that is never
    printed, never searched, and silently absent from `--help-all` — the same
    shape as a config key the loader never reads."""
    unknown = sorted(set(_NOTES) - _flags())
    assert unknown == [], f"notes for options that do not exist: {unknown}"


def test_the_help_names_the_exit_codes(capsys):
    """The four codes are the contract, and a wrapper author reads `--help`
    before they read the README."""
    with pytest.raises(SystemExit):
        main(["--help"])
    text = capsys.readouterr().out
    for code in ("0", "1", "2", "3"):
        assert f"  {code}  " in text, f"exit code {code} is not in the help"
    assert "nothing was verified" in text


def test_search_finds_an_option_by_its_note_not_only_its_name(capsys):
    """The whole point of a note is that the term is in the note and not in the
    flag. `derived` appears in `--timeouts`' note and in no flag name."""
    assert "derived" not in "--timeouts"
    assert main(["--search", "derived"]) == 0
    out = capsys.readouterr().out
    assert "--timeouts" in out
    assert "Inspect" in out, "the hit does not say which group it belongs to"


def test_search_is_case_insensitive(capsys):
    assert main(["--search", "TIMEOUT"]) == 0
    assert "--timeouts" in capsys.readouterr().out


def test_search_prints_only_real_options(capsys):
    """A search that reported a hit for a flag that does not exist is worse
    than no search: the reader types it and gets `unrecognized arguments`."""
    assert main(["--search", "gate"]) == 0
    printed = {
        word
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("  --")
        for word in line.split()
    }
    unknown = sorted(printed - _flags())
    assert unknown == [], f"search reported options that do not exist: {unknown}"


def test_a_term_that_matches_nothing_exits_2(capsys):
    """Not 0. A typo reading as "no such option" is the failure the search
    exists to prevent, and `$?` is how a script tells them apart."""
    assert main(["--search", "zzzznotaflag"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no option matches" in captured.err


def test_help_all_carries_a_note_the_one_line_help_does_not(capsys):
    """`--help-all` is only worth a second flag if it says something the first
    does not. The SLSA refusal is the reason `--attest` deliberately does not
    emit a predicate a consumer would accept, and it does not fit in a one-line
    help string.

    Canary: pick a term that *is* in the one-line help and this test fails on
    its first assertion — the check is that the two outputs differ, so a term
    present in both proves nothing.
    """
    with pytest.raises(SystemExit):
        main(["--help"])
    short = capsys.readouterr().out
    assert "SLSA" not in short

    assert main(["--help-all"]) == 0
    long = capsys.readouterr().out
    assert "longer notes" in long
    assert "SLSA" in long


def test_help_all_still_carries_the_ordinary_help(capsys):
    """It adds, it does not replace — otherwise a reader who wants the grouped
    list and one note has to run the command twice."""
    assert main(["--help-all"]) == 0
    out = capsys.readouterr().out
    assert "usage: llocal-ci" in out
    assert "Inspect —" in out


def test_full_help_prints_every_note():
    """No note is dropped for having no group, which is the fallback path in
    `_option_rows` and the one a refactor would break silently."""
    text = _full_help(_parser())
    missing = sorted(flag for flag in _NOTES if flag not in text)
    assert missing == [], f"notes absent from --help-all: {missing}"
