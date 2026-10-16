"""A browser view of a run, live while it runs and afterwards.

The terminal view exists because a check you cannot watch run is not a check.
This is the same idea for a run you are not sitting in front of: a gate that has
hung for eleven minutes should be visible from a browser tab, and a run from
last Tuesday should be readable without re-running it.

**Polling, not SSE.** `GET /api/state` is a plain request answered from the
state's snapshot, and the page asks again a second later. Server-sent events
would hold a handler thread per client blocked in a write, and `serve_forever`
cannot return while one of those is stuck on a browser that never disconnected
— so Ctrl-C would become a question mark. Every handler here is short-lived,
`ThreadingHTTPServer`'s threads are daemons, and `shutdown` drains cleanly.

`protocol_version` stays at its default HTTP/1.0, which closes the connection
after each response. That is exactly right for polling. Raising it to 1.1
without a `Content-Length` on every response is how clients hang.

**What is trusted, and what is not.** A manifest is a file on disk that anything
can write, and `history.gate_rows`'s own docstring says so. So the two
attacker-controlled segments in a log URL are never turned into a path by
concatenation: the run id is looked up in the set of runs that actually exist,
and the gate's log is looked up in the set of basenames the manifest itself
records. After that, the resolved path must still be inside the run directory —
which is what catches an absolute path, a `..` chain, a symlink a gate planted,
and anything percent-encoded, none of which a `..` deny-list catches reliably.

Every log byte goes through `runner.redact_log`, and every interpolation through
`report._e`. A log is arbitrary bytes from a failing suite: it can hold a DSN the
operator pasted, and it can hold `<script>`.

There is no authentication. The server binds loopback and that is the whole
boundary, so a non-loopback `--serve-host` is refused rather than offered — this
is a local tool, and publishing every gate's log to a network is not a thing it
should do because a flag was passed.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse, urlsplit

from . import history
from .live import RunState
from .report import _CSS, _e, _status_class, _tail, latest
from .runner import redact_log


class WebError(Exception):
    """The server cannot start, with the reason named."""


#: The only hosts a request may name. A browser will happily resolve any name to
#: 127.0.0.1, so a page the operator visits can reach a loopback server it has no
#: business reaching — this is the standard DNS-rebinding mitigation, and it is
#: one set membership.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "::1"})

#: Hosts a server may bind to. Loopback only: see the module docstring.
_LOOPBACK_BINDS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass
class Server:
    """A run directory, and optionally a live run to render beside it."""

    run_dir: Path
    state: RunState | None = None
    run_id: str = ""
    host: str = "127.0.0.1"
    port: int = 0
    title: str = ""

    _httpd: ThreadingHTTPServer | None = field(default=None, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.host not in _LOOPBACK_BINDS:
            raise WebError(
                f"refusing to bind {self.host!r}: this server has no "
                "authentication and serves every gate's log, so it binds "
                "loopback only. A non-loopback bind would publish the run to "
                "the network."
            )

    @property
    def url(self) -> str:
        host, port = self._address()
        return f"http://{host}:{port}/"

    def _address(self) -> tuple[str, int]:
        if self._httpd is not None:
            bound = self._httpd.server_address
            return str(bound[0]), int(bound[1])
        return self.host, self.port

    def start(self) -> Server:
        """Bind and start serving on a background thread. Returns self."""
        if self._httpd is not None:
            return self
        self._httpd = ThreadingHTTPServer((self.host, self.port), _handler(self))
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="llocal-ci-web", daemon=True
        )
        self._thread.start()
        return self

    def serve_forever(self, ready: Callable[[Server], None] | None = None) -> None:
        """Block in this thread until `shutdown`. Ctrl-C is a clean stop.

        `ready` is called *after* the socket is bound and before the first
        request is served. It exists because the port is only known once the
        bind happens: with no port given, `url` before this call reports the
        placeholder `0`, so a caller that printed it first announced
        `http://127.0.0.1:0/` — a URL that reaches nothing, printed by the one
        flag whose whole job is to say where to look.
        """
        if self._httpd is None:
            self._httpd = ThreadingHTTPServer((self.host, self.port), _handler(self))
        if ready is not None:
            ready(self)
        try:
            self._httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Stop serving and release the port. Idempotent, never raises."""
        httpd, self._httpd = self._httpd, None
        if httpd is None:
            return
        try:
            httpd.shutdown()
            httpd.server_close()
        except OSError:  # pragma: no cover - a closed socket is the expected case
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def _handler(server: Server) -> type[BaseHTTPRequestHandler]:
    """The request handler, closed over one server.

    A closure rather than a module global, so two servers in one process — which
    is what the test suite does — cannot answer for each other.
    """

    class Handler(BaseHTTPRequestHandler):
        # HTTP/1.0 closes the connection per response, which is what polling
        # wants. See the module docstring before changing this.
        protocol_version = "HTTP/1.0"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            """Silence the default per-request line on stderr.

            The view is drawn on a terminal that is also showing the run, and a
            line per poll would be one line per second forever.
            """
            del format, args

        def do_GET(self) -> None:  # noqa: N802 - the base class names it
            if not self._host_ok():
                self._send(400, "text/plain; charset=utf-8", b"bad Host header\n")
                return
            route = urlparse(self.path)
            parts = [unquote(p) for p in route.path.split("/") if p]
            try:
                self._route(parts)
            except Exception:  # noqa: BLE001 - a handler must never kill the server
                self._send(500, "text/plain; charset=utf-8", b"internal error\n")

        # ── routing ─────────────────────────────────────────────────────────

        def _route(self, parts: list[str]) -> None:
            if not parts:
                return self._html(_index(server))
            if parts == ["api", "state"]:
                return self._json(_state_document(server))
            if parts == ["runs"]:
                return self._html(_runs_page(server))
            if parts == ["history"]:
                return self._html(_history_page(server))
            if len(parts) == 2 and parts[0] == "runs":
                return self._run(parts[1])
            if len(parts) == 4 and parts[0] == "runs" and parts[2] == "log":
                return self._log(parts[1], parts[3])
            self._send(404, "text/plain; charset=utf-8", b"not found\n")

        def _run(self, run_id: str) -> None:
            if run_id not in _run_ids(server.run_dir):
                return self._send(404, "text/plain; charset=utf-8", b"no such run\n")
            self._html(_run_page(server, run_id))

        def _log(self, run_id: str, gate: str) -> None:
            data = _manifest(server, run_id)
            if data is None:
                return self._send(404, "text/plain; charset=utf-8", b"no such run\n")
            path = _log_path(server, run_id, data, gate)
            if path is None:
                return self._send(404, "text/plain; charset=utf-8", b"no such log\n")
            # text/plain, never text/html: a log is arbitrary bytes, and served
            # as HTML a gate that prints `<script>` runs it in the operator's
            # browser. nosniff stops a browser from deciding otherwise.
            text, _total, _cut = _tail(path)
            self._send(
                200,
                "text/plain; charset=utf-8",
                redact_log(text).encode("utf-8"),
                extra={"X-Content-Type-Options": "nosniff"},
            )

        # ── guards ──────────────────────────────────────────────────────────

        def _host_ok(self) -> bool:
            """Whether the `Host` header names this server.

            A page the operator visits can point a name at 127.0.0.1, so without
            this check any site could read the run through the browser. The port
            is compared too, so a request aimed at another local service is
            refused rather than answered here.
            """
            header = self.headers.get("Host", "")
            if not header:
                return False
            # `urlsplit` on a scheme-relative URL parses the authority properly,
            # including bracketed IPv6, which splitting on ":" does not.
            parsed = urlsplit("//" + header)
            if parsed.hostname is None:
                return False
            bound_host, bound_port = server._address()
            if parsed.port is not None and parsed.port != bound_port:
                return False
            return parsed.hostname.lower() in _LOOPBACK_HOSTS

        # ── responses ───────────────────────────────────────────────────────

        def _html(self, body: str) -> None:
            self._send(200, "text/html; charset=utf-8", body.encode("utf-8"))

        def _json(self, document: dict) -> None:
            body = json.dumps(document, sort_keys=True).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", body)

        def _send(
            self, code: int, content_type: str, body: bytes, extra: dict | None = None
        ) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            # A run's page is live; a cached copy of it is a wrong one.
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return Handler


