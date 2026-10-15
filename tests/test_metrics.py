"""Prometheus export: CI health as a time series rather than a memory.

The failure this exists for is the one nobody is looking at — a suite four
times slower over three months, a flake rate that climbed from zero. Both are
invisible in any single run and obvious in a series.

The rules pinned here are the ones a naive exporter gets wrong: a cached result
must not be counted as a run, an unmeasured gate must emit no rate rather than
a zero, and a gate name with a quote in it must not take down the whole scrape.
"""

from __future__ import annotations

import json
from pathlib import Path

from llocal_ci.cli import main
from llocal_ci.metrics import PREFIX, render


def _manifest(run_dir: Path, run_id: str, gates: list[dict], *, when: str = "") -> Path:
    directory = run_dir / run_id
    directory.mkdir(parents=True, exist_ok=True)
    (run_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    path = directory / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "started": when or f"2026-01-0{len(list(run_dir.iterdir()))}T00:00:00Z",
                "finished": when or f"2026-01-0{len(list(run_dir.iterdir()))}T00:00:01Z",
                "gates": gates,
            }
        ),
        encoding="utf-8",
    )
    return path


def _gate(name: str, status: str, seconds: float = 1.0) -> dict:
    return {"name": name, "status": status, "seconds": seconds}


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / ".ci-runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _samples(text: str, metric: str) -> list[str]:
    """The sample lines of one metric family, without its HELP and TYPE."""
    return [
        line
        for line in text.splitlines()
        if line.startswith(f"{PREFIX}_{metric}") and not line.startswith("#")
    ]


def _value(text: str, metric: str, gate: str = "") -> str:
    """The value of one sample, addressed by its gate label (or by none)."""
    want = f'gate="{_escape(gate)}"' if gate else ""
    for line in _samples(text, metric):
        if want in line:
            return line.rsplit(" ", 1)[1]
    raise AssertionError(f"no {metric} sample for {gate!r} in:\n{text}")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _unescape(value: str) -> str:
    """The exposition format's label escaping, read back.

    Written out rather than checked with a quote count: `it\"s` contains an odd
    number of quotes and is a *correctly* escaped label, so counting them
    asserts the opposite of the format.
    """
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            nxt = value[index + 1]
            out.append({"n": "\n", "\\": "\\", '"': '"'}.get(nxt, nxt))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _labels(text: str, metric: str) -> list[str]:
    """Every `gate` label value in a family, unescaped."""
    found: list[str] = []
    for line in _samples(text, metric):
        head, _, _ = line.rpartition(" ")
        _, _, tail = head.partition('gate="')
        found.append(_unescape(tail.rstrip('"}')))
    return found


# ── the format ──────────────────────────────────────────────────────────────


def test_every_family_has_help_and_type(tmp_path):
    """Prometheus rejects an exposition whose HELP or TYPE is missing or
    malformed, and it rejects the *whole scrape* — so one bad family takes down
    every metric on the host."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    text = render(run_dir)
    for line in text.splitlines():
        if line.startswith("# HELP "):
            assert len(line.split(" ", 3)) == 4, line
        elif line.startswith("# TYPE "):
            assert len(line.split(" ")) == 4, line
            assert line.split(" ")[3] in ("counter", "gauge"), line
    assert "# TYPE llocal_ci_gate_pass_total counter" in text


def test_the_exposition_is_sorted_and_stable(tmp_path):
    """Two scrapes of an unchanged history must be byte-identical, or every
    consumer sees a diff on every poll."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("b", "PASS"), _gate("a", "PASS")])
    assert render(run_dir) == render(run_dir)


# ── what is counted ─────────────────────────────────────────────────────────


