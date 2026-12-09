# Output schemas: the JSON documents this tool emits

Every machine-readable output of this tool is one of two shapes: the **run
document** (the manifest, the source of truth for a run) or a **mode
document** (a question answered before or without a run). Mode documents
always carry `kind` and `exit_code`, and `exit_code` always matches the
process exit. Human prose is never a contract; these shapes are.

## The run document (`--json`, manifests)

`Run.as_dict(project, config, code=...)`, written beside every run under
`.ci-runs/<run-id>/manifest.json` with the identity fields added:

| Field | Shape |
|---|---|
| `project`, `config` | string |
| `started`, `finished` | ISO-8601 string stamps |
| `exit_code` | integer, matches `$?` |
| `tree`, `commit` | string digests (the tree is the identity; the commit beside it) |
| `config_sha256` | string, first 16 hex of the config digest |
| `env` | object, values redacted (`***` for credential-shaped) |
| `gates` | array of gate results, below |

Each gate result: `name`, `status` (`PASS|FAIL|SKIP|CACHED|FLAKY|UNSTABLE`),
`seconds`, `reason`, `log`, `detail`, `timed_out`, `attempts`, `start_offset`,
`cached_from`, `quarantined_until`, `contract_breach`, `cancelled`, `inputs`,
`requirements`. Fields are additive: a reader must default missing fields,
never assume them.

`--events` streams one JSON object per line as gates start and finish; it is
a run-stream mode only and is refused by every question-answering mode.

## Mode documents

| `kind` | Flag | Payload |
|---|---|---|
| `capabilities` | `--capabilities --json` | `tool{name,version,schema}`, `exit_codes`, `result_states` (+quarantine note), `tiers`, `needs`, `denies`, `shipped_gates`, `features`, `agent_commands` |
| `doctor` | `--doctor --json` | `project`, `config`, `selected`, `counts{error,warning,note}`, `findings[{severity,code,gate,message,detail}]` |
| `explain` | `--explain --json` | `mode` (`recorded|planned`), `run_id` (recorded), `note` (planned fallback), `gates[]`: recorded rows carry `status/reason/why/...`; planned rows carry `selected/selection/would_skip/wave/depends_on/cacheable/cache_key/guard/sandbox/trust` |
| `plan` | `--plan --json` | `selection{tier,only,touches,changed,staged,affected}`, `gates[{name,selected,reason,wave,depends_on,resource,resolved_command,needs,need_status,guard,sandbox,timeout_seconds,timeout_source,cache{status,key,would_reuse},touches,env_keys}]`, `counts{selected,skipped}` |
| `list` | `--list --json` | `gates[{name,tier,proves,run,depends_on,resource,timeout,needs}]`; with `--verbose`, plus `guard`, `sandbox{confined,reason}`, `env_keys`, `contract` |
| `history` | `--history --json` | `gates[{name,runs,observed,pass_rate,flake_rate,median_seconds,p95_seconds,health}]`, `slow`, `damaged`, `note` (when empty) |
| `health` | `--health --json` | `gates[{name,score,verdict,why}]`, `damaged`, `unproven` |
| `coverage` | `--coverage --json` | `holes[{gates,claim,support,moved,reason}]`, `examined` (count), `undeclared[{gate,path,why}]` |
| `timeouts` | `--timeouts --json` | `gates[{name,timeout,source}]`, `thin` |
| `cost` | `--cost --json` | `runs`, `wall_seconds`, `total`, `costs[{gate,seconds,runs,resource,weight,weighted,unreadable}]`, `unmeasured`, `damaged` |
| `clusters` | `--clusters --json` | `clusters[{gate,count,runs,first_seen,causes,chronic}]`, `note` (when empty) |
| `order` | `--order --json` | `edges[{gate,depends_on,support,total,reason,already_declared}]`, `note` (when empty) |
| `trend` | `--trend [--since VALUE] --json` | `window{since,baseline_run_id,size_a,size_b}`, `gates[{name,window_a,window_b,delta}]` (rates/durations per window), `regressions[{gate,kind,message}]` |

Exit semantics are the modes' own and are carried in `exit_code`: doctor
errors are `2` (warnings `0` unless `--strict`); coverage is `1` for an
undeclared input, `3` for no comparable history; history/clusters/order are
`3` when no readable history exists; a named `--run-id` that cannot be read
is `2`; an empty selection is `3`.

## Config schema

`docs/schema/ci-config.schema.json` is generated from the code constants by
`scripts/gen_config_schema.py` and re-generated-and-compared by
`tests/test_schema_docs.py`. It is a projection of `config.py`/`schema.py`,
never a second source of truth. Regenerate after any schema bump:

```bash
python3 scripts/gen_config_schema.py
```

The `x-features` extension maps each config key to the schema version that
introduced it, the same table `schema.FEATURES` holds, for consumers that
read the schema file directly.