# Roadmap — phased implementation with dependency graph

Sequencing principle: **repair the ways the tool can lie, then make it worth running more
often.** A capability built on a runner that can report green for a gate that measured
nothing inherits that defect, and the more capable the tool looks the less the defect is
noticed. Phases 0 and 1 are therefore prerequisites for everything after them, and they are
short.

Every phase has an **exit criterion that can fail**. A phase whose exit criterion is "the
tests pass" is not a phase; it is a hope.

Complexity notation: `n` = gates in the registry, `r` = runs in history, `L` = log bytes.

---

## Dependency graph

```
                    ┌──────────────────────────────────────────┐
                    │ PHASE 0 — close the fail-open paths       │
                    │ D1 D2 D3 D4 D6 D7                         │
                    │ (no prerequisites; ships alone)           │
                    └───────────────┬──────────────────────────┘
                                    │
                    ┌───────────────▼──────────────────────────┐
                    │ PHASE 1 — evidence foundation             │
                    │ C15 manifest · C16 run history · F37 json │
                    └───────┬───────────────────────┬──────────┘
                            │                       │
        ┌───────────────────▼───────┐   ┌───────────▼──────────────┐
        │ PHASE 2 — scheduler        │   │ PHASE 3 — falsifiability │
        │ B7 graph · B8 parallel     │   │ A1 falsify contract      │
        │ B9 leases · D2 timeouts    │   │ A3 canary ledger         │
        │ B11 diff selection         │   │ A6 exit-code contract    │
        └───────────┬───────────────┘   └───────────┬──────────────┘
                    │                               │
        ┌───────────▼───────────────┐   ┌───────────▼──────────────┐
        │ PHASE 4 — diagnosis        │   │ PHASE 5 — security       │
        │ D22 attribution            │   │ E29 env allowlist        │
        │ D23 clustering             │   │ E30 DSN pattern guard    │
        │ D24 new-vs-known           │   │ E32 discovered DSNs      │
        │ D26 health scoring         │   │ E34 log redaction        │
        │ D27 quarantine             │   │ E35 run-dir hygiene      │
        └───────────┬───────────────┘   └───────────┬──────────────┘
                    │                               │
                    └───────────┬───────────────────┘
                                │
                    ┌───────────▼──────────────────────────────┐
                    │ PHASE 6 — composition and ecosystem       │
                    │ H48 cross-repo contracts · H49 schema     │
                    │ negotiation · H50 entry-point gates       │
                    │ C18 signing · C19 attestation             │
                    └──────────────────────────────────────────┘
```

**Hard edges** (a node cannot start before its predecessor lands):

| Edge | Why |
|---|---|
| Phase 1 → Phase 2 | Parallel execution is unobservable and undebuggable without a per-run manifest. Two gates interleaving in one terminal is noise. |
| Phase 1 → Phase 3 | The canary ledger (A3) is a consumer of run history (C16). |
| Phase 1 → Phase 4 | Every diagnosis capability is a query over history. |
| Phase 2 → Phase 4 | D22 (bisect) needs a scheduler that can run a gate subset in a scratch worktree; B7+B8 provide it. |
| Phase 2 → Phase 5 | E29 (env allowlist) and E32 (DSN discovery) change what a gate can see, and both must be validated under parallel execution where two gates share a resource. |
| Phase 0 → everything | The guard bypass (D1) and the measurement-of-nothing defects (D3, D4, D6) are inherited by every later capability. |

**Soft edges** (recommended order, not blocking): A6 before A1 (the exit-code contract is
the cheaper half of the same idea); D26 before D27 (scoring identifies what to quarantine);
E30 before E32 (the pattern guard is a superset of the three named variables).

---

## Critical path

```
D1 ─► C15 ─► B7 ─► B8 ─► D22 ─► H48
     6h     1.5d   1.5d   2d     1.5d      ≈ 8.5 days
```

The critical path runs through the guard fix, the manifest, the graph, parallelism,
attribution, and cross-repo contracts. Every other item in phases 2–5 hangs off this spine
in parallel and does not extend it.

