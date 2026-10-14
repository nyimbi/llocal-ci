"""`--repeat N` measures stability. It does not verify anything.

A gate run five times and passing four is not a pass. It is a gate with a
stability of 0.8, and calling that green is the retry-folded-into-green failure
one level up — the same lie, with more evidence available and ignored. The
status is `UNSTABLE`, it is never folded into the pass count, and it fails the
run: a verdict that is a coin flip is not evidence either way.

The measurement is only worth making if the repetitions are real, so caching is
off for them by construction and each repetition keeps its own log. A stability
fraction computed from one execution and four cache hits measures nothing, and
an overwritten log destroys the evidence of the run that behaved differently.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from llocal_ci.runner import Result, Run

HEAD = 'project = "d"\nschema_version = 6\n'


def _run(tmp_path: Path, body: str, *flags: str) -> int:
    from llocal_ci.cli import main

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(
        ["--config", str(config), "--trust", "--run-dir", str(tmp_path / "r"), *flags]
    )


def _manifest(tmp_path: Path) -> dict:
    return json.loads(
        sorted((tmp_path / "r").glob("**/manifest.json"))[-1].read_text(encoding="utf-8")
    )


# ── the stability measurement ───────────────────────────────────────────────


def test_a_gate_that_always_passes_is_stable(tmp_path, capsys):
    body = HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
    assert _run(tmp_path, body, "--repeat", "3") == 0
    out = capsys.readouterr().out
    assert "stable: 3/3 runs passed (stability 1.00)" in out


def test_a_gate_that_sometimes_passes_is_unstable(tmp_path, capsys):
    """The finding the flag exists for. Three of four is not a pass."""
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; test $(wc -l < n.txt) -le 3"\n'
        'tier = "fast"\n'
    )
    code = _run(tmp_path, body, "--repeat", "4")
    out = capsys.readouterr().out
    assert "UNSTABLE" in out and "3/4 runs passed (stability 0.75)" in out
    assert code == 1, "an unstable gate fails the run"


def test_an_unstable_gate_is_not_counted_as_a_pass(tmp_path, capsys):
    """The whole point. Folding it into the pass line is the retry-folded-into-
    green failure, with the evidence sitting right there."""
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; test $(wc -l < n.txt) -le 2"\n'
        'tier = "fast"\n'
    )
    _run(tmp_path, body, "--repeat", "4")
    out = capsys.readouterr().out
    assert "0 passed" in out
    assert "1 unstable" in out
    assert "UNSTABLE (--repeat: the gate disagreed with itself — not a pass)" in out


def test_the_manifest_carries_the_stability(tmp_path):
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; test $(wc -l < n.txt) -le 3"\n'
        'tier = "fast"\n'
    )
    _run(tmp_path, body, "--repeat", "4")
    manifest = _manifest(tmp_path)
    entry = manifest["gates"][0]
    assert entry["status"] == "UNSTABLE"
    assert entry["detail"] == "3/4 runs passed (stability 0.75)"
    assert manifest["counts"]["unstable"] == 1


# ── the repetitions are real ────────────────────────────────────────────────


def test_every_repetition_actually_runs(tmp_path):
    """Caching would make the fraction meaningless: one execution and N cache
    hits is a stability of 1.0 that measures nothing."""
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt"\ntier = "fast"\n'
        'touches = ["a.py"]\n'
    )
    _run(tmp_path, body, "--repeat", "3")
    assert (tmp_path / "n.txt").read_text(encoding="utf-8").count("x") == 3


def test_each_repetition_keeps_its_own_log(tmp_path):
    """An overwritten log destroys exactly the evidence the repetition exists
    to produce: the output of the run that behaved differently."""
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; echo run-$(wc -l < n.txt | tr -d \' \')"\n'
        'tier = "fast"\n'
    )
    _run(tmp_path, body, "--repeat", "3")
    logs = sorted((tmp_path / "r").glob("**/g*.log"))
    assert len(logs) == 3, [p.name for p in logs]
    bodies = {p.read_text(encoding="utf-8").strip() for p in logs}
    assert bodies == {"run-1", "run-2", "run-3"}


def test_the_failing_log_is_the_one_recorded(tmp_path):
    """A gate failing two of five has two interesting logs, and pointing at the
    last run would show whichever happened to be last rather than a failure."""
    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; '
        "echo run-$(wc -l < n.txt | tr -d ' '); test $(wc -l < n.txt) -ge 3\"\n"
        'tier = "fast"\n'
    )
    _run(tmp_path, body, "--repeat", "4")
    manifest = _manifest(tmp_path)
    log = Path(manifest["gates"][0]["log"])
    assert "run-1" in log.read_text(encoding="utf-8"), "the first failing run"


# ── the boundaries ──────────────────────────────────────────────────────────


def test_repeat_one_is_the_ordinary_path(tmp_path, capsys):
    """`--repeat 1` must not go through the repetition driver: the ordinary run
    has its own statuses, and routing it through the loop would report every
    gate as `stable` and lose the FLAKY distinction."""
    body = HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
    assert _run(tmp_path, body, "--repeat", "1") == 0
    out = capsys.readouterr().out
    assert "stable" not in out
    assert "1 passed" in out


def test_a_zero_or_negative_repeat_is_clamped(tmp_path):
    """`--repeat 0` would divide by zero. Clamped at the CLI, because a crash
    on a flag value is a worse answer than the obvious one."""
    body = HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
    assert _run(tmp_path, body, "--repeat", "0") == 0


# ── the exit code ───────────────────────────────────────────────────────────


def test_unstable_fails_even_with_allow_flaky():
    """`--allow-flaky` opts in to a gate that failed and then passed. It is not
    an opt-in to a gate whose verdict is a coin flip, and there is no flag for
    that because there should not be one."""
    run = Run(results=[Result("g", "UNSTABLE", 1.0, detail="2/3 runs passed (stability 0.67)")])
    assert run.exit_code(allow_flaky=True) == Run.EXIT_FAILED
    assert run.exit_code(allow_flaky=False) == Run.EXIT_FAILED


def test_an_unstable_gate_is_not_a_verification():
    """It ran, and it did not verify. A run whose only result is unstable
    verified nothing, and that is a different code from a failure."""
    run = Run(results=[Result("g", "UNSTABLE", 1.0)])
    assert run.exit_code() == Run.EXIT_FAILED, "a failure outranks nothing-verified"


def test_a_stable_gate_and_an_unstable_one_together_still_fail():
    run = Run(
        results=[
            Result("good", "PASS", 1.0),
            Result("flappy", "UNSTABLE", 1.0, detail="2/3"),
        ]
    )
    assert run.exit_code() == Run.EXIT_FAILED


# ── history ─────────────────────────────────────────────────────────────────


def test_an_unstable_result_enters_the_history_denominator(tmp_path):
    """It ran, so it is a sample; it did not agree with itself, so it is not a
    pass. Both facts are needed for the stability to mean anything."""
    from llocal_ci.history import load

    body = (
        HEAD
        + '[[gates]]\nname = "g"\nrun = "echo x >> n.txt; test $(wc -l < n.txt) -le 3"\n'
        'tier = "fast"\n'
    )
    _run(tmp_path, body, "--repeat", "4")
    gate = load(tmp_path / "r")["g"]
    assert gate.unstable == 1
    assert gate.skips == 0, "an unstable result is not a skip"
    assert gate.observed == 1
    assert gate.passes == 0
