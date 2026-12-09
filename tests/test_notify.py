"""Notifications: making the long tiers usable unattended.

The `e2e`, `live` and `security` tiers are the ones worth having and the ones
nobody sits through. Four rules, each a way a notifier goes wrong, and each
pinned here: the target is a credential and lives in the environment, the
payload is redacted because a chat channel is a shared destination, a failed
notification is not a failed run, and nothing is sent unless asked.
"""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from llocal_ci.cli import main
from llocal_ci.config import ConfigError, load
from llocal_ci.notify import Payload, Target, dispatch, report, send, wanted

RECEIVED: list[dict] = []


class _Handler(BaseHTTPRequestHandler):
    """A real endpoint. A mocked `urlopen` would test the mock's shape, not the
    request the notifier actually builds — and the request is the whole
    contract with Slack, ntfy, and whatever else is on the other end."""

    def do_POST(self):  # noqa: N802 — BaseHTTPRequestHandler's spelling
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        RECEIVED.append(
            {
                "path": self.path,
                "headers": dict(self.headers),
                "body": body.decode("utf-8", "replace"),
            }
        )
        if self.path == "/fail":
            self.send_response(500)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def endpoint():
    RECEIVED.clear()
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = str(server.server_address[0]), int(server.server_address[1])
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


# ── the config refuses a committed credential ───────────────────────────────


def _config(tmp_path: Path, notify: str, gates: str = "") -> Path:
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 8\n'
        + (gates or '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n')
        + notify,
        encoding="utf-8",
    )
    return path