Two observations that matter more than the total:

1. **The critical path's first two nodes are 2 days combined and unblock everything.** D1 is
   hours; C15 is a day and a half. Nothing else on the path can start before them.
2. **Phase 3 is entirely off the critical path.** Falsifiability (A1) is the highest-value
   capability in this document and it blocks nothing and is blocked by nothing except
   Phase 1's history. It can proceed in parallel with Phase 2 from day 2. If one stream has
   to be cut, cut Phase 4 — not Phase 3.

---

## Phase 0 — Close the fail-open paths

**Duration:** 1–2 days. **Prerequisites:** none. **Blocks:** all.

| Item | File:line | Change |
|---|---|---|
| D1 | `guard.py:61-68`, `guard.py:104` | Percent-decode the database name before the denylist comparison |
| D2 | `runner.py:182-190` | `timeout=` per gate; a timeout is FAIL, and the process *group* is killed |
| D3 | `registry.py:61-62` | Parse and validate `SPICEDB_ENDPOINT` at config load; a probe never raises |
| D4 | `ratchet.py:52-92` | Non-zero exit with unparseable stdout is a measurement failure, not a count of 0 |
| D6 | `secrets.py:95-96` | A missing report after a zero exit is an error, not an empty result |
| D7 | `secrets.py:228-240` | Catch `RuntimeError` in `main`; report it as the gate's structured failure |

**Exit criterion — each one a canary, each one watched to fail:**

- `psql "postgresql:///postgre%73"` reaches `postgres`; `guard_dsn` on the same DSN raises.
  (The canary is the *bypass shape*, per D1 — the plain-name test already passes and is
  what let this survive.)
- A gate running `sleep 3600` fails within its timeout, and `pgrep -f pytest` afterwards
  shows no orphan — proving the process group was killed, not just the shell.
- `SPICEDB_ENDPOINT=localhost:abc llocal-ci --tier fast` exits 2 with a config message and
  runs the fast gates. Today it exits on an uncaught `ValueError` and runs nothing.
- `ratchet` with a check whose command is `exit 2` exits 2, not 0.
- `secrets` with an unwritable report path exits 2, not 0.

**Risk.** D2's timeout is the only change here that can break working projects — a
legitimately long gate starts failing. Mitigate with a generous default (30 min), a
per-gate override in `ci.toml`, and a run that reports `timeout` distinctly so the operator
knows to raise it rather than to investigate the gate.

---

## Phase 1 — Evidence foundation

**Duration:** 2–3 days. **Prerequisites:** Phase 0. **Blocks:** Phases 2–6.

- **C15 run manifest** — `manifest.py`; git SHA, dirty-tree content hash, tool version,
  resolved commands, redacted effective env, per-gate timing and exit.
- **C16 append-only history** — `.ci-runs/<utc>-<sha>/` instead of the overwritten
  `{name}.log` at `runner.py:177`. This is D17: the failing run's log is destroyed by the
  re-run you did to read it.
- **F37 JSON output** — `--json` over `Run`/`Result` (`runner.py:48-86`).
- **F38 event stream** — one JSON object per line, on the stdout already line-buffered at
  `cli.py:71-73`.

**Exit criterion.** Two runs of the same tree produce manifests whose gate results match
and whose timings differ; the second run's directory does not overwrite the first. A
`--json` consumer can read pass/fail/skip without parsing prose. Every `Result` carries a
`run_id`.

**Complexity.** Manifest write is O(n) in gates. History growth is O(r·n) files; mitigated
by C17 (content-addressed logs) if disk becomes an issue — but do not build C17 until
measured, since r·n for a 40-gate registry run 20×/day is 800 files/day and the
content-addressing is a day of work to avoid a problem that may not exist.

---

## Phase 2 — Scheduler

**Duration:** 4–6 days. **Prerequisites:** Phase 1. **Blocks:** Phase 4.

