# Next-horizon plan: extensions, improvements, and enhancements

**Status:** proposed (planning document; no implementation in this change)  
**Date:** 2026-12-08  
**Scope:** next-horizon work beyond the closed backlog in `docs/improvements/` (`STATUS.md`: 51 features / 28 defects landed, exit criteria met).  
**Goal:** implementation-grade plan a junior engineer can execute without making technical/architectural/structural/algorithmic decisions.

---

## 0. Verified codebase facts (plan anchors)

These facts were verified against the current tree and constrain the design:

- **CLI dispatch / JSON rule:** `cli.py` builds argparse groups (`Run/Inspect/Diagnose/Prove/Replay/Output/Evidence/Safety/Help`), has `_NOTES`/`_GROUPS` for help/search, and refuses `--json/--events` for question-answering modes (the `inspection` list + special cases for `report/metrics/attest/verify/replay/attribute/sign`) with exit `2` (`"no run to emit"`). Any new mode must explicitly choose one: (a) refuse `--json/--events` like other inspection modes, or (b) support a JSON document and be exempted from refusal by design (with a stable schema and `exit_code`).
- **Exit/JSON agreement:** run JSON comes from `Run.as_dict(project, config, code=...)`; process exit uses `Run.exit_code()` plus CLI escalations (e.g. `require_falsification` escalates to `2` after run). Manifest is `runner.write_manifest(run, project, config)` and stores `run.as_dict(...)` + `tree`, `commit`, `config_sha256`, redacted `env`.
- **Result/Run model:** `runner.Result` statuses are `PASS|FAIL|SKIP|CACHED|FLAKY|UNSTABLE` plus fields `reason/detail/timed_out/attempts/start_offset/cached_from/quarantined_until/contract_breach/cancelled/inputs/requirements/log/seconds/name`. `Run.exit_code()` returns `1` for unexcused failures / flaky (unless allowed) / unstable; `3` when nothing verified; else `0`.
- **Config/schema:** `config.py` validates dataclasses (`Gate`, `Project`) and enforces `TOP_KEYS`/`GATE_KEYS`/`DENIES`/`TIERS`/`NEEDS`/`NOTIFY_KEYS`/expects shape. `schema.py` has `SCHEMA`, `FEATURES` (key -> min version), `SHIPPED_GATES` via entry points. Unknown keys and future keys are errors.
- **Trust:** `trust.config_hash()` hashes sorted `(name, run, uses, sorted(gate.env.items()), timeout)`; `--trust` acknowledges; trust check gates modes that execute declared commands.
- **Cache:** `cache.key()` returns `None` for no touches, no matched inputs, or falsify gates; uses `_gate_part` over dataclass fields minus `_VERDICT_NEUTRAL` plus effective env. `observed_key()` uses observed read set for `cache_on_observed` gates. `lookup/store` are local files under run-dir cache, addressed by digest of gate name.
- **History/report:** `history._manifests/load/recorded_runs/unreadable_manifests/gate_rows` exist (note: there is no singular `_manifest`; `_manifests` is the discovery function); `report.latest(run_dir)` selects newest readable run. Report/metrics/web/attest read manifests from run dirs.
- **Observe/cache_on_observed:** observations are recorded via `observe.traced(...)` and `observe.observe_snapshot(...)`, returning `Observation(gate, method=DECLARED|TRACED|SNAPSHOT|NONE, reads, writes, declared, why)`; `observe.discrepancies()` (not "compare") yields discrepancies, and `observe.report()`/`as_json()` render them. `observe.record(run_dir, observations)` persists to `<run_dir>/observed.json` (replacing the previous record); `load_recorded` reads it back. Only TRACED observations can see reads (`can_see_reads()`). CLI loads recorded observations via `observe.load_recorded(run_dir)` and passes them to `run_gates(observed=...)`; missing traced record => gate not cached (warns).
- **Coverage:** `coverage.undeclared_inputs()` already catches command/falsify script/file references outside `touches` (D24). `--coverage` has specific exit semantics.
- **Requires:** `requires.Requirement` has `repo/gate/sha/signer`; `resolve/check` reads `.ci-runs` manifests in target repo and validates commit prefix + gate PASS (+ optional signer). Failure is FAIL (not skip).
- **Sandbox:** `sandbox.plan(gate, cwd)` returns `Plan(command, confined, reason)`; macOS uses `sandbox-exec` profile denying network; Linux uses `bwrap --unshare-net` if present; else unconfined with reason. `copy_ignore(project,*extra)` unifies scratch excludes.
- **Notify:** `config.Target`/`notify.Target` fields are `name,kind,token_env,events,gates`; `notify.payload_for` builds payload from manifest; no URL in config.

No assumption in this plan may contradict these facts. If implementation reveals drift, update this plan first.

---

## 1. Non-negotiable invariants

Every item below must preserve these properties (they are the product contract):

1. **Honest evidence.** Never fold `SKIP/CACHED/FLAKY/UNSTABLE/quarantined` into `PASS`. Never exit `0` when nothing was verified. `$?` and JSON `exit_code` must agree.
2. **Fail-closed config.** Unknown keys and keys newer than the declared `schema_version` are errors naming the key. A new `ci.toml` key => bump `schema.SCHEMA` and add the key to `schema.FEATURES` in the same commit; update `config.py` (`TOP_KEYS` / `GATE_KEYS` / kind-specific key sets) and validation.
3. **Trust boundary.** The trust hash covers what executes. Current hash fields are `(name, run, uses, sorted(gate.env.items()), timeout)`; if matrix/includes (G4/G5) are implemented, hash must be computed over the *fully resolved* gate set (same fields, post-expansion/merge) so generated/merged command changes force re-ack. Comment-only/proves-only changes must still not force re-ack. Modes that execute declared commands remain behind the trust check; read-only modes do not.
4. **Guard before cache/execute.** DSN/env guard and hardcoded-DSN scan before cache lookup and execution. Missing evidence is not clean evidence.
5. **Sandbox honesty.** `confined` only when actually enforced; otherwise unconfined with reason.
6. **Additive compatibility.** Manifest/result JSON fields are additive with defaults; old manifests remain readable by history/report/web/metrics/attest/replay.
7. **Stdlib-first.** No new runtime dep. `cryptography` remains optional (`sign` extra) only.
8. **No hidden execution.** `--plan/--doctor/--explain/--capabilities/--list/--graph` and read-only inspection modes must not execute gate commands. Only modes explicitly defined as executing/probing (`run`, `--observe`, `--falsify`, `--mutate`, `--recheck`, `--replay`, `--attribute`, `--canary*`, `--watch` reruns) may execute commands, and they follow existing trust/guard rules.

## 2. Architecture decisions (fixed for implementers)

These decisions remove implementation ambiguity:

- **New inspection modes default to no `--events`.** `--events` is run-stream only.
- **`doctor`, `explain`, `trend`, and `capabilities` support `--json`** as structured documents (their own schema) and are *exempted* from the generic inspection JSON refusal in `cli.py` only for `--json` (not `--events`). They must emit a document containing `kind` and `exit_code` and exit with that code. Rationale: machine/agent consumers need them; this matches run/metrics JSON-document precedent while keeping event semantics clean.
- **No new `Result.status` values.** New states are represented via existing statuses + fields (`reason/detail/...`) or in separate report/doctor documents.
- **Static analysis is conservative/advisory by default.** Only provable structural errors are `error` (exit 2). Heuristics are `warning`/`note` (exit 0 unless `--strict` is passed).
- **Shared cache v1 is local directory CAS only** (no network transport, no daemon). Atomic writes required.
- **Linux sandbox v1:** keep `bwrap` as enforced backend; do not add fake/partial `unshare` fallback. Detect/report honestly. Landlock/seccomp via ctypes is deferred (high risk, OS-specific) unless implemented behind explicit backend with tests; default remains “unconfined with reason”.
- **JUnit/SARIF are export formats over recorded run/manifest data** (no new truth source).
- **Agent-facing outputs are stable and explicit.** JSON documents include `kind` and `exit_code`; run JSON remains the source of truth for gate results. Human prose is not a contract.