def test_a_url_in_the_config_is_refused_by_name(tmp_path):
    """A webhook URL *is* the credential — anyone holding it can post as the
    integration — so writing one into ci.toml commits a secret to the
    repository. `unknown key` does not explain that, so `url` gets its own
    sentence."""
    path = _config(
        tmp_path,
        '[[notify]]\nname = "chat"\nkind = "slack"\nurl = "https://hooks.example/T00/B00/secret"\n',
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "`url` is not accepted" in str(exc.value)
    assert "token_env" in str(exc.value)


def test_token_env_is_required(tmp_path):
    path = _config(tmp_path, '[[notify]]\nname = "chat"\nkind = "slack"\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "needs `token_env`" in str(exc.value)


def test_the_kind_and_event_lists_have_one_definition(tmp_path):
    """The config's validator reads `notify.KINDS` and `notify.EVENTS`, not a
    copy of them.

    `config.py` carried `NOTIFY_KINDS` and `NOTIFY_EVENTS` beside the real
    tuples, with no reader on either side — so the two agreed only until
    somebody added a kind, at which point the validator refused a kind the
    notifier supports (or accepted one it does not). Pinned by adding a kind to
    the module and asserting the validator follows, which is the direction that
    fails loudly rather than the one that fails open.
    """
    import llocal_ci.config as config_mod
    import llocal_ci.notify as notify_mod

    assert not hasattr(config_mod, "NOTIFY_KINDS")
    assert not hasattr(config_mod, "NOTIFY_EVENTS")
    path = _config(tmp_path, '[[notify]]\nname = "t"\nkind = "teams"\ntoken_env = "X"\n')
    original = notify_mod.KINDS
    try:
        notify_mod.KINDS = (*original, "teams")
        assert load(path).notify[0].kind == "teams"
    finally:
        notify_mod.KINDS = original
    with pytest.raises(ConfigError):
        load(path)


def test_an_unknown_kind_is_refused(tmp_path):
    """A misspelled kind posts a JSON document into a channel expecting plain
    text, which arrives as noise rather than as a notification."""
    path = _config(tmp_path, '[[notify]]\nname = "chat"\nkind = "slackk"\ntoken_env = "X"\n')
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown kind" in str(exc.value)


def test_an_unknown_event_is_refused(tmp_path):
    path = _config(
        tmp_path,
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "X"\nevents = "sometimes"\n',
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown events" in str(exc.value)


def test_a_duplicate_name_is_refused(tmp_path):
    path = _config(
        tmp_path,
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "X"\n'
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "Y"\n',
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "duplicate notify name" in str(exc.value)


def test_a_filter_naming_a_missing_gate_is_refused(tmp_path):
    """A filter naming a gate that does not exist matches nothing, so the
    notification would silently never fire."""
    path = _config(
        tmp_path, '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "X"\ngates = ["nope"]\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "not declared" in str(exc.value)


def test_an_unknown_notify_key_is_refused(tmp_path):
    path = _config(
        tmp_path, '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "X"\nchannels = ["#x"]\n'
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "unknown key" in str(exc.value)


def test_no_notify_section_means_no_targets(tmp_path):
    """Nothing is sent unless asked. A tool that posts to a channel unasked is a
    tool that gets muted, and a muted channel is no notification with more
    configuration."""
    project = load(_config(tmp_path, ""))
    assert project.notify == ()


def test_the_config_states_its_schema(tmp_path):
    """A config using `notify` on a build that predates it is refused by name
    rather than running with the announcement silently dropped."""
    path = tmp_path / "ci.toml"
    path.write_text(
        'project = "d"\nschema_version = 6\n'
        '[[gates]]\nname = "a"\nrun = "true"\ntier = "fast"\n'
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "X"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load(path)
    assert "notify" in str(exc.value)


# ── the request ─────────────────────────────────────────────────────────────


def test_a_webhook_receives_the_counts(endpoint, monkeypatch):
    monkeypatch.setenv("CI_HOOK", endpoint)
    target = Target(name="c", kind="webhook", token_env="CI_HOOK")
    payload = Payload("d", "r1", 1, 3, 2, 0, "abc123")
    outcome = send(target, payload)
    assert outcome.sent
    body = json.loads(RECEIVED[0]["body"])
    assert body["counts"] == {"passed": 3, "failed": 2, "skipped": 0}
    assert body["tree"] == "abc123" and body["exit_code"] == 1


def test_a_slack_target_posts_slack_json(endpoint, monkeypatch):
    """Slack takes `{"text": ...}`. A generic JSON document arrives as an
    unrendered blob, which is the notification that gets ignored."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    send(Target(name="c", kind="slack", token_env="CI_HOOK"), Payload("d", "r1", 1, 1, 1, 0, "t"))
    body = json.loads(RECEIVED[0]["body"])
    assert set(body) == {"text"}, "Slack renders `text`; anything else is a blob"
    assert "1 passed, 1 failed" in body["text"]


def test_an_ntfy_target_posts_raw_text_with_a_title(endpoint, monkeypatch):
    """ntfy takes the message as the body and the title as a header. A JSON
    document here is posted verbatim into the topic."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    send(Target(name="c", kind="ntfy", token_env="CI_HOOK"), Payload("d", "r1", 0, 5, 0, 0, "t"))
    assert RECEIVED[0]["headers"]["Content-Type"].startswith("text/plain")
    assert "5 passed" in RECEIVED[0]["body"]
    assert not RECEIVED[0]["body"].startswith("{")


def test_the_title_names_the_project_and_the_verdict(endpoint, monkeypatch):
    monkeypatch.setenv("CI_HOOK", endpoint)
    send(
        Target(name="c", kind="webhook", token_env="CI_HOOK"),
        Payload("myproject", "r1", 0, 7, 0, 0, "t"),
    )
    assert json.loads(RECEIVED[0]["body"])["title"] == "myproject: 7 passed"


def test_an_exit_three_run_does_not_push_a_zero_failed_title(endpoint, monkeypatch):
    """Exit **3** is "nothing failed, nothing verified", so `failed == 0`.

    The title branched on `failed`, and `wanted()` sends a `failure` target for
    any non-zero code — so the line that reaches a phone for an all-skipped or
    all-cached run read "0 failed". Prose had no word for "verified nothing"
    while the exit code did.
    """
    monkeypatch.setenv("CI_HOOK", endpoint)
    send(Target(name="c", kind="ntfy", token_env="CI_HOOK"), Payload("d", "r1", 3, 0, 0, 3, "t"))
    # The body lists every count and the exit code, which is accurate. The title
    # is the single line that stands alone, and it is the one that must not read
    # "0 failed" for a run that verified nothing.
    assert RECEIVED[0]["headers"]["Title"] == "d: nothing verified"
    assert Payload("d", "r1", 3, 0, 0, 3, "t").title() == "d: nothing verified"
    assert "failed" not in Payload("d", "r1", 3, 0, 0, 3, "t").title()


def test_an_unreadable_manifest_is_not_pushed_as_zero_failed(tmp_path):
    """The case where a notification matters most is the one it lied about.

    `payload_for` answered every count with a literal `0` for a manifest it could
    not read, so a failed run with a corrupt record — the failure notification
    people actually rely on — arrived titled "**0 failed**". A push that
    contradicts its own exit code is worse than no push, because the reader acts
    on the title.
    """
    from llocal_ci.notify import payload_for

    run = tmp_path / "r1"
    run.mkdir()
    (run / "manifest.json").write_text("{ truncated", encoding="utf-8")

    payload = payload_for(tmp_path, "r1", project="d", exit_code=1)
    assert payload.failed == 0 and not payload.recorded
    assert "0 failed" not in payload.title()
    assert "unreadable" in payload.title()
    assert "counts not recorded" in payload.text()

    # A manifest that parses to a non-object is the same absence, and was the
    # `AttributeError` this fallback was widened for.
    (run / "manifest.json").write_text("[1,2,3]", encoding="utf-8")
    assert not payload_for(tmp_path, "r1", project="d", exit_code=1).recorded


def test_a_readable_manifest_still_reports_its_counts(tmp_path):
    """The control: the placeholder must not swallow the real record."""
    from llocal_ci.notify import payload_for

    run = tmp_path / "r1"
    run.mkdir()
    (run / "manifest.json").write_text(
        json.dumps({"counts": {"passed": 3, "failed": 2, "skipped": 1}}),
        encoding="utf-8",
    )
    payload = payload_for(tmp_path, "r1", project="d", exit_code=1)
    assert payload.recorded
    assert payload.title() == "d: 2 failed"
    assert "3 passed, 2 failed, 1 skipped" in payload.text()


def test_the_url_is_read_from_the_environment_at_send_time(monkeypatch, endpoint):
    """The config names the variable, not the URL, so the value is resolved when
    the run happens — which is what lets the same config work on a laptop and on
    a runner with different secrets."""
    target = Target(name="c", kind="webhook", token_env="CI_HOOK")
    monkeypatch.delenv("CI_HOOK", raising=False)
    assert not send(target, Payload("d", "r1", 0, 1, 0, 0, "t")).sent
    monkeypatch.setenv("CI_HOOK", endpoint)
    assert send(target, Payload("d", "r1", 0, 1, 0, 0, "t")).sent


# ── a failed notification is not a failed run ───────────────────────────────


def test_an_unset_variable_is_reported_not_raised(monkeypatch):
    monkeypatch.delenv("CI_HOOK", raising=False)
    outcome = send(
        Target(name="c", kind="webhook", token_env="CI_HOOK"), Payload("d", "r1", 0, 1, 0, 0, "t")
    )
    assert not outcome.sent and "not set" in outcome.detail


def test_an_http_error_is_reported_not_raised(endpoint, monkeypatch):
    """A notifier that raises turns a webhook's outage into the run's failure."""
    monkeypatch.setenv("CI_HOOK", endpoint + "/fail")
    outcome = send(
        Target(name="c", kind="webhook", token_env="CI_HOOK"), Payload("d", "r1", 1, 0, 1, 0, "t")
    )
    assert not outcome.sent and "500" in outcome.detail


def test_an_unreachable_host_is_reported_not_raised(monkeypatch):
    monkeypatch.setenv("CI_HOOK", "http://127.0.0.1:1/nope")
    outcome = send(
        Target(name="c", kind="webhook", token_env="CI_HOOK"), Payload("d", "r1", 0, 1, 0, 0, "t")
    )
    assert not outcome.sent and outcome.detail


def test_the_report_says_the_verdict_is_unchanged(monkeypatch):
    monkeypatch.delenv("CI_HOOK", raising=False)
    outcomes = [
        send(
            Target(name="c", kind="webhook", token_env="CI_HOOK"),
            Payload("d", "r1", 0, 1, 0, 0, "t"),
        )
    ]
    assert "verdict is unchanged" in report(outcomes)


# ── what is sent, and when ──────────────────────────────────────────────────


def test_failure_is_the_default_and_a_green_run_sends_nothing():
    """A channel that receives every green run is a channel nobody reads, and
    then the failure is missed too."""
    target = Target(name="c", kind="webhook", token_env="X")
    assert not wanted(target, 0)
    assert wanted(target, 1)
    assert wanted(target, 3)


def test_always_covers_a_green_run():
    assert wanted(Target(name="c", kind="webhook", token_env="X", events="always"), 0)


def test_recovery_covers_only_a_green_run():
    target = Target(name="c", kind="webhook", token_env="X", events="recovery")
    assert wanted(target, 0) and not wanted(target, 1)


def test_nothing_is_dispatched_when_no_event_matches(tmp_path):
    run_dir = tmp_path / ".ci-runs"
    (run_dir / "r1").mkdir(parents=True)
    (run_dir / "r1" / "manifest.json").write_text(
        json.dumps({"gates": [], "counts": {}}), encoding="utf-8"
    )
    outcomes = dispatch(
        [Target(name="c", kind="webhook", token_env="X")],
        run_dir,
        "r1",
        project="d",
        exit_code=0,
    )
    assert outcomes == []
    assert "no notification was due" in report(outcomes)


def test_a_gates_filter_selects_which_output_is_included(tmp_path: Path, endpoint, monkeypatch):
    """The filter is a declaration, and a declaration that reads as applied and
    is not is the defect class this tool exists to catch."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    run_dir = tmp_path / ".ci-runs"
    (run_dir / "r1").mkdir(parents=True)
    (run_dir / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "tree": "t",
                "counts": {"passed": 0, "failed": 2, "skipped": 0},
                "gates": [
                    {"name": "keep", "status": "FAIL", "log": "keep.log"},
                    {"name": "drop", "status": "FAIL", "log": "drop.log"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "r1" / "keep.log").write_text("KEEP THIS\n", encoding="utf-8")
    (run_dir / "r1" / "drop.log").write_text("DROP THIS\n", encoding="utf-8")
    dispatch(
        [Target(name="c", kind="webhook", token_env="CI_HOOK", gates=("keep",))],
        run_dir,
        "r1",
        project="d",
        exit_code=1,
    )
    body = RECEIVED[0]["body"]
    assert "KEEP THIS" in body and "DROP THIS" not in body


# ── the payload is redacted ─────────────────────────────────────────────────


def test_a_credential_in_a_gate_log_is_masked(tmp_path: Path, endpoint, monkeypatch):
    """A notification lands in a chat channel — a shared destination, and the
    one with the widest audience this tool ever writes to. A failing suite
    prints its own config, which holds the DSN."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    run_dir = tmp_path / ".ci-runs"
    (run_dir / "r1").mkdir(parents=True)
    (run_dir / "r1" / "a.log").write_text(
        "DATABASE_URL=postgresql://u:hunter2@h/db\nboom\n", encoding="utf-8"
    )
    (run_dir / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "tree": "t",
                "counts": {"passed": 0, "failed": 1, "skipped": 0},
                "gates": [{"name": "a", "status": "FAIL", "log": "a.log"}],
            }
        ),
        encoding="utf-8",
    )
    dispatch(
        [Target(name="c", kind="webhook", token_env="CI_HOOK")],
        run_dir,
        "r1",
        project="d",
        exit_code=1,
    )
    assert "hunter2" not in RECEIVED[0]["body"]
    assert "u:***@h/db" in RECEIVED[0]["body"]


def test_the_excerpt_is_a_tail_not_the_whole_log(tmp_path: Path, endpoint, monkeypatch):
    monkeypatch.setenv("CI_HOOK", endpoint)
    run_dir = tmp_path / ".ci-runs"
    (run_dir / "r1").mkdir(parents=True)
    (run_dir / "r1" / "a.log").write_text(
        "".join(f"line {n}\n" for n in range(500)), encoding="utf-8"
    )
    (run_dir / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "tree": "t",
                "counts": {"passed": 0, "failed": 1, "skipped": 0},
                "gates": [{"name": "a", "status": "FAIL", "log": "a.log"}],
            }
        ),
        encoding="utf-8",
    )
    dispatch(
        [Target(name="c", kind="webhook", token_env="CI_HOOK")],
        run_dir,
        "r1",
        project="d",
        exit_code=1,
    )
    body = RECEIVED[0]["body"]
    assert "line 499" in body and "line 0\n" not in body


def test_a_missing_manifest_does_not_crash_the_payload(tmp_path: Path):
    from llocal_ci.notify import payload_for

    payload = payload_for(
        tmp_path / ".ci-runs",
        "nope",
        project="d",
        exit_code=1,
    )
    assert payload.failed == 0 and payload.tree == ""


# ── the CLI ─────────────────────────────────────────────────────────────────


def _repo(tmp_path: Path, notify: str, run: str = "true") -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    path = tmp_path / "ci.toml"
    path.write_text(
        f'project = "d"\nschema_version = 8\n'
        f'[[gates]]\nname = "a"\nrun = "{run}"\ntier = "fast"\n' + notify,
        encoding="utf-8",
    )
    return path


def test_the_cli_sends_only_when_asked(tmp_path, capsys, endpoint, monkeypatch):
    """`[[notify]]` declares where to send; `--notify` is the decision to send.
    A config section that posts by itself makes every run announce itself."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    config = _repo(
        tmp_path,
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "CI_HOOK"\nevents = "always"\n',
    )
    run_dir = tmp_path / ".ci-runs"
    assert main(["--config", str(config), "--trust", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert RECEIVED == [], "no --notify, so nothing is sent"
    assert (
        main(
            [
                "--config",
                str(config),
                "--run-dir",
                str(run_dir),
                "--notify",
            ]
        )
        == 0
    )
    assert len(RECEIVED) == 1
    assert "SENT" in capsys.readouterr().out


def test_a_failed_notification_does_not_change_the_exit_code(tmp_path, capsys, monkeypatch):
    """A run that verified the tree must not report 1 because a webhook was
    down, and an operator who learns notifications can flip an exit code learns
    to remove the notifications."""
    monkeypatch.setenv("CI_HOOK", "http://127.0.0.1:1/nope")
    config = _repo(
        tmp_path,
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "CI_HOOK"\nevents = "always"\n',
    )
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--notify",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "NOT SENT" in out
    assert "verdict is unchanged" in out


def test_a_failing_run_still_exits_one_with_notifications_on(
    tmp_path, capsys, endpoint, monkeypatch
):
    monkeypatch.setenv("CI_HOOK", endpoint)
    config = _repo(
        tmp_path, '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "CI_HOOK"\n', run="false"
    )
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--notify",
            ]
        )
        == 1
    )
    assert len(RECEIVED) == 1, "a failing run is what the default event is for"
    assert "FAIL a" in RECEIVED[0]["body"]


def test_the_notification_describes_the_recorded_run(tmp_path, capsys, endpoint, monkeypatch):
    """Built from the manifest, so the notification and the record can never
    describe different runs."""
    monkeypatch.setenv("CI_HOOK", endpoint)
    config = _repo(
        tmp_path,
        '[[notify]]\nname = "c"\nkind = "webhook"\ntoken_env = "CI_HOOK"\nevents = "always"\n',
    )
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--notify",
            ]
        )
        == 0
    )
    capsys.readouterr()
    body = json.loads(RECEIVED[0]["body"])
    run_id = sorted(p.name for p in run_dir.iterdir() if p.is_dir())[0]
    assert body["run_id"] == run_id


def test_an_outcome_with_no_targets_says_so(tmp_path, capsys):
    config = _repo(tmp_path, "")
    run_dir = tmp_path / ".ci-runs"
    assert (
        main(
            [
                "--config",
                str(config),
                "--trust",
                "--run-dir",
                str(run_dir),
                "--notify",
            ]
        )
        == 0
    )
    assert "RUN   a" in capsys.readouterr().out, "the run still happened"


def test_payload_includes_requested_artifacts(tmp_path):
    from llocal_ci.notify import payload_for

    run = tmp_path / "r1"
    run.mkdir()
    (run / "manifest.json").write_text(
        json.dumps({"counts": {"passed": 1, "failed": 0, "skipped": 0}, "tree": "t"}),
        encoding="utf-8",
    )
    payload = payload_for(
        tmp_path,
        "r1",
        project="d",
        exit_code=0,
        artifacts={"run_dir": "/tmp/r1", "report": "/tmp/r1.html"},
    )
    text = payload.text()
    assert "artifacts:" in text
    assert "run_dir: /tmp/r1" in text
    assert "report: /tmp/r1.html" in text
    body, _ = __import__("llocal_ci.notify", fromlist=["_body"])._body(
        Target(name="c", kind="webhook", token_env="X"), payload
    )
    data = json.loads(body)
    assert data["artifacts"]["run_dir"] == "/tmp/r1"


def test_dispatch_filters_artifacts_by_target_include(monkeypatch, tmp_path):
    from llocal_ci.notify import Outcome, dispatch

    run = tmp_path / "r1"
    run.mkdir()
    (run / "manifest.json").write_text(
        json.dumps({"counts": {"passed": 0, "failed": 1, "skipped": 0}, "tree": "t"}),
        encoding="utf-8",
    )
    seen = {}

    def fake_send(target, payload):
        seen[target.name] = payload.artifacts
        return Outcome(target.name, True, "ok")

    monkeypatch.setattr("llocal_ci.notify.send", fake_send)
    dispatch(
        [
            Target(name="a", kind="webhook", token_env="X", include=("run_dir",)),
            Target(name="b", kind="webhook", token_env="X", include=()),
        ],
        tmp_path,
        "r1",
        project="d",
        exit_code=1,
        artifacts={"run_dir": "/r", "report": "/r.html", "web": "http://x"},
    )
    assert seen["a"] == {"run_dir": "/r"}
    assert seen["b"] == {}
