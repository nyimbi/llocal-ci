# Installation

## Requirements

- Python 3.11 or newer (the tool itself uses only the standard library).
- macOS or Linux for the full feature set. Confinement (`denies`) uses
  `sandbox-exec` on macOS and `bwrap` on Linux; without one, gates still run but
  the tool reports them as unconfined instead of pretending otherwise.
- `git` for diff-based selection, blame and replay modes.
- Optional: `cryptography` for signing and verifying manifests.

## Install the tool

From PyPI (once the package is published), as an isolated tool:

```bash
uv tool install llocal-ci
# or
pipx install llocal-ci
```

Add the signing extra with `uv tool install "llocal-ci[sign]"`.

From a checkout, with [uv](https://docs.astral.sh/uv/), installed editable so
every project on the machine shares one copy:

```bash
uv tool install --editable ~/src/pjs/llocal-ci
```

With signing support:

```bash
uv tool install --editable '~/src/pjs/llocal-ci[sign]'
```

From a checkout elsewhere, replace the path. With plain pip:

```bash
python3 -m pip install -e /path/to/llocal-ci
```

Verify the install by asking the build about itself. This works even with no
`ci.toml` present:

```bash
llocal-ci --capabilities --json
llocal-ci --schema
```

Both print the version, the config schema this build implements, and the gates
it ships.

## Set up a project

Create `ci.toml` at the root of the project you want to check:

```toml
project = "myproj"
schema_version = 18

[[gates]]
name = "lint"
run  = "uv run ruff check ."
tier = "fast"
proves = "the tree lints"
touches = ["src/**/*.py"]
```

Then from that project:

```bash
llocal-ci --doctor      # preflight: will this run work at all
llocal-ci --tier fast   # run the fast gates
```

`--doctor` executes no gate commands; it validates the config, globs, proofs,
guards and sandbox plan first.

## Where things are written

Runs, logs, manifests and the cache go to `.ci-runs/` in the project (or
`--run-dir PATH`). Add it to `.gitignore`: it is evidence about a machine, not
source. The trust record, `trust.json`, lives there too, so it is per checkout.

## Publishing (maintainers)

The package metadata lives in `pyproject.toml` (hatchling backend). Build and
check the distributions locally:

```bash
uv build                 # dist/llocal-ci-<version>-py3-none-any.whl + .tar.gz
uvx twine check dist/*
```

Publishing is done by `.github/workflows/publish.yml` on GitHub release, via
PyPI Trusted Publishing (OIDC, no stored token). One manual step is required
once on PyPI: add a trusted publisher for `llocal-ci` naming this repository,
the workflow `publish.yml`, and the `pypi` environment. After that, creating a
release on GitHub publishes the version.

## Upgrading

The tool is installed editable, so an upgrade is a `git pull` in its checkout.
A `ci.toml` that declares a `schema_version` newer than the installed build is
refused by name, which is the intended failure: update the tool, or lower the
declaration, but never run a config with declarations silently dropped.
