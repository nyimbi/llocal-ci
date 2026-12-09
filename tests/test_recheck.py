"""`--recheck` re-derives a negative finding instead of trusting its status line.

The finding this exists for: a *true* negative finding whose status line rotted
to the opposite answer. Lindela's `[E:S-032]` read "Palantir `/pricing/` returns
404"; it now 302-redirects to Palantir's own `/404` page, so `curl -L` reports
200 and a re-checker running the command in the finding concludes the opposite
of what the finding says. The finding was true in both cases and only the
annotation rotted.

Three verdicts, and the boundary between them is the point. `HOLDS` is a fact
re-derived. `MOVED` is a fact that no longer holds, reported with both dates and
both codes, because the question is which side rotted. `UNREACHABLE` is a fact
about the *machine* — folding it into `MOVED` makes a laptop without network
look like a rotted register, and folding it into `HOLDS` is the same lie one
level down.
"""

from __future__ import annotations

from datetime import date

import pytest

from llocal_ci.config import ConfigError, Gate, load
from llocal_ci.recheck import HOLDS, MOVED, UNREACHABLE, check, recheck, report

HEAD = 'project = "d"\nschema_version = 7\n'


def _gate(**expects) -> Gate:
    return Gate(
        name="g",
        run="true",
        tier="fast",
        expects={"kind": "status", "on": "2026-01-01", **expects},
    )


def _serve(handler) -> str:
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            handler(self)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass  # the test's stdout is the assertion, not the server's access log

    server = HTTPServer(("127.0.0.1", 0), H)
    Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/x"


def _answers(code: int):
    def handler(h):
        h.send_response(code)
        h.end_headers()
        h.wfile.write(b"")

    return handler


# ── the three verdicts ──────────────────────────────────────────────────────


def test_a_fact_that_still_holds_is_reported_holding():
    url = _serve(_answers(404))
    finding = check(_gate(url=url, code=404))
    assert finding is not None and finding.verdict == HOLDS
    assert "still answers 404" in finding.detail
    assert "2026-01-01" in finding.detail, "the date it was observed is the context"


def test_a_fact_that_moved_is_reported_with_both_sides():
    """The whole finding. A bare mismatch cannot say which side rotted."""
    url = _serve(_answers(200))
    finding = check(_gate(url=url, code=404), today=date(2026, 10, 14))
    assert finding is not None and finding.verdict == MOVED
    assert finding.expected == 404 and finding.observed == 200
    assert "2026-01-01" in finding.detail, "the recorded date"
    assert "2026-10-14" in finding.detail, "the recheck date"
    assert "redirect's target" in finding.detail, "the usual cause, named"


def test_a_redirect_is_not_followed():
    """Following it is exactly the behaviour that turns a true 404 finding into
    a false 200 — the failure this module exists for.

    The target answers **200**, not 404, so a handler that follows the redirect
    reports 200 and the test discriminates. Pointing the target at another 404
    would let a following implementation pass, because `urlopen` raises the
    final code as an `HTTPError` either way.
    """

    def handler(h):
        if h.path == "/x":
            h.send_response(302)
            h.send_header("Location", "/landing")
        else:
            h.send_response(200)
        h.end_headers()
        h.wfile.write(b"")

    url = _serve(handler)
    finding = check(_gate(url=url, code=404))
    assert finding is not None
    assert finding.verdict == MOVED, "a 302 is not a 404, whatever it points at"
    assert finding.observed == 302, "the URL's own answer, not its redirect target's"


def test_an_unreachable_host_is_not_a_moved_fact():
    """A network failure is evidence about the machine, not about the finding.
    Reporting it as MOVED is how an operator learns to ignore the report."""
    finding = check(_gate(url="http://127.0.0.1:1/x", code=404))
    assert finding is not None
    assert finding.verdict == UNREACHABLE
    assert "fact about the machine" in finding.detail
    assert finding.observed == 0


def test_an_unreachable_host_is_not_a_held_fact_either():
    """The same lie one level down: "we could not check" and "the check passed"
    are different sentences, and only one of them is evidence."""
    finding = check(_gate(url="http://127.0.0.1:1/x", code=404))
    assert finding is not None and finding.verdict != HOLDS


# ── the report ──────────────────────────────────────────────────────────────


def test_no_expectation_is_not_reported_as_holding():
    """The tool's own defect class: a mode that checked nothing and reported
    success."""
    text = report([], declared=12)
    assert "Nothing was re-checked" in text
    assert "not the same as everything holding" in text


def test_the_report_names_the_moved_count_and_the_operator_action():
    url = _serve(_answers(500))
    text = report([check(_gate(url=url, code=404))], declared=1)  # type: ignore[list-item]
    assert "MOVED" in text
    assert "1 of 1 re-checked fact(s) moved" in text
    assert "asserting" in text and "false" in text


def test_the_report_separates_unverified_from_held():
    text = report([check(_gate(url="http://127.0.0.1:1/x", code=404))], declared=1)  # type: ignore[list-item]
    assert "could not be re-derived" in text
    assert "Unverified is not the" in text


def test_the_report_says_so_when_everything_holds():
    url = _serve(_answers(404))
    text = report([check(_gate(url=url, code=404))], declared=1)  # type: ignore[list-item]
    assert "all 1 re-checked fact(s) still hold" in text


def test_a_gate_with_no_expectation_yields_no_finding():
    assert check(Gate(name="g", run="true", tier="fast")) is None


def test_recheck_only_returns_gates_that_declared_one():
    url = _serve(_answers(404))
    gates = (_gate(url=url, code=404), Gate(name="plain", run="true", tier="fast"))
    assert [f.gate for f in recheck(gates)] == ["g"]