## 2.1 Agentic coding optimization (Claude/Codex/OpenCode/Pi/CI agents)

Goal: make llocal-ci a reliable agent tool with minimal context cost and no ambiguous signals.

**A. Discovery/context (machine-first)**
- `--capabilities --json` (P0-A1): one-call contract for tool version, schema, exit codes, result states, tiers/needs/denies, shipped gates, and recommended agent commands. No config required.
- `--schema` (existing) + JSON schema docs (P1-A2): config generation/validation without scraping prose.
- `--help-all --search <term>`: discover flags by intent.

**B. Preflight/safe execution**
- `--list --verbose` / `doctor --json` (P0-D1): resolved commands/env/guard/sandbox/readiness before execution.
- Trust/guard model unchanged: never auto-acknowledge command changes; config changes that affect execution require `--trust` after review.

**C. Tight agent loop**
- Default iteration command: `llocal-ci --tier fast --fail-fast --json` (or `--only <gate> --json`).
- Dry-run plan before execution: `--plan --json` (P1-B1, no execution, resolved/redacted plan).
- Diff-scoped: `--changed` / `--staged` (P1-B3) or `--touches <base> --json`; optional affected propagation `--affected direct|deps` (P2-G1).
- Fresh evidence only when required: `--no-cache` (CACHED is not a fresh PASS).
- Exit-code policy: 0 proceed; 1 fix code/log; 2 fix config/proof/invocation; 3 fix environment/selection.

**D. Debug/repair**
- `--explain --json` (P0-D2): why selected/skipped/cached/failed/contract-breach/quarantined.
- Failing log path from manifest/JSON; `--blame`, `--attribute BASE`, `--replay`.
- Exports (P1-E1) for IDE/PR/agent UIs; trend (P1-E2) for regression context; graph export (P2-G3) for DAG visibility; watch mode (P2-G2) for continuous local loops.

**E. Repo instructions**
- `AGENTS.md` + `llms.txt` carry canonical agent loop rules and safety invariants (P0-C1).
- No agent may reinterpret SKIP/CACHED/FLAKY/UNSTABLE/QUARANTINED as PASS.

---

## 3. Phase map

| Phase | Work packages | Ship criteria |
|---|---|---|
| P0 | P0-C1 agent/contributor guidance, P0-C2 schema ergonomics, P0-D1 doctor, P0-D2 explain, P0-A1 capabilities/discovery JSON | read-only, no run semantics changes, tests/docs/help/search updated |
| P1 | P1-B1 `--plan --json`, P1-B2 inspection JSON coverage, P1-B3 `--changed/--staged`, P1-E1 JUnit/SARIF export, P1-E2 trend summary, P1-E3 notify artifact links, P1-A2 ci.toml JSON Schema + output-schema docs | exports/read models only; no gate execution semantics change; backward-compatible manifest/config handling |
| P2 | P2-I1 touches/input-truth lint, P2-I2 cache_on_observed safety, P2-I3 observe drift surfacing, P2-G1 affected `direct|deps`, P2-G2 watch mode, P2-G3 graph export | advisory by default; cache safety favors over-invalidation; watch uses existing selection/run contracts |
| P3 | P3-X1 shared cache CAS, P3-X2 timeout policy ergonomics, P3-G4 matrix gates, P3-G5 config includes | no evidence semantics change; schema bumps only for G4/G5; CACHED remains CACHED |
| P4 | P4-X3 richer requires, P4-X4 sandbox parity, P4-X5 plugin harness/docs | schema bumps as needed; fail-closed trust/provenance |

Dependency edges: P0-D1 -> P2-I1/I3 (shared finding model); P0-A1 independent; P1-B1 builds on selection/schedule/cache/guard planning; P1-B2 builds on existing mode data; P1-E1 independent; P1-A2 follows P0-C2/schema rules; P2-G1 builds on `select`/`depends_on`; P2-G2 builds on G1/B3 selection + run loop; P2-G3 builds on `schedule`/critical path; P2-I2 before P3-X1 (hard dependency); P3-X2 can ship before X1; P3-G4/G5 require schema/manifest/trust-hash review; P4-X4 before P4-X3 preferred (lower trust-surface risk). Delivery order is defined by §9 slices.

---

## 4. Work packages (implementation-grade)

### P0-C1 — Repo-local contributor/agent guidance
**Files:** `AGENTS.md` (new), optional `CONTRIBUTING.md`; update links from `llms.txt` only if needed.
**Content (must include):**
- Commands: `uv run pytest -q`, `uv run pytest -vxs tests`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `uv run llocal-ci --tier fast`.
- Style: spaces (ruff-managed), line length 100, dataclasses/frozen models, typed errors (`ConfigError`, etc.), stdlib-first, no new runtime deps without justification.
- Architecture map: `cli` dispatch, `config/schema` validation, `runner` execution/manifest, `registry` needs decisions, `cache/history/report`.
- Invariants from §1 and schema bump checklist.
- Test convention: tests in `tests/test_*.py`; keep tests real/fixture-based.
- **Agent loop rules (for Claude/Codex/OpenCode/Pi/agentic coding):** inspect before trust (`--list --verbose`, `--schema`); iterate with `llocal-ci --tier fast --fail-fast --json` (or `--only`); branch on exit code (1=fix code, 2=fix config/proof, 3=fix env/selection); never treat SKIP/CACHED/FLAKY/UNSTABLE as PASS; use `--no-cache` only when fresh evidence is required; do not auto-`--trust` without reviewing command changes.
**Acceptance:** docs-qa passes; instructions do not conflict with `pyproject.toml`/`ci.toml`; includes agent loop rules.

### P0-C2 — Config/schema ergonomics
**Files:** `config.py`, `schema.py`, `cli.py` (help/schema text), `tests/test_config.py`, `tests/test_schema.py`.
**Algorithm/behavior:**
- In config key validation, when encountering unknown key `k`:
  - compute `suggestions = difflib.get_close_matches(k, sorted(allowed), n=3, cutoff=0.6)` (stdlib `difflib`).
  - if suggestion exists: `unknown key 'tmeout' (did you mean 'timeout'?)`; else current message.
  - still raise `ConfigError` (no auto-accept).
- For schema-version-gated keys (future-key case): error must include `key`, `requires schema_version >= N`, `config declares M`, `tool supports {schema.SCHEMA}`.
- `--schema` output: include existing key/version list and a one-line bump rule (`bump schema.SCHEMA and add key to FEATURES in same commit`).
**Do not:** auto-rewrite `ci.toml`.
**Tests:**
- typo suggests `timeout`; nonsense key gives no suggestion; both exit/config error.
- future key reports required version/tool support.
- schema output contains bump rule.