def _run_ids(run_dir: Path) -> set[str]:
    """Every run id that actually exists, as directory names.

    The allow-list the URL's run segment is checked against. Matching `..` with
    a deny-list would be the "one of two spellings" bug: percent-encoding, a
    symlink, and an absolute path are all ways past a string check.
    """
    try:
        return {p.parent.name for p in run_dir.glob("*/manifest.json")}
    except OSError:  # pragma: no cover - an unreadable run dir yields no runs
        return set()


def _manifest(server: Server, run_id: str) -> dict | None:
    """One run's manifest, or `None` when the id is not a run that exists."""
    if run_id not in _run_ids(server.run_dir):
        return None
    try:
        data = json.loads((server.run_dir / run_id / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _log_names(data: dict) -> set[str]:
    """The log basenames a manifest records.

    The gate name is *not* a function to its log filename: `_log_name` sanitises
    non-alphanumerics and appends a digest on collision, so `a-b` and `a_b` both
    become `a_b.log` and one of them is `a_b.<digest>.log`. Deriving the filename
    from the URL segment would 404 the collided gate and turn a gate named `a/b`
    into two path segments. The manifest already knows the answer.
    """
    return {
        Path(str(entry.get("log"))).name for entry in history.gate_rows(data) if entry.get("log")
    }


def _log_path(server: Server, run_id: str, data: dict, gate: str) -> Path | None:
    """The log file for one gate of one run, or `None` if there is not one.

    Two attacker-controlled segments become a path here, so the containment
    check is not optional: `report._resolve_log` returns an absolute path
    unchanged and will happily resolve `../../..`, which is right for rendering
    a report from a run directory that has moved and wrong for a URL.
    """
    wanted = Path(gate).name
    if wanted not in _log_names(data):
        return None
    entry = next(
        (e for e in history.gate_rows(data) if Path(str(e.get("log") or "")).name == wanted),
        None,
    )
    if entry is None:
        return None
    run_path = (server.run_dir / run_id).resolve()
    candidate = Path(str(entry["log"]))
    if not candidate.is_absolute():
        candidate = run_path / candidate
    resolved = candidate.resolve()
    if not _contained(run_path, resolved):
        return None
    return resolved


def _contained(base: Path, candidate: Path) -> bool:
    """Whether `candidate` is inside `base`, both already resolved.

    `is_relative_to` on resolved paths, so a symlink planted inside the run
    directory that points outside it is caught. A lexical check on the
    unresolved path would follow the link.
    """
    try:
        return candidate.is_relative_to(base)
    except (OSError, ValueError):  # pragma: no cover - pathological paths only
        return False


def _state_document(server: Server) -> dict:
    """The one document `/` and `/api/state` both serve.

    A live run and a recorded one must produce the same shape, or the page grows
    two code paths and then two bugs. When a run is in flight its state is the
    live one; otherwise it is read from the manifest of the newest recorded run.
    """
    if server.state is not None:
        document = server.state.as_dict()
        document["run_id"] = server.run_id
        document["live"] = True
        document["project"] = server.title
        return document
    run_id = _newest(server)
    if run_id is None:
        return {"gates": [], "done": 0, "total": 0, "run_id": "", "live": False, "project": ""}
    data = _manifest(server, run_id) or {}
    state = RunState.from_manifest(data)
    document = state.as_dict()
    document["run_id"] = run_id
    document["live"] = False
    document["project"] = str(data.get("project") or "")
    return document


def _newest(server: Server) -> str | None:
    """The newest recorded run, or `None` when there is none.

    `report.latest` raises when the directory is empty, and a server answering
    `/` on a checkout with no runs should render an empty page rather than a
    500.
    """
    try:
        return latest(server.run_dir)
    except Exception:  # noqa: BLE001 - no runs is not an error for a browse page
        return None


# ── pages ───────────────────────────────────────────────────────────────────


def _page(title: str, body: list[str]) -> str:
    """One self-contained document. Same rule as `--report`: no CDN, no fetch.

    A CI artifact is read years after it was written, which is exactly when a
    CDN link is dead — and a local view that phoned out for a stylesheet would
    not work on the machine with no network, which is where local CI runs.
    """
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{_e(title)}</title>",
            f"<style>{_CSS}</style>",
            "</head><body>",
            *body,
            "</body></html>",
        ]
    )


