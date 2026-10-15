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
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Check:
    name: str
    run: str
    count: str
    #: Exit codes that mean "the tool ran and reported a count". Most linters
    #: exit 1 to mean "findings", so the default is `(0, 1)`. Any other code is
    #: a measurement failure — see `measure`.
    allow_exit: tuple[int, ...] = (0, 1)


#: The counters a check may name. Validated at load, so a typo fails the config
#: rather than the run.
COUNTERS = ("json-array", "pyright", "stdout-int")


class MeasurementError(ValueError):
    """A check that did not produce a count, with the reason stated."""


def measure(check: Check, root: Path) -> int:
    """Run one check and return its count.

    Raises `MeasurementError` when the check did not produce a number.

    **An exit code outside `allow_exit` is a measurement failure, not a count
    of zero.** A tool that is uninstalled, misnamed, missing its own config, or
    crashed exits non-zero with empty stdout. Reading that as `0` and comparing
    it against a baseline of, say, 3 reports an *improvement* — the ratchet
    loosens without any file being rewritten, which is exactly what this
    module's design claims cannot happen. The count is as load-bearing as the
    baseline, and only the baseline was protected.
    """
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

    if proc.returncode not in check.allow_exit:
        tail = output.strip().splitlines()[-5:]
        raise MeasurementError(
            f"{check.name}: {check.run!r} exited {proc.returncode}, which is not in "
            f"{list(check.allow_exit)}. A check that did not run measured nothing; "
            f"reading it as 0 would loosen the ratchet.\n" + "\n".join(tail)
        )

    if spec == "json-array":
        text = proc.stdout.strip()
        if not text:
            return 0
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise MeasurementError(f"{check.name}: stdout is not JSON: {exc}") from None
        if not isinstance(data, list):
            raise MeasurementError(f"{check.name}: stdout is not a JSON array")
        return len(data)

    if spec == "pyright":
        text = proc.stdout.strip()
        if not text:
            return 0
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise MeasurementError(f"{check.name}: stdout is not JSON: {exc}") from None
        # JSON that parses is not pyright's JSON. `[1,2,3]`, a string, or a
        # `summary` that is not an object each reached `.get` and raised
        # `AttributeError` out of `measure`, which `run` does not catch — so a
        # check whose tool printed something unexpected reported exit **1**,
        # "the tree is broken", for output that says nothing about the tree.
        # The other two counters already refuse this way; this one was the
        # counter that could crash instead of failing.
        if not isinstance(data, dict):
            raise MeasurementError(
                f"{check.name}: stdout is {type(data).__name__}, not a pyright object"
            )
        summary = data.get("summary", {})
        if not isinstance(summary, dict):
            raise MeasurementError(
                f"{check.name}: pyright summary is {type(summary).__name__}, not an object"
            )
        count = summary.get("errorCount", 0)
        if isinstance(count, bool) or not isinstance(count, int):
            raise MeasurementError(
                f"{check.name}: pyright errorCount is {count!r}, not an integer"
            )
        return count

    if spec == "stdout-int":
        text = proc.stdout.strip()
        if not text:
            return 0
        try:
            return int(text)
        except ValueError:
            raise MeasurementError(
                f"{check.name}: stdout {text[:80]!r} is not an integer"
            ) from None

    if spec.startswith("regex:"):
        pattern = spec[len("regex:") :]
        # The pattern is the operator's, and a bad one is a config error, not a
        # count. `re.search` raises `re.error` on an unbalanced group or a bad
        # escape, and `match.group(1)` raises `IndexError` when the pattern has
        # no group 1 — neither is a `MeasurementError`, so `run` let both out as
        # exit **1**. `int(...)` on a non-numeric capture is the third way. All
        # three mean "this check did not produce a count", which is the one
        # thing the counters are supposed to say.
        try:
            match = re.search(pattern, output, re.MULTILINE)
        except re.error as exc:
            raise MeasurementError(
                f"{check.name}: count regex {pattern!r} is not a valid pattern: {exc}"
            ) from None
        if not match:
            return 0
        try:
            return int(match.group(1))
        except IndexError:
            raise MeasurementError(
                f"{check.name}: count regex {pattern!r} has no capture group; "
                "the count must be group 1."
            ) from None
        except ValueError:
            raise MeasurementError(
                f"{check.name}: regex group 1 is {match.group(1)!r}, not an integer"
            ) from None

    raise MeasurementError(
        f"{check.name}: unknown count {spec!r}. Use json-array, pyright, "
        "stdout-int, or regex:<pattern>."
    )