### P0-D1 — Doctor / preflight mode
**Files:** `cli.py`, new `src/llocal_ci/doctor.py`, `tests/test_doctor.py` (plus small refactors in `cli.py` to reuse verbose planning).
**CLI:**
- Add `--doctor` (`action="store_true"`) in `Inspect` group with note: “validate config/tree/machine readiness without running gates”.
- Add `--strict` in `Inspect` or `Output/Run-adjacent`? (choose one group: `Inspect`) only affecting doctor exit (warnings become exit 2). Default off.
- `--doctor --json` supported (JSON document). `--doctor --events` refused.
- Selection flags honored: `--config/--tier/--only/--touches` (same as run selection) to scope checks.
**Refactor (required):** extract `cli._list_verbose` per-gate planning into a reusable helper returning structured rows, e.g. `collect_gate_plan(project, gate, root) -> dict` in `cli.py` or `doctor.py`, so doctor and verbose list cannot drift.
**Doctor data model (internal):**
```python
@dataclass(frozen=True)
class Finding:
    severity: str   # "error" | "warning" | "note"
    code: str       # stable id, e.g. "config.unknown_key", "touches.no_match"
    gate: str = ""  # empty for project-level
    message: str = ""
    detail: dict[str, object] = field(default_factory=dict)
```
**Checks (in order):**
1. Config load/resolve (`config.load`, and `cli._resolve_uses(project, config_path)` — the `uses`-resolution helper lives in `cli.py`, not `config.py`) — errors from these are `error`.
2. Gate selection (`project.tier(expression)` — there is no `select_tier` function; the API is the `Project.tier` method in `config.py`, honoring `--only`/`--touches`) — empty selection => `warning` (`exit 3` not used; doctor is a diagnostic mode).
3. Per gate:
   - `contract.findings(gate)` => `warning` code `contract.proves`.
   - `coverage.undeclared_inputs(project.gates)` — signature takes the whole project-gate tuple and returns `list[Undeclared]`, not a per-gate call; call once per project and filter findings to this gate => `warning` `touches.undeclared_input` (advisory; same evidence as coverage).
   - touches globs: for each pattern in `gate.touches`, `glob.glob(root/pattern, recursive=True)` filtered to files; zero total matches => `warning` `touches.no_match`.
   - falsify: if present, target file exists and contains `find` exactly once? (`count == 1` required for safe mutation) else `error` `falsify.target_missing`/`falsify.not_unique`; `replace` != `find` — config validates only that `falsify` is a string->string table; it does *not* check `find != replace`, so this is a new doctor check (`error` `falsify.noop_mutation`), not a duplicate of a load-time check.
   - command path hints (conservative): tokenise `shlex.split` best-effort; ignore on parse failure. For tokens that look like repo-relative paths (`./*`, `src/*`, `tests/*`, `scripts/*`, `*.py`, `*.sh`, `*.toml`) and contain no shell glob chars, if path missing => `warning` `command.missing_path`.
   - needs probe via `registry.decide` (or probe directly) => `note`/`warning` `needs.unavailable` with reason; not an error.
   - guard DSN check via existing guard logic (`_list_verbose` logic) => `error` `guard.refused` for refusal, `note` for pass.
   - sandbox plan via `sandbox.plan` => `note` with `confined/unconfined` and reason.
   - ~~`cache_on_observed` true and no touches => warning~~ **dropped: unreachable.** `config.load` already raises `ConfigError` for `cache_on_observed` without `touches`, so doctor can never observe this state.
4. Duplicates/resources: duplicate names already rejected; overlapping exclusive resource is fine (that’s the lease). Warn on suspicious resource format? no, avoid noise.
**JSON shape:**
```json
{"kind":"doctor","exit_code":0,"project":"...","config":"...","selected":N,
 "counts":{"error":0,"warning":1,"note":3},
 "findings":[{"severity":"warning","code":"...","gate":"...","message":"...","detail":{}}]}
```
**Exit code:** `0` no errors (warnings allowed) unless `--strict` and warnings>0 => `2`. Any error => `2`. Config load/resolve failure => `2`.
**`cli.py` dispatch:** handle before run selection executes gates; do not run gates; do not require trust acknowledgement. Add to JSON refusal exemption for `--json` but keep `--events` refused.
**Tests:**
- clean fixture => exit 0, no errors.
- missing falsify find string => error exit 2.
- touches matches nothing => warning.
- guard refusal surfaced as error.
- `--json` document has `kind/exit_code`; `--events` refused.
- does not execute subprocess gate commands (monkeypatch subprocess.run to fail if called).

### P0-D2 — Explain / provenance mode
**Files:** `cli.py`, new `src/llocal_ci/explain.py`, `tests/test_explain.py`.
**CLI (fixed, no ambiguity):**
- `--explain` (`action="store_true"`) in `Inspect` group. No positional gate argument.
- Gate scope uses existing `--only GATE` (repeatable) and/or `--tier/--touches` selection; default is all selected gates.
- `--run-id` already exists (default `latest`). `--json` supported; `--events` refused.
- `--planned` NOT added. Rule:
  - if recorded run resolves (`--run-id`, default latest): explain recorded run provenance.
  - if no recorded runs exist: fall back to planned explanation from config + selection and print a note "no recorded runs; showing planned explanation" (exit 0 when plan produced).
**Data sources:** `report.latest`/manifest loading (`json.loads`), `runner.Run`-equivalent manifest dict, `config.load` + `project.tier(expression)` (no `select_tier` exists)/`registry.decide`/`schedule.schedule`, `cache.key` (no cache reads needed), `sandbox.plan`, `trust.unacknowledged`.
**Recorded explanation row per gate:**
```json
{"name":"x","status":"CACHED","reason":"...","detail":"...","attempts":1,
 "seconds":0.0,"start_offset":0.0,"cached_from":"...","quarantined_until":"",
 "contract_breach":false,"cancelled":false,"inputs":"<hash>",
 "requirements":[...],"log":"...","why":"cached: identical declared inputs; original run <id>"}
```
`why` is deterministic text derived from status/reason fields (no guessing).
**Planned explanation row:**
```json
{"name":"x","selected":true,"selection":"tier:fast","would_skip":"","would_skip_reason":"",
 "wave":0,"depends_on":[...],"resource":"","touches":[...],"cacheable":true,
 "cache_key":"<hash>|null","guard":"passes|REFUSES","sandbox":"confined|unconfined","trust":"acknowledged|changed|no-record"}
```
**Exit:** `0` when explanation produced; `2` bad args/missing named gate/run-id; `3` no recorded runs and no planned context? (prefer `2` for explicit missing run-id, `3` for no history when default latest absent but planned fallback may exist).
**Tests:** recorded manifest with CACHED/FLAKY/UNSTABLE/SKIP/QUARANTINED/contract breach renders correct why; planned mode does not execute commands; JSON/exit_code.

### P0-A1 — Agent capabilities / discovery JSON
**Motivation.** Agentic coding tools (Claude/Codex/OpenCode/Pi/custom agents) need a stable, machine-readable description of what this llocal-ci build can do without scraping help text.

**Design.**
- Add `--capabilities` (`action="store_true"`) in `Inspect` group. Supports `--json` only when emitting its own JSON document; `--events` refused.
- Output JSON document (default human text also allowed, but JSON is the agent contract):
```json
{"kind":"capabilities","exit_code":0,
 "tool":{"name":"llocal-ci","version":"<tool_version()>","schema":<SCHEMA>},
 "exit_codes":{"0":"verified (pass/cached/quarantined)","1":"gate failed","2":"config/invocation/proof error","3":"nothing verified"},
 "result_states":["PASS","FAIL","SKIP","CACHED","FLAKY","UNSTABLE","QUARANTINED"],
 "result_states_note":"QUARANTINED is a field combination (quarantined_until non-empty on an existing status), not a Result.status constant; never emit a QUARANTINED status literal.",
 "tiers":["fast","default","e2e","a11y","live","security","docker"],
 "needs":["db","redis","docker","network","spicedb"],
 "denies":["network"],
 "shipped_gates":{"ratchet":"llocal_ci.gates.ratchet","secrets":"llocal_ci.gates.secrets"},
 "features":{...schema.FEATURES...},
 "agent_commands":{"inspect":"llocal-ci --list --verbose","fast":"llocal-ci --tier fast --fail-fast --json","select":"llocal-ci --touches <base> --json","explain":"llocal-ci --explain --json"}}
```
- Values must come from code constants (`schema.SCHEMA/FEATURES/SHIPPED_GATES`, `config.TIERS/NEEDS/DENIES`, `runner.Run` exit constants) — no duplicated literals.
- No config required (works before config load, like `--schema`); if config present may optionally include project name but not required.
**CLI dispatch (fixed):** handle like `--schema`: after JSON-refusal block is passed (exempted) and before config load. Do not require `ci.toml`.
**Files:** `cli.py`, `tests/test_capabilities.py` (or `test_schema.py`), `README.md`, `llms.txt`.
**Tests:** `--capabilities --json` returns exit 0 and required keys; values match constants; works in dir with no `ci.toml`; `--events` refused; no config read.