def _nav() -> str:
    return (
        '<p class="sub"><a href="/">run</a> · <a href="/runs">runs</a> · '
        '<a href="/history">history</a></p>'
    )


def _index(server: Server) -> str:
    """The newest run — live when one is in flight, recorded otherwise.

    Polls `/api/state` and redraws the table in place. The polling script is
    inline and tiny on purpose: this is a local view, not an app, and a fetch
    to a CDN would break on the machine with no network.
    """
    document = _state_document(server)
    rows = _table(document)
    live = bool(document.get("live"))
    return _page(
        f"llocal-ci — {document.get('project') or 'run'}",
        [
            f"<h1>{_e(document.get('project') or 'llocal-ci')}</h1>",
            _nav(),
            f'<p class="sub">run <code>{_e(document.get("run_id") or "none")}</code>'
            f" · {'live' if live else 'recorded'}</p>",
            f'<div id="gates">{rows}</div>',
            "<script>",
            _POLL_SCRIPT if live else "",
            "</script>",
        ],
    )


#: Redraws the gate table from `/api/state` once a second. Written as a string
#: because it is one small function and an external file would be a second thing
#: to serve; `textContent` everywhere, never `innerHTML`, so a gate name or a
#: detail line cannot become markup.
_POLL_SCRIPT = """
function esc(s){return String(s == null ? "" : s);}
function render(d){
  var t = document.createElement("table");
  var head = document.createElement("tr");
  ["gate","status","time","detail"].forEach(function(h){
    var th = document.createElement("th"); th.textContent = h; head.appendChild(th);
  });
  t.appendChild(head);
  (d.gates || []).forEach(function(g){
    var tr = document.createElement("tr");
    [g.name, g.status, g.seconds + "s", g.detail].forEach(function(v, i){
      var td = document.createElement("td");
      td.textContent = esc(v);
      if (i === 1) { td.className = g.status === "PASS" ? "pass"
                     : (g.status === "FAIL" ? "fail" : "warn"); }
      if (i === 2) { td.className = "num"; }
      tr.appendChild(td);
    });
    t.appendChild(tr);
  });
  var box = document.getElementById("gates");
  box.textContent = "";
  box.appendChild(t);
  document.getElementById("done").textContent = d.done + "/" + d.total;
}
function poll(){
  fetch("/api/state", {cache: "no-store"}).then(function(r){return r.json();})
    .then(function(d){ render(d); setTimeout(poll, 1000); })
    .catch(function(){ setTimeout(poll, 2000); });
}
poll();
"""


