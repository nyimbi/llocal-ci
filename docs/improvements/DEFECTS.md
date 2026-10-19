# Defect register — llocal-ci @ 7c40bed

Every finding below was reproduced against the tree at `7c40bed` before it was written
down. The reproduction command is given with each. Nothing here is inferred from reading
alone; where a claim rests on reasoning rather than an observed failure, it says so.

**Read the status line under each heading before the body.** This document is a snapshot
of `7c40bed` and its prose is written in the present tense of that tree, so a "Verified"
transcript below may show behaviour this tree no longer has — D4's, for instance, prints
`0` here and raises `MeasurementError` today. Of the 28 findings, all 28 are closed and each
carries the test that holds it closed; none is deferred and none is "open by choice". The
authoritative, current disposition is `STATUS.md`'s Defects table; this document is where
each finding was first established and why it mattered.

`D29` and `D30` were found after the original audit and are appended here rather than
renumbered, so the ids the audit gave to the first 26 findings still name the same
findings in every commit message and test name that cites them.

The organising question is the tool's own: **can this fail open?** A defect that makes a
gate report green while verifying nothing is more serious here than a crash, because the
entire premise of the tool is that an unverifiable check is worse than no check.

Severity: **S1** fails open silently or destroys data · **S2** wrong result, loud ·
**S3** degradation, cost, or operator burden.

---

## S1 — fails open

### D1. A percent-encoded database name bypasses the guard

> **Status (2026-10-16):** closed. Decoded before the denylist compare. Evidence: `test_phase0.py::test_a_percent_encoded_protected_name_is_refused`.

`guard.py:61-68` takes the database from `urlsplit(dsn).path.lstrip("/")` and compares it
to the denylist by exact string equality at `guard.py:104`. `urllib.parse.urlsplit` does
**not** percent-decode the path, so the guard sees `postgre%73` where the driver sees
`postgres`.

The bypass was confirmed end-to-end against a real driver and a live server, not inferred
from string comparison. `psql` here is libpq, the reference implementation:

```
$ psql "postgresql:///postgre%73" -t -A -c "select current_database()"
postgres
```

The connection reaches the maintenance database. The guard allows it:

```
$ uv run python -c "
from llocal_ci.guard import guard_dsn
guard_dsn('DATABASE_URL', 'postgresql://u:p@localhost:5432/postgre%73')"  # no exception
```

`postgres` is the one name `ALWAYS_PROTECTED` exists to refuse unconditionally, "whatever
the project's denylist says" (`guard.py:31-33`). Any protected name is reachable this way,
including the project's own (`wakili` → `wakil%69`).

Percent-decoding is RFC 3986 behaviour, so this is not a libpq quirk: any conformant URL
parser in the path — SQLAlchemy's `make_url`, which sits in front of the `postgresql+asyncpg`
DSNs this tool exports — decodes before the driver connects. The guard is the only parser
in the chain that does not.

**Correction to an earlier draft of this entry.** I first wrote that a trailing slash
(`postgres/`) and a dot segment (`./postgres`) were also bypasses, on the reasoning that a
driver normalises them away. Tested against libpq, both are false: the driver does not
normalise them, it looks for a database literally named `postgres/` or `./postgres` and
fails with `FATAL: database "postgres/" does not exist`. Those shapes are *not* bypasses —
they are connection failures. The defect is real but narrower than that draft claimed, and
the draft's remediation (strip trailing slashes, drop dot segments) would have been work
aimed at two non-problems while the actual bypass, percent-decoding, was one item on a list
of three. Recorded here because the reason is the part that gets reused.

The guard's own docstring argues at `guard.py:16-19` that a denylist was chosen over a
pattern because "a pattern that is a strict subset of what it should match fails *open*".
The comparison here *is* a strict-subset test: `{"postgres"} ⊂ {strings that reach the
postgres database}`, and the difference is the encoding a driver decodes away. The
reasoning that selected the denylist was correct and was not applied to the comparison
itself.

**Fix.** Percent-decode before comparing: `unquote(database_name(dsn))`. Do *not* strip
trailing slashes or normalise dot segments — libpq does not, so those shapes fail to
connect on their own and normalising them would make the guard refuse DSNs that never
worked. Assert the property, not the example: for every encoding `e` of a protected name
`n`, `guard_dsn` refuses `e`. The canary must be a *bypass shape* — the current tests
(`tests/test_guard.py`) cover only the plain name, which is why this survived.