### P1-E1 — JUnit / SARIF export
**Files:** `cli.py`, new `src/llocal_ci/export.py`, `tests/test_export.py`, `README.md`, `llms.txt`.
**CLI:**
- `--junit [PATH]` (`nargs="?" const="-"`) and `--sarif [PATH]` in `Output` group.
- Operate on recorded run (`--run-id`, default latest), like `--report/--attest`. Add to inspection/mode handling (not a run-producing mode).
- `--json`/`--events` refusal applies as usual (these are not JSON run modes; they emit their own formats).
**JUnit mapping (fixed):**
- Root `<testsuites name="llocal-ci" tests=T failures=F errors=E skipped=S time=...>`
- One `<testsuite name="{project}" ...>` per run.
- One `<testcase name="{gate}" classname="{project}" time="{seconds}">` per gate.
- Status mapping:
  - `PASS`: no child.
  - `CACHED`: no failure child; `<properties><property name="llocal_ci.status" value="CACHED"/><property name="llocal_ci.cached_from" value="..."/></properties>` and `<system-out>` note.
  - `FLAKY`: `<failure message="FLAKY: passed on retry" type="flaky">detail</failure>`? No - flaky passed after retry; but calling failure would mislead. Better: pass testcase with properties `status=FLAKY attempts=N`; this preserves "not plain pass" in properties while not breaking JUnit consumers. Include `<system-out>` with reason.
  - `UNSTABLE`: `<failure message="UNSTABLE" type="unstable">...</failure>` (it fails the run).
  - `SKIP`: `<skipped message="{reason}"/>`.
  - `QUARANTINED`: `<skipped message="QUARANTINED until {date}: {reason}">` plus property `status=QUARANTINED` (quarantined failure is excused for exit but still reported).
  - `FAIL`: `<failure message="{detail/reason}" type="fail|timeout|contract_breach|cancelled">` with redacted log tail in `<system-out>`/`<system-err>`; use `redact_log`.
- Always escape XML (`xml.sax.saxutils.escape` / `xml.etree` not necessary; stdlib `html.escape` is HTML, so use `xml.sax.saxutils.escape` for XML text and quote escaping for attrs).
- Include `<properties>`: run_id, commit, tree, config, exit_code.
**SARIF 2.1.0 minimal structure (fixed):**
```json
{"version":"2.1.0","$schema":"https://json.schemastore.org/sarif-2.1.0.json",
 "runs":[{"tool":{"driver":{"name":"llocal-ci","informationUri":"https://github.com/opencode-ai/llocal-ci","rules":[...]}},"results":[...],"invocations":[...]}]}
```
- One rule per finding type: `llocal-ci/gate/fail`, `llocal-ci/gate/unstable`, `llocal-ci/gate/skip`, `llocal-ci/gate/contract-breach`, `llocal-ci/gate/quarantined`, `llocal-ci/contract/proves`, `llocal-ci/coverage/undeclared-input`, `llocal-ci/guard/refused`.
- Result fields: `ruleId`, `level` (`error` for FAIL/UNSTABLE/contract breach/guard refused; `warning` for quarantined/proves/undeclared-input; `note` for skip/cached/flaky metadata if emitted), `message.text`, `locations` only when a concrete file/line is known (from log parsing or known finding detail); otherwise omit locations (do not fabricate).
- Do not emit SARIF result for plain PASS. CACHED may be omitted or note-level with property; prefer omission to reduce noise.
- Physical location URI: repo-relative POSIX path.
**Implementation:** build from manifest dict via `history` helpers, `report._tail`/`report._resolve_log`, and `runner.redact_log` (it lives in `runner.py`; `report.py` imports it).
**Tests:** parse XML with `xml.etree.ElementTree`; validate SARIF required keys present; status mapping cases; redaction applied; missing run => exit 2.

### P1-E2 — Trend / regression summary
**Files:** `cli.py`, new `src/llocal_ci/trend.py` (or extend `history.py` with pure functions), `tests/test_trend.py`.
**CLI:** `--trend` (`action="store_true"`) in `Inspect` group, `--since <value>` default `last-green` where value is `last-green`, a positive integer N (runs), or a run id. `--json` supported; `--events` refused.
**Dispatch:** before config load (read-only history mode, like `--history/--clusters`); uses `--run-dir` or default `.ci-runs` beside config path resolution without parsing config.
**Algorithm:**
- Load run manifests newest-first via existing manifest discovery.
- Define window A = runs since `last-green` (first run with exit_code==0) or N recent runs. Window B = previous same-size window.
- Per gate: compute pass/fail/flake/unstable rates, median/p95 duration from `durations`/manifest seconds. Delta = A-B.
- Flag regressions: new failures (fail in A, no fail in B), flaky increase > 0.1 absolute, p95 duration increase > 25% and absolute > 2s (reuse/adapt `history.slow_gates` threshold logic but explicit).
- No history => exit 3 with truthful message.
**JSON:** `kind, exit_code, window, gates:[{name,rate_a,rate_b,delta,...}], regressions:[...]`.
**Tests:** fixture manifests produce deterministic deltas; no-history exits 3.

### P1-E3 — Notify artifact links
**Files:** `config.py`, `schema.py`, `notify.py`, `cli.py`, `tests/test_notify.py`, `tests/test_config.py`.
**Schema change (required):** add optional notify key `include` (list of strings from allowed set `{"run_dir","report","attest","web"}`) in `NOTIFY_KEYS`; bump `schema.SCHEMA` by +1 and add `include` to `FEATURES`. Backward compatible (missing => default empty).
**Config validation:** `include` must be list of unique known values.
**Payload:** extend `notify.Payload`/`payload_for` to accept optional artifact refs dict; include in `text()` and JSON webhook body when present. Never include secrets/tokens.
**CLI wiring:** when `--notify` used with `--report`/`--attest`/`--serve-live`, pass generated paths/URL.
**Tests:** old config loads; unknown include value errors; payload contains paths; no token leakage.

### P1-A2 — ci.toml JSON Schema + stable output schema docs
**Motivation.** Agentic coding tools generate/validate config and parse outputs reliably when schemas are explicit.

**Design.**
- Add generated `docs/schema/ci-config.schema.json` (JSON Schema draft 2020-12 or 2019-09; pick one and record it) describing `ci.toml` structure: top-level keys, gate fields, types, enums (`tier/needs/denies/kind/events`), and `schema_version` minimum/current.
- Add `docs/schema/run.schema.json` (or `docs/schema/output-schemas.md`) documenting JSON outputs for run (`--json`), doctor, explain, trend, capabilities (kind/exit_code/required fields).
- Add `llocal-ci --schema --json`? Optional; but `--schema` currently prints text and is in inspection list refused for --json. Simpler: keep `--schema` text and add `--capabilities --json` (P0-A1) plus schema files in docs. Avoid overloading existing flags.
- Generation rule: schema file is generated/checked by a small script (`scripts/gen_config_schema.py`) or a test that asserts schema enums match `config.TIERS/NEEDS/DENIES/NOTIFY_KEYS/GATE_KEYS`/`schema.FEATURES`. No runtime dep.
**Files:** `docs/schema/*.json`, `scripts/gen_config_schema.py` (optional), `tests/test_schema_docs.py`, `README.md`, `llms.txt`.
**Tests:** test loads schema JSON and asserts enum sets equal code constants; validates sample config shape (minimal stdlib/json checks, no jsonschema dep).
**Acceptance:** schema files stay in sync via test; agents can use them for config generation/validation.

