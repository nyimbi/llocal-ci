# Gate plugins (`uses = "<name>"`)

`llocal-ci` resolves a gate's `uses` through the Python entry-point group `llocal_ci.gates`.

## Contract

- Entry point group: `llocal_ci.gates`
- Entry point name: the `uses` id referenced in `ci.toml`
- Entry point value: importable module (or module:function) providing the gate implementation module invoked by the runner.

When a gate declares `uses = "name"`, the CLI resolves it to a module command equivalent to:

```bash
python -m <module> --project-root <root> --config <ci.toml>
```

The gate module must:

- accept `--project-root` and `--config` (the config path passed by the tool)
- read its settings from the passed config path
- exit `0` on pass, `1` on check failure, `2` on config/usage error
- emit clear stdout/stderr diagnostics
- not depend on the current working directory except through `--project-root`

## `ci.toml`

```toml
schema_version = 18

[[gates]]
name = "my-gate"
uses = "my-gate"
tier = "fast"
```

`run` and `uses` are mutually exclusive; a gate must declare one of them.

## Minimal test harness

```python
import subprocess, sys
from pathlib import Path

def run_gate(module: str, project_root: Path, config: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, "--project-root", str(project_root), "--config", str(config)],
        capture_output=True,
        text=True,
        check=False,
    )
```

Use a temp project root + temp `ci.toml`, then assert exit code/output. Real fixtures only; no mocks.