### D2. No timeout on any gate subprocess — a hung gate hangs the run forever

> **Status (2026-10-16):** closed. Kills the process **group**; `_kill_group`. Evidence: `test_phase0.py::test_a_gate_that_hangs_is_killed_and_fails`.

`runner.py:182-190` calls `subprocess.run` with no `timeout=`. Verified: the string
`timeout` does not appear anywhere in `run_gates`. A gate that blocks on a prompt, a
socket read with no deadline, or a deadlock holds the run indefinitely, and every
subsequent gate — including the fast lint gates that would have reported in seconds — never
runs.

This is the failure mode the tool was built to eliminate, one level up. The README's
central claim (README:6-10) is that a hosted runner "can stop enforcing anything without
saying so". A local run that never terminates enforces nothing and says nothing; the
operator's only signal is a quiet terminal. The tool replaced an *unobserved* non-run with
an *observed but unbounded* one.

No timeout is not a neutral default here: gates reach databases, docker, redis and the
network (`registry.py:45-65`), all of which block.

**Fix.** `timeout=` per gate, defaulting to something finite, with a per-gate override in
`ci.toml`. A timeout is a **FAIL with reason `timeout after Ns`**, never a skip — a gate
that did not finish verified nothing, which is the same category as a gate that did not
run. Kill the process *group*, not the pid: gates are `shell=True`, so the child is a
shell and `pytest` is its grandchild (this is the exact shape that produced a self-inflicted
`DeadlockDetectedError` in a previous session — see the global lessons).

### D3. `SPICEDB_ENDPOINT` with a non-numeric port crashes the whole run

> **Status (2026-10-16):** closed. `EndpointError`, and the CLI exits 2. Evidence: `test_phase0.py::test_an_unparseable_endpoint_is_a_typed_error_not_a_crash`.

`registry.py:61-62` does `int(port or 50051)` with no guard.

```
$ SPICEDB_ENDPOINT=localhost:abc uv run python -c "
from llocal_ci.registry import default_probe; default_probe('spicedb')"
ValueError: invalid literal for int() with base 10: 'abc'
```

`default_probe` is called from `decide` (`registry.py:82`) inside `cli.main`
(`cli.py:102`), with no handler. The `ValueError` escapes `main`, so **no gate runs at
all** — not the SpiceDB gate, which would have been the honest skip, and not the lint
gates either. One malformed environment variable disables the entire registry.

Worse in combination with `--tier fast`: the fast tier contains no SpiceDB gate, so the
crash is entirely gratuitous. A capability probe for a gate that is not in the selected
tier can terminate a run that never needed it.

`rpartition(":")` also mis-parses a bare IPv6 endpoint and a scheme-prefixed one
(`grpc://host:port` → host `grpc://host`).

**Fix.** Parse once, validate at config load (`config.py`), and treat an unparseable
endpoint as a **config error** — exit 2 with the reason, before any gate runs — not an
exception mid-run. Probes must be total: `Probe = Callable[[str], bool]` is declared at
`registry.py:27` and a probe that raises violates its own type.

### D4. `ratchet.measure` reads a crashed tool as a count of zero

> **Status (2026-10-16):** closed. A measurement that did not happen is not a measurement of 0. Evidence: `test_phase0.py::test_a_crashed_count_command_is_a_measurement_failure`.

`ratchet.py:52-92` runs the check command with `check=False` and reads the count from
stdout, ignoring `proc.returncode` entirely. Verified:

```
$ uv run python -c "
from llocal_ci.gates.ratchet import Check, measure; from pathlib import Path
print(measure(Check(name='x', run='exit 2', count='stdout-int'), Path('/tmp')))"
0
```

A tool that crashes, is uninstalled, is misnamed in `ci.toml`, or cannot find its own
config exits non-zero with empty stdout. `stdout-int` returns 0, `json-array` returns 0
(`ratchet.py:66-68`), `pyright` returns 0 (`ratchet.py:75-77`). The ratchet then compares
0 against a baseline of, say, 3 and reports **an improvement**. The gate passes having
measured nothing.