- **B7 dependency graph** — `depends_on`; topological sort in a new `graph.py`;
  `config.py:149-157` validates every named dependency resolves. A cycle is a config error
  at load, not a hang at run time.
- **B8 parallel execution** — bounded worker pool; logs already go to separate files
  (`runner.py:177`), so isolation is already there.
- **B9 resource leases** — `resource = "db:wakili_svc"`; same-resource gates serialise,
  different-resource gates parallelise.
- **D2 timeout integration** — timeouts become a scheduler concern (a timed-out gate frees
  its lease).
- **B11 diff-based selection** — `touches = ["services/**"]` ∩ `git diff --name-only`.

**Exit criterion.** Wakili's default tier completes in less wall-clock than the sum of its
gates, with byte-identical per-gate results to a sequential run of the same tier — the
equivalence is the test, and it must be run on the real 332-line `ci.toml`, not a fixture.
Two gates declaring the same `resource` never overlap (asserted by a gate that writes a
lock file and fails if it finds one).

**Complexity.** Wall-clock O(Σ t_i) → O(critical path). Selection O(n) → O(|affected|).

**Risk — this is the highest-risk phase.** Parallel execution turns a deterministic tool
into a concurrent one, and the recorded incident (a killed `ci.sh` leaving `pytest` running
against the same Postgres, producing a `DeadlockDetectedError` in an unrelated table) is
exactly the shape of failure a naive pool introduces. Two mitigations, both mandatory:
resource leases land *with* parallelism, not after; and the equivalence test above runs
against the real registry. Do not ship B8 without B9.

---

## Phase 3 — Falsifiability

**Duration:** 3–4 days. **Prerequisites:** Phase 1. **Parallel with:** Phase 2.

- **A6 exit-code contract** — `Gate.exits: tuple[int, ...]`, checked at `runner.py:193`.
  Cheapest item in the document; do it first.
- **A1 per-gate falsifiability** — `falsify = { mutate, expect }`; apply in a scratch
  worktree, assert non-zero.
- **A3 canary ledger** — `.ci-runs/canary.jsonl`; flag a gate whose canary predates its last
  modification.

**Exit criterion.** Every gate in Wakili's registry has either a passing falsification
record or is listed as `UNFALSIFIED` in the summary. Point the harness at a gate known to
be blind (a gate running `true`) and confirm it reports `UNFALSIFIED` — the harness must be
watched failing on a planted defect before it is trusted. A gate whose file changed after
its last canary is flagged on the next run.

**Complexity.** O(n · t_gate) for a full falsification sweep — expensive, so it runs on a
schedule or on `--falsify`, never on every run. The per-run cost is O(1): compare mtimes
against the ledger.

**Why this is the highest-value phase.** The recorded incidents include a `make ci` target
that was a no-op because `ci/` was a directory, a workflow in a directory GitHub does not
read, a `GROUPS` shell variable collision that ran zero of four groups and exited 0, a
`grep -v` filter that hid the files the check owned, and a canary whose mutation was a
superstring of the asserted text. Five separate gates, green for months, verifying nothing.
A1 is the only capability in this document that detects that class automatically.

---

## Phase 4 — Diagnosis

**Duration:** 4–5 days. **Prerequisites:** Phases 1 and 2. **Blocks:** nothing.

- **D23 failure clustering** — normalise signatures, cluster over history.
- **D24 new-vs-known classification** — `NEW` vs `KNOWN` with first-seen run.
- **D22 failure attribution** — bisect the diff in a scratch worktree.
- **D26 gate health scoring** — pass rate, flake rate, duration trend, canary age.
- **D27 quarantine with expiry** — `QUARANTINED` status, bounded, forces resolution.
- **D25 blame mapping**, **D28 causal ordering proposals**, **F40 duration regression**.

**Exit criterion.** A failure introduced in a synthetic commit is classified `NEW` and the
changed file is named; the same failure reproduced on a second run is classified `KNOWN`
with the first run's id. A gate quarantined for N days fails again on day N+1.

