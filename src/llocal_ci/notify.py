"""Tell somebody a run finished, when the run is one they are not watching.

The long tiers — `e2e`, `live`, `security` — are the ones worth having and the
ones nobody sits through. A notification is what makes them usable unattended,
and without it the honest use of a ten-minute tier is not to run it.

Four rules, each a way a notifier goes wrong:

**A notification target is a credential.** A Slack webhook URL *is* the
credential — anyone holding it can post as the integration — so it is read from
the environment by name and never written into `ci.toml`. The config declares
`token_env = "SLACK_WEBHOOK"` and the tool reads that variable. A URL written
into a repository file is a credential committed to the repository, and the
first thing the config validator does with a `url` key is refuse it.

**The payload is redacted.** A gate's log is what makes a notification worth
sending, and a failing suite prints its own config — so the same `redact_log`
the terminal and the report use runs here. A notification lands in a chat
channel, which is a *shared* destination, and it is the destination with the
widest audience this tool ever writes to.

**A failed notification is not a failed run.** The run's verdict is about the
tree. `notify` reports its own failure on stderr and never changes the exit
code — a run that verified the tree must not report `1` because a webhook was
down, and an operator who learns that notifications can flip an exit code
learns to remove the notifications.

**Nothing is sent unless asked.** No config section, no request. A CI tool that
posts to a channel by default is a tool that gets muted, and a muted channel is
the same as no notification with more configuration.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .history import gate_rows
from .runner import Run, redact_log

#: Kinds, and the body shape each expects. Named rather than inferred from the
#: URL, because a URL that guesses wrong posts a JSON document into a channel
#: that expected plain text — which is a notification that arrives as noise.
KINDS = ("slack", "ntfy", "webhook")

#: Events a notifier may subscribe to. `failure` is the default because it is
#: the one that is actionable; a channel that receives every green run is a
#: channel nobody reads, and then the failure is missed too.
EVENTS = ("failure", "always", "recovery")

TIMEOUT = 10.0


@dataclass(frozen=True)
class Target:
    name: str
    kind: str
    #: The *name* of the environment variable holding the URL. Never the URL.
    token_env: str
    events: str = "failure"
    #: Which gates' output to include. Empty means every failing gate, capped.
    gates: tuple[str, ...] = ()
    #: Optional artifact refs to include (paths/URLs only; never secrets).
    include: tuple[str, ...] = ()

    def url(self) -> str:
        return os.environ.get(self.token_env, "").strip()


@dataclass(frozen=True)
class Outcome:
    target: str
    sent: bool
    detail: str = ""


@dataclass(frozen=True)
class Payload:
    project: str
    run_id: str
    exit_code: int
    passed: int
    failed: int
    skipped: int
    tree: str
    lines: list[str] = field(default_factory=list)
    #: Optional artifact references (run_dir/report/attest/web). Paths/URLs only.
    artifacts: dict[str, str] = field(default_factory=dict)
    #: Whether the manifest could be read at all. `False` means every count
    #: below is a placeholder zero rather than a measurement, which is the one
    #: thing the title and the body must not present as a result.
    recorded: bool = True

    def title(self) -> str:
        """The one line a phone shows, so it must not contradict the exit code.

        This branched on `failed`, and exit **3** — nothing failed, nothing
        verified — has `failed == 0`, so an all-skipped run pushed a
        notification reading "0 failed". `wanted()` sends a `failure` target
        for any non-zero code, so this is the line that actually arrives. Prose
        had no word for "verified nothing" while the exit code did; now the
        title branches on the code and says it.

        **Not "all-cached"**, which an earlier draft of this docstring named
        alongside it: a cache hit is exit `0`, so it takes the branch below and
        titles as "N passed" with N = 0. That reads oddly but it is not this
        branch's case, and listing it here is how the exit-3 docstring in
        `runner.py` came to name a case the code answers the other way.

        A manifest that could not be read is checked *first*. `payload_for`
        answered every count with a literal `0` for an unreadable record, so a
        failed run whose manifest was corrupt or missing — the case where the
        notification matters most — arrived titled "**0 failed**". A push that
        contradicts its own exit code is worse than no push.
        """
        if not self.recorded:
            return f"{self.project}: run {self.run_id} — counts unreadable"
        if self.exit_code == 0:
            return f"{self.project}: {self.passed} passed"
        if self.exit_code == Run.EXIT_NOTHING_VERIFIED:
            return f"{self.project}: nothing verified"
        return f"{self.project}: {self.failed} failed"

    def text(self) -> str:
        counts = (
            f"{self.passed} passed, {self.failed} failed, {self.skipped} skipped"
            if self.recorded
            else "counts not recorded: the manifest could not be read"
        )
        head = (
            f"{self.project} — run {self.run_id} — tree {self.tree}\n"
            f"{counts} (exit {self.exit_code})"
        )
        if self.artifacts:
            refs = "\n".join(f"{k}: {v}" for k, v in self.artifacts.items())
            head = f"{head}\nartifacts:\n{refs}"
        return "\n\n".join([head, *self.lines]) if self.lines else head


def _body(target: Target, payload: Payload) -> tuple[bytes, str]:
    """The request body and its content type, per kind."""
    text = payload.text()
    if target.kind == "slack":
        body: dict[str, object] = {"text": text}
        if payload.artifacts:
            body["artifacts"] = payload.artifacts
        return json.dumps(body).encode("utf-8"), "application/json"
    if target.kind == "ntfy":
        # ntfy takes the message as the raw body and the title as a header, so
        # a JSON document here would be posted verbatim into the topic.
        return text.encode("utf-8"), "text/plain; charset=utf-8"
    body = {
        "project": payload.project,
        "run_id": payload.run_id,
        "exit_code": payload.exit_code,
        "counts": {
            "passed": payload.passed,
            "failed": payload.failed,
            "skipped": payload.skipped,
        },
        "tree": payload.tree,
        "title": payload.title(),
        "text": text,
    }
    if payload.artifacts:
        body["artifacts"] = payload.artifacts
    return json.dumps(body).encode("utf-8"), "application/json"


def _headers(target: Target, content_type: str, payload: Payload) -> dict[str, str]:
    """Headers for the request, including ntfy's title.

    The title was the constant `"llocal-ci"`, so the one line that says whether
    the run passed — the line a phone shows first — never reached ntfy at all:
    every push was titled with the tool's name. The payload carries the verdict
    and ntfy has a header for it, so the two are now connected.
    """
    headers = {"Content-Type": content_type, "User-Agent": "llocal-ci"}
    if target.kind == "ntfy":
        headers["Title"] = payload.title()
    return headers


def send(target: Target, payload: Payload, *, timeout: float = TIMEOUT) -> Outcome:
    """POST the payload, and report what happened without raising.

    A notifier that raises turns a webhook's outage into the run's failure. The
    run's verdict is about the tree, and this is not.
    """
    url = target.url()
    if not url:
        return Outcome(
            target.name,
            False,
            f"${target.token_env} is not set, so there is nowhere to send",
        )
    body, content_type = _body(target, payload)
    request = urllib.request.Request(
        url,
        data=body,
        headers=_headers(target, content_type, payload),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            code = int(response.status)
    except urllib.error.HTTPError as exc:
        return Outcome(target.name, False, f"the endpoint answered {exc.code}")
    except Exception as exc:  # a notifier must not take the run down with it
        return Outcome(target.name, False, f"{type(exc).__name__}: {exc}")
    if not 200 <= code < 300:
        return Outcome(target.name, False, f"the endpoint answered {code}")
    return Outcome(target.name, True, f"sent ({code})")


def wanted(target: Target, exit_code: int) -> bool:
    """Whether this target's `events` covers this outcome."""
    if target.events == "always":
        return True
    if target.events == "failure":
        return exit_code != 0
    return exit_code == 0