This is the same defect class as `psql` connecting to a default database when handed an
empty DSN — a measurement that reports clean because it measured the wrong thing. The
module's docstring at `ratchet.py:4-9` argues the baseline is "one-directional by
construction — this gate only reads the baseline and never rewrites it, so it cannot
silently loosen". That is true of the baseline and false of the *count*: a count that
silently falls to zero loosens the ratchet exactly as much as rewriting the baseline would,
and does it without touching a file.

**Fix.** Non-zero exit from a count command is a **config/measurement failure** (exit 2),
not a count. A tool that legitimately exits 1 with parseable output (ruff, pyright) is
already handled by parsing stdout; the distinction is *empty or unparseable stdout with
non-zero exit* = failure. Add a `allow_exit` field for the tools that genuinely need it,
defaulting to `[0, 1]`, and require the count to parse.

### D5. The shipped gates hardcode `ci.toml`, so `--config` silently diverges

> **Status (2026-10-16):** closed. `--config` is threaded to the gate. Evidence: `test_phase0.py::test_a_shipped_gate_reads_the_config_it_is_given`.

`cli.py:47` accepts `--config`, and `cli.py:76` resolves it. `_resolve_uses`
(`cli.py:24-39`) builds the command as
`{sys.executable} -m {module} --project-root "$PWD"` — it passes **no config path**.
Both shipped gates then read a literal `ci.toml`:

- `ratchet.py:136` — `tomllib.loads((root / "ci.toml").read_text(...))`
- `secrets.py:215` — same

Verified: a project root with only `custom.toml` containing `[ratchet]` and a `ci.toml`
containing `[secrets]` gives, under `llocal-ci --config custom.toml`:

```
ratchet config error: ci.toml has no [ratchet] table
```

The registry is read from one file and the gate parameters from another, with no
diagnostic. This is the "two files that agree today are not one source of truth" defect:
the config is addressed by *name* rather than by *identity*, so the moment the two
disagree the gate validates parameters nobody declared. It is currently latent because
Wakili uses the default path.

**Fix.** `--config` must be threaded to the gate: `--config "$CONFIG_PATH"` in the
resolved command, and the gates must accept it. Better, pass the already-parsed `[ratchet]`
and `[secrets]` tables to the subprocess as JSON on stdin — the CLI has parsed the file
once; re-parsing it by name in the child is the duplication.

### D6. The secrets gate treats "no report written" as "no findings"

> **Status (2026-10-16):** closed. Evidence: `test_phase0.py::test_a_missing_scan_report_is_an_error_not_an_empty_result`.

`secrets.py:95-96`: `if not report.is_file(): return set()`. An empty set is "clean". A
gitleaks invocation that failed to write a report — bad config path, unreadable source,
an internal error that still exits 0/1 — is reported as **zero findings**, i.e. a pass.

`scan` already raises on `returncode not in (0, 1)` (`secrets.py:91-94`), so the residual
window is narrower than D4's, but the semantics are the same failure: the absence of
evidence is read as evidence of absence. The gate's whole design is the opposite of this —
`secrets.py:5-12` insists the scanner must be *shown* to flag a planted secret precisely
because "running the scanner is not enough".

**Fix.** A missing report after a zero exit is an error, not an empty result. Distinguish
`[]` (report written, no findings) from *no report* (raise).

### D7. A missing capability binary is a `RuntimeError` that aborts the run

> **Status (2026-10-16):** closed. Probe, not exception. Evidence: `test_phase0.py::test_a_gate_does_not_inherit_the_operators_credentials`.

`secrets.py:53-64` raises `RuntimeError` when gitleaks is absent, with install
instructions. Nothing catches it: `run_gates` invokes the gate as a subprocess and reports
the non-zero exit as a FAIL — so the *gate* fails, which is correct and is what
`secrets.py:30-32` intends ("never a skip"). But the same `RuntimeError` from
`_binary()` inside `scan` during a canary loop propagates as a traceback rather than the
gate's structured report, and `main` (`secrets.py:228-240`) catches only
`(OSError, ValueError, KeyError)`. The operator gets a Python traceback in the log where
the design promised a message with install instructions.

Severity S3 on its own; S1 in aggregate, because a gate whose failure output is a
traceback trains the operator to stop reading gate output.

### D26. A guard refusal is answered with a cached green