def test_a_cached_result_is_not_a_run(tmp_path):
    """A gate cached four hundred times and run twice has two samples. Folding
    cache hits into the run count makes a gate look well-exercised in
    proportion to how little it ran."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    _manifest(run_dir, "r2", [_gate("a", "CACHED")])
    text = render(run_dir)
    assert _value(text, "gate_runs_total", "a") == "1"
    assert _value(text, "gate_cached_total", "a") == "1"


def test_a_skip_is_not_a_run(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "SKIP")])
    assert _value(render(run_dir), "gate_runs_total", "a") == "0"


def test_counts_are_per_status(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS"), _gate("b", "FAIL")])
    _manifest(run_dir, "r2", [_gate("a", "FAIL"), _gate("b", "PASS")])
    _manifest(run_dir, "r3", [_gate("a", "FLAKY"), _gate("b", "UNSTABLE")])
    _manifest(run_dir, "r4", [_gate("a", "PASS"), _gate("b", "PASS")])
    text = render(run_dir)
    assert _value(text, "gate_runs_total", "a") == "4"
    assert _value(text, "gate_pass_total", "a") == "2"
    assert _value(text, "gate_fail_total", "a") == "1"
    assert _value(text, "gate_flake_total", "a") == "1"
    assert _value(text, "gate_unstable_total", "b") == "1"


def test_a_quarantine_is_exported(tmp_path):
    """A quarantined failure is excused, not deleted — that is the whole design,
    and an exporter that dropped it would be the silent deletion the quarantine
    exists to avoid."""
    run_dir = _run_dir(tmp_path)
    _manifest(
        run_dir,
        "r1",
        [
            {**_gate("a", "FAIL"), "quarantined_until": "2026-12-31"},
        ],
    )
    text = render(run_dir)
    assert _value(text, "gate_quarantined_total", "a") == "1"
    assert _value(text, "gate_fail_total", "a") == "1", "still a failure, and said so"


def test_durations_are_exported_one_sample_per_observation(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS", 1.5)])
    _manifest(run_dir, "r2", [_gate("a", "PASS", 2.5)])
    samples = _samples(render(run_dir), "gate_duration_seconds")
    assert len(samples) == 2, samples
    assert " 1.5" in samples[0] and " 2.5" in samples[1]


# ── an absent series is not a zero ──────────────────────────────────────────


def test_an_unmeasured_gate_emits_no_rate(tmp_path):
    """A zero rate and an unmeasured gate are the same number and opposite
    findings, and a dashboard cannot tell them apart after the fact."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS"), _gate("b", "SKIP")])
    text = render(run_dir)
    assert _value(text, "gate_pass_rate", "a") == "1.000000"
    assert not [line for line in _samples(text, "gate_pass_rate") if 'gate="b"' in line]
    assert not [line for line in _samples(text, "gate_flake_rate") if 'gate="b"' in line]


