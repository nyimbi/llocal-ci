"""Check that a gate's `proves` line describes what its command does.

`proves` is the tool's contract with the reader. It is what the summary prints,
what `--list` shows, and the one sentence an operator reads to decide whether a
gate is worth its runtime — and it is free text, which is where a gate stops
meaning what it says. `proves = "types"` on a command that runs a formatter is a
green light labelled with a different light's purpose, and the recorded version
of this defect is exactly that pair: nothing in the tool looked at the two
strings together.

The tool cannot read English and does not pretend to. It checks the two things
about the pair that *are* mechanical:

* **restatement** — `proves` repeats the command. The field then adds nothing to
  the summary, which is the only place it is read.
* **category mismatch** — both sides name a category from a closed vocabulary
  and they are disjoint: the claim says types, the command names only
  formatting.

Neither side is privileged. The command may be wrong for the claim, or the claim
may be a leftover from a command that was replaced, and the finding says so
rather than guessing which one the operator meant. A checker that picks a side
earns a reputation for being wrong, and then it gets turned off.

**The vocabulary is small and the failure mode is silence.** A gate whose
command names no category is not checked: an unrecognised tool is not evidence
of a mismatch, and a checker that fired on every tool it did not know would be
gone within a day. Every stem here names a category unambiguously, and nothing
is added on a hunch.

**A claim is only read when it is short.** `proves = "the chain builds from 001
on an empty database, down, and up again"` contains "builds" as a verb in a
sentence about migrations, and reading it as a build claim fires on a gate that
is correct. A category label lives in a few words; prose lives in a sentence, so
a claim longer than `_MAX_CLAIM_WORDS` is left alone. The limit only ever makes
the check quieter, never louder, and it is the reason this module can be trusted
on the repository it was written in.
"""

from __future__ import annotations

import re

from .config import Gate

#: Category stems, applied to both the claim and the command. A tool whose name
#: says nothing about its category is simply not recognised, which is the safe
#: direction: an unrecognised tool is not evidence of a mismatch.
#:
#: The `(?<!-)` on the single-word stems is not decoration. `--format json` is a
#: flag, not a formatter, and `pip-audit --format requirements-txt` names no
#: formatting at all — a stem that read it as one would report a vulnerability
#: gate as mislabelled, which is the false positive that gets a checker deleted.
#: A hyphen before the word is what a flag looks like and a category name never
#: does.
_STEMS: tuple[tuple[str, str], ...] = (
    ("lint", r"(?<!-)\blint|\beslint\b|\bflake8\b|\bpylint\b|\bruff check\b"),
    ("format", r"(?<!-)\bformat|\bprettier\b|\bblack\b"),
    ("types", r"(?<!-)\btype|\bpyright\b|\bmypy\b|\btsc\b"),
    ("tests", r"(?<!-)\btest|\bpytest\b|\bvitest\b|\bjest\b"),
    ("build", r"(?<!-)\bbuild"),
    # A runner, not the word. `python scripts/wcag_audit.py --with playwright`
    # is an accessibility gate that happens to drive a browser, and reading
    # `playwright` as "this gate is about end-to-end flows" would report it as
    # mislabelled — the same class as the flag above, one level subtler.
    (
        "end to end",
        r"\bend[- ]to[- ]end\b|\be2e\b|\bplaywright\s+(?:exec\s+)?test\b"
        r"|\bcypress\s+run\b|\bwebdriver\b",
    ),
    ("accessibility", r"\baccessib|\ba11y\b|\bwcag\b"),
    ("vulnerabilities", r"\bvulnerab|\baudit\b|\bcve\b"),
    ("migrations", r"(?<!-)\bmigrat|\balembic\b"),
)

#: A claim longer than this is prose, not a label, and is not read as naming a
#: category. Four words covers every label seen in practice — `types`,
#: `frontend lint`, `the frontend builds`, `public flows end to end` — and
#: excludes the sentences where these words appear as ordinary verbs.
_MAX_CLAIM_WORDS = 4

#: A restatement shorter than this is not compared. A one-character `proves`
#: is a substring of half the commands in existence, and the check would fire on
#: a coincidence of spelling rather than on a restatement.
_MIN_RESTATEMENT = 4


def _categories(text: str, *, words: int | None = None) -> set[str]:
    """The categories `text` names, or an empty set when it names none.

    `words` caps how long `text` may be to be read at all. It is applied to the
    claim and not to the command: a command is shell, where a stem is nearly
    always a tool name, and a claim is English, where it often is not.
    """
    if words is not None and len(text.split()) > words:
        return set()
    lowered = text.lower()
    return {name for name, pattern in _STEMS if re.search(pattern, lowered)}


def _list(names: set[str]) -> str:
    return ", ".join(sorted(names))


def findings(gate: Gate) -> list[str]:
    """What is wrong with this gate's `proves` line, as prose findings.

    Empty when the line is absent, or when nothing about the pair can be checked
    mechanically. An absent `proves` is *not* a finding: the field is optional,
    `--list` falls back to the command, and a check that fired on every gate
    that omitted it would be scoped wider than the defect it exists for.
    """
    claim = " ".join(gate.proves.split())
    if not claim:
        return []
    # `uses` is all the loader has: the CLI substitutes the command later, so a
    # gate read here names its category through the shipped gate's name or not
    # at all. `--list --verbose` passes the resolved form and gets the full
    # check.
    command = " ".join((gate.run or gate.uses).split())

    out: list[str] = []
    if len(claim) >= _MIN_RESTATEMENT and command and claim.lower() in command.lower():
        out.append(
            f"`proves` restates the command ({claim!r}) — the summary prints the "
            "same line twice and states no contract of its own"
        )

    claimed = _categories(claim, words=_MAX_CLAIM_WORDS)
    named = _categories(command)
    if claimed and named and not (claimed & named):
        out.append(
            f"`proves` claims {_list(claimed)} while the command names "
            f"{_list(named)} — one of the two is wrong, and the summary prints "
            "the claim"
        )
    return out


def report(project_gates: tuple[Gate, ...]) -> list[tuple[str, list[str]]]:
    """Every gate with a contract finding, in declaration order.

    A tuple rather than a dict so the caller prints in the order the file
    declares, which is the order an operator reads it in.
    """
    out = []
    for gate in project_gates:
        found = findings(gate)
        if found:
            out.append((gate.name, found))
    return out