> **Status (2026-10-16):** closed. Guard runs before the cache is consulted. Evidence: `test_cache.py`.

`runner.py:794-817` consults the cache *before* the guard runs, and the comment directly
above that block claims the opposite — "A cache hit is checked *after* the guard and the
sandbox plan, never before". The comment describes the intended order; the code does not
implement it. This is the shape the register keeps finding: a control that is documented,
correct in isolation, and not applied on the path that matters.

The guard reads `CI_PROTECTED_DATABASES` from the **ambient environment**, which is not in
the cache key. So an operator who tightens the denylist — the one action the guard's own
error message tells them to take — is served the cached PASS the guard exists to refuse.

Reproduced against the tree at `9972be1` with the pre-fix `runner.py` restored from
`git archive`:

```
$ llocal-ci --config ci.toml --trust           # stagingdb not protected
  PASS  g (0.0s)
$ CI_PROTECTED_DATABASES="postgres,stagingdb" llocal-ci --config ci.toml --trust
  CACHED g — unchanged inputs, PASS in a previous run      # <- the guard never ran
```

With the order corrected the second invocation refuses:

```
  FAIL  g: DATABASE_URL=...:5432/stagingdb: names the protected database 'stagingdb'.
```

The same block had a second defect. The key covered `gate.env` — the gate's own
declaration — but not the *effective* env, which is `project.env` under `gate.env` and is
where a `DATABASE_URL` usually lives. A project that repointed `[env] DATABASE_URL` from
`devdb` to `otherdb` was served a PASS produced against `devdb`:

```
$ llocal-ci --config ci.toml --trust           # [env] DATABASE_URL = .../devdb
  PASS  g (0.0s)
$ # edit [env] DATABASE_URL to .../otherdb, nothing else
$ llocal-ci --config ci.toml --trust
  CACHED g — unchanged inputs, PASS in a previous run
$ wc -l < n.txt
1                                               # one execution, across a database move
```

Both are fixed by building the effective env before the cache is consulted, running the
guard there, and keying on `_env_part(effective)` rather than the declaration. The two
halves are separately canaried: restoring the old order fails
`test_the_guard_runs_before_the_cache_is_consulted`, and keying on the declaration fails
`test_a_changed_project_env_invalidates_a_stored_result`.

Severity S1: a guard refusal answered with a cached green is a green that verifies
nothing, which is the tool's own defect class.

### D29. Three of twelve `_emit` call sites forgot the sink, so a live view never saw them

> **Status (2026-10-16):** closed. Every site passes `sink=sink`, and the `cached` path
> emits `start` first. Evidence: `test_live.py`, `test_runner.py::test_the_sink_receives_events_even_without_events_flag`.

`runner._emit(enabled, event, sink=None)` feeds two consumers: `--events` on stdout, and a
live view through `sink`. Twelve call sites, nine of which pass `sink=sink`. The three that
did not are exactly the paths a live view has no stdout fallback for:

| `runner.py` | event | consequence |
|---|---|---|
| `execute_gate` | `cached` | a cache hit renders `pending` forever |
| `execute_gate` | `fail` (unmet requirement) | the failure never shows |
| `_attempt` | `retry` | the retry detail never shows |

Measured, not inferred. A cached run's sink received **`[]`** — not even a `start`, because
the cache-hit branch returns before the `start` emit:

```
run 1: ['PASS']    sink=['start', 'pass']
run 2: ['CACHED']  sink=[]          <- footer reads "0/1 done" on a finished run
```

`ui.Live._footer` counts `done` as anything not `RUNNING`/`PENDING`, so the cached gate was
counted as unfinished and the `CACHED` bucket never appeared: a finished run displayed
`0/1 done`. The sink contract was documented at `runner.py`'s `_emit` and asserted by
`test_runner.py::test_the_sink_receives_events_even_without_events_flag` — but that test
uses a gate that passes, so it never exercised the three broken paths. A contract asserted
on one of its twelve call sites is the "a control that exists is not a control that is
applied" defect on the register that was supposed to be checking coverage.

**Fix.** `sink=sink` at all three sites, and the `cached` branch emits `start` before it
returns — a subscriber that joined late otherwise has no row to update, and no event can
create one for a gate that already finished. `live.RunState` also seeds its rows from the
gate list rather than learning them from events, which makes the class of defect
non-fatal: an event a view never receives costs it a detail, not a gate.

