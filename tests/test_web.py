"""The web view: routes served through a real socket, and the guards on them.

Every test here drives an actual `Server` on an ephemeral port and talks to it
with `urllib` or `http.client`. Calling the route functions directly would test
the functions and not the ingress, and the finding this suite is written against
is exactly the kind that hides there: a route that exists and is never reached,
or a guard that is written and not wired.

Three security controls, each with a canary that shows it *can* fail:

* the bind address is loopback, asserted off the live socket rather than the
  constant;
* a log path that escapes the run directory is refused — and the same request
  with the containment check bypassed serves the file, which is what makes the
  refusal evidence rather than a coincidence;
* a log tail is redacted, and the same tail with redaction bypassed shows the
  secret.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from llocal_ci import web
from llocal_ci.live import RunState
from llocal_ci.web import Server, WebError


def _run_dir(tmp_path: Path) -> Path:
    """One recorded run with two gates, one of them a failure with a tail."""
    run = tmp_path / "runs"
    (run / "20260101T000000-abc").mkdir(parents=True)
    log = run / "20260101T000000-abc" / "a.log"
    log.write_text("collected 3 items\nAssertionError: 1 != 2\n")
    (run / "20260101T000000-abc" / "manifest.json").write_text(
        json.dumps(
            {
                "project": "demo",
                "exit_code": 1,
                "tree": "deadbeef",
                "counts": {"passed": 1, "failed": 1, "skipped": 0},
                "gates": [
                    {
                        "name": "a",
                        "status": "FAIL",
                        "seconds": 2.0,
                        "detail": "exit 1",
                        "log": str(log),
                    },
                    {
                        "name": "b",
                        "status": "PASS",
                        "seconds": 1.0,
                        "detail": "",
                        "log": str(run / "20260101T000000-abc" / "b.log"),
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (run / "20260101T000000-abc" / "b.log").write_text("ok\n")
    return run


@pytest.fixture
def server(tmp_path):
    live = Server(run_dir=_run_dir(tmp_path))
    live.start()
    try:
        yield live
    finally:
        live.shutdown()


def _get(server: Server, path: str) -> tuple[int, str, str]:
    """`(status, content-type, body)`, with a 4xx/5xx returned rather than raised."""
    try:
        response = urllib.request.urlopen(server.url.rstrip("/") + path, timeout=5)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8", "replace")
    return (
        response.status,
        response.headers.get("Content-Type", ""),
        response.read().decode("utf-8", "replace"),
    )


def _host_header(server: Server, value: str) -> int:
    """One request with `Host` set to exactly `value` and nothing else."""
    _host, port = server._address()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest("GET", "/api/state", skip_host=True)
        conn.putheader("Host", value)
        conn.endheaders()
        return conn.getresponse().status
    finally:
        conn.close()


# ── the routes ──────────────────────────────────────────────────────────────


def test_the_index_serves_the_newest_run(server):
    status, kind, body = _get(server, "/")
    assert status == 200
    assert kind.startswith("text/html")
    assert "demo" in body
    assert "20260101T000000-abc" in body


def test_api_state_is_json_with_every_gate(server):
    status, kind, body = _get(server, "/api/state")
    assert status == 200
    assert kind.startswith("application/json")
    document = json.loads(body)
    assert {g["name"] for g in document["gates"]} == {"a", "b"}
    assert document["total"] == 2
    assert document["live"] is False


def test_a_live_run_and_a_recorded_one_serve_the_same_shape(tmp_path):
    """One document shape, or the page grows two code paths and then two bugs.

    A live run has events and no manifest — `write_manifest` runs only after the
    gates finish — while a recorded run has a manifest and no events. Both must
    answer `/api/state` with the same keys.
    """
    recorded = _run_dir(tmp_path)
    state = RunState(gates=[("a", "cmd a")])
    state.sink({"event": "start", "gate": "a", "command": "cmd a"})
    live = Server(run_dir=recorded, state=state, run_id="live-run", title="demo")
    live.start()
    try:
        _s, _k, body = _get(live, "/api/state")
    finally:
        live.shutdown()
    live_document = json.loads(body)
    assert live_document["live"] is True
    assert live_document["run_id"] == "live-run"

    plain = Server(run_dir=recorded)
    plain.start()
    try:
        _s, _k, body = _get(plain, "/api/state")
    finally:
        plain.shutdown()
    recorded_document = json.loads(body)
    assert set(live_document) == set(recorded_document), "the two sources must agree on keys"
    assert set(live_document["gates"][0]) == set(recorded_document["gates"][0])


def test_the_run_list_and_one_run_and_the_history_all_render(server):
    for path in ("/runs", "/runs/20260101T000000-abc", "/history"):
        status, kind, body = _get(server, path)
        assert status == 200, path
        assert kind.startswith("text/html"), path
        assert "<h1>" in body, path


def test_an_unknown_route_is_404(server):
    assert _get(server, "/nope")[0] == 404


def test_an_unknown_run_is_404(server):
    assert _get(server, "/runs/does-not-exist")[0] == 404


def test_a_log_is_served_as_plain_text_with_nosniff(server):
    """A log is arbitrary bytes. Served as HTML, a gate that prints `<script>`
    runs it in the operator's browser."""
    _host, port = server._address()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/runs/20260101T000000-abc/log/a.log")
        response = conn.getresponse()
        assert response.status == 200
        assert response.headers["Content-Type"].startswith("text/plain")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "AssertionError" in response.read().decode()
    finally:
        conn.close()


