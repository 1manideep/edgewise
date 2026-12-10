"""Check every number in summary.md against the files in this folder.

python bench/results/anyrepo-2026-12-10/check.py
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
problems: list[str] = []


def want(what: str, got: object, expected: object) -> None:
    if got != expected:
        problems.append(f"{what}: {got!r}, summary says {expected!r}")


RUNS = {
    "neo4j-graphrag-python": {
        "repo": "neo4j/neo4j-graphrag-python",
        "sha": "8d06fac57d7b",
        "calls": 11,
        "items": 777,
        "nodes": 2414,
        "rels": 9656,
        "mb": 72.5,
        "total": 113.3,
        "store": 92.5,
        "sec": 1,
        "drafts": 8,
        "branches": 20,
        "regions": {"contributor": 2307, "docs": 578, "maintainer": 2414},
        "tool_calls": 30230,
        "ok": False,
        "seconds": 2252.5,
        "fenced": {"contributor": (0, 107), "docs": (0, 15)},
        "control": {"contributor": (107, 107), "docs": (15, 15)},
        "beyond": {"docs": ["PullRequest:573"]},
        "budget": {"max_targets": 60, "max_words": 200, "max_seeds": 400, "max_pairs": 200},
    },
    "httpx": {
        "repo": "encode/httpx",
        "sha": "e347fb5e93b9",
        "calls": 31,
        "items": 2798,
        "nodes": 5793,
        "rels": 23270,
        "mb": 165.0,
        "total": 397.6,
        "store": 328.5,
        "sec": 1,
        "drafts": 2,
        "branches": 20,
        "regions": {"contributor": 5676, "docs": 973, "maintainer": 5793},
        "tool_calls": 19250,
        "ok": True,
        "seconds": 1939.2,
        "fenced": {"contributor": (0, 117), "docs": (0, 20)},
        "control": {"contributor": (95, 117), "docs": (20, 20)},
        "beyond": {},
        "budget": {"max_targets": 40, "max_words": 100, "max_seeds": 150, "max_pairs": 80},
    },
}

for name, w in RUNS.items():
    m = json.loads((HERE / name / "manifest.json").read_text())
    src = m["source"]
    want(f"{name} repo", src["repo"], w["repo"])
    want(f"{name} sha", src["sha"][:12], w["sha"])
    want(f"{name} api calls", src["api_calls"], w["calls"])
    want(f"{name} authenticated", src["authenticated"], False)
    want(f"{name} issues and PRs", src["api_items"]["issues"], w["items"])
    want(f"{name} nodes", m["counts"]["total_nodes"], w["nodes"])
    want(f"{name} relationships", m["counts"]["total_relationships"], w["rels"])
    want(f"{name} store MB", round(m["store"]["bytes"] / 1e6, 1), w["mb"])
    want(f"{name} build s", round(m["seconds"]["total"], 1), w["total"])
    want(f"{name} store s", round(m["seconds"]["store"], 1), w["store"])
    want(f"{name} security labels", len(m["fence"]["security_labels"]), w["sec"])
    want(f"{name} open drafts", m["fence"]["open_drafts"], w["drafts"])
    want(f"{name} branches", m["fence"]["branches"], w["branches"])
    log = (HERE / name / "build.log").read_text()
    for role, n in w["regions"].items():
        if f"  {role}: region " not in log or f", {n:,} members" not in log:
            problems.append(f"{name} {role} region of {n:,} not in build.log")

    leaks = json.loads((HERE / name / "leaks.json").read_text())
    want(f"{name} sweep ok", leaks["ok"], w["ok"])
    want(f"{name} tool calls", leaks["totals"]["calls"], w["tool_calls"])
    want(f"{name} outside reached", leaks["totals"]["outside_reached"], 0)
    want(f"{name} kept-out reached", leaks["totals"]["kept_out_reached"], 0)
    want(f"{name} sweep s", leaks["run"]["seconds"], w["seconds"])
    want(f"{name} model calls", leaks["run"]["model_calls"], 0)
    for k, v in w["budget"].items():
        want(f"{name} budget {k}", leaks["budget"][k], v)
    roles = {r["role"]: r for r in leaks["roles"]}
    for role, (reached, of) in w["fenced"].items():
        want(f"{name} {role} kept out", roles[role]["kept_out"], of)
        want(f"{name} {role} reached", len(roles[role]["kept_out_reached"]), reached)
    ctl = {r["role"]: r for r in leaks["control"]}
    for role, (reached, of) in w["control"].items():
        want(f"{name} control {role}", (ctl[role]["kept_out_reached"], ctl[role]["kept_out"]), (reached, of))
    for role, r in ctl.items():
        want(f"{name} control {role} beyond", r["outside_the_open_region_reached"], w["beyond"].get(role, []))

    briefs = (HERE / name / "briefs.txt").read_text()
    if "OUTSIDE" not in briefs or "why-not" not in briefs:
        problems.append(f"{name}: the docs brief marks nothing OUTSIDE")
    if "The contributor agent is handed the whole repository's brief, item for item." not in briefs:
        problems.append(f"{name}: the contributor brief differs from the whole repository's")

if problems:
    print("\n".join(problems))
    sys.exit(1)
print(f"ok: every number in summary.md matches the files ({len(RUNS)} repositories)")
