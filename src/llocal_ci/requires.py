"""Require another repository's gate to have passed at a given commit.

A gate in this repository can depend on a fact another repository established:

    [[gates]]
    name = "integration"
    run  = "uv run pytest tests/integration"
    requires = [{ repo = "../situ-cloudevents", gate = "types", sha = "a1b2c3d" }]

The workspace this tool was built for is `~/src/pjs/*` — eighty-odd repositories
that depend on each other and are not a monorepo. The only cross-repo mechanism
today is running both by hand and remembering, and "remembering" is not a
mechanism: the second repository's gate is either run again or assumed, and an
assumption reads exactly like a pass in every report either one produces.

**The proof is the recorded run, and the pin is the commit.** A requirement
names a commit, and is satisfied only by a recorded run *at that commit* in
which the named gate has status PASS. The commit is required rather than
optional: an unpinned requirement — "gate X passed at some point" — is
satisfied by a manifest anybody can write, at a tree nobody can identify, and
a mechanism that accepts one is a mechanism that reports cross-repo
verification while performing none. Pinning means the config moves when the
other repository does, which is the honest cost of a contract with a specific
artifact rather than with a name.

The match is a prefix, at least seven hex characters, because an operator
writes `a1b2c3d` and the manifest records forty characters. Seven is the floor
Git itself picks when it needs one to be unambiguous; shorter prefixes match
several commits, and a requirement that matches several commits is a
requirement that does not name one.

**An unsigned manifest satisfies a requirement, and says so.** This is the
rule `sign` and `attest` already follow: refusing unsigned evidence outright
would make the feature unusable in the case it exists for — two repositories on
one machine, where neither operator has minted a key — and a mechanism nobody
can use verifies nothing. So the evidence is accepted, and the result records
that it was unsigned. An operator who needs provenance names it: `signer` is a
key fingerprint, and when it is present the manifest must carry a signature
from that key. The default is permissive and *labelled*; the strict version is
one field away.

**A requirement's failure is a FAIL, not a SKIP.** A `needs` skip is "this
machine cannot ask the question"; this is "the premise of the question is
false". The gate *can* run here, and running it would produce a verdict about a
tree whose precondition is unverified — evidence that looks like more than it
is, which is this tool's own defect class one repository over. A skip would
also be folded into "verified nothing" and could be excused; a FAIL cannot.

The check runs on every execution, before the cache is consulted, for the same
reason the DSN guard does: the cache key covers this tree, and the requirement
is a fact about another one. A cached PASS is a claim about a previous run, and
a run whose premise has since become false must not be able to report one.
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import sign
from .history import _manifests, gate_rows, stamp_of

#: The shortest commit prefix a requirement may pin. Four hex characters match
#: sixteen commits in a repository of a thousand; seven is where Git stops
#: calling a prefix ambiguous, and a requirement must name one commit.
MIN_SHA = 7

#: Keys a `requires` entry may carry. Checked against the entry's own keys, so
#: a misspelled `sha` is refused rather than leaving a requirement that matches
#: the newest run of anything.
REQUIRED_KEYS = frozenset({"repo", "gate", "sha", "signer", "max_age_days"})

#: The status that satisfies a requirement. Not `attest.EVIDENCE`, which is
#: {"PASS", "FAIL"} — both are claims about a tree, and a requirement needs a
#: gate that *passed*. A FAIL satisfying a requirement that reads as proof is
#: the subset defect: the predicate would be wider than the thing it tests.
SATISFIED = "PASS"

#: How many recorded commits a failure names before eliding. Enough to show the
#: drift, few enough to read.
_NAMED_COMMITS = 3


class RequirementError(Exception):
    """A `requires` entry that cannot be resolved, with the reason named."""


@dataclass(frozen=True)
class Requirement:
    """One `requires` entry: a gate in another repository, at a commit."""

    repo: str
    gate: str
    sha: str
    #: A key fingerprint the evidence must be signed by. Empty means unsigned
    #: evidence is accepted, and reported as unsigned.
    signer: str = ""
    #: Optional freshness bound (days). None means no age bound.
    max_age_days: int | None = None


@dataclass(frozen=True)
class Evidence:
    """What resolving one requirement found."""

    requirement: Requirement
    ok: bool
    detail: str
    #: The full commit the satisfying manifest recorded, when one matched.
    commit: str = ""
    #: Whether the manifest carried a signature that verified.
    signed: bool = False
    #: The manifest the evidence came from, for a reader who wants to look.
    path: str = ""

    def line(self) -> str:
        mark = "ok  " if self.ok else "MISS"
        req = self.requirement
        return f"  {mark} {req.repo}:{req.gate}@{req.sha} — {self.detail}"


def _short(commits: list[str]) -> str:
    shown = ", ".join(commits[:_NAMED_COMMITS])
    if len(commits) > _NAMED_COMMITS:
        shown += f", and {len(commits) - _NAMED_COMMITS} more"
    return shown or "none"


def _status_of(row: dict, gate: str) -> str | None:
    for entry in gate_rows(row):
        if entry.get("name") == gate:
            return str(entry.get("status") or "")
    return None


def _signature(row: dict, requirement: Requirement, path: Path) -> tuple[bool, str, str]:
    """Whether the manifest's signature satisfies the requirement.

    Returns `(ok, detail, signer)`. The detail is the refusal's wording when it
    does not, and is unused when it does; `signer` is the fingerprint of the key
    the *verified* signature belongs to, or `""` when there is none. The two are
    returned together because they are the same fact: a caller that recomputes
    the signer from somewhere else can disagree with the check that just ran.

    The document is re-read from `path` rather than verified from `row`, because
    `history._manifests` injects a `_path` key into every row it returns and
    `sign.canonical` covers every key but `signature`. A row therefore hashes to
    different bytes than the file it came from, and a signature checked against
    it fails *always* — which reads as tampering on a manifest nobody touched.
    Verifying the bytes on disk is also the honest thing: a signature is a claim
    about a file.
    """
    block = row.get(sign.SIG_FIELD)
    signed = isinstance(block, dict) and bool(block.get("value"))
    if not signed:
        if requirement.signer:
            return (
                False,
                (
                    f"the requirement names signer {requirement.signer} but {path} "
                    "carries no signature, so nothing ties it to that key"
                ),
                "",
            )
        return True, "", ""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"{path} is signed but cannot be re-read to check it: {exc}", ""
    try:
        verdict, detail = sign.verify(document, None)
    except sign.SignError as exc:
        # The `cryptography` extra is absent, so a signed manifest cannot be
        # checked. Refusing is the only honest answer: accepting it would report
        # provenance that was never verified, which is what `signer` exists to
        # prevent.
        return False, f"{path} is signed but the signature cannot be checked: {exc}", ""
    if verdict != sign.SIGNED:
        return False, f"{path} is signed but the signature does not verify: {detail}", ""
    # Read from `document` — the file that was just verified — never from `row`.
    # `row` is the *parsed* history row, and the two can disagree: a signature
    # block that verifies is one `verify` accepted, while `row` may carry a
    # different `fingerprint`, or none. Taking the provenance line from `row`
    # printed "signed by deadbeefdeadbeef" for a manifest whose verified
    # signature was elsewhere, which is a claim about the file that the check
    # just run does not support.
    block = document.get(sign.SIG_FIELD)
    found = str(block.get("fingerprint") or "") if isinstance(block, dict) else ""
    if requirement.signer and found != requirement.signer:
        return (
            False,
            (
                f"the requirement names signer {requirement.signer} but {path} was "
                f"signed by {found or 'an unnamed key'}"
            ),
            "",
        )
    return True, "", found


def resolve(requirement: Requirement, *, root: Path) -> Evidence:
    """Find the evidence a requirement asks for, or say what is missing."""
    base = (root / requirement.repo).resolve()
    run_dir = base / ".ci-runs"
    if not run_dir.is_dir():
        return Evidence(
            requirement,
            ok=False,
            detail=(
                f"no recorded runs in {requirement.repo} — {run_dir} is not a "
                "directory. Run its gates first, or fix the path."
            ),
        )
    rows = _manifests(run_dir)
    if not rows:
        return Evidence(requirement, ok=False, detail=f"{requirement.repo} has no recorded run")
    recorded = [str(r.get("commit") or "") for r in rows]
    pinned = [r for r in rows if str(r.get("commit") or "").startswith(requirement.sha)]
    if not pinned:
        # Named, not merely absent: the operator's next move depends on whether
        # the other repository is behind, ahead, or never recorded a commit at
        # all — and "no match" collapses all three into one unactionable line.
        unrecorded = sum(1 for c in recorded if not c)
        detail = (
            f"no run of {requirement.repo} at commit {requirement.sha}; it has "
            f"runs at {_short([c[:12] for c in recorded if c])}"
        )
        if unrecorded:
            detail += (
                f", and {unrecorded} run(s) recording no commit at all — those "
                "predate commit recording, so re-run them"
            )
        return Evidence(requirement, ok=False, detail=detail)
    # Newest first: the pin may match one commit, but several runs at that
    # commit are possible and the most recent is the one that speaks for it.
    pinned.sort(key=lambda r: (stamp_of(r), r["_path"]), reverse=True)
    seen: set[str] = set()
    for row in pinned:
        path = Path(str(row["_path"]))
        commit = str(row.get("commit") or "")
        status = _status_of(row, requirement.gate)
        if status is None:
            seen.add("absent")
            continue
        if status != SATISFIED:
            seen.add(status)
            continue
        ok, why, signer = _signature(row, requirement, path)
        if not ok:
            return Evidence(requirement, ok=False, detail=why, commit=commit, path=str(path))
        # The provenance line and `signed` both come from the verified
        # signature, never from the raw row. `Evidence.signed` was
        # `bool(fingerprint)` computed off `row`'s block, so a manifest carrying
        # `{"fingerprint": "deadbeef…", "value": ""}` — a block `sign.verify`
        # reads as UNSIGNED, because it has no signature value — was reported
        # `signed: True, "signed by deadbeefdeadbeef"`. The requirement check
        # said unsigned and the provenance line said signed, about one file, in
        # one record.
        # The producer's own expiry is a hard bound, checked before age: a
        # manifest that says when its claims stop being usable is not argued
        # with by a clock comparison.
        expires = row.get("expires")
        if isinstance(expires, str) and expires:
            from datetime import date

            try:
                expired = date.fromisoformat(expires) < date.today()
            except ValueError:
                return Evidence(
                    requirement,
                    ok=False,
                    detail=(
                        f"{requirement.gate} passed at {commit[:12]} but its manifest records "
                        f"an unreadable expiry {expires!r}; cannot prove the evidence is usable"
                    ),
                    commit=commit,
                    path=str(path),
                )
            if expired:
                return Evidence(
                    requirement,
                    ok=False,
                    detail=(
                        f"evidence expired on {expires} (declared by the manifest) for "
                        f"{requirement.gate} at {commit[:12]}"
                    ),
                    commit=commit,
                    path=str(path),
                )
        # Freshness bound: stale/missing-stamp evidence is a FAIL (no override).
        if requirement.max_age_days is not None:
            stamp = stamp_of(row)
            if not stamp:
                return Evidence(
                    requirement,
                    ok=False,
                    detail=(
                        f"{requirement.gate} passed at {commit[:12]} but the evidence "
                        "has no recorded timestamp; cannot prove freshness"
                    ),
                    commit=commit,
                    path=str(path),
                )
            try:
                ts = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                # A stamp with no offset is read as UTC, not as local time: our
                # manifests write UTC, and assuming the machine's zone would
                # make the same evidence look hours older or newer depending on
                # where it is read.
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
            except ValueError:
                return Evidence(
                    requirement,
                    ok=False,
                    detail=(
                        f"{requirement.gate} passed at {commit[:12]} but its timestamp "
                        f"{stamp!r} is unreadable; cannot prove freshness"
                    ),
                    commit=commit,
                    path=str(path),
                )
            age = (datetime.now(UTC) - ts.astimezone(UTC)).total_seconds() / 86400
            if age > requirement.max_age_days:
                return Evidence(
                    requirement,
                    ok=False,
                    detail=(
                        f"evidence is stale ({age:.1f} days old, max {requirement.max_age_days}) "
                        f"for {requirement.gate} at {commit[:12]}"
                    ),
                    commit=commit,
                    path=str(path),
                )
        detail = f"{requirement.gate} passed at {commit[:12]}"
        detail += f", signed by {signer}" if signer else ", unsigned"
        return Evidence(
            requirement,
            ok=True,
            detail=detail,
            commit=commit,
            signed=bool(signer),
            path=str(path),
        )
    if seen == {"absent"}:
        return Evidence(
            requirement,
            ok=False,
            detail=(
                f"{requirement.repo} at {requirement.sha} records no gate named "
                f"{requirement.gate!r}. The requirement names a gate that repository "
                "does not declare."
            ),
        )
    named = ", ".join(sorted(seen))
    return Evidence(
        requirement,
        ok=False,
        detail=(
            f"{requirement.repo} at {requirement.sha}: gate {requirement.gate!r} is "
            f"{named}, not {SATISFIED}. A requirement is satisfied by a pass, not by "
            "a run."
        ),
    )


def check(requirements: tuple[Requirement, ...], *, root: Path | None) -> list[Evidence]:
    """Resolve every requirement. An empty tuple resolves to nothing."""
    if root is None:
        # A project loaded without a source directory has no root to resolve a
        # relative repository against, and a requirement silently treated as
        # satisfied is the failure this module exists to prevent.
        return [
            Evidence(
                r,
                ok=False,
                detail=(
                    "cannot resolve a repository path: this project has no source "
                    "directory, so there is no root for the path to be relative to"
                ),
            )
            for r in requirements
        ]
    return [resolve(r, root=root) for r in requirements]


def unmet(evidence: list[Evidence]) -> list[Evidence]:
    """The requirements that are not satisfied."""
    return [e for e in evidence if not e.ok]


def report(evidence: list[Evidence]) -> str:
    """A block for `--list --verbose`, or the empty string when there are none."""
    if not evidence:
        return ""
    return "\n".join(["  requires"] + [e.line() for e in evidence])


def as_dict(evidence: list[Evidence]) -> list[dict]:
    """The evidence as a document, for `--json` and for a manifest."""
    return [
        {
            **dataclasses.asdict(e.requirement),
            "ok": e.ok,
            "detail": e.detail,
            "commit": e.commit,
            "signed": e.signed,
            "path": e.path,
        }
        for e in evidence
    ]
