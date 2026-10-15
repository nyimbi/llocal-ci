"""Re-derive the facts a negative finding rests on, before trusting it again.

Some of the most useful evidence in a defect register is a *negative* finding:
a vendor page that returns 404, an endpoint that is not reachable, a redirect
that does not exist. Those findings are true when written and then rot in a
particular way — not by becoming false, but by their *status line* changing
while their substance holds. `curl -L` reports 200 the moment a 404 becomes a
redirect to a branded 404 page, so a re-checker running the command in the
finding concludes the opposite of what the finding says.

Nothing in a lint sees this, because each number is internally consistent with
its own line. What catches it is recording the fact in a form a machine can
re-derive, and re-deriving it on a schedule.

    [[gates]]
    name    = "vendor-pricing-404"
    run     = "curl -fsS -o /dev/null https://vendor.example/pricing/"
    expects = { kind = "status", url = "https://vendor.example/pricing/",
                code = 404, on = "2026-10-14" }

`--recheck` fetches every `expects` and reports three outcomes:

* **HOLDS** — the fact re-derived. Nothing to do.
* **MOVED** — the status differs. Reported with *both* dates and both codes,
  because the interesting question is which side rotted, and a bare mismatch
  cannot say.
* **UNREACHABLE** — the request did not complete. Deliberately not folded into
  MOVED: a network failure is evidence about the machine, not about the fact,
  and reporting it as a moved status is how an operator learns to ignore the
  report. It is also not folded into HOLDS, which is the same lie one level
  down — "we could not check" and "the check passed" are different sentences.

The recheck does not run the gate's command. It re-derives the *fact*, from the
URL and the code, using the standard library — so it works on a machine with no
`curl`, and the tool cannot be talked into a different answer by whatever the
gate's shell happens to do.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date

from .config import Gate

#: Seconds before a recheck gives up. A fact-check that can hang is one that
#: holds the whole report, and the report is the deliverable.
TIMEOUT = 10.0

HOLDS = "HOLDS"
MOVED = "MOVED"
UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class Finding:
    gate: str
    verdict: str
    url: str
    detail: str
    expected: int = 0
    observed: int = 0
    seen_on: str = ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse to follow a redirect, so the URL's own answer is the answer.

    `urllib` follows redirects by default, and following one is exactly the
    behaviour that turns a true 404 finding into a false 200: the recorded fact
    is that the URL answers 404, and a redirect to a branded 404 page answers
    302, which the default handler silently resolves to 200. That is the failure
    this whole module exists for, and it is the default behaviour of the
    standard library — so it is disabled here rather than assumed away.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None  # not a redirect to follow; the caller sees the real code


#: One opener, built once. A per-call opener would rebuild the handler chain for
#: every gate, and the chain is the only thing standing between a 302 and a
#: report that says 200.
_OPENER = urllib.request.build_opener(_NoRedirect)


def _fetch(url: str, timeout: float) -> tuple[int, str]:
    """`(status, "")` on a completed request, or `(0, reason)`.

    A redirect is *not* followed (see `_NoRedirect`). An HTTP error code is a
    completed exchange — the server answered — and a 404 reaching here is the
    expected outcome for most of these gates.
    """
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "llocal-ci"})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return int(response.status), ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), ""
    except Exception as exc:  # noqa: BLE001 — the reason is the report
        return 0, f"{type(exc).__name__}: {exc}"


def check(gate: Gate, *, timeout: float = TIMEOUT, today: date | None = None) -> Finding | None:
    """Re-derive one gate's expectation, or None when it declares none."""
    expects = gate.expects
    if not expects:
        return None
    kind = expects.get("kind")
    if kind != "status":
        # `config.load` refuses these, so reaching here means a Gate was built
        # by hand. Reported rather than skipped: an un-recheckable expectation
        # is one that reads as holding forever.
        return Finding(gate.name, UNREACHABLE, "", f"unsupported `expects.kind` {kind!r}")

    url = str(expects["url"])
    expected = int(expects["code"])  # type: ignore[arg-type]
    seen_on = str(expects["on"])
    observed, reason = _fetch(url, timeout)
    if observed == 0:
        return Finding(
            gate.name,
            UNREACHABLE,
            url,
            f"could not reach {url} ({reason}) — this is a fact about the machine, "
            "not about the finding",
            expected=expected,
            seen_on=seen_on,
        )
    if observed == expected:
        return Finding(
            gate.name,
            HOLDS,
            url,
            f"{url} still answers {observed}, as recorded on {seen_on}",
            expected=expected,
            observed=observed,
            seen_on=seen_on,
        )
    stamp = (today or date.today()).isoformat()
    return Finding(
        gate.name,
        MOVED,
        url,
        f"recorded {expected} on {seen_on}; {url} answers {observed} today ({stamp}). "
        "One of the two is wrong — and a status that changed to a redirect's target "
        "is the usual way a true finding reads as the opposite of what it says",
        expected=expected,
        observed=observed,
        seen_on=seen_on,
    )


def recheck(gates: tuple[Gate, ...], *, timeout: float = TIMEOUT) -> list[Finding]:
    """Re-derive every declared expectation, in declaration order."""
    found = [check(gate, timeout=timeout) for gate in gates]
    return [f for f in found if f is not None]


def report(findings: list[Finding], *, declared: int) -> str:
    """The recheck as prose, distinguishing "no expectation" from "all held"."""
    if not findings:
        return (
            f"no gate among the {declared} selected declares an `expects` table. "
            "Nothing was re-checked — which is not the same as everything holding."
        )
    lines = []
    for finding in findings:
        # The verdict word, not a glyph. This report gets grepped — by an
        # operator, by a wrapper script — and `????` is not a thing anyone can
        # search for. A status you cannot grep is a status that reaches nobody.
        lines.append(f"{finding.verdict:11} {finding.gate}: {finding.detail}")
    moved = [f for f in findings if f.verdict == MOVED]
    unknown = [f for f in findings if f.verdict == UNREACHABLE]
    lines.append("")
    if moved:
        lines.append(
            f"{len(moved)} of {len(findings)} re-checked fact(s) moved. Update the "
            "finding's status line and its date, or the finding is now asserting "
            "something false."
        )
    if unknown:
        lines.append(
            f"{len(unknown)} fact(s) could not be re-derived. Unverified is not the "
            "same as held; re-run where the host is reachable."
        )
    if not moved and not unknown:
        lines.append(f"all {len(findings)} re-checked fact(s) still hold.")
    return "\n".join(lines)
