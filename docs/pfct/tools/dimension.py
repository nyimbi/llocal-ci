#!/usr/bin/env python3
"""Dimension the llocal-ci source tree for the PFCT architecture inventory.

Measures, per module, with the tools already on the machine (stdlib AST +
`git log`, nothing installed): physical lines, functions, the largest function,
import in/out degree, commits in the last 180 days, and whether a test file
names the module. Prints a Markdown table and a JSON blob to paste into the
inventory.

Usage: python3 docs/pfct/tools/dimension.py [--json]
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src" / "llocal_ci"
TESTS = ROOT / "tests"
WINDOW = "180 days ago"


def imports_of(path: Path) -> set[str]:
	out: set[str] = set()
	tree = ast.parse(path.read_text(encoding="utf-8"))
	for node in ast.walk(tree):
		if isinstance(node, ast.ImportFrom) and node.module:
			# Relative imports (`from . import config`, level > 0) name a module
			# of this package too; skipping them reported every module as
			# having zero importers.
			out.add(node.module.split(".")[0])
		elif isinstance(node, ast.Import):
			for alias in node.names:
				out.add(alias.name.split(".")[0])
	return out


def functions_of(path: Path) -> list[tuple[str, int]]:
	tree = ast.parse(path.read_text(encoding="utf-8"))
	out: list[tuple[str, int]] = []
	for node in ast.walk(tree):
		if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
			span = (node.end_lineno or node.lineno) - node.lineno + 1
			out.append((node.name, span))
	return out


def churn(path: Path) -> int:
	done = subprocess.run(
		["git", "-C", str(ROOT), "log", f"--since={WINDOW}", "--oneline", "--", str(path)],
		capture_output=True, text=True, check=False,
	)
	return len(done.stdout.splitlines())


def main() -> int:
	modules = sorted(SRC.rglob("*.py"))
	in_degree: dict[str, int] = {m.stem: 0 for m in modules}
	imports: dict[str, set[str]] = {}
	for module in modules:
		imports[module.stem] = imports_of(module)
	for name, deps in imports.items():
		for dep in deps:
			if dep in in_degree:
				in_degree[dep] += 1
	test_files = [t.read_text(encoding="utf-8", errors="replace") for t in sorted(TESTS.glob("test_*.py"))]
	rows = []
	for module in modules:
		rel = module.relative_to(SRC)
		lines = len(module.read_text(encoding="utf-8").splitlines())
		funcs = functions_of(module)
		largest = max(funcs, key=lambda f: f[1]) if funcs else ("", 0)
		named = sum(1 for body in test_files if module.stem in body)
		rows.append({
			"module": str(rel),
			"lines": lines,
			"functions": len(funcs),
			"largest": f"{largest[0]} ({largest[1]} lines)",
			"imports_out": sorted(imports[module.stem] & in_degree.keys()),
			"imported_by": in_degree[module.stem],
			"churn_180d": churn(module),
			"test_files_naming_it": named,
		})
	rows.sort(key=lambda r: -r["lines"])
	if "--json" in sys.argv:
		print(json.dumps(rows, indent=2))
		return 0
	print("| module | lines | functions | largest | imports out | imported by | churn 180d | test files |")
	print("|---|---|---|---|---|---|---|---|")
	for r in rows:
		print(
			f"| `{r['module']}` | {r['lines']} | {r['functions']} | {r['largest']} | "
			f"{', '.join(r['imports_out']) or '-'} | {r['imported_by']} | {r['churn_180d']} | "
			f"{r['test_files_naming_it']} |"
		)
	total = sum(r["lines"] for r in rows)
	print(f"\n{len(rows)} modules, {total} physical lines (comments and blanks included).")
	print("Tool: Python 3 ast + git log, run 2026-12-13.")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
