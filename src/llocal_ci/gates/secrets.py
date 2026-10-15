"""Prove the secrets scanner works, in both directions, then scan the tree.

A `.gitleaks.toml` that exists and prevents nothing is the common failure: the
default ruleset does not flag a password inside a connection URI, so a config
that only extends the defaults goes green while a live credential sits in a
tracked file. Running the scanner is not enough — the scanner must be shown to
*flag* a planted secret and to *pass* a legitimate fixture.

Both directions matter because a scanner that fails everything is as broken as
one that fails nothing, and both have shipped. The second direction is also
what keeps the first honest: the tempting fix for a false positive is to
allowlist the whole test tree, which makes the scanner useless again.

Canaries are declared in `ci.toml`:

    [secrets]
    config = ".gitleaks.toml"
    paths  = ["."]                       # directories to scan for real findings

    [[secrets.canaries]]
    name   = "production-database-password shape"
    body   = 'DATABASE_URL = "postgresql://user:Secret-2026@db.example.io:5432/app"'
    flag   = true                        # this one MUST be flagged

    [[secrets.canaries]]
    name   = "test fixture"
    body   = 'API_KEY = "sk_test_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"'
    flag   = false                       # this one must NOT be flagged

The binary is resolved from `GITLEAKS_BIN`, else `PATH`. A missing binary is a
failure with install instructions, never a skip: a secrets scan that did not
run has verified nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


class ScanError(RuntimeError):
    """gitleaks could not be run or produced no usable report."""


@dataclass(frozen=True)
class Canary:
    name: str
    body: str
    flag: bool


def _binary() -> str:
    explicit = os.environ.get("GITLEAKS_BIN")
    if explicit:
        # Checked for existence rather than trusted. Trusting it means the
        # failure surfaces as a `FileNotFoundError` from `subprocess.run` — an
        # `OSError` escaping past every `except ScanError`, so the operator gets
        # a Python traceback where the design promised a message. A gate whose
        # failure output is a traceback trains the operator to stop reading it.
        if not os.path.isfile(explicit) or not os.access(explicit, os.X_OK):
            raise ScanError(
                f"GITLEAKS_BIN={explicit} is not an executable file. Unset it to "
                "search PATH, or point it at the binary.\n"
                "  macOS:  brew install gitleaks\n"
                "  or:     https://github.com/gitleaks/gitleaks/releases"
            )
        return explicit
    found = shutil.which("gitleaks")
    if not found:
        raise ScanError(
            "gitleaks not found. Install it, or set GITLEAKS_BIN.\n"
            "  macOS:  brew install gitleaks\n"
            "  or:     https://github.com/gitleaks/gitleaks/releases"
        )
    return found


def scan(directory: Path, config: Path) -> set[str]:
    """The basenames of files gitleaks flagged under `directory`.

    Raises `ScanError` when gitleaks did not produce a report. The absence of a
    report is not evidence of a clean tree: gitleaks is asked for JSON at a
    path it chooses, and a run that failed to write one — an unreadable source,
    a bad config path, an internal error that still exits 0 or 1 — previously
    returned the empty set, which reads as "no findings". The whole design of
    this gate is that a scanner must be *shown* to work; treating a missing
    report as a pass is the same defect one layer down.
    """
    binary = _binary()
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        # An executable that exists but cannot be run — wrong architecture, a bad
        # interpreter line, a permission bit lost in a checkout — raises
        # `OSError` from `run` itself, before any exit code exists. Typed here so
        # it reaches the operator as the gate's own message rather than a
        # traceback that scrolls the real finding off the screen.
        try:
            proc = subprocess.run(
                [
                    binary,
                    "detect",
                    "--no-git",
                    "--source",
                    str(directory),
                    "--config",
                    str(config),
                    "--redact",
                    "--report-format",
                    "json",
                    "--report-path",
                    str(report),
                ],
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise ScanError(f"could not run {binary}: {exc}") from None
        # gitleaks exits 1 when it finds something; that is not an error here.
        if proc.returncode not in (0, 1):
            raise ScanError(
                f"gitleaks exited {proc.returncode}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
            )
        if not report.is_file():
            raise ScanError(
                f"gitleaks exited {proc.returncode} but wrote no report to {report}. "
                "A scan that produced no report verified nothing; treating it as zero "
                f"findings would report a clean tree.\n{proc.stdout[-1000:]}"
            )
        try:
            findings = json.loads(report.read_text() or "[]")
        except json.JSONDecodeError as exc:
            raise ScanError(f"gitleaks report is not JSON: {exc}") from None
    if not isinstance(findings, list):
        raise ScanError("gitleaks report is not a JSON array")
    # An array of findings is not an array of *readable* findings. `f["File"]`
    # was subscripted unguarded, so an entry that is not an object, has no
    # `File`, or names a non-string raised `TypeError`/`KeyError` out of
    # `scan`. Every caller catches `ScanError` and nothing else, so it escaped
    # to `main` — exit **1**, "a gate failed, the tree is broken". Worse for a
    # gate like this one, the tempting alternative is to skip the unreadable
    # entry, and a dropped finding is a secret reported clean. Refuse the whole
    # report instead: a scan whose output cannot be read verified nothing.
    flagged: set[str] = set()
    for index, finding in enumerate(findings):
        where = finding.get("File") if isinstance(finding, dict) else None
        if not isinstance(where, str) or not where:
            raise ScanError(
                f"gitleaks report entry {index} names no file "
                f"({finding!r:.120}). A finding that cannot be attributed to a "
                "file cannot be reported, and dropping it would call a secret clean."
            )
        flagged.add(Path(where).name)
    return flagged


#: Files excluded from the scanned tree because the gate itself requires them
#: to contain a secret-shaped string. `ci.toml` declares the canaries, and one
#: of them is a production-password shape *by design* — that is the whole point
#: of a positive canary — so scanning it flags the declaration and fails every
#: run, for every project that uses this gate. A gate that cannot pass is
#: indistinguishable from no gate, and the fix people reach for is to widen the
#: gitleaks allowlist, which is what makes the scanner useless. The declaration
#: file is excluded here instead, once, in the tool.
_DECLARATION_FILES = frozenset({"ci.toml"})


def _tracked_tree(root: Path) -> Path:
    """A staging directory holding the tracked files as they are on disk.

    Scanning the working tree with `--no-git` walks `node_modules`, `.venv` and
    every build output — 400 s and counting on a project this size, because
    gitleaks ignores `.gitignore` in that mode. The files that matter are the
    ones git tracks, and the content that matters is what is on disk *now*, so
    an uncommitted secret is caught. `git archive HEAD` would miss exactly that
    case; `git ls-files` plus a copy does not.

    A project without git raises, and the caller reports it rather than
    silently scanning the wrong set.
    """
    listing = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if listing.returncode != 0:
        raise ScanError("not a git repository; cannot determine the tracked files")

    staging = Path(tempfile.mkdtemp(prefix="llocal-ci-secrets-"))
    for raw in listing.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="surrogateescape")
        if Path(rel).name in _DECLARATION_FILES:
            continue
        source = root / rel
        if not source.is_file():  # a tracked file deleted in the working tree
            continue
        destination = staging / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(source, destination)
        except OSError:
            continue
    return staging


def run(root: Path, config_rel: str, canaries: list[Canary], paths: list[str]) -> int:
    """Canary the scanner, then scan the tracked tree. Non-zero on any failure."""
    config = root / config_rel
    if not config.is_file():
        print(f"ERROR: {config} is missing")
        return 2

    failures = 0

    # Direction 1 and 2: the canaries.
    for canary in canaries:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "sample.py").write_text(canary.body + "\n")
            try:
                got = "sample.py" in scan(directory, config)
            except ScanError as exc:
                # A scanner that could not run is a failure of this gate, not a
                # canary result. Report it as the gate's own structured error
                # rather than letting a traceback stand in for a message.
                print(f"ERROR: {exc}")
                return 2
        ok = got is canary.flag
        expected = "flagged" if canary.flag else "not flagged"
        actual = "flagged" if got else "not flagged"
        print(f"  {'PASS' if ok else 'FAIL'}  {canary.name}: expected {expected}, got {actual}")
        failures += not ok

    # Direction 3: the real tree. `paths` names subdirectories of the tracked
    # set to scan; "." means all of it.
    try:
        staging = _tracked_tree(root)
    except ScanError as exc:
        print(f"ERROR: {exc}")
        return 2
    try:
        for rel in paths:
            target = staging if rel in (".", "") else staging / rel
            try:
                flagged = scan(target, config)
            except ScanError as exc:
                print(f"ERROR: {exc}")
                return 2
            print(f"  {'PASS' if not flagged else 'FAIL'}  scan {rel}: {len(flagged)} finding(s)")
            if flagged:
                print(f"        {sorted(flagged)}")
            failures += bool(flagged)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    if failures:
        print(f"\n{failures} secrets check(s) FAILED")
        print(
            "If a canary that must be flagged was not, the custom rule in the config "
            "is missing or was narrowed. Do not fix a false positive by allowlisting "
            "the directory holding the fixture — that is what makes the scanner useless."
        )
        return 1

    print(f"\nall {len(canaries) + len(paths)} secrets checks passed")
    return 0


def _from_config(
    root: Path, config_path: Path | None = None
) -> tuple[str, list[Canary], list[str]]:
    """Read the `[secrets]` table from the project's config.

    `config_path` is the file the CLI loaded, so `--config` does not leave this
    gate reading a different file than the registry came from.
    """
    import tomllib

    path = config_path or (root / "ci.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    table = raw.get("secrets")
    if not isinstance(table, dict):
        raise ValueError(f"{path} has no [secrets] table")
    config = table.get("config", ".gitleaks.toml")
    paths = table.get("paths", ["."])
    canaries = [
        Canary(name=c["name"], body=c["body"], flag=bool(c["flag"]))
        for c in table.get("canaries", [])
    ]
    return config, canaries, list(paths)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llocal-ci secrets")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--config", default=None, help="the ci.toml the CLI loaded")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    try:
        config, canaries, paths = _from_config(root, Path(args.config) if args.config else None)
    except (OSError, ValueError, KeyError) as exc:
        print(f"secrets config error: {exc}")
        return 2
    return run(root, config, canaries, paths)


if __name__ == "__main__":
    raise SystemExit(main())