def test_a_count_of_zero_is_exported_and_a_rate_is_not(tmp_path):
    """The absent-is-not-zero rule has a boundary, and it is the one between a
    count and a rate. Zero flakes is the truth about a gate that never flaked,
    and a counter that vanished when it hit zero would make every
    `increase()` over it reset. A zero *rate* is different: it is the same
    number an unmeasured gate would produce, and opposite in meaning."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    text = render(run_dir)
    assert _value(text, "gate_flake_total", "a") == "0"
    assert f"# HELP {PREFIX}_gate_flake_total" in text
    assert _value(text, "gate_pass_rate", "a") == "1.000000"


def test_a_family_with_no_sample_emits_no_help(tmp_path):
    """A family nothing at all is known about is left out rather than emitted
    with a HELP line and no samples: Prometheus reads that as absent anyway, and
    it makes the output look like it carries more than it does."""
    run_dir = _run_dir(tmp_path)
    text = render(run_dir)
    assert not _samples(text, "gate_pass_total")
    assert f"# HELP {PREFIX}_gate_pass_total" not in text


def test_the_run_count_is_always_exported(tmp_path):
    """It is the sample size, and nothing else in the exposition carries it: a
    flake rate over two runs and one over two hundred are the same metric name
    and different evidence."""
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    _manifest(run_dir, "r2", [_gate("a", "PASS")])
    assert _value(render(run_dir), "run_runs_total") == "2"


# ── the boundaries ──────────────────────────────────────────────────────────


def test_an_empty_history_is_a_valid_scrape(tmp_path):
    """A fresh checkout is not a broken exporter, and exiting non-zero there is
    the shape of alarm that gets muted."""
    run_dir = _run_dir(tmp_path)
    text = render(run_dir)
    assert _value(text, "run_runs_total") == "0"
    assert "no gate history" in text
    assert not _samples(text, "gate_pass_total")


def test_a_missing_run_directory_is_a_valid_scrape(tmp_path):
    text = render(tmp_path / "never-created")
    assert _value(text, "run_runs_total") == "0"


def test_a_quote_in_a_gate_name_does_not_break_the_scrape(tmp_path):
    """A gate name is arbitrary text from a config file, and an unescaped quote
    makes Prometheus reject the *whole* exposition — so a gate called `it's`
    would take down every other metric on the host."""
    run_dir = _run_dir(tmp_path)
    names = ['it"s', "back\\slash", "new\nline", "plain"]
    _manifest(run_dir, "r1", [_gate(name, "PASS") for name in names])
    text = render(run_dir)
    assert _labels(text, "gate_pass_total") == sorted(names, key=lambda n: n), (
        "every name must survive the exposition unchanged"
    )


def test_a_corrupt_manifest_is_skipped_not_fatal(tmp_path):
    run_dir = _run_dir(tmp_path)
    _manifest(run_dir, "r1", [_gate("a", "PASS")])
    bad = run_dir / "r2"
    bad.mkdir()
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    text = render(run_dir)
    assert _value(text, "gate_pass_total", "a") == "1"
    assert _value(text, "run_runs_total") == "1", "an unreadable manifest is not a run"


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 6\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    return config


def test_the_cli_prints_metrics_to_stdout(tmp_path, capsys):
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--metrics"]) == 0
    out = capsys.readouterr().out
    assert f"# TYPE {PREFIX}_gate_pass_total counter" in out
    assert _value(out, "gate_pass_total", "a") == "1"


def test_the_cli_writes_to_a_file(tmp_path, capsys):
    """A scrape target reads a file far more often than it reads stdout, and a
    file is what a sidecar exporter is pointed at."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    destination = tmp_path / "out" / "metrics.prom"
    assert (
        main(
            [
                "--config",
                str(config),
                "--run-dir",
                str(run_dir),
                "--metrics",
                str(destination),
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == "", "nothing on stdout when a path was given"
    assert f"# TYPE {PREFIX}_gate_pass_total counter" in destination.read_text(encoding="utf-8")


def test_metrics_does_not_run_any_gate(tmp_path, capsys):
    """It reads history. Running the suite to export a metric about past runs
    would make a scrape cost the thing it is measuring."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--metrics"]) == 0
    out = capsys.readouterr().out
    assert "RUN   a" not in out
    assert "no gate history" in out


def test_metrics_does_not_require_the_trust_check(tmp_path, capsys):
    """It executes nothing, so there is nothing to acknowledge. A read-only mode
    that demanded --trust would teach the operator to pass --trust routinely,
    which is how a control stops meaning anything."""
    config = _repo(tmp_path)
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    config.write_text(
        'project = "d"\nschema_version = 6\n[[gates]]\nname = "a"\nrun = "false"\ntier = "fast"\n',
        encoding="utf-8",
    )
    assert main(["--config", str(config), "--run-dir", str(run_dir), "--metrics"]) == 0


def test_a_damaged_manifest_is_named_in_the_scrape(tmp_path):
    """`llocal_ci_run_runs_total 3` over a directory holding five runs scraped
    as fact. The count is the best available answer and stays a number; the
    dropped ones are named in a comment beside it, because a monitoring system
    has no other place to learn they exist."""
    run_dir = tmp_path / ".ci-runs"
    for i in range(3):
        good = run_dir / f"r{i}"
        good.mkdir(parents=True)
        (good / "manifest.json").write_text(
            json.dumps({"run_id": f"r{i}", "gates": []}), encoding="utf-8"
        )
    for i in (3, 4):
        bad = run_dir / f"r{i}"
        bad.mkdir(parents=True)
        (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")

    text = render(run_dir)
    assert "llocal_ci_run_runs_total 3" in text
    assert "could not be read" in text
    assert "r3" in text and "r4" in text


def test_a_clean_history_scrape_says_nothing_extra(tmp_path):
    """The control: the comment must mean something, so it cannot appear when
    every manifest was read."""
    run_dir = tmp_path / ".ci-runs"
    good = run_dir / "r0"
    good.mkdir(parents=True)
    (good / "manifest.json").write_text(json.dumps({"run_id": "r0", "gates": []}), encoding="utf-8")
    text = render(run_dir)
    assert "llocal_ci_run_runs_total 1" in text
    assert "could not be read" not in text


def test_the_cli_history_says_how_many_manifests_it_could_not_read(tmp_path, capsys):
    """The table's `runs` column is a count of readable runs. A reader who sees
    "3" needs to know a fourth exists and could not be counted."""
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs"
    good = run_dir / "r0"
    good.mkdir(parents=True)
    (good / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "r0",
                "started": "2026-01-01T00:00:00Z",
                "gates": [{"name": "a", "status": "PASS", "seconds": 1.0}],
            }
        ),
        encoding="utf-8",
    )
    bad = run_dir / "r1"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{ truncated", encoding="utf-8")

    assert main(["--config", str(config), "--history", "--run-dir", str(run_dir)]) == 0
    err = capsys.readouterr().err
    assert "r1" in err and "cannot be read" in err


def test_a_history_of_only_damaged_manifests_is_not_no_history(tmp_path, capsys):
    """An empty run directory genuinely has no runs; a directory of damaged
    manifests does not. Only one of those supports "no history yet"."""
    config = tmp_path / "ci.toml"
    config.write_text(
        'project = "d"\nschema_version = 12\n[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / ".ci-runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{ truncated", encoding="utf-8")

    code = main(["--config", str(config), "--history", "--run-dir", str(run_dir.parent)])
    out = capsys.readouterr()
    assert code == 3, "nothing could be read, so nothing was verified"
    assert "no readable history" in out.out
    assert "no history under" not in out.out
