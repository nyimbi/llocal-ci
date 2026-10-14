"""Store a gate's log by its content, so identical output is stored once.

A run keeps every gate's output forever — that is the point of the run-id
directory, and the recorded incident is a re-run destroying the evidence of the
failure it was run to inspect. The cost of keeping everything is that a 40-gate
suite run fifty times a day accumulates two thousand files, and almost all of
them are the same few: a passing gate that prints nothing, a `ruff check` that
prints `All checks passed!`, a suite whose output is identical on an unchanged
tree.

So the content is stored once, under a digest, and every log that has that
content is a hard link to it. The path a human reads does not change, the
manifest's reference does not change, and the disk holds one copy.

Three rules, each a way this goes wrong:

* **The path stays.** Content-addressing that rewrites the manifest to point at
  a blob path trades a human-readable log for a hash. The whole value of the log
  is that a failing gate's output is readable at the path the report printed.
* **A hard link, not a symlink.** A symlink into a store that a cleanup pass
  removes is a log that disappears; a hard link is the content, and it survives
  whatever happens to the store.
* **A failure to link is not a failure to log.** Across filesystems `os.link`
  raises, and the answer is to leave the file exactly where it is. A
  deduplication that can lose a log is worse than the disk it saves — and the
  log it would lose is the one from the run that failed.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

#: Where the single copies live, relative to the run directory. Under `.ci-runs`
#: rather than beside the logs, so it is covered by the same `*` ignore rule and
#: so a run directory copied elsewhere still resolves.
BLOB_DIR = "blobs"

#: A log smaller than this is not worth a link. The directory entry for a hard
#: link costs an inode and a name; linking a 20-byte log saves nothing and makes
#: the store harder to read. Not a correctness boundary — a performance one.
MIN_BYTES = 512


@dataclass(frozen=True)
class Tally:
    """What addressing did, so the saving is a measurement rather than a claim."""

    addressed: int = 0
    shared: int = 0
    unique: int = 0
    bytes_saved: int = 0
    skipped: int = 0

    def describe(self) -> str:
        if not self.addressed:
            return f"no log was content-addressed ({self.skipped} too small or unreadable)"
        return (
            f"{self.addressed} log(s) content-addressed: {self.unique} unique, "
            f"{self.shared} shared, {self.bytes_saved / 1024:.1f} KiB not stored twice"
        )


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _already_linked(path: Path, blob: Path) -> bool:
    """Whether `path` and `blob` are already the same inode.

    `os.path.samefile` rather than comparing digests: the question is whether
    this file *is* the stored content, which is a fact about the inode and not
    about the bytes. Two files with equal content that are not linked are two
    copies, and reporting them as one is a saving that did not happen.
    """
    try:
        return path.stat().st_ino == blob.stat().st_ino
    except OSError:
        return False


def address(logs: list[Path], run_dir: Path) -> Tally:
    """Replace each log with a hard link to its content's single copy.

    Idempotent: a log already linked to its blob is counted as shared and left
    alone, so running this twice does not move a file it has already addressed.
    """
    blobs = run_dir / BLOB_DIR
    addressed = shared = unique = saved = skipped = 0
    seen: dict[str, Path] = {}
    for log in logs:
        try:
            size = log.stat().st_size
        except OSError:
            skipped += 1  # a log that is already gone is not one to address
            continue
        if size < MIN_BYTES:
            # Deliberately not counted as addressed: the tally is a claim about
            # saving, and a link on a 20-byte file saves nothing.
            skipped += 1
            continue
        try:
            digest = _digest(log)
        except OSError:
            skipped += 1
            continue
        blob = seen.get(digest) or blobs / digest[:32]
        if blob in seen.values() or blob.exists():
            if _already_linked(log, blob):
                shared += 1
                addressed += 1
                continue
            shared += 1
            addressed += 1
            saved += size
            # `_link(source, target)`: the store holds the inode and this log
            # becomes a second name for it. Reversed, the call replaces the
            # *store* entry with a link to this log — so the store silently
            # holds the wrong content and the saving does not happen. Caught by
            # asserting on `st_ino` rather than on the content, which is equal
            # either way.
            _link(blob, log)
            continue
        blobs.mkdir(parents=True, exist_ok=True)
        # The first copy is moved into the store and linked back, so the store
        # holds the inode and the log path is a second name for it. Writing a
        # copy into the store and leaving the original would be two copies
        # again, which is the thing this module exists to avoid.
        try:
            os.replace(log, blob)
            _link(blob, log)
        except OSError:
            # Cross-device, a permission problem, a read-only run dir: put the
            # log back where it was and leave it alone. A deduplication that can
            # lose a log is worse than the disk it saves, and the log it would
            # lose is the failing one.
            if not log.exists() and blob.exists():
                shutil.copy2(blob, log)
            skipped += 1
            continue
        seen[digest] = blob
        unique += 1
        addressed += 1
    return Tally(addressed, shared, unique, saved, skipped)


def _link(source: Path, target: Path) -> None:
    """Hard-link `target` to `source`, replacing `target` if it exists."""
    if target.exists() or target.is_symlink():
        target.unlink()
    os.link(source, target)

