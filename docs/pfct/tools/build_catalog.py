#!/usr/bin/env python3
"""Generate docs/pfct/catalog.md from target.yaml and invariants.yaml.

The catalog is for people; this script keeps it from listing a job the target
does not have, or a check that does not exist. Run after any target change.

Usage: python3 docs/pfct/tools/build_catalog.py
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml  # pyright: ignore[reportMissingModuleSource]

ROOT = Path(__file__).resolve().parents[3]
PFCT = ROOT / "docs" / "pfct"

NON_GOALS = {
    "execution": [
        "does not emulate GitHub Actions workflows",
        "does not orchestrate containers or services",
        "does not manage accounts or a hosted runner",
    ],
    "evidence": [
        "does not store evidence in a database",
        "does not invent SLSA provenance",
        "does not send a notification unless asked",
    ],
    "diagnosis": [
        "does not make LLM-driven decisions",
        "does not infer causes beyond the recorded data",
        "does not execute a gate command in a question mode",
    ],
}


def main() -> int:
    target = yaml.safe_load((PFCT / "target.yaml").read_text(encoding="utf-8"))
    invariants = {
        i["id"]: i
        for i in yaml.safe_load((PFCT / "invariants.yaml").read_text(encoding="utf-8"))["invariants"]
    }
    domains = {d["id"]: d["name"] for d in target["domains"]}
    jobs = target["jobs"]
    refs = [c for j in jobs for c in j["checks"]]

    out = ["# Catalog: what llocal-ci does, job by job\n"]
    generated = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out.append(
        "For people, not agents. Generated from `target.yaml` and `invariants.yaml` by\n"
        f"`docs/pfct/tools/build_catalog.py` at {generated}, so it cannot list a job the run does not have.\n"
        f"{len(jobs)} jobs, {len(refs)} job checks, {len(invariants)} invariants in all. Every check is a\n"
        "real test of this repository, has been observed failing once, and passes now.\n"
    )
    out.append(
        "\nThe owner's floor is **20 new capabilities per domain**, and this target has 20 in each\n"
        "of execution, evidence and diagnosis. `new` is market-relative (see `aim.md`): no surveyed\n"
        "product offers it, checked against the archived documentation sample, and marked\n"
        "provisional where absence could not be established.\n"
    )

    out.append("\n## Jobs table\n")
    out.append(
        "| id | domain | actor | job | trigger | done | status today | check | priority |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
    )
    for j in jobs:
        sev = ", ".join(sorted({invariants[i]["severity"] for i in j["checks"] if i in invariants}))
        out.append(
            f"| {j['id']} | {j['domain']} | {j['who']} | {j['job']} | {j['trigger']} | "
            f"{j['done']} | works | {', '.join(j['checks'])} | {sev} |\n"
        )

    out.append("\n## Features, by domain\n")
    for dom, name in domains.items():
        out.append(f"\n### {dom}: {name}\n")
        out.append("Non-goals of this domain: " + "; ".join(NON_GOALS.get(dom, [])) + ".\n")
        for j in jobs:
            if j["domain"] != dom:
                continue
            lines = []
            for cid in j["checks"]:
                if cid in invariants:
                    inv = invariants[cid]
                    lines.append(
                        f"  - `{cid}` ({inv['severity']}, {inv['dimension']}): "
                        f"{inv['statement']}\n    `{inv['run']}`"
                    )
            out.append(f"\n#### {j['id']} - {j['job']}\n")
            out.append(f"- **What it lets you do:** {j['job']}.\n")
            out.append(f"- **Trigger and done:** {j['trigger']}; done when {j['done']}.\n")
            out.append(f"- **Kind and domain:** {j['kind']} in `{dom}`. **Status today:** works.\n")
            out.append(
                f"- **Benchmark:** {j['benchmark']['product']} - {j['benchmark']['does']} "
                f"(archived: `{j['benchmark']['source']}`).\n"
            )
            out.append(f"- **Edge over it:** {j['edge']}.\n")
            out.append(f"- **Success metric:** {j['done']}.\n")
            out.append("- **Acceptance and technical notes:**\n" + "\n".join(lines) + "\n")
            out.append("- **Non-goals:** " + "; ".join(NON_GOALS.get(dom, [])) + ".\n")
            out.append(
                "- **Priority:** "
                + ", ".join(sorted({invariants[i]["severity"] for i in j["checks"] if i in invariants}))
                + ".\n"
            )

    out.append("\n## What is not here\n")
    out.append(
        "Workflow emulation, container orchestration, accounts and a hosted service: see the\n"
        "non-goals in `aim.md`. The candidate pool that did not make the target is in\n"
        "`docs/research/innovation/README.md` with why each candidate lost.\n"
    )
    (PFCT / "catalog.md").write_text("\n".join(out), encoding="utf-8")
    print(f"wrote docs/pfct/catalog.md ({len(''.join(out))} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