### P2-I1 — Touches/input-truth hardening
**Files:** `coverage.py` (or `doctor.py`), `cli.py`, `tests/test_coverage.py`, `tests/test_doctor.py`.
**Algorithm (conservative):**
- Reuse `coverage.undeclared_inputs()` as-is.
- Add `command_path_references(command: str) -> set[str]`:
  - parse with `shlex.split(command, posix=True)`; on `ValueError` return empty set.
  - ignore tokens starting with `-` or containing `://`.
  - accept tokens matching `^(?:\./|src/|tests/|scripts/|docs/|ci\.toml|pyproject\.toml|Makefile|package\.json|go\.mod|Cargo\.toml)\S*` or ending with known file suffixes (`.py,.sh,.toml,.yml,.yaml,.json,.ts,.tsx,.rs,.go`).
  - normalize `./` prefix; ignore `$PWD`, `$`-expansions.
  - return candidates that exist under project root as files or dirs.
- Add `missing_touch_declarations(gate, root)` returning findings for referenced paths not covered by any touches glob (`globs.matches`/`fnmatch` semantics must match `select`/cache behavior; reuse same matcher).
- Add `empty_touch_globs(gate, root)`.
- Surface in doctor as warnings (`touches.command_ref`, `touches.no_match`). Do not change run exit behavior by default.
**Tests:** detects `uv run python scripts/ci_register.py` when touches omit scripts; ignores URLs/flags; no-match glob warns.

### P2-I2 — `cache_on_observed` safety
**Motivation.** `cache_on_observed` can serve a green result for a tree that would fail if a gate reads a file only on the failing branch (documented hazard in `cache.py`/README).

**Verified current mechanism (must preserve):**
- CLI loads recorded observations via `observe.load_recorded(run_dir)` and passes only `can_see_reads()` traces to `run_gates(observed=...)`.
- Runner looks up `reads = (observed or {}).get(gate.name, ())` and passes them to `cache.lookup()`.
- If `cache_on_observed` is true but no traced reads are recorded, CLI prints a note and the gate is not cached. This is the existing over-invalidation baseline.

**Design (fixed, no new decision):**
- Preserve existing rule: no traced observation => no observed-cache hit/store. Never use SNAPSHOT/NONE as read evidence.
- Make reason explicit in result detail when `cache_on_observed` is set but no usable trace exists: `observed cache unavailable: no traced read record (run --observe)`.
- Add additive manifest/result fields: `observed_reads_count` (int, default 0), `observed_reads_digest` (str, default `""`) = sha256 of sorted observed read paths (or "" when none). This records what was keyed.
- In `cache.store`/entry metadata (if extended), store `observed_paths_digest` for observed-keyed entries; on lookup require it matches current observed paths digest (same as key inputs) — defense in depth.
- Doctor warning `cache.observed_hazard` when `cache_on_observed=true`: "observed-cache is opt-in; safe only when read set is stable across pass/fail branches; requires traced --observe record." Severity warning.
- Optional hardening (same slice): invalidate recorded observed trace when gate's command/env/touches fingerprint changes (store fingerprint alongside observe record). If not implemented, doctor warns "trace may be stale". Implementer should choose the stale-fingerprint hardening if low-risk; otherwise warn.
**Tests:**
- no traced observation => gate not CACHED; detail/note present.
- traced observation present => CACHED on identical inputs.
- observed read set differs (one extra file read/content changed) => cache miss.
- snapshot-only observation (can_see_reads false) is ignored.
- old manifests without new fields still load.

### P2-I3 — Observe drift surfacing
**Files:** `doctor.py`, `history.py` (or `observe.py`), `cli.py`, `tests/test_observe.py`/`test_doctor.py`.
**Design:**
- **Reuse the existing record, do not add a second path.** `observe.record()` already persists per-gate observations to `<run_dir>/observed.json` (`gate/method/reads/writes/why`), replacing the previous record, and `observe.load_recorded(run_dir)` reads them back. A separate `<run_dir>/observe/<gate>.json` would create two truth sources. Doctor reads via `load_recorded` and runs `observe.discrepancies()` (the function is named `discrepancies`, not `compare`) to compare declared touches to observed reads/writes: report undeclared reads/writes as warnings.
- If no observe data, emit no finding.
- Label finding with run_id/timestamp.

### P3-X1 — Shared content-addressed cache
**Files:** `cache.py`, `cli.py`, `config.py`, `schema.py`, `runner.py`, `tests/test_cache.py`.
**CLI/config:** `--cache-dir PATH` (CLI) overrides default; optional config key `[cache] dir = "..."` or top-level `cache_dir` requires schema bump (prefer one key: top-level `cache_dir` string, schema bump + FEATURES + TOP_KEYS). Env interpolation not required.
**CAS layout (fixed):**
- root: `<cache_dir>/entries/<sha256>.json` (metadata) and `<cache_dir>/objects/` not needed (result is small JSON).
- key is full sha256 hex (not truncated to 16) for shared-store collision resistance; local cache may keep existing name scheme for compat or migrate. Recommendation: use `sha256` hex for new cache_dir mode, keep old behavior when using default run-dir cache.
**Atomic write algorithm (required):**
1. `mkdir(parents=True, exist_ok=True)`.
2. write JSON to temp file `.<name>.tmp-<pid>-<rand>` in same directory.
3. `flush()` + `os.fsync(fd)`.
4. `os.replace(tmp, final)`.
5. on failure, best-effort remove temp; return miss on read errors.
**Concurrency:** atomic replace makes writers safe; readers tolerate missing/partial (temp file not visible at final name).
**No behavior change:** CACHED remains CACHED; manifest records `cached_from` and `cache_source`.
**Prune:** `--cache-prune --cache-dir ... --max-age-days N` (optional; if added, explicit mode). v1 can omit prune.

### P3-X2 — Timeout/adaptive policy ergonomics
**Files:** `runner.py`, `history.py`, `cli.py`, `doctor.py`, `config.py/schema.py` (only if config keys added), tests.
**v1 (no schema bump):** improve reporting only.
- In `--json` run output / manifest, add additive `timeout_source` and `timeout_seconds` per gate result (or run metadata). Need to capture from runner decision point.
- In summary, print `timeout=<n>s (<source>)` for slow/timed-out/adaptive cases.
- `doctor` warns when gate has >=10 samples and p99*1.5 > default but adaptive not enabled (advisory).
**v2 (schema bump, optional):** `timeout_max_seconds` / `timeout_min_seconds` per gate. Not required in v1.

### P4-X3 — Richer cross-repo requires
**Files:** `requires.py`, `config.py`, `schema.py`, `cli.py`, `runner.py`, tests.
**Schema bump:** extend requirement allowed keys (currently `repo,gate,sha,signer`) with `max_age_days` (int >=0) and/or `require_signed` (bool) only if needed. Prefer `max_age_days` and existing `signer`.
**Validation:** `max_age_days` int; `sha` min length unchanged.
**Resolution:**
- existing checks remain.
- if `max_age_days` set, compare manifest stamp (`history.stamp_of`) age to now; stale => `ok=False` with detail `evidence is stale (N days old, max M)`.
- if `signer` set, existing signature verification remains mandatory (already).
- unreachable/missing/stale/unverified => FAIL (same severity class as unmet).
**No opt-out for stale in v1.**
**Tests:** stale fails; fresh passes; backward compat for existing requires.