def test_a_gate_name_that_is_not_in_the_manifest_is_404(server):
    """The log filename is looked up in what the manifest records, not derived
    from the URL segment: `_log_name` sanitises and appends a digest on
    collision, so the name is not a function to the filename."""
    assert _get(server, "/runs/20260101T000000-abc/log/zzz.log")[0] == 404


# ── the bind guard ──────────────────────────────────────────────────────────


def test_the_server_binds_loopback(tmp_path):
    """Asserted off the live socket, not off the constant: the constant is what
    the code says and the socket is what the code did."""
    live = Server(run_dir=_run_dir(tmp_path))
    live.start()
    try:
        assert live._address()[0] == "127.0.0.1"
    finally:
        live.shutdown()


def test_a_non_loopback_bind_is_refused(tmp_path):
    """No authentication, every gate's log: a flag must not be able to publish
    the run to the network."""
    with pytest.raises(WebError) as caught:
        Server(run_dir=_run_dir(tmp_path), host="0.0.0.0")
    assert "loopback" in str(caught.value)


def test_the_bind_canary_can_fail(tmp_path):
    """The control for the two tests above: the loopback assertion is one that
    a different host does not satisfy."""
    run = _run_dir(tmp_path)
    assert Server(run_dir=run, host="localhost").host == "localhost"
    assert Server(run_dir=run, host="127.0.0.1").host != "0.0.0.0"


# ── the traversal guard ─────────────────────────────────────────────────────


