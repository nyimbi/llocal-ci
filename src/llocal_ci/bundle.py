"""`--bundle DIR`: one recorded run as a directory a reviewer can open offline.

A manifest is evidence, but evidence scattered across a run directory is
evidence only for the person who knows where it lives. A bundle copies the
manifest (with any embedded signature), every gate log, the observed traces and
the falsify ledger into one directory, adds a README that says what each file
is and how to check it, and a SHA256SUMS file so a recipient can tell that what
they received is what was sent.

What is deliberately not copied: the cache. It holds results keyed by inputs,
not the record of this run, and it is large. A bundle is the claim and its
supporting output, not the machine state that produced it.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

#: Files and directories under a run directory that are not evidence.
_NOT_EVIDENCE = frozenset({"cache"})

README = """# llocal-ci evidence bundle

This directory is one recorded run of `llocal-ci`, copied so it can be read
without the machine that produced it.

- `manifest.json` - the run: tree and commit, every gate's status, timings,
  reasons, and a `signature` block when the run was signed.
- `*.log` - each gate's own output, as recorded.
- other files - observed traces or the falsification ledger, when present.
- `SHA256SUMS` - one line per evidence file: `<sha256>  <path>`.

To check that nothing changed in transit:

    shasum -a 256 -c SHA256SUMS

To check a signature, if the manifest has one:

    llocal-ci --verify manifest.json --public-key <the signer's key>

A signature says the file is intact and came from that key. It does not say the
gates ran or that the tree was the one you meant; read the manifest for that.
"""


class BundleError(Exception):
    """A bundle that cannot be written, with the reason stated."""


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(run_dir: Path, run_id: str, dest: Path) -> dict:
    """Copy the recorded run into `dest`; return the document describing it.

    Refuses a non-empty destination rather than mixing two runs' evidence, and
    refuses a run that does not exist (through `export.load_run`, whose error
    names the run). The returned document is what `--json` prints.
    """
    from .export import load_run

    _manifest, resolved = load_run(run_dir, run_id)
    source = run_dir / resolved
    if dest.exists() and any(dest.iterdir()):
        raise BundleError(f"{dest} is not empty; bundle into a new directory")
    dest.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source)
        if rel.parts and rel.parts[0] in _NOT_EVIDENCE:
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        copied.append(rel.as_posix())
    if "manifest.json" not in copied:
        raise BundleError(f"the run {resolved!r} has no manifest to bundle")

    sums = "".join(f"{_digest(dest / rel)}  {rel}\n" for rel in copied)
    (dest / "SHA256SUMS").write_text(sums, encoding="utf-8")
    (dest / "README.md").write_text(README, encoding="utf-8")

    return {
        "kind": "bundle",
        "exit_code": 0,
        "run_id": resolved,
        "path": str(dest),
        "files": copied,
    }