### P4-X4 — Sandbox parity & honesty
**Files:** `sandbox.py`, `cli.py`, `tests/test_sandbox.py`.
**Backend order (fixed):**
- macOS: `sandbox-exec` (existing).
- Linux: `bwrap` if present (existing). No other enforced backend in v1.
- else unconfined with reason including platform and missing tool.
**Improvements:**
- include backend name in `Plan` detail/reason (`confined: sandbox-exec profile` / `confined: bwrap --unshare-net`).
- doctor/list-verbose show backend.
- optional detection of `unshare`/`systemd-run` for reporting only (`available but not used`) — no enforcement claim.
**Do not:** claim landlock/seccomp enforcement unless implemented and tested.

### P4-X5 — Gate-plugin ergonomics / harness
**Files:** `docs/plugins.md` (or `docs/gates.md`), `src/llocal_ci/testing.py` (small helpers, optional), `tests/test_plugin_harness.py`.
**Contract (document):**
- entry point group: `llocal_ci.gates`, name = `uses` id, value = importable module.
- gate module invoked as `python -m <module> --project-root <root> --config <config>` (resolved by CLI).
- must read config path passed; must exit 0 on pass, 1 on check failure, 2 on config/usage error.
- should emit clear stdout/stderr; must not depend on CWD except project-root.
**Harness helpers (stdlib/pytest-friendly):**
- `resolve_uses(project, config_path)` reuse (or expose existing function).
- fixture to run module with `--project-root/--config` in temp dir and assert exit code/output.

---

## 5. Cross-cutting implementation details

### 5.1 CLI dispatch rules (exact)
- For every new flag: add argparse arg in correct group, add `_NOTES` entry, keep `--search` working.
- Update JSON refusal block in `cli.py` (currently around the `inspection` list / `--json --events` refusal):
  - any mode that answers a question (not a run stream) must be in the `inspection` list so `--events` is refused.
  - for `--json`, exempt only modes that emit their own JSON document (all such modes must emit `kind` + `exit_code`):
    ```python
    json_doc_modes = {"doctor","explain","trend","capabilities","plan","list","history","health","coverage","timeouts","cost","clusters","order"}
    if inspection and args.events:
        ... refuse ...
    if inspection and args.json and not (set(inspection) <= json_doc_modes):
        ... refuse ...
    ```
  - add modes to `json_doc_modes` only when their JSON schema is implemented and tested.
  - this keeps existing behavior unchanged for all other inspection modes.
- Dispatch order (before run execution / before trust-gated run path): handle `capabilities` before config load (like `--schema`); handle `trend` before config load (read-only history mode, like `--history/--clusters`); handle `doctor` after config load+resolve and selection but before trust-gated execution; handle `explain` after config load/selection (planned) and/or manifest resolution (recorded) but before trust-gated execution. None may execute gate commands.
- `--doctor/--explain/--trend/--capabilities` must not execute declared commands and must not require trust acknowledgement.

### 5.2 JSON document schema (new modes)
All mode JSON documents include:
- `kind`: mode name (`doctor|explain|trend|capabilities|plan|list|history|health|coverage|timeouts|cost|clusters|order`)
- `exit_code`: int (matches process)
- `project`, `config` when available
- mode-specific payload (`findings`/`gates`/`regressions`/`clusters`/etc.)

This keeps `--json` machine-consumable without overloading run-manifest schema. Run JSON remains `run.as_dict()`.

### 5.3 Manifest compatibility
- Additive fields only. Missing fields defaulted in readers.
- Do not rename/remove existing fields (`gates[].status/seconds/reason/detail/...`, top-level counts/exit_code).
- New fields proposed: gate-level `observed_inputs`, `observed_reads_count`, `timeout_source`, `timeout_seconds_applied`, `cache_source`; top-level none required.

### 5.4 Atomic file writes (required for cache and any new durable state)
Use this helper (new `src/llocal_ci/fs.py` or in `cache.py`):
```python
def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid4().hex}")
    fd = os.open(tmp, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try: os.unlink(tmp)
        except FileNotFoundError: pass
```
(Use stdlib `uuid`/`secrets` for temp name; `uuid4().hex` is fine.)

### 5.5 Redaction / secret safety
Reuse `runner._redact_env` / `guard._redact` / `runner.redact_log` for logs and env-like values. Exports (JUnit/SARIF/notify), doctor/explain JSON, and any new output must pass log tails through `redact_log` and must not emit raw DSN passwords/secret env values. Use the same redaction rules as verbose list/manifest.

### 5.6 Path normalization
Use repo-relative POSIX paths (`path.relative_to(root).as_posix()`) in manifests/reports/exports. Reuse `observe._relative`/glob matching semantics where applicable.

---

## 6. Test plan (must exist per slice)

### P0
- `tests/test_doctor.py`: clean config exit 0; missing falsify target exit 2; no-match touches warning; guard refusal error; JSON shape; no subprocess execution.
- `tests/test_explain.py`: recorded run explanation for PASS/CACHED/FLAKY/UNSTABLE/SKIP/QUARANTINED/contract breach; planned fallback; missing run-id exit 2.
- `tests/test_config.py`/`test_schema.py`: typo suggestion; future-key message.

### P1
- `tests/test_export.py`: JUnit XML parses; status mapping properties; SARIF 2.1.0 required keys/ruleIds; redaction; missing run exit 2.
- `tests/test_trend.py`: window math deterministic; no-history exit 3.
- `tests/test_notify.py`: include artifacts in payload; no secret leakage.

### P2
- `tests/test_coverage.py`: command path refs and no-match globs.
- `tests/test_cache.py`: observed-read difference invalidates; snapshot-only observer prevents observed-cache; atomic write survives temp file.
- `tests/test_observe.py`: drift surfaced from fixture observe record.

### P3/P4
- `tests/test_cache.py`: shared cache dir hit/miss across run dirs.
- `tests/test_requires.py`: stale evidence fails; signed/age constraints.
- `tests/test_sandbox.py`: backend selection/reporting; confined only when enforced.

Regression commands:
```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run llocal-ci --tier fast
```

---

## 7. Docs updates per slice

- `README.md`: new flags/modes, semantics, examples.
- `llms.txt`: agent workflows for doctor/explain/exports/cache safety.
- `--help-all` notes + search terms.
- `docs/plugins.md` for P4-X5.

---

## 8. SOTA / algorithm notes (selected, justified)

- **SARIF 2.1.0** (OASIS): use minimal compliant structure (`version`, `$schema`, `runs[].tool.driver`, `results[]` with `ruleId/level/message/locations` as available). Do not invent locations. Source: OASIS SARIF 2.1.0 spec / Microsoft SARIF tutorials.
- **JUnit XML**: Jenkins/xUnit-compatible shape (`testsuites/testsuite/testcase/failure/error/skipped/system-out/properties`). Map non-standard states via properties + explicit messages (no silent collapse). Sources: Jenkins JUnit/XUnit conventions, pytest junitxml behavior.
- **Config typo suggestion**: `difflib.get_close_matches` (stdlib, Ratcliff/Obershelp similarity) with `cutoff=0.6, n=3` — deterministic, no deps.
- **Atomic CAS/cache writes**: temp-file + fsync + atomic rename (`os.replace`) prevents partial JSON on crash; content-addressed names by SHA-256.
- **Sandboxing**: prefer kernel-enforced bwrap network namespace on Linux when present; report unconfined otherwise. Do not claim seccomp/landlock enforcement without real implementation.
- **Selection/input truth**: conservative static path tokenization + observed-trace evidence (strace/dtruss when available) + snapshot drift; advisory before enforcement to avoid false positives.

