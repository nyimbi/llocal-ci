"""Enforce what a gate declares it must not reach.

`needs` is a *skip condition*: a gate declaring `network` is skipped when the
probe fails. That is a statement about this machine, not a boundary on the gate.
The recorded failure is a control that exists and is not applied — a sensitivity
gate correct at 19 call sites while 8 others posted to the same external model
over raw `httpx` — and `needs` was that shape: it decided whether a gate ran,
never what it could reach.

So enforcement is a separate declaration, `denies`, and it is the opposite
polarity from `needs` on purpose. Confining a gate that *requires* the network
would guarantee it fails; what is worth stating is that a lint gate must not
have one, because then it cannot exfiltrate the source it just read.

**Not a default.** Denying the network to every gate that does not ask for it
would break the ones that legitimately fetch — `uv sync` on a cold cache,
`npm ci`, `docker pull` — and the pressure that creates is an opt-out added to
every such gate until the control means nothing. An explicit declaration on the
gates where it is true is worth more than a default everyone routes around.

Enforcement is per-platform and honest about its absence:

* macOS — `sandbox-exec`, the kernel's own profile mechanism. Denying
  `network*` in a profile is enforced by the kernel, not by a wrapper that can
  be unset.
* Linux — `bwrap` (bubblewrap) when present.
* Neither present, or a `needs` no profile can express (`docker` is a
  capability, not a reachable resource) — the gate runs *unconfined*, and the
  run says so.

That last point is the whole design. A sandbox that silently does not apply is
worse than no sandbox: it converts "this gate was confined" into an assumption
nobody checked. So `plan()` returns the profile or the reason there is none, and
the reason is printed next to the gate.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .config import DENIES, Gate, Project

#: Declarations this module can enforce. Imported from `config` rather than
#: restated: two lists that agree today are not one source of truth, and the
#: copy that goes stale is the one nothing reads — `gate.py` existed twice in
#: one tree and the deployed copy was not the one the checker read. `config`
#: owns the vocabulary because it is what refuses an unknown declaration at
#: load, so this module reads it rather than defining a second one.
ENFORCEABLE = frozenset(DENIES)

#: Directories a scratch copy of the project never needs, and that make the copy
#: unaffordable when they are large.
#:
#: **`target` is the one that bites.** Falsification, mutation testing and
#: attribution each copy the whole project tree, and the original lists named
#: `.git`, `.venv`, `node_modules`, `.ci-runs` and `__pycache__` — everything a
#: build *environment* is, and nothing a build *product* is. A Rust workspace's
#: `target/` is routinely tens of gigabytes, so `--falsify` on any Rust gate
#: copied the entire build output before running a gate that takes a second, and
#: the symptom is a hang with no output rather than an error: the tool was
#: working correctly on a tree that was simply too big to copy.
#:
#: The tool's own control-run message already said "the scratch worktree has no
#: `.git`, no virtualenv and no build output" — that was the intent, and `target`
#: was missing from the list that implements it. `.pytest_cache`, `.mypy_cache`
#: and `.ruff_cache` are here for the same reason as `__pycache__`: a stale cache
#: in the copy can make a gate pass for a reason the source tree does not share.
#:
#: One list, imported by every copier. The three sites previously spelled their
#: own, and two of them disagreed.
SCRATCH_EXCLUDES = (
    ".git",
    ".venv",
    "node_modules",
    ".ci-runs",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "target",
    "dist",
    "build",
    ".next",
    ".turbo",
    ".gradle",
    ".cargo-target",
)


def copy_ignore(
    project: Project | None = None, *extra: str
) -> Callable[[str, list[str]], Iterable[str]]:
    """The `ignore` callable every scratch copy passes to `shutil.copytree`.

    One function rather than `ignore_patterns(*SCRATCH_EXCLUDES)` spelled at
    each site, because a project's own `copy_excludes` has to reach all three
    and the previous version of this constant exists precisely because "the
    three sites previously spelled their own, and two of them disagreed".

    Returned as the `copytree` callable itself: the three call sites pass it
    straight through, and a `object` annotation would only push the cast into
    each of them.

    A `None` project keeps the built-in list, so a caller that has no config —
    a test, a probe — behaves exactly as before.

    `*extra` is for a copier with its own names beyond the shared list. It
    exists because `attribute.py` carries `venv` (no dot) that
    `SCRATCH_EXCLUDES` does not, and folding that site onto this function
    without it would have silently stopped excluding a virtualenv.
    """
    declared = project.copy_excludes if project is not None else ()
    # A name in both lists is not an error; `ignore_patterns` takes a set, and
    # a project repeating `.next` is a reader being explicit, not a conflict.
    return shutil.ignore_patterns(*SCRATCH_EXCLUDES, *declared, *extra)


#: The whole macOS profile, deny-by-default. `allow default` then `deny
#: network*` is the narrower change: a gate must still read its own tree, run
#: its own interpreter, and write its temp files, and a profile that denied
#: file writes would fail every suite for a reason unrelated to the network.
_MACOS_PROFILE = "(version 1)\n(allow default)\n(deny network*)\n"


def _platform() -> str:
    """`sys.platform`, widened to `str`.

    Pyright narrows `sys.platform` to the literal for the platform it is
    checking on, which makes the other platform's branch statically dead and
    the final fallback unreachable — a Linux path that type-checks as
    nonexistent. The widening keeps every branch live to the checker.
    """
    return str(sys.platform)


@dataclass(frozen=True)
class Plan:
    """How a gate will be confined, or why it will not be."""

    command: str
    confined: bool
    reason: str = ""


def _bwrap(command: str, cwd: Path | None) -> str | None:
    """The bwrap invocation, or None when bwrap is absent.

    `--unshare-net` is the boundary. `--dev-bind / /` keeps the filesystem
    visible: this is a network sandbox, and pretending otherwise would break
    every gate that needs to read its own tree.
    """
    if shutil.which("bwrap") is None:
        return None
    # `cwd` is a path from the operator's tree and may contain spaces or shell
    # metacharacters; it is quoted like the command rather than interpolated raw.
    where = f"--chdir {_quote(str(cwd))} " if cwd else ""
    return f"bwrap --dev-bind / / --unshare-net {where}-- sh -c {_quote(command)}"


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _linux_available() -> list[str]:
    found = []
    for tool in ("unshare", "systemd-run"):
        if shutil.which(tool) is not None:
            found.append(tool)
    return found


def plan(gate: Gate, cwd: Path | None) -> Plan:
    """The command to run for `gate`, confined as far as this platform allows.

    The order of the checks is the order of the claims: nothing declared means
    nothing to confine; a `denies` outside `ENFORCEABLE` is unconfined and says
    which one; then the platform, then the tool.
    """
    wanted = [need for need in gate.denies if need in ENFORCEABLE]
    if not wanted:
        return Plan(gate.run, False, "")
    if len(wanted) != len(gate.denies):
        unenforced = sorted(set(gate.denies) - ENFORCEABLE)
        return Plan(
            gate.run,
            False,
            f"UNENFORCED: {', '.join(unenforced)} is not a reachable resource this "
            "runner can restrict",
        )
    if _platform() == "darwin":
        if shutil.which("sandbox-exec") is None:
            return Plan(gate.run, False, "unconfined: sandbox-exec not found")
        profile = _quote(_MACOS_PROFILE)
        return Plan(
            f"sandbox-exec -p {profile} /bin/sh -c {_quote(gate.run)}",
            True,
            "confined: sandbox-exec profile",
        )
    if _platform().startswith("linux"):
        wrapped = _bwrap(gate.run, cwd)
        if wrapped is not None:
            return Plan(wrapped, True, "confined: bwrap --unshare-net")
        avail = _linux_available()
        note = f"; available but not used: {', '.join(avail)}" if avail else ""
        return Plan(
            gate.run,
            False,
            f"unconfined: bwrap not found (apt install bubblewrap){note}",
        )
    return Plan(gate.run, False, f"unconfined: no sandbox mechanism for {_platform()}")