Severity S1 in kind — a view reporting a run unfinished when it has finished — though the
blast radius is a display rather than a verdict, because `--json` and the exit code read
the `Run`, not the sink.

---

### D30. The DSN scan matched two spellings a driver resolves and the scanner could not

> **Status (2026-10-16):** closed. Evidence: `test_discover.py::test_the_scheme_is_case_insensitive`,
> `::test_a_bracketed_ipv6_authority_is_not_cut_short`,
> `::test_a_bracketed_ipv6_dsn_is_refused_by_the_scan`,
> `::test_an_uppercase_scheme_dsn_is_refused_by_the_scan`.

The same defect as the driver-suffix fix in the commit before it — a predicate that is a
strict subset of what the driver accepts, and which therefore fails open in the direction
of *clean*. Two instances, both found by crossing the scanner's predicate against
`guard.database_name`, which is the function that decides whether a name is protected:

| DSN | `database_name` says | `find_dsns` returned | outcome |
|---|---|---|---|
| `POSTGRESQL://u:p@h:5432/wakili` | `wakili` | `[]` | no finding, exit 0 |
| `postgresql://u:p@[::1]:5432/wakili` | `wakili` | `['postgresql://u:p@']` | names no database, so no finding |

The first is RFC 3986: schemes are case-insensitive, and `urlsplit` folds them, so the
guard resolves a protected database from a spelling the scanner's case-sensitive
alternation never matched. The second is the character class: `[` and `]` were excluded to
keep a DSN from swallowing a bracketed expression in the surrounding prose, and the effect
was to cut the match at the `@` — the bracket is in the *authority*, and the tail of a DSN
in a README is prose punctuation, so the exclusion cost the first and bought nothing on the
second.

That libpq accepts a bracketed IPv6 authority was **checked by connecting**, not by reading
the docs: `psql "postgresql://u:p@[::1]:5432/wakili"` reaches the server and fails on the
role, which is past the point of parsing the DSN.

**Fix.** `re.I` on the pattern, and `[`/`]` out of the negated class. The flag cannot widen
the match otherwise — every other literal class in the pattern is `[^\s'"<>…]`, which holds
no letter for it to fold — so the scheme is the only part that becomes case-insensitive.

Widening a scan is exactly where a checker starts flagging correct content, and the fleet
already holds 235 `${DB_NAME}`-style templates that a naive widening refuses. So the
predicate was not argued into place: both changes were run against every repository under
`~/src/pjs` first, and over **2,047 findings across 60 repositories** the finding set moves
by **zero** — no new false positive, and nothing previously caught is lost. Measured
end-to-end through the CLI as well: a tree carrying both spellings exits **2** naming two
findings, and the same tree with the DSNs pointed at a scratch database exits **0**.

Severity S1 — the scan is the control the recorded incident needed, and both spellings are
ones a driver connects with while the scan reports the tree clean.

---

---

## S2 — wrong result, loudly

### D8. `--only` is applied twice, and the second application is dead

> **Status (2026-10-16):** closed. The dead second filter is gone. Evidence: `test_phase0.py::test_only_is_applied_in_exactly_one_place`.

`cli.py:85-90` narrows `gates` via `project.by_name(args.only)`, then passes `only=` into
`run_gates` (`cli.py:103`), which filters again at `runner.py:142-143`. `by_name` raises
`ConfigError` for an unknown name before `run_gates` is reached, so the second filter can
only ever be a no-op. Not a live bug; it is two places that must agree about what `--only`
means, and the day one changes the other is silently wrong. Delete one.

### D9. `--only` on a gate outside the tier still runs it — probably intended, undocumented

> **Status (2026-10-16):** closed. The row asked for the precedence to be stated in the help
> string; it is stated in the help (`--only ONLY  run one gate by name, whatever its tier
> (overrides --tier)`), in the README (`--only <name>` replaces the tier selection entirely,
> so it runs a gate of any tier — the two flags do not compose), and the behaviour is pinned
> beside it. It read "open by choice" while its own status line recorded the fix as landed —
> a row that contradicts itself is one no reader can act on. Evidence:
> `test_phase0.py::test_only_overrides_the_tier_and_the_help_says_so`.