---

## 9. Delivery slices (recommended, with concrete sequence)

Order rationale: discovery/preflight first (agent value), then debug/plan/interop, then correctness hardening before shared cache, then watch/graph ergonomics, then low-risk observability/cache, then schema-heavy ecosystem work.

### Slice A (first PR) — no run semantics change
1. **P0-C1**: add `AGENTS.md` (commands/style/invariants/schema checklist + agent loop rules for Claude/Codex/OpenCode/Pi).
2. **P0-C2**: edit `config.py`/`schema.py` error messages + `difflib.get_close_matches`; update `tests/test_config.py`/`tests/test_schema.py`; update `--schema` text in `cli.py`.
3. **P0-A1**: add `--capabilities --json` (machine-readable tool/schema/exit-code/result-state contract from code constants); add `tests/test_capabilities.py`; docs/llms update.
4. **P0-D1**:
   - create `src/llocal_ci/doctor.py` with `Finding` dataclass + `collect(project, config_path, gates, run_dir)` returning findings and summary.
   - refactor `cli._list_verbose` planning into reusable helper (e.g. `gate_plan(project, gate) -> dict`) used by both verbose list and doctor.
   - add `--doctor` and `--strict` args in `cli.py` Inspect group + `_NOTES` entries.
   - add JSON refusal carve-out per §5.1.
   - dispatch doctor after config load/selection; print human report or JSON doc.
   - add `tests/test_doctor.py`.
   - update `README.md` and `llms.txt`.
5. Run: `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run llocal-ci --tier fast`.

### Slice B (agent debug + dry-run)
1. **P0-D2**: add `src/llocal_ci/explain.py`, `--explain` flag, JSON carve-out, `tests/test_explain.py`, docs.
2. **P1-B1**: add `src/llocal_ci/plan.py` + `--plan --json` dry-run execution plan (no gate execution); tests/docs.
3. **P1-B3**: add `--changed`/`--staged` selectors in `select.py`/`cli.py`; tests/docs.

### Slice C (interop + inspection JSON)
1. **P1-E1**: add `src/llocal_ci/export.py` with `render_junit(manifest, run_dir)` and `render_sarif(manifest, run_dir)`; add `--junit/--sarif` flags; tests/docs.
2. **P1-B2**: add JSON documents for read-only inspection modes (`list/history/health/coverage/timeouts/cost/clusters/order`) with `kind+exit_code`; tests/docs.
3. **P1-A2**: add `docs/schema/ci-config.schema.json` + output-schema docs; add sync test against code constants; docs/llms update.

### Slice D (correctness hardening before shared cache)
1. **P2-I1**: extend `coverage.py` with conservative path-ref checks + no-match touches; wire into doctor; tests.
2. **P2-I2**: add manifest observed-input fields; make observed-cache miss when reads unavailable; atomic cache writes; tests.
3. **P2-G1**: affected propagation `--affected direct|deps` (reverse-dependency closure over `depends_on`); tests.

### Slice E (local dev loop + graph)
1. **P2-G2**: watch mode (`--watch`, stdlib polling + debounce) rerunning affected/selected gates; tests/docs.
2. **P2-G3**: graph export (`--graph json|dot`); tests/docs.
3. **P3-X2**: timeout source reporting fields; doctor advisory (reporting-only v1, no schema bump).

### Slice F (shared cache + integrations)
1. **P3-X1**: `--cache-dir` + CAS atomic store; tests. (Requires D complete.)
2. **P1-E3**: schema bump for notify `include`; notify payload artifact links; tests.
3. **P1-E2**: add `trend.py` + `--trend/--since`; tests/docs.

### Slice G (trust/ecosystem/schema-heavy)
1. **P4-X4**: sandbox backend reporting; tests (bounded local hardening).
2. **P4-X3**: requires freshness/signature schema+validation; tests.
3. **P3-G4**: matrix gates (schema bump, deterministic expansion, trust-hash over resolved config).
4. **P3-G5**: config includes (schema bump, deterministic merge, trust hash over fully resolved config).
5. **P4-X5**: plugin docs/harness.

Each slice must be mergeable alone with tests/docs/help.

---

## 10. Decisions (fixed; no engineer choice required)

1. **Doctor strictness:** default exit `0` on warnings; `--strict` makes warnings exit `2`. Errors always exit `2`.
2. **JUnit mapping:** `PASS`=pass; `CACHED`=pass + properties (`llocal_ci.status=CACHED`, `cached_from`); `FLAKY`=pass + properties (`llocal_ci.status=FLAKY`, attempts); `UNSTABLE`=failure; `FAIL`=failure; `SKIP`=skipped; `QUARANTINED`=skipped + properties (`llocal_ci.status=QUARANTINED`, until). Never represent CACHED/FLAKY as plain PASS with no property.
3. **Explain source:** recorded run when available (`--run-id`, default latest); if no recorded runs, planned explanation with note, exit `0`.
4. **Cache hash:** default run-dir cache keeps existing behavior; shared `--cache-dir` uses full SHA-256 content-addressed filenames. Atomic writes required.
5. **Requires stale policy:** stale/missing/unverified evidence is FAIL. No override flag in v1.
6. **New-mode JSON:** `doctor/explain/trend/capabilities/plan` and inspection read-only modes support `--json` document (`kind`,`exit_code`) where specified; `--events` remains run/watch stream only.
7. **Linux sandbox:** enforced backend is `bwrap` only; otherwise unconfined with reason. No fake enforcement.

---

## 11. Verification evidence (code reviewed)

This revision was checked against: `cli.py` (arg groups, JSON refusal block, dispatch), `runner.py` (`Result/Run`, `exit_code`, `as_dict`, `write_manifest`, `_emit`), `config.py` (`Gate/Project`, key sets, notify), `schema.py` (`SCHEMA/FEATURES/SHIPPED_GATES`), `registry.py` (needs decisions), `cache.py` (key/lookup/store, observed_key), `history.py` (manifest loading, pass-rate semantics), `report.py` (latest/tail/redaction), `metrics.py` (exposition), `coverage.py` (`undeclared_inputs`), `contract.py` (`findings`), `observe.py` (`Observation/compare`), `requires.py` (Requirement/resolve), `sandbox.py` (`plan/copy_ignore`), `trust.py` (config hash), `notify.py` (payload/target), `web.py` (server constraints), and `README.md`/`ci.toml`/`llms.txt`.

## 12. Competitive-analysis-driven additions (from docs/research/2026-12-08-local-ci-competitive-analysis.md)

Research basis: primary docs for Dagger/Earthly/Turborepo/Nx/Taskfile/GitLab runner, plus secondary act/lefthook/just references. Goal: close agent/monorepo UX gaps without abandoning evidence-first determinism.