def payload_for(
    run_dir: Path,
    run_id: str,
    *,
    project: str,
    exit_code: int,
    only: tuple[str, ...] = (),
    lines: int = 20,
    artifacts: dict[str, str] | None = None,
) -> Payload:
    """Build the payload from the recorded manifest.

    Read from the manifest rather than from a live `Run` for the same reason the
    report is: the notification is about a run that has finished, and building
    it from the record means the two can never describe different runs.
    """
    manifest = run_dir / run_id / "manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Payload(project, run_id, exit_code, 0, 0, 0, "", recorded=False)
    # A manifest that parses is not a manifest that is an object, and the
    # fallback above is for a file that could not be *read* — an unreadable
    # record, where "I have no counts" is honest. `[1,2,3]` is readable and
    # carries no counts either, but `data.get` on it raised `AttributeError`
    # out of `--notify` as a traceback, and a notification is the last thing
    # that should be able to take a finished run down. Treated as the same
    # absence: a payload with no counts, which the reader can see is empty.
    #
    # `recorded=False` is what makes that absence legible. The zeros alone read
    # as a measurement — "0 passed, 0 failed" — and the title's job is the one
    # line a phone shows, where "0 failed" beside exit 1 is a contradiction.
    if not isinstance(data, dict):
        return Payload(project, run_id, exit_code, 0, 0, 0, "", recorded=False)
    counts = data.get("counts", {})
    excerpts: list[str] = []
    for entry in gate_rows(data):
        if entry.get("status") != "FAIL":
            continue
        if only and entry.get("name") not in only:
            continue
        name = entry.get("name", "?")
        excerpt = _excerpt(run_dir, run_id, str(entry.get("log") or ""), lines)
        excerpts.append(f"FAIL {name}\n{excerpt}" if excerpt else f"FAIL {name}")
    return Payload(
        project=project,
        run_id=run_id,
        exit_code=exit_code,
        passed=int(counts.get("passed", 0)),
        failed=int(counts.get("failed", 0)),
        skipped=int(counts.get("skipped", 0)),
        tree=str(data.get("tree", "")),
        lines=excerpts,
        artifacts=dict(artifacts or {}),
    )