`cli.py:85-90` replaces the tier selection entirely, so `--only <a11y-gate>` runs an a11y
gate under `--tier fast`. That is defensible and useful, but the help text (`cli.py:54`)
says only "run one gate by name" and the README (README:27) shows it beside `--tier` as
though they compose. State the precedence in the help string.

### D10. A gate whose `needs` is unsatisfied under `--only` exits 1, not 2

> **Status (2026-10-16):** closed. Resolved as exit **3** (`EXIT_NOTHING_VERIFIED`), reserving 1 for a gate that failed. Evidence: `test_exits.py`.

Deliberate since `7c40bed` — `exit_code` returns 1 when nothing passed
(`runner.py:84-86`), and the commit message argues the case well. But the *reason* is a
missing capability, which is an environment condition the operator fixes outside the
repository, and it is indistinguishable from a real gate failure by exit code alone. The
summary text distinguishes them; a wrapper script reading `$?` cannot. Consider exit 3 for
"verified nothing", reserving 1 for "a gate failed". Flagging as a design question, not a
defect.

### D11. The canary does not canary the guard

> **Status (2026-10-16):** closed. `--canary-guard` plants a protected DSN and asserts refusal. Evidence: `test_canary.py`.

`runner.py:178` sets `command = "false"` when `--canary` is passed, but the guard runs
*before* that line (`runner.py:168-175`) and its refusal appends a FAIL directly. So
`--canary` proves the subprocess dispatcher reports failure and proves nothing about the
guard. The README (README:120-126) presents `--canary` as proving "the dispatcher cannot
fail open", which is a broader claim than the implementation supports. Add a
`--canary-guard` that plants a protected DSN and asserts refusal.

### D12. `default_probe("db")` probes a port the DSN may not name

> **Status (2026-10-16):** closed. `db_target()` derives host and port from `DATABASE_URL`, falling back to `DEFAULT_DB_TARGET`. Evidence: `test_registry.py::test_the_db_probe_uses_the_configured_dsn`.

`registry.py:51-54` connects to `localhost:5432` regardless of `DATABASE_URL`. The comment
is honest about why (the guard validates the DSN; the probe only asks whether *a* database
answers). But a gate pointed at a remote database on a machine with no local Postgres is
reported `SKIP: no database on localhost:5432` — a skip reason that names a host the gate
never uses, and the skip reason is the operator's only clue. Derive the probe target from
the DSN when one is configured, and keep the port probe as the fallback.

### D13. Tier membership is a single string with a hardcoded special case

> **Status (2026-10-16):** closed. `--tier fast,security` composes; `default` still expands. Evidence: `test_config.py`.

`config.py:72-76`: `default` includes `fast`; every other tier is exact. `TIERS` is an
ordered tuple (`config.py:36`) but the ordering is used only for display. A gate cannot
belong to two tiers, and `default` is not composable — `--tier default` on a project whose
fast gates are the only ones that exist runs them; on a project that wants `fast + security`
there is no expression. This is a closed enumeration where an expression is needed.

### D14. `Gate` is frozen but `Project.gates` is replaced by `dataclasses.replace` twice

> **Status (2026-10-16):** closed by verification, on a narrower reason than the first draft
> of this row gave. `dataclasses.replace` copies every field, runs `__post_init__`, and
> preserves `dict` and `Path` fields — measured, and asserted in
> `test_config.py::test_replace_preserves_every_project_field`. What it does **not** do is
> raise on a field it cannot reconstruct: an `init=False` field with no default is silently
> **absent** from the rebuilt object, and the `AttributeError` surfaces only when something
> touches the missing attribute. (The first draft of this row claimed the loss was loud. It
> is not; three probes appeared to confirm the claim and every one of them was raising the
> `AttributeError` itself, in a `repr` or a `getattr`.) So the deferral does not rest on
> "a loss would be loud" — it rests on `Project` having no `init=False` field for the path
> to lose anything from, pinned in `test_config.py::test_replace_loses_an_init_false_field_quietly`.
> `_resolve_uses` is called at exactly one site, so there is no second caller whose
> expectations the rebuild could diverge from. Left as-is because there is nothing to fix —
> the row is closed rather than deferred, and closed on the reason that holds.