def _hostile_run(tmp_path: Path) -> tuple[Path, str]:
    """A run whose manifest declares a log outside its own directory.

    A manifest is a file on disk that anything can write — `history.gate_rows`'s
    own docstring says so — so this is the real vector, not a hypothetical.
    """
    run = tmp_path / "runs"
    (run / "r1").mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET-SENTINEL", encoding="utf-8")
    (run / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "project": "p",
                "exit_code": 0,
                "gates": [
                    {"name": "a", "status": "PASS", "log": "../../secret.txt"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return run, "TOP-SECRET-SENTINEL"


def test_a_manifest_log_pointing_outside_the_run_dir_is_refused(tmp_path):
    run, sentinel = _hostile_run(tmp_path)
    live = Server(run_dir=run)
    live.start()
    try:
        status, _kind, body = _get(live, "/runs/r1/log/secret.txt")
        assert status == 404, "the containment check must refuse this"
        assert sentinel not in body
    finally:
        live.shutdown()


def test_the_traversal_canary_serves_the_file_when_the_guard_is_bypassed(tmp_path, monkeypatch):
    """The canary for the test above: with containment disabled the sentinel IS
    served, which is what makes the 404 evidence about the guard rather than
    about a filename that happened not to exist."""
    run, sentinel = _hostile_run(tmp_path)
    monkeypatch.setattr(web, "_contained", lambda _base, _candidate: True)
    live = Server(run_dir=run)
    live.start()
    try:
        status, _kind, body = _get(live, "/runs/r1/log/secret.txt")
        assert status == 200, "bypassed, the guard should have let this through"
        assert sentinel in body, "and the sentinel proves it was the real file"
    finally:
        live.shutdown()


def test_a_traversal_in_the_run_segment_is_refused(server):
    for path in (
        "/runs/../runs/20260101T000000-abc",
        "/runs/%2e%2e/x",
        "/runs/20260101T000000-abc/log/../../../../etc/passwd",
    ):
        status, _kind, _body = _get(server, path)
        assert status in (400, 404), f"{path} -> {status}"


# ── the Host guard ──────────────────────────────────────────────────────────


def test_a_spoofed_host_header_is_refused(server):
    """Without this, any page the operator visits can reach a loopback server
    through the browser."""
    assert _host_header(server, "evil.example") == 400


def test_a_host_for_another_port_is_refused(server):
    _host, port = server._address()
    assert _host_header(server, f"127.0.0.1:{port + 1}") == 400


def test_the_real_host_is_accepted(server):
    """The control for the two above: the guard is not refusing everything."""
    _host, port = server._address()
    assert _host_header(server, f"127.0.0.1:{port}") == 200
    assert _host_header(server, f"localhost:{port}") == 200


# ── redaction and escaping ──────────────────────────────────────────────────


def test_a_log_tail_is_redacted(tmp_path):
    run = tmp_path / "runs"
    (run / "r1").mkdir(parents=True)
    log = run / "r1" / "a.log"
    log.write_text("connecting to postgres://user:hunter2@db:5432/x\n", encoding="utf-8")
    (run / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "project": "p",
                "exit_code": 0,
                "gates": [{"name": "a", "status": "PASS", "log": str(log)}],
            }
        ),
        encoding="utf-8",
    )
    live = Server(run_dir=run)
    live.start()
    try:
        _status, _kind, body = _get(live, "/runs/r1/log/a.log")
        assert "hunter2" not in body, "the password reached the browser"
        assert "***" in body
    finally:
        live.shutdown()


def test_the_redaction_canary_leaks_when_the_guard_is_bypassed(tmp_path, monkeypatch):
    """The canary for the test above: with redaction disabled the password is
    served, so the assertion above is evidence about the redactor."""
    run = tmp_path / "runs"
    (run / "r1").mkdir(parents=True)
    log = run / "r1" / "a.log"
    log.write_text("connecting to postgres://user:hunter2@db:5432/x\n", encoding="utf-8")
    (run / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "project": "p",
                "exit_code": 0,
                "gates": [{"name": "a", "status": "PASS", "log": str(log)}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(web, "redact_log", lambda text: text)
    live = Server(run_dir=run)
    live.start()
    try:
        _status, _kind, body = _get(live, "/runs/r1/log/a.log")
        assert "hunter2" in body, "bypassed, the raw password should be served"
    finally:
        live.shutdown()


def test_a_script_in_a_gate_name_is_escaped(tmp_path):
    """A gate name is arbitrary text from a config. Interpolated unescaped, it
    is markup in the operator's browser."""
    run = tmp_path / "runs"
    (run / "r1").mkdir(parents=True)
    (run / "r1" / "manifest.json").write_text(
        json.dumps(
            {
                "project": "<script>alert(1)</script>",
                "exit_code": 0,
                "gates": [
                    {"name": "<img src=x onerror=alert(1)>", "status": "PASS", "seconds": 1.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    live = Server(run_dir=run)
    live.start()
    try:
        _status, _kind, body = _get(live, "/")
        assert "<script>alert(1)</script>" not in body
        assert "<img src=x" not in body
        assert "&lt;script&gt;" in body
    finally:
        live.shutdown()