# ── the declaration ─────────────────────────────────────────────────────────


def test_an_expectation_needs_a_code():
    """A `status` expectation with no code has nothing to compare against, and
    a recheck that cannot compare reports it as holding."""
    with pytest.raises(ConfigError, match="expects.code"):
        load(_write('expects = { kind = "status", url = "https://x/", on = "2026-01-01" }'))


def test_an_expectation_needs_the_date_it_was_observed():
    with pytest.raises(ConfigError, match="expects.on"):
        load(_write('expects = { kind = "status", url = "https://x/", code = 404 }'))


def test_an_unparseable_date_is_refused():
    with pytest.raises(ConfigError, match="ISO date"):
        load(
            _write(
                'expects = { kind = "status", url = "https://x/", code = 404, on = "yesterday" }'
            )
        )


def test_a_non_url_is_refused():
    with pytest.raises(ConfigError, match="expects.url"):
        load(
            _write(
                'expects = { kind = "status", url = "x/pricing/", code = 404, on = "2026-01-01" }'
            )
        )


def test_a_boolean_code_is_refused():
    """`bool` is an `int`, so `code = true` would silently mean 1."""
    with pytest.raises(ConfigError, match="HTTP status integer"):
        load(
            _write(
                'expects = { kind = "status", url = "https://x/", code = true, on = "2026-01-01" }'
            )
        )


def test_a_status_outside_http_is_refused():
    with pytest.raises(ConfigError, match="HTTP status integer"):
        load(
            _write(
                'expects = { kind = "status", url = "https://x/", code = 99, on = "2026-01-01" }'
            )
        )


def test_an_unknown_kind_is_refused_by_name():
    """An expectation the tool cannot re-derive is one it reports as holding."""
    with pytest.raises(ConfigError, match="expects.kind"):
        load(
            _write(
                'expects = { kind = "regex", url = "https://x/", code = 404, on = "2026-01-01" }'
            )
        )


def test_a_misspelled_expects_key_is_refused():
    """A misspelled key is a field the recheck silently does not read."""
    with pytest.raises(ConfigError, match="unknown `expects` key"):
        load(
            _write(
                'expects = { kind = "status", ur1 = "https://x/", code = 404, on = "2026-01-01" }'
            )
        )


def test_expects_needs_a_schema_version_that_declares_it():
    """The tool is installed editable and shared, so an old build reading this
    key would run the gate and never re-derive the fact."""
    with pytest.raises(ConfigError, match="`expects`, which needs schema_version >= 7"):
        load(
            _write(
                'expects = { kind = "status", url = "https://x/", code = 404, on = "2026-01-01" }',
                schema=6,
            )
        )


def test_an_expectation_round_trips_through_load():
    project = load(
        _write('expects = { kind = "status", url = "https://x/", code = 404, on = "2026-01-01" }')
    )
    assert project.gates[0].expects["code"] == 404


def _write(expects: str, schema: int = 7):
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp()) / "ci.toml"
    path.write_text(
        f'project = "d"\nschema_version = {schema}\n'
        f'[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n{expects}\n',
        encoding="utf-8",
    )
    return path


# ── the exit code, at the CLI boundary ──────────────────────────────────────


def _cli(tmp_path, body: str) -> int:
    from llocal_ci.cli import main

    config = tmp_path / "ci.toml"
    config.write_text(body, encoding="utf-8")
    return main(["--config", str(config), "--recheck"])


def test_a_moved_fact_exits_non_zero(tmp_path, capsys):
    """A rotted finding is a defect in the register, and a wrapper script that
    reads `$?` is the only consumer this tool has."""
    url = _serve(_answers(200))
    code = _cli(
        tmp_path,
        HEAD
        + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        + f'expects = {{ kind = "status", url = "{url}", code = 404, on = "2026-01-01" }}\n',
    )
    assert code == 1
    assert "MOVED" in capsys.readouterr().out


def test_a_held_fact_exits_zero(tmp_path, capsys):
    url = _serve(_answers(404))
    code = _cli(
        tmp_path,
        HEAD
        + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        + f'expects = {{ kind = "status", url = "{url}", code = 404, on = "2026-01-01" }}\n',
    )
    assert code == 0
    assert "still hold" in capsys.readouterr().out


def test_rechecking_nothing_is_not_success(tmp_path, capsys):
    """The tool's own defect class: a mode asked to verify something that
    verified nothing must not exit 0. `3`, not `1` — nothing failed, and the
    operator's next move is to declare an expectation, not to fix code."""
    code = _cli(tmp_path, HEAD + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n')
    assert code == 3
    assert "Nothing was re-checked" in capsys.readouterr().out


def test_an_unreachable_fact_is_not_a_failure(tmp_path, capsys):
    """A network failure is a machine condition. Exiting 1 would make a laptop
    without network indistinguishable from a register full of rotted facts."""
    code = _cli(
        tmp_path,
        HEAD
        + '[[gates]]\nname = "g"\nrun = "true"\ntier = "fast"\n'
        + 'expects = { kind = "status", url = "http://127.0.0.1:1/x", code = 404, '
        'on = "2026-01-01" }\n',
    )
    assert code == 3
    assert "UNREACHABLE" in capsys.readouterr().out


def test_recheck_does_not_demand_a_trusted_config(tmp_path):
    """It runs no gate. A read-only mode that refuses before it can report is
    one an operator cannot use to find out what has rotted."""
    url = _serve(_answers(404))
    assert (
        _cli(
            tmp_path,
            HEAD
            + '[[gates]]\nname = "g"\nrun = "echo hi"\ntier = "fast"\n'
            + f'expects = {{ kind = "status", url = "{url}", code = 404, on = "2026-01-01" }}\n',
        )
        == 0
    )
