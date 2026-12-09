"""`--only` names gates, and naming two of them must run two of them.

`--only` was a scalar argparse option (`default=None`, no `action="append"`),
so argparse applied its ordinary repeated-flag rule: the last occurrence wins
and the earlier ones vanish with no diagnostic. Observed:

    llocal-ci --only ruff-check --only frontend-lint
      -> one gate ran (frontend-lint)

Both gates were named by the operator and the tool ran half the request while
reporting a clean pass. That is the shape of every silent-drop defect in this
repository: the run says "1 passed" and nothing on screen distinguishes a
one-gate request from a two-gate request that lost one.

The flag now accumulates, and a single `--only` keeps the reading the help
text describes — "run one gate by name, whatever its tier".
"""

from __future__ import annotations

from pathlib import Path

import pytest

CONFIG = """\
project = "d"
schema_version = 5

[[gates]]
name = "a"
run = "true"
tier = "fast"

[[gates]]
name = "b"
run = "true"
tier = "fast"

[[gates]]
name = "c"
run = "true"
tier = "fast"
"""


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def _ran(run_dir: Path) -> set[str]:
    """The gates that actually executed, read off their own logs.

    Logs land at `<run_dir>/<run-id>/<gate>.log`, not at the top level.
    """
    return {p.stem for p in run_dir.rglob("*.log")}


def test_two_only_flags_run_both_gates(config: Path, tmp_path: Path):
    from llocal_ci.cli import main

    run_dir = tmp_path / "run"

    assert (
        main(["--config", str(config), "--only", "a", "--only", "b", "--run-dir", str(run_dir)])
        == 0
    )

    assert _ran(run_dir) == {"a", "b"}, "both named gates must run; the third must not"


def test_one_only_flag_still_runs_exactly_one(config: Path, tmp_path: Path):
    """The control: accumulating must not turn the ordinary case into a fan-out."""
    from llocal_ci.cli import main

    run_dir = tmp_path / "run"

    assert main(["--config", str(config), "--only", "a", "--run-dir", str(run_dir)]) == 0

    assert _ran(run_dir) == {"a"}


def test_only_still_overrides_the_tier(config: Path, tmp_path: Path):
    """The documented reading: `--tier fast --only c` runs c, not a, b and c."""
    from llocal_ci.cli import main

    run_dir = tmp_path / "run"

    assert (
        main(["--config", str(config), "--tier", "fast", "--only", "c", "--run-dir", str(run_dir)])
        == 0
    )

    assert _ran(run_dir) == {"c"}


def test_an_unknown_only_name_still_exits_two(config: Path, tmp_path: Path):
    """The accumulated form must keep the existing typo contract.

    `--only nope` answered `2` before this change (a command mistake, not a
    broken tree), and a second `--only` must not turn a typo into a pass.
    """
    from llocal_ci.cli import main

    run_dir = tmp_path / "run"

    assert (
        main(["--config", str(config), "--only", "a", "--only", "nope", "--run-dir", str(run_dir)])
        == 2
    )

    assert _ran(run_dir) == set(), "no gate runs when the selection is invalid"