### P1-B1 — Dry-run execution plan JSON (`--plan --json`)
**CLI:** `--plan` (`action="store_true"`) in Inspect group. Supports `--json` (document `kind:"plan"`, `exit_code`); `--events` refused. No gate execution, no trust-gated command execution.
**Plan document (fixed fields):**
```json
{"kind":"plan","exit_code":0,"project":"...","config":"...","selection":{"tier":"...","only":[...],"touches":"...","changed":false,"staged":false,"affected":"direct"},
 "gates":[{"name":"...","selected":true,"reason":"tier:fast","wave":0,"depends_on":[...],"resource":"...",
   "resolved_command":"...","needs":[...],"need_status":{"db":"ok"},"guard":"passes|refused","sandbox":{"confined":false,"reason":"..."},
   "timeout_seconds":1800,"timeout_source":"default|declared|adaptive","cache":{"status":"hit|miss|disabled|unkeyed","key":"...","would_reuse":"..."},
   "touches":[...],"env_keys":[...]}],
 "counts":{"selected":N,"skipped":M}}
```
**Rules:** reuse existing config/selection/registry/sandbox/cache-key/timeout logic; never execute gate commands and never require `--trust`. Capability probes (existing `registry` TCP/binary checks) are allowed; they are read-only checks. Never include secret env values (keys only or redacted values as existing verbose-list does). `cache.status=hit` means a matching cache entry exists now for the computed key; `unkeyed` means no stable key (no touches/falsify/observed constraint as per cache rules). 
**Exit:** 0 plan produced; 2 config/selection/guard-resolution error; 3 empty selection.
**Files:** `cli.py`, `plan.py` (new), `tests/test_plan.py`, README/llms.

### P1-B2 — Inspection JSON coverage
**CLI:** add `--json` support for read-only inspection modes: `--list`, `--history`, `--health`, `--coverage`, `--timeouts`, `--cost`, `--clusters`, `--order`. `--events` refused.
**Behavior:** each mode emits one JSON document with `kind` (`list|history|health|coverage|timeouts|cost|clusters|order`) and `exit_code` matching process exit; human output unchanged without `--json`.
**Implementation:** factor existing mode renderers into data+render functions (same as D1 refactor); JSON uses data shape.
**Files:** `cli.py` plus relevant modules (`history.py`, `cost.py`, `coverage.py`, `critical.py` as needed), tests per mode.

### P1-B3 — `--changed` / `--staged` selectors
**CLI:** `--changed` (`action="store_true"`) and `--staged` (`action="store_true"`) in Run group. Mutually exclusive with each other and with `--touches` (exit 2 if combined).
**Semantics (fixed):**
- `--changed`: `git diff --name-only --diff-filter=ACMR HEAD` union `git ls-files --others --exclude-standard` (dedup/sort). Includes unstaged + untracked; does not require a base ref.
- `--staged`: `git diff --name-only --cached --diff-filter=ACMR`.
- Return `None` when git command fails / not a git repo (unknown) — caller must refuse with exit 2 ("cannot determine changed files").
- Feed resulting file list through existing `select._matches`/`globs.matches` logic; do not create a second matcher. Factor a helper `select_gates(gates, files) -> tuple[Gate,...]` used by both `affected()` and new selectors.
**Exit:** unknown file set => 2. Known empty set => selection may be empty (normal exit 3).
**Files:** `select.py` (add `changed_worktree_files(root)`, `staged_files(root)`, `select_gates(gates, files)`), `cli.py`, tests.

### P2-G1 — Affected propagation (`--affected direct|deps`)
**CLI:** `--affected` choices `direct|deps` (default `direct`). Applies only when selection came from diff/touches/changed/staged.
**Algorithm (fixed):**
```python
def with_dependents(declared: tuple[Gate,...], selected: tuple[Gate,...]) -> tuple[Gate,...]:
    wanted = {g.name for g in selected}
    changed = True
    while changed:
        changed = False
        for g in declared:
            if g.name in wanted: continue
            if any(dep in wanted for dep in g.depends_on):
                wanted.add(g.name); changed = True
    return tuple(g for g in declared if g.name in wanted)
```
Deterministic (declaration order preserved), no duplicates. Combined with existing `with_dependencies` (includes prerequisites) as needed: when diff-selecting, compute `direct = affected_by_files`; then `selected = with_dependents(declared, direct)` if deps mode; then `selected = with_dependencies(declared, selected)` to ensure prerequisites present.
**Files:** `select.py` or `schedule.py` (`with_dependents`), `cli.py`, tests.

### P2-G2 — Watch mode (`--watch`)
**CLI:** `--watch` (`action="store_true"`) in Run group. `--interval` float seconds default `1.0`, min `0.2`. Compatible with `--tier/--only/--changed/--staged/--touches/--affected/--json/--events/--fail-fast/--jobs/--no-cache`.
**Behavior (fixed):**
- initial run immediately (normal run semantics).
- then poll for filesystem changes by snapshotting `(relpath, mtime_ns, size)` over repo tree, excluding `.git`, run dir, and `sandbox.SCRATCH_EXCLUDES` plus project `copy_excludes`.
- debounce: after change detected, sleep `interval` and re-scan once; run only if snapshot still stable.
- on change, recompute selection using current selector (`--changed/--staged/--touches/--affected`) and run selected gates. If selector is `--touches BASE`, keep same base and recompute changed_files.
- each cycle writes normal run dir/manifest.
- SIGINT/Ctrl-C: stop watch loop cleanly, print "watch stopped", exit 0.
**Safety:** no gate execution without existing trust/guard checks; trust is checked once at startup and again if config hash changes on reload? (v1: check at startup only; if config file mtime/hash changes, stop with exit 2 and message "config changed; restart watch after review").
**Files:** `watch.py` (new), `cli.py`, tests.

### P2-G3 — Graph export (`--graph json|dot`)
**CLI:** `--graph` choices `json|dot` in Output group; uses current selection. Read-only, no execution.
**JSON:** `{"kind":"graph","exit_code":0,"gates":[...],"nodes":[{"name","tier","resource","depends_on","wave","critical_path":bool}],"edges":[{"from","to","type":"depends_on"}]}`
**DOT:** `digraph llocal_ci { ... }`; deterministic node/edge order (declaration order). Escape labels/IDs. Mark critical path nodes with `color="red"` / `penwidth=2` (if critical path computed).
**Files:** `graph.py` (new), `cli.py`, `tests/test_graph.py`.

### P3-G4 — Matrix gates (schema bump)
**Config:** gate field `matrix` (table of string -> list[string|int|bool], non-empty). Expansion creates gates named `<name>[<k>=<v>,...]` in deterministic lexicographic key order and cartesian-product value order.
**Substitution:** replace exact `{key}` tokens in `run`, `proves`, `resource`, `touches[]`, `depends_on[]`, and gate `env` values. Unknown `{...}` tokens left untouched; unknown matrix key reference is config error.
**Schema:** bump SCHEMA/FEATURES; add `matrix` to `GATE_KEYS`; validate no duplicate expanded names, empty matrix, or conflicting generated names.
**Trust:** hash over fully resolved expanded gates (post-substitution).

### P3-G5 — Config includes (schema bump)
**Config:** top-level `include = ["path.toml", ...]` resolved relative to the including file.
**Merge (deterministic):**
- load includes in order, recursively (forbid cycles).
- scalars (`project`, `schema_version`, `require_falsification`, `scan_dsns`): local wins if set.
- `env`: deep-merge dict, local key wins.
- `gates`: concatenate included then local; duplicate gate name => ConfigError.
- notify/cost/ratchet/secrets/copy_excludes: local wins when present; otherwise inherited.
**Trust:** hash over fully resolved final gate/config execution fields.

**Non-goals (explicit):** no hosted-CI workflow emulation (act/GitLab exec parity), no mandatory containers/services, no LLM-driven runner decisions.

## 13. Per-feature acceptance checklist

- [ ] Invariants §1 preserved.
- [ ] Schema checklist §5.1/§4 in old plan completed when keys changed.
- [ ] CLI help/notes/`--search` updated.
- [ ] JSON/exit-code contract verified (including 2/3 paths).
- [ ] Old manifest/config compatibility verified.
- [ ] Unit tests added; full gates green.
- [ ] README + `llms.txt` updated.
- [ ] No secret/DSN leakage in new outputs.