def _table(document: dict) -> str:
    """The gate table, rendered server-side so the page works without the poll."""
    out = ["<table>", "<tr><th>gate</th><th>status</th><th>time</th><th>detail</th></tr>"]
    for gate in document.get("gates", []):
        status = str(gate.get("status", ""))
        out.append(
            "<tr>"
            f"<td>{_e(gate.get('name', ''))}</td>"
            f'<td class="{_status_class(status)}">{_e(status)}</td>'
            f'<td class="num">{_e(gate.get("seconds", ""))}s</td>'
            f"<td>{_e(gate.get('detail', ''))}</td>"
            "</tr>"
        )
    out.append("</table>")
    out.append(
        f'<p class="sub"><span id="done">{_e(document.get("done", 0))}/'
        f"{_e(document.get('total', 0))}</span> done</p>"
    )
    return "".join(out)


def _runs_page(server: Server) -> str:
    ids = sorted(_run_ids(server.run_dir), reverse=True)
    if not ids:
        return _page("runs", ["<h1>runs</h1>", _nav(), '<p class="sub">no runs recorded</p>'])
    out = ["<h1>runs</h1>", _nav(), "<table>", "<tr><th>run</th><th>project</th><th>exit</th></tr>"]
    for run_id in ids:
        data = _manifest(server, run_id) or {}
        exit_code = data.get("exit_code", "")
        cls = "pass" if exit_code == 0 else "fail"
        out.append(
            "<tr>"
            f'<td><a href="/runs/{_e(run_id)}">{_e(run_id)}</a></td>'
            f"<td>{_e(data.get('project', ''))}</td>"
            f'<td class="{cls}">{_e(exit_code)}</td>'
            "</tr>"
        )
    out.append("</table>")
    return _page("runs", out)


def _run_page(server: Server, run_id: str) -> str:
    data = _manifest(server, run_id) or {}
    state = RunState.from_manifest(data)
    document = state.as_dict()
    document["done"] = state.done()[0]
    document["total"] = state.done()[1]
    out = [
        f"<h1>{_e(data.get('project') or 'run')} — {_e(run_id)}</h1>",
        _nav(),
        f'<p class="sub">exit {_e(data.get("exit_code", ""))} · '
        f"tree {_e(data.get('tree', ''))}</p>",
        _table(document),
    ]
    logs = sorted(_log_names(data))
    if logs:
        out.append("<h2>logs</h2>")
        for name in logs:
            out.append(f'<p><a href="/runs/{_e(run_id)}/log/{_e(name)}">{_e(name)}</a></p>')
    return _page(f"{run_id}", out)


def _history_page(server: Server) -> str:
    """What the run history adds up to.

    Deliberately narrow. `history.clusters`, `slow_gates`, `suggested_timeouts`
    and `propose_dependencies` all return dataclasses, not documents, and each
    would need a projection written and tested to be served honestly. This
    serves the counts and the per-gate history that `history.load` already
    returns, rather than a JSON-serialisation error discovered in production.
    """
    try:
        loaded = history.load(server.run_dir)
    except Exception:  # noqa: BLE001 - an unreadable history is an empty one here
        loaded = {}
    out = [
        "<h1>history</h1>",
        _nav(),
        f'<p class="sub">{_e(history.recorded_runs(server.run_dir))} recorded run(s) · '
        f"{_e(len(loaded))} gate(s) with history</p>",
    ]
    if loaded:
        out.extend(
            ["<table>", "<tr><th>gate</th><th>runs</th><th>passes</th><th>failures</th></tr>"]
        )
        for name in sorted(loaded):
            gate = loaded[name]
            runs = int(getattr(gate, "runs", 0) or 0)
            passes = int(getattr(gate, "passes", 0) or 0)
            failures = int(getattr(gate, "failures", 0) or 0)
            out.append(
                f"<tr><td>{_e(name)}</td>"
                f'<td class="num">{_e(runs)}</td>'
                f'<td class="num">{_e(passes)}</td>'
                f'<td class="num">{_e(failures)}</td></tr>'
            )
        out.append("</table>")
    return _page("history", out)