def _excerpt(run_dir: Path, run_id: str, log: str, lines: int) -> str:
    """The last few lines of a failing gate's log, redacted.

    Redacted because a notification lands in a chat channel — a shared
    destination, and the one with the widest audience this tool ever writes to.
    """
    if not log:
        return ""
    path = Path(log)
    if not path.is_absolute():
        path = run_dir / run_id / path
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            window: list[str] = []
            for line in handle:
                window.append(line)
                if len(window) > lines:
                    del window[0]
    except OSError:
        return ""
    return redact_log("".join(window)).rstrip()


def dispatch(
    targets: list[Target],
    run_dir: Path,
    run_id: str,
    *,
    project: str,
    exit_code: int,
    artifacts: dict[str, str] | None = None,
) -> list[Outcome]:
    """Send to every target whose `events` covers this outcome."""
    outcomes: list[Outcome] = []
    for target in targets:
        if not wanted(target, exit_code):
            continue
        selected = {k: v for k, v in (artifacts or {}).items() if k in target.include}
        payload = payload_for(
            run_dir,
            run_id,
            project=project,
            exit_code=exit_code,
            only=target.gates,
            artifacts=selected,
        )
        outcomes.append(send(target, payload))
    return outcomes


def report(outcomes: list[Outcome]) -> str:
    if not outcomes:
        return "no notification was due (no target subscribed to this outcome)"
    lines = [f"  {'SENT' if o.sent else 'NOT SENT'}  {o.target}: {o.detail}" for o in outcomes]
    if not any(o.sent for o in outcomes):
        lines.append(
            "  No notification was delivered. The run's verdict is unchanged — "
            "a webhook that is down is not a defect in the tree."
        )
    return "\n".join(lines)