**Complexity.** Clustering O(r · s) in runs × signature length; attribution O(log |diff|)
gate runs (the bisect), which is why it is opt-in rather than automatic.

---

## Phase 5 — Security posture

**Duration:** 3–4 days. **Prerequisites:** Phases 1 and 2. **Blocks:** nothing.

- **E29 environment allowlist** — build `gate_env` from declared vars + allowlist instead of
  `**os.environ` (`runner.py:156-162`).
- **E30 DSN pattern guard** — match `*_URL`/`*_DSN`/`*_CONN` rather than the three names at
  `runner.py:32`.
- **E32 discovered-DSN scanning** — scan tracked config for connection strings and check
  each with `guard_dsn`.
- **E34 log redaction** — run the gitleaks ruleset over the printed tail.
- **E35 run-dir hygiene** — `.gitignore`, mode 0700.
- **E31, E33, E36** as capacity allows.

**Exit criterion.** A gate running `env` cannot see an operator variable that is not on the
allowlist or declared. A project adding `REPLICA_DATABASE_URL` pointing at a protected
database fails the guard with no code change to the tool. A DSN hardcoded in a test module
is refused before the gate runs — this is the case the environment guard structurally
cannot cover, and the recorded incident (ten test modules hardcoding the production DSN,
two seeding prod while the app read a scratch database) is exactly it.

**Risk.** E29 will break gates that implicitly rely on inherited variables. Mitigate by
running it in report-only mode first: build the restricted env, diff it against the current
one, print what a gate would lose, and require an explicit opt-in for a week.

---

## Phase 6 — Composition and ecosystem

**Duration:** 4–6 days. **Prerequisites:** Phases 1–5.

- **H49 schema negotiation** — `schema_version` in `ci.toml`, checked at `config.load`
  (`config.py:95`). Do this *first* in the phase: the tool is installed editable and shared
  by every project (README:15-19), so the first project to use a Phase 2–5 key against an
  older installed tool fails silently today.
- **H48 cross-repo gate contracts** — `requires = { repo, gate, sha }` resolved from the
  local attestation store. *(Implemented: `requires.py`, schema 11. The manifest now records
  the commit beside the tree digest, because a requirement pins a commit and the tree digest
  folds in the working-tree status. An unmet requirement is a FAIL, checked before the cache;
  an unsigned manifest satisfies one and says so, and a named `signer` makes it strict.)*
- **C18 signing**, **C19 attestation export**, **H50 entry-point gate discovery**
  (`cli.py:18-21`).

**Exit criterion.** A `ci.toml` using `falsify` against a tool that does not support it
fails at load with a message naming the key and the version, instead of running without it.
A gate in repo A requiring a gate in repo B passes when B's attestation is present at the
declared SHA and fails with a clear reason when it is absent.

---

## Effort and ordering summary

| Phase | Days | Prereq | On critical path | Highest-value item |
|---|---|---|---|---|
| 0 | 1–2 | — | **yes** | D1 guard bypass |
| 1 | 2–3 | 0 | **yes** | C16 run history |
| 2 | 4–6 | 1 | **yes** | B8 + B9 parallelism with leases |
| 3 | 3–4 | 1 | no | A1 falsifiability |
| 4 | 4–5 | 1, 2 | no | D24 new-vs-known |
| 5 | 3–4 | 1, 2 | no | E32 discovered DSNs |
| 6 | 4–6 | 1–5 | **yes** (H48) | H49 schema negotiation |

**Total:** 21–30 days serial; **8–9 days to the end of the critical path** if phases 3, 4
and 5 run in parallel with 2. Phases 3–5 are independent of each other and of Phase 6.

**If only one week is available:** Phase 0, then Phase 1's C15+C16, then A6 and A1. That is
the guard fixed, the evidence kept, and the gates proven able to fail — the three things
that make every later claim trustworthy.

**If only one day is available:** D1, D2, D3, D4, D6. Five independent fail-open paths,
each a handful of lines, each with a canary that can be watched failing. Nothing else in
this document is worth doing on a tool that can report green for a gate that measured
nothing.