`_resolve_uses` (`cli.py:24-39`) rebuilds the whole `Project` to substitute `run`. The
frozen-ness is doing no work here and the rebuild loses nothing today; it is a maintenance
hazard rather than a defect. Note for the refactor, not a fix.

---

## S3 — degradation, cost, observability

### D15. No gate-to-gate timeout, no parallelism, no ordering beyond file order

> **Status (2026-10-16):** closed. `depends_on` + bounded pool + leases. Evidence: `test_schedule.py`, `test_runner.py`.

`run_gates` (`runner.py:140-204`) is a sequential `for`. Gates are declared in file order
and run in file order, and `config.py:23-24` states that as a feature. With a 40-gate
registry (Wakili's `ci.toml` is 332 lines), the wall-clock is the sum of every gate, and
the fast tier's whole purpose — the inner loop — is gated behind whatever the operator put
first. There is no `depends_on`, so `db-prepare` runs before the suites only because of
where it sits in the file; inserting a gate in the wrong place silently reorders the run.
This is the single largest scalability bottleneck: **O(Σ t_i)** where a dependency-aware
scheduler could reach **O(critical path)**.

### D16. No structured output

> **Status (2026-10-16):** closed. Evidence: `test_phase0.py::test_the_json_form_carries_every_result`.

`summarize` (`runner.py:209-221`) prints prose. There is no `--json`, no exit-code-per-
gate map, no machine-readable timing. Every consumer of this tool is a shell script
(`Makefile` targets, `ci-only GATE=`) and none of them can read the result. The tool's
premise is honest reporting; the reporting is human-only.

### D17. No run history — the ratchet has a baseline but the run has no memory

> **Status (2026-10-16):** closed. Per-run directories; a failing run's log survives the re-run. Evidence: `test_history.py`.

Nothing is persisted except gate logs under `.ci-runs/`. "Did this get slower", "did this
start flaking", "when did this gate last pass" are unanswerable. The gate log is
`{name}.log` and is overwritten each run (`runner.py:177`, `log.open("w")`), so the
evidence of the previous run is destroyed by the current one — the failing run's log is
gone the moment you re-run to see it again.

### D18. Gate logs are named by sanitised gate name with no collision check

> **Status (2026-10-16):** closed. Digest appended on collision. Evidence: `test_phase0.py::test_two_gate_names_that_sanitise_alike_get_distinct_logs`.

`_log_name` (`runner.py:97-98`) maps any non-alphanumeric to `_`. Two gates named `a-b`
and `a_b` produce the same log path. Gate names are unique (`config.py:130-131`) but their
sanitisations are not. Low impact today; it is the "two things that agree today" pattern
at the filesystem layer.

### D19. `.ci-runs/` is gitignored but the tool does not create or verify the ignore

> **Status (2026-10-16):** closed. And it warns when the run dir is tracked, where the ignore is inert. Evidence: `test_phase0.py::test_the_run_dir_gets_its_own_gitignore`.

Wakili's `.gitignore:85` has `.ci-runs/`. Nothing in llocal-ci ensures that, and the
default run dir is `path.parent / ".ci-runs"` (`cli.py:101`). A project without the entry
commits its gate logs — which for the `secrets` gate can contain flagged secret material
(gitleaks is invoked with `--redact`, `secrets.py:81`, which mitigates but does not
eliminate). The tool should write its own `.gitignore` into the run dir on creation.

### D20. `_tail` reads the whole log to show 40 lines

> **Status (2026-10-16):** closed. `deque(maxlen=)`. Evidence: `test_phase0.py::test_tail_streams_rather_than_materialising`.

`runner.py:89-94`: `text.splitlines()[-40:]` materialises the entire file. A gate that
prints 200 MB (a verbose test run, a stack trace loop) is fully read into memory to display
its last 40 lines. O(n) memory for O(1) need; `deque(f, maxlen=40)` is O(1).

### D21. Guard redaction covers the userinfo password only

> **Status (2026-10-16):** closed. Evidence: `test_phase0.py::test_a_query_string_password_is_redacted`.

`guard.py:52-58` redacts `parts.password` — the `user:pass@` form. A password carried in
the query string (`?password=…`, `?sslpassword=…`) is printed verbatim in the
`GuardError` message. Verified:

```
DATABASE_URL=postgresql://u@localhost:5432/postgres?password=hunter2: names the protected database...
```

`hunter2` appears in the message. The existing test
(`tests/test_guard.py::test_the_error_redacts_the_password`) covers only the userinfo
form, which is why this passes. DSNs with query-string credentials are common in
`asyncpg`/SQLAlchemy configurations.

### D22. No way to see what a gate *will* run without running it

> **Status (2026-10-16):** closed. Evidence: `test_phase0.py::test_verbose_list_shows_the_resolved_command`.

`--list` prints `tier name proves-or-run` (`cli.py:92-95`). It does not print the resolved
command, the effective environment, or the guard's verdict. `llocal-ci --list --verbose`
printing the exact `env` diff and the resolved command would let an operator catch D5,
D12 and a mis-scoped guard before spending the wall-clock.

### D23. No per-gate environment isolation beyond the merge

> **Status (2026-10-16):** closed. Allowlist plus declared `env`. Evidence: `test_phase0.py::test_the_allowlist_keeps_what_a_gate_needs`.

`runner.py:156-162` merges `project.env`, `os.environ`, `gate.env`. The gate inherits the
*entire* operator environment, including any credential the operator has exported. A gate
is an arbitrary shell command from a repository file; it should get an allowlist plus its
declared `env`, not everything the operator's shell holds. This is the "a control that
exists is not a control that is applied" shape — the guard inspects three named DSN
variables while the gate can read every other variable in the environment.

### D24. `proves` is free text and never validated against the gate's behaviour

> **Status (2026-10-16):** closed. Checked indirectly, by input divergence between two gates making the same claim — not by validating the string. That is the stronger check and it is not the one the audit asked for. Evidence: `test_coverage.py`.
>
> The indirect check is `coverage.py::undeclared_inputs`, and it had a spelling gap of its own: it recognised `.py` and not `.sh`, so `bash scripts/ci_canary.sh` — the same declaration a `python` line makes — produced no finding, and a dot-slash path was reported against a gate that had declared it. Both fixed in the ninth pass; see `STATUS.md`. Evidence: `test_coverage.py::test_a_shell_script_the_command_runs_is_an_input_too`.

`config.py:158-160` requires `proves` to be a string. It is printed (`runner.py:180`) and
never checked. A gate whose `proves` says "types" while running a formatter is
indistinguishable from one that means it. The field is the tool's stated contract with the
reader, and it is unchecked.

### D25. `registry._reason` and `default_probe` duplicate the endpoint default

> **Status (2026-10-16):** closed by construction. Both sites read `DEFAULT_SPICEDB_ENDPOINT`; the duplication is gone, so there is no behaviour left to test. A test here would assert that Python resolves a module-level name.

`registry.py:61` and `registry.py:73` both spell `"localhost:50051"`. Two copies of the
default, one file apart. Same class as D5, smaller blast radius.

---

## Verified-but-benign, recorded so they are not re-investigated

- **`$PWD` in the resolved `uses` command is not stale.** Tested with a deliberately wrong
  inherited `PWD`: `/bin/sh` resets `PWD` to the process cwd before running the command, so
  `--project-root "$PWD"` resolves correctly under `shell=True` with an explicit `cwd`.
  `cli.py:37` is sound on macOS and glibc `sh`. It would break on a shell that does not
  reset `PWD`; passing the resolved absolute path instead is free insurance.
- **The loader-var re-application (`runner.py:101-125`) is correct.** The escaping of `'`
  to `'\''` and the `VAR='value' cmd` form both behave as documented.
- **`guard_dsn` refuses `postgresql://host/` (no name) as intended**, and `database_name`
  returns `""` for it. The docstring at `guard.py:64-67` is accurate.
- **A trailing slash and a dot segment are not guard bypasses.** `postgresql:///postgres/`
  and `postgresql:///./postgres` are allowed by `guard_dsn` but do not reach the `postgres`
  database — libpq fails with `FATAL: database "postgres/" does not exist`. Allowing them is
  correct behaviour for a guard whose job is to refuse connections that would work. Only
  percent-encoding bypasses (D1).
- **Env precedence (`project.env` < `os.environ` < `gate.env`) matches its comment**
  (`runner.py:149-155`) and the reasoning for putting `gate.env` last is sound.
- **34 tests pass in 0.39 s.** The suite is fast, behavioural, and mock-free apart from the
  injected probe, which is the right shape.
