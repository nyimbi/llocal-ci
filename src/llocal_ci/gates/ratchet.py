"""The quality ratchet: counts may not increase over a recorded baseline.

A project that cannot yet meet zero lint/type errors can still refuse to get
*worse*. The baseline is a JSON file of named counts; each check produces a
count; a check that rises above its baseline fails the gate.

The baseline is all-zeros in a clean project, which makes it a plain
zero-tolerance check. It is one-directional by construction — this gate only
reads the baseline and never rewrites it, so it cannot silently loosen.

Checks are declared in `ci.toml` under `[ratchet]`:

    [ratchet]
    baseline = "ci/quality_baseline.json"

    [[ratchet.checks]]
    name = "ruff_errors"
    run  = "ruff check --output-format json ."     # exit 0/1; JSON array on stdout
    count = "json-array"                            # count of a JSON array

    [[ratchet.checks]]
    name = "pyright_errors"
    run  = "pyright --outputjson libs/ services/"
    count = "pyright"                               # summary.errorCount

    [[ratchet.checks]]
    name = "format_files"
    run  = "ruff format --check ."
    count = "regex:^(\\d+) files? would be reformatted"   # first capture group

Three counters cover most tools: a JSON array's length, pyright's summary, and
a regex capture. A tool that fits none can be wrapped in a script that prints
the number, counted with `count = "stdout-int"`.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Check:
    name: str
    run: str
    count: str


def measure(check: Check, root: Path) -> int:
    """Run one check and return its count. Raises ValueError on a bad spec."""
    proc = subprocess.run(
        check.run,
        shell=True,
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    spec = check.count

    if spec == "json-array":
        text = proc.stdout.strip()
        if not text:
            return 0
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError(f"{check.name}: stdout is not a JSON array")
        return len(data)

    if spec == "pyright":
        text = proc.stdout.strip()
        if not text:
            return 0
        data = json.loads(text)
        return int(data.get("summary", {}).get("errorCount", 0))

    if spec == "stdout-int":
        text = proc.stdout.strip()
        return int(text) if text else 0

    if spec.startswith("regex:"):
        match = re.search(spec[len("regex:") :], output, re.MULTILINE)
        return int(match.group(1)) if match else 0

    raise ValueError(
        f"{check.name}: unknown count {spec!r}. Use json-array, pyright, "
        "stdout-int, or regex:<pattern>."
    )


def run(root: Path, baseline_path: Path, checks: list[Check]) -> int:
    """Compare every check's count to the baseline; fail on any increase."""
    if not baseline_path.is_file():
        print(f"ratchet baseline {baseline_path} is missing.")
        print("Create it with the current counts; the ratchet only ever reads it.")
        return 1
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    actual: dict[str, int] = {}
    for check in checks:
        actual[check.name] = measure(check, root)

    print(json.dumps({"baseline": baseline, "actual": actual}, indent=2, sort_keys=True))

    # A check with no baseline entry cannot be compared, and a count that is
    # never compared is never enforced — treat it as a failure, not a pass.
    unbaselined = sorted(set(actual) - set(baseline))
    if unbaselined:
        print(
            f"ratchet has no baseline for {unbaselined}. Add them to {baseline_path} "
            "or the check is not enforced.",
            file=__import__("sys").stderr,
        )
        return 1

    regressions = {
        name: {"baseline": baseline[name], "actual": actual[name]}
        for name in actual
        if actual[name] > baseline[name]
    }
    if regressions:
        print("quality ratchet failed: counts increased", file=__import__("sys").stderr)
        print(json.dumps(regressions, indent=2, sort_keys=True), file=__import__("sys").stderr)
        return 1
    return 0


def _from_config(root: Path) -> tuple[Path, list[Check]]:
    """Read the `[ratchet]` table from the project's ci.toml."""
    import tomllib

    raw = tomllib.loads((root / "ci.toml").read_text(encoding="utf-8"))
    table = raw.get("ratchet")
    if not isinstance(table, dict):
        raise ValueError("ci.toml has no [ratchet] table")
    baseline = root / table.get("baseline", "ci/quality_baseline.json")
    checks = [
        Check(name=c["name"], run=c["run"], count=c.get("count", "stdout-int"))
        for c in table.get("checks", [])
    ]
    if not checks:
        raise ValueError("[ratchet] declares no checks")
    return baseline, checks


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llocal-ci ratchet")
    parser.add_argument("--project-root", default=".")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    try:
        baseline, checks = _from_config(root)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ratchet config error: {exc}")
        return 2
    return run(root, baseline, checks)


if __name__ == "__main__":
    raise SystemExit(main())