def run(root: Path, baseline_path: Path, checks: list[Check]) -> int:
    """Compare every check's count to the baseline; fail on any increase."""
    if not baseline_path.is_file():
        print(f"ratchet baseline {baseline_path} is missing.")
        print("Create it with the current counts; the ratchet only ever reads it.")
        return 1
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ratchet baseline {baseline_path} is not valid JSON: {exc}")
        return 2
    if not isinstance(baseline, dict):
        print(f"ratchet baseline {baseline_path} must be an object of name -> count.")
        return 2

    actual: dict[str, int] = {}
    for check in checks:
        try:
            actual[check.name] = measure(check, root)
        except MeasurementError as exc:
            # A check that measured nothing is a failure of the gate, not a
            # count of zero. Exit 2 distinguishes "the measurement is broken"
            # from "the count rose" (1), so the operator knows whether to fix
            # the check or the code.
            print(f"ratchet measurement failed: {exc}", file=sys.stderr)
            return 2

    print(json.dumps({"baseline": baseline, "actual": actual}, indent=2, sort_keys=True))

    # A check with no baseline entry cannot be compared, and a count that is
    # never compared is never enforced — treat it as a failure, not a pass.
    unbaselined = sorted(set(actual) - set(baseline))
    if unbaselined:
        print(
            f"ratchet has no baseline for {unbaselined}. Add them to {baseline_path} "
            "or the check is not enforced.",
            file=sys.stderr,
        )
        return 1

    regressions = {
        name: {"baseline": baseline[name], "actual": actual[name]}
        for name in actual
        if actual[name] > baseline[name]
    }
    if regressions:
        print("quality ratchet failed: counts increased", file=sys.stderr)
        print(json.dumps(regressions, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    return 0


def _from_config(root: Path, config_path: Path | None = None) -> tuple[Path, list[Check]]:
    """Read the `[ratchet]` table from the project's config.

    `config_path` is the file the CLI actually loaded. Reading a literal
    `ci.toml` here while the registry came from `--config` elsewhere is the
    "two files that agree today are not one source of truth" defect: the gate
    validates parameters nobody declared, and the divergence is silent until
    the day the two files differ.
    """
    import tomllib

    path = config_path or (root / "ci.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    table = raw.get("ratchet")
    if not isinstance(table, dict):
        raise ValueError(f"{path} has no [ratchet] table")
    baseline = root / table.get("baseline", "ci/quality_baseline.json")
    checks = []
    for entry in table.get("checks", []):
        spec = entry.get("count", "stdout-int")
        base = spec.split(":", 1)[0] if ":" in spec else spec
        if base not in COUNTERS and base != "regex":
            raise ValueError(
                f"[ratchet] check {entry.get('name')!r}: unknown count {spec!r}. "
                f"Use {', '.join(COUNTERS)}, or regex:<pattern>."
            )
        allow = entry.get("allow_exit")
        checks.append(
            Check(
                name=entry["name"],
                run=entry["run"],
                count=spec,
                allow_exit=tuple(allow) if allow is not None else (0, 1),
            )
        )
    if not checks:
        raise ValueError("[ratchet] declares no checks")
    return baseline, checks


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llocal-ci ratchet")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--config", default=None, help="the ci.toml the CLI loaded")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    try:
        baseline, checks = _from_config(root, Path(args.config) if args.config else None)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ratchet config error: {exc}")
        return 2
    return run(root, baseline, checks)


if __name__ == "__main__":
    raise SystemExit(main())
