#!/usr/bin/env python3
"""Relate 1.6.0's ``SHORTEST`` with predicates against Edgewise's level-by-level ``path`` search.

Relate 1.6.0 says shortest paths now honour relationship predicates at search speed (relate#1270,
relate#1316). Edgewise finds a ``path`` level by level (``shortest.py``, ``query.path_level``) because
Relate 1.5.0's ``ALL SHORTEST`` with a ``WHERE`` on every step enumerated trails. This script runs the
same 211 ``path`` calls as ``scripts/measure_path.py`` (its ``recorded_calls`` from the dev pilot runs,
under the scope each was recorded with, plus seeded random pairs of crew-region members) on five engines:

* ``A``: the level-by-level search of this checkout, on Relate 1.6.0;
* ``B``: the same, on Relate 1.5.0 (the time baseline);
* ``C``: the old statement, ``query.shortest_paths`` at ``7b96d7c^`` (``ALL SHORTEST`` over a quantified
  pattern with a ``WHERE`` on every step), as plain Cypher on Relate 1.6.0;
* ``D``: a Relate-native 1.6.0 statement that keeps the fence in one statement: the allowed types in the
  pattern, and each link's two ends checked against the region's ``SEES`` links, collected in the
  statement, as a relationship predicate (the form 1.6.0 admits to its shortest-route search);
* ``Dp``: the same, with the region's member ids passed as a parameter, read once per open, as Edgewise
  reads its members once per open.

For C and D the ``path`` tool of this checkout runs unchanged, except that the one search it calls
(``shortest.shortest`` as ``walker`` sees it) is swapped for the statement: of several shortest paths
it picks the one whose node ids, then links, sort first, as ``shortest.py`` does, and the result goes
through the same checks, budget and rendering as A's. Every row the statement returns is also checked
on its own: every node a region member (by the store's ``SEES`` links) of an allowed label, every link
of an allowed type in an allowed direction between its two nodes. A row that fails is a fence break.

Every engine runs in its own process of the right Python environment, once per round, the engines'
order rotating from round to round. Every call opens its own session on a read-only copy of the store.

    python scripts/measure_shortest_16.py --out bench/results/relate-1.6-shortest-2026-12-09

writes results.json, summary.md, command.txt and machine.json there.
"""

# ruff: noqa: S603, S607, S311
# (fixed git, tar and Python commands and this file itself; a seeded sample, not a secret; the worker
# imports Edgewise and Relate only inside the environment it runs in)
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import types as pytypes
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import measure_path as mp  # noqa: E402  (reused: the calls, the scopes, the session mask, the statistics)

PY15 = "/home/mani/work/edgewise/.venv/bin/python"
PY16 = "/home/mani/work/lanes/DATA-venv16/bin/python"
STORE15 = "/home/mani/work/lanes/DATA/data/demo-v2.rl"
STORE16 = "/tmp/data-d4/demo-v2-16.rl"  # noqa: S108  (where the 1.6.0 build was left)
ENGINES = ("A", "B", "C", "D", "Dp", "U")
MODE = {"A": "level", "B": "level", "C": "old", "D": "native", "Dp": "native-param", "U": "unfenced"}
FENCED = ("A", "B", "C", "D", "Dp")  # U is a control: it has no fence by design
VENV = {"A": "16", "B": "15", "C": "16", "D": "16", "Dp": "16", "U": "16"}
NAME = {
    "A": "Level by level, Relate 1.6.0",
    "B": "Level by level, Relate 1.5.0",
    "C": "Old ALL SHORTEST, Relate 1.6.0",
    "D": "Native SHORTEST, Relate 1.6.0",
    "Dp": "Native SHORTEST, member ids as a parameter, Relate 1.6.0",
    "U": "Control: SHORTEST with the types only, no fence, Relate 1.6.0",
}
PROFILE_C = 5  # C is profiled on its first few random calls only: each takes seconds
REGION_LABEL = "EwRegion"


# ------------------------------------------------------------------------------------- the statements


def native_statement(
    from_label: str, to_label: str, types: list[str], bound: int, *, param: bool, fence: bool = True
) -> str:
    """D (``param`` False), Dp (``param`` True) and, without ``fence``, the control U. Every link of
    the path has an allowed type and both its ends are members: so every node is a member. The scopes
    measured here allow every type both ways, so the types in the pattern are the whole direction rule;
    a scope with a one-way type cannot be written this way, and ``worker`` refuses it."""
    for name in (from_label, to_label, *types):
        if not name.isidentifier():
            raise ValueError(f"{name!r} is not a label or type")
    if not isinstance(bound, int) or not 1 <= bound <= 64:
        raise ValueError("bound must be a whole number from 1 to 64")
    own = "$own" if param else "own"
    members = (
        "" if param or not fence else "CALL (g) { MATCH (g)-[:SEES]->(m) RETURN collect(id(m)) AS own } "
    )
    where = f" WHERE id(startNode(r)) IN {own} AND id(endNode(r)) IN {own}" if fence else ""
    return (
        f"MATCH (g:{REGION_LABEL} {{id: $rid}}) "
        f"MATCH (a:{from_label} {{_id: $a}}) WHERE (g)-[:SEES]->(a) "
        f"MATCH (b:{to_label} {{_id: $b}}) WHERE (g)-[:SEES]->(b) "
        f"{members}"
        f"MATCH p = ALL SHORTEST (a) (()-[r:{'|'.join(types)}{where}]-()){{1,{bound}}} (b) "
        "RETURN [n IN nodes(p) | n._id] AS nodes, "
        "[r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges"
    )


def old_query_module(old_src: Path) -> Any:
    """``query.py`` as of ``7b96d7c^``, loaded as ``edgewise_old.query`` without running the old
    package's ``__init__``: C's statement is the old ``query.shortest_paths``, verbatim."""
    pkg = pytypes.ModuleType("edgewise_old")
    pkg.__path__ = [str(old_src / "edgewise")]
    sys.modules["edgewise_old"] = pkg
    spec = importlib.util.spec_from_file_location("edgewise_old.query", old_src / "edgewise" / "query.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["edgewise_old.query"] = module
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------------- the fence check


def fence_ok(
    nodes: list[str],
    edges: list[tuple[str, str, str]],
    members: set[str],
    scope: Any,
    out_types: set[str],
    in_types: set[str],
    label_of: Any,
) -> bool:
    """Every node a member of an allowed label, every link between its two nodes, of a type allowed in
    the direction it is walked, between labels the schema allows."""
    if len(nodes) != len(edges) + 1:
        return False
    if any(n not in members or label_of(n) not in scope.labels for n in nodes):
        return False
    for here, (start, rel, end), there in zip(nodes, edges, nodes[1:], strict=False):
        if {start, end} != {here, there} or start == end:
            return False
        direction = "out" if start == here else "in"
        if rel not in (out_types if direction == "out" else in_types):
            return False
        if not scope.edge_ok(rel, direction, label_of(here), label_of(there)):
            return False
    return True


# ------------------------------------------------------------------------------------------ one worker


def plan_rungs(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each operator of a ``PROFILE`` plan that carries a shortest-path rung: its name, the start of its
    details, the rung and the frontier's reason to decline, as 1.6.0 reports them."""
    out: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        actual = node.get("actual") or {}
        kernel = actual.get("kernel") or {}
        if node.get("operator") == "Expand" and kernel.get("rung"):
            out.append(
                {
                    "operator": node["operator"],
                    "details": str(node.get("details", ""))[:60],
                    "rung": kernel.get("rung"),
                    "frontier_decline": actual.get("frontier_decline"),
                }
            )
        for child in node.get("children") or []:
            walk(child)

    if plan:
        walk(plan["root"])
    return out


def worker(args: argparse.Namespace) -> None:
    """Run every call once with one engine and write the times, output digests and fence checks."""
    import relate

    import edgewise
    from edgewise import Edgewise, Home, grant_for_store, shortest
    from edgewise import walker as walker_module
    from edgewise.render import render

    mode = args.mode
    home = Home(Path(args.home))
    store = Path(args.store)
    calls = json.loads(Path(args.calls).read_text(encoding="utf-8"))
    old_query = old_query_module(Path(args.old_src)) if mode == "old" else None

    # What the swapped search sees of the call it serves, and what it saw.
    state: dict[str, Any] = {}

    def expander(run: Any, label_of: Any, out: Any, into: Any, labels: Any, template: Any, **_: Any) -> Any:
        return {"run": run, "label_of": label_of, "out": sorted(set(out)), "into": sorted(set(into))}

    def statement_search(spec: dict[str, Any], starts: Any, target: str, bound: int, avoid: Any = ()) -> Any:
        if avoid:
            raise RuntimeError("a fence or the sync hides nodes here: the statements do not handle that")
        (start,) = list(starts)
        ew, label_of = state["ew"], spec["label_of"]
        a, b = label_of(start), label_of(target)
        params: dict[str, Any] = {"a": start, "b": target}
        if mode == "old":
            cypher = old_query.shortest_paths(ew.scope, a, b, bound)
            params |= {"out_types": spec["out"], "in_types": spec["into"], "labels": sorted(ew.scope.labels)}
        else:
            if spec["out"] != spec["into"]:
                raise RuntimeError("a one-way type: the native statement cannot keep its direction")
            cypher = native_statement(
                a, b, spec["out"], bound, param=mode == "native-param", fence=mode != "unfenced"
            )
            if mode == "native-param":
                params["own"] = state["own"]
        rows = spec["run"](cypher, params)
        cands = []
        breaks = 0
        for row in rows:
            nodes = [str(n) for n in row["nodes"]]
            edges = [(str(e[0]), str(e[1]), str(e[2])) for e in row["edges"]]
            if not fence_ok(
                nodes, edges, state["members"], ew.scope, set(spec["out"]), set(spec["into"]), label_of
            ):
                breaks += 1
            cands.append((len(edges), nodes, edges))
        state["last"] = {"rows": len(rows), "breaks": breaks, "cypher": cypher, "params": params}
        if not cands:
            return None
        _, nodes, edges = min(cands)  # the shortest, then the node ids, then the links that sort first
        return shortest.Route(nodes, edges)

    if mode != "level":
        walker_module.shortest = pytypes.SimpleNamespace(
            expander=expander, shortest=statement_search, Route=shortest.Route
        )

    grants = {
        arm: grant_for_store(
            home, store, agent=f"shortest16-{arm.lower()}", scope_path=ROOT / p, ttl_seconds=86400
        )
        for arm, p in mp.SCOPES.items()
    }
    out = []
    profiles = []
    for arm in ("E", "B"):
        mine = [(i, c) for i, c in enumerate(calls) if c["arm"] == arm]
        with Edgewise.open(store, grant=grants[arm], home=home) as ew:
            region = ew.store.run(
                f"MATCH (g:{REGION_LABEL} {{id: $rid}})-[:SEES]->(n) RETURN n._id AS m, id(n) AS own",
                {"rid": ew.region.id},
            )
            state["ew"] = ew
            state["members"] = {str(r["m"]) for r in region}
            state["own"] = [r["own"] for r in region]
            label_of = ew.store.schema.label_of
            for i, c in mine:
                session = ew.start()
                session.seen.update((c["from"], c["to"]))
                kw = {"types": c["types"]} if c["types"] else {}
                state.pop("last", None)
                t0 = time.perf_counter()
                result = ew.path(c["from"], c["to"], session=session.id, **kw)
                ms = (time.perf_counter() - t0) * 1000
                text = mp.SESSION.sub("session X", render(result))
                rec: dict[str, Any] = {
                    "i": i,
                    "ms": ms,
                    "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "found": result.path is not None,
                    "hops": len(result.path.edges) if result.path is not None else None,
                }
                if result.path is not None:  # the returned path, checked on its own, for every engine
                    wanted = set(c["types"] or ew.scope.all_types)
                    rec["path_fence_ok"] = fence_ok(
                        [n.id for n in result.path.nodes],
                        [tuple(e) for e in result.path.edges],
                        state["members"],
                        ew.scope,
                        set(ew.scope.types("out")) & wanted,
                        set(ew.scope.types("in")) & wanted,
                        label_of,
                    )
                last = state.get("last")
                if last is not None:
                    rec["rows"], rec["row_fence_breaks"] = last["rows"], last["breaks"]
                    profile_this = mode != "old" or (
                        mode == "old" and c["source"] == "random" and len(profiles) < PROFILE_C
                    )
                    if args.profile and profile_this:
                        cur = ew.store._conn.execute(
                            "PROFILE " + last["cypher"], {**last["params"], "rid": ew.region.id}
                        )
                        cur.fetchall()
                        profiles.append({"i": i, "rungs": plan_rungs(cur.consume().plan)})
                    if c["source"] == "random" and not state.get("shown"):
                        rec["statement"] = last["cypher"]  # the first random call's, as run
                        state["shown"] = True
                out.append(rec)
    Path(args.out_file).write_text(
        json.dumps(
            {
                "engine_from": str(Path(edgewise.__file__).parent),
                "relate": relate.__version__,
                "mode": mode,
                "calls": sorted(out, key=lambda r: r["i"]),
                "profiles": profiles,
            }
        ),
        encoding="utf-8",
    )


def members_worker(args: argparse.Namespace) -> None:
    """The crew region's members, with this environment's Relate."""
    import relate

    from edgewise import Edgewise, Home, grant_for_store

    home = Home(Path(args.home))
    store = Path(args.store)
    grant = grant_for_store(
        home, store, agent="shortest16-members", scope_path=ROOT / mp.SCOPES["E"], ttl_seconds=3600
    )
    with Edgewise.open(store, grant=grant, home=home) as ew:
        members = sorted(ew.members)
    Path(args.out_file).write_text(
        json.dumps({"relate": relate.__version__, "members": members}), encoding="utf-8"
    )


# ---------------------------------------------------------------------------------------- orchestration


def _git(*cmd: str) -> str:
    return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def machine(py: dict[str, str]) -> dict[str, Any]:
    cpu = ""
    mem_gb = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                mem_gb = round(int(line.split()[1]) / 2**20)
    except OSError:
        pass
    versions = {
        v: subprocess.run(
            [p, "-c", "import platform, relate; print(platform.python_version(), relate.__version__)"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        for v, p in py.items()
    }
    return {
        "platform": platform.platform(),
        "chip": cpu or platform.processor(),
        "cpus": os.cpu_count(),
        "memory_gb": mem_gb,
        "python": {f"relate {r}": pyv for pyv, r in versions.values()},
        "shared": (
            "a cloud machine shared with other jobs while this ran (each run waited for a machine-wide "
            "slot); load averages are recorded per round"
        ),
    }


def fmt(ms: float) -> str:
    return f"{ms:,.0f}" if ms >= 100 else f"{ms:,.1f}"


def summary_md(res: dict[str, Any]) -> str:
    s, eng = res["summary"], res["engines"]
    rounds, n = res["rounds"], res["calls_total"]
    total = n * rounds
    m = res["machine"]
    cols = [e for e in ENGINES if e in s]
    fence = res["fence"]
    lines = ["# Relate 1.6.0 SHORTEST with predicates against the level-by-level search", ""]
    # The lead: fence first, then who is faster.
    if fence["row_breaks"] or fence["path_breaks"]:
        lines.append(
            f"FENCE BREAK: {fence['row_breaks']} returned rows and {fence['path_breaks']} returned paths "
            "failed the fence check; they are listed in results.json under `fence.where`."
        )
    else:
        lines.append(
            f"Fence check: no fenced engine ({', '.join(fence['engines'])}) returned a path or a row that "
            f"leaves the region or takes a link the scope does not allow, on any of its {total} calls."
        )
    a_med = s["A"]["median"]
    a_p95 = s["A"]["p95"]
    for e in ("Dp", "D", "C"):
        if e in s:
            med, p95 = s[e]["median"], s[e]["p95"]
            ratio = med / a_med
            word = "faster" if med < a_med else "slower"
            if abs(ratio - 1) < 0.1:
                word = f"about as fast as A (median within a tenth, {word})"
            else:
                word += " than A"
            times = f"{ratio:,.0f}" if ratio >= 10 else f"{ratio:,.2f}"
            lines.append(
                f"{e} ({NAME[e]}) is {word}, A being Edgewise's level-by-level search on the same Relate: "
                f"median {fmt(med)} ms per call against {fmt(a_med)} ms ({times} times A's), 95th "
                f"percentile {fmt(p95)} ms against {fmt(a_p95)} ms; {s[e]['identical']} of {total} outputs "
                "byte-identical to A's."
            )
    lines += [
        "",
        f"Measured {res['started']} on {m['chip']}, {m['cpus']} CPUs, {m['memory_gb']} GB. "
        "The machine was shared with other jobs while this ran; each round's load average is below.",
        "",
        f"- Stores: read-only copies. Relate 1.6.0 runs on `{res['stores']['16']['path']}` (built by 1.6.0), "
        f"Relate 1.5.0 on `{res['stores']['15']['path']}`; both have graph digest "
        f"`{res['stores']['16']['graph_digest']}`.",
        f"- Code: this checkout, `{res['commit'][:7]}`; C's statement from `{res['old_rev']}` "
        f"({res['old_commit'][:7]}).",
        f"- Calls: {n} per engine per round. {res['calls_recorded']} are `path` calls recorded in the dev "
        f"pilot runs, under the scope each was recorded with; {res['calls_random']} are random pairs of "
        f"crew-region members (seed {res['seed']}). Each call opens its own session; the time is the "
        "whole `path` call, from the request to the rendered result.",
        f"- Rounds: {rounds}. Each engine runs once per round in its own process, the order rotating "
        "(round 1: " + ", ".join(res["round_detail"][0]["order"]) + ").",
        f"- Command: `{res['command']}`",
        "",
        "## Engines",
        "",
        "- A: `query.path_level` and `shortest.py`, one statement per level from the end with the smaller "
        "frontier, on Relate 1.6.0.",
        "- B: the same code on Relate 1.5.0.",
        "- C: the old `query.shortest_paths` (`ALL SHORTEST` over a quantified pattern with a `WHERE` on "
        "every step) on Relate 1.6.0, verbatim, its `LIMIT 256` included.",
        "- D: one statement, the allowed types in the pattern and both ends of every link checked "
        "against the region's `SEES` links, collected in the same statement, as a relationship predicate.",
        "- Dp: as D, with the members' store ids passed as a parameter, read once per open (Edgewise also "
        "reads its members once per open).",
        "- U: a control, not a candidate: as D without the membership predicate, the allowed types only. "
        "It shows whether an unfenced search would leave the region on these calls, and so whether the "
        "fence check has anything to catch.",
        "",
        "For C, D and Dp the `path` tool of this checkout runs unchanged but for its search, which is the "
        "statement. Of several shortest paths it keeps the one whose node ids, then links, sort first, as "
        "`shortest.py` does, and renders it through the same code. Calls with `types` pass the narrowed "
        "type lists as the parameters (the old code had no `types`).",
        "",
        "## Result",
        "",
        "| | " + " | ".join(f"{e}: {NAME[e]}" for e in cols) + " |",
        "|---|" + "---|" * len(cols),
        f"| Outputs byte-identical to A, of {total} | "
        + " | ".join(str(s[e]["identical"]) for e in cols)
        + " |",
        f"| Paths found, of {total} | " + " | ".join(str(s[e]["found"]) for e in cols) + " |",
        "| Fence breaks (rows, returned paths) | "
        + " | ".join(f"{s[e]['row_fence_breaks']}, {s[e]['path_fence_breaks']}" for e in cols)
        + " |",
        f"| Median per call, ms, all {total} timings | "
        + " | ".join(fmt(s[e]["median"]) for e in cols)
        + " |",
        "| Median per call, ms, by round (lowest to highest) | "
        + " | ".join(f"{fmt(s[e]['round_medians_min'])} to {fmt(s[e]['round_medians_max'])}" for e in cols)
        + " |",
        "| 95th percentile, ms (nearest rank) | " + " | ".join(fmt(s[e]["p95"]) for e in cols) + " |",
        "| Quartiles, ms | " + " | ".join(f"{fmt(s[e]['p25'])} to {fmt(s[e]['p75'])}" for e in cols) + " |",
        "| Fastest and slowest call, ms | "
        + " | ".join(f"{fmt(s[e]['min'])} to {fmt(s[e]['max'])}" for e in cols)
        + " |",
        "",
    ]
    if "C" in s:
        at = s["C"]["rows_at_limit"]
        lines.append(
            f"C returned 256 rows, its `LIMIT`, on {at} of {total} calls"
            + (
                "; on those it picked among the first 256 shortest paths only."
                if at
                else ", so the limit never cut a set of shortest paths short."
            )
        )
        lines.append("")
    if "U" in s:
        u = s["U"]
        broke = len({w["call"] for w in res["fence"]["control_where"]})
        lines.append(
            f"U, the control without the fence: rows that fail the fence check, {u['row_fence_breaks']} "
            f"(on {broke} of the {n} calls); outputs that match A's, {u['identical']} of {total}; paths "
            f"found, {u['found']} of {total}. Where its first path leaves the region, the `path` tool's own "
            "second check (`_path_ok`) refuses it and the call reports no path. "
            + (
                "The check does catch an unfenced path; the fenced engines' counts are in the table."
                if u["row_fence_breaks"]
                else "On these calls an unfenced search never left the region, so the control proves "
                "nothing about the check."
            )
        )
        lines.append("")
    lines += ["## Rounds", "", "| Round | Order | " + " | ".join(f"{e} median, ms" for e in cols)]
    lines[-1] += " | Load average before (1, 5, 15 min) |"
    lines.append("|---|---|" + "---|" * len(cols) + "---|")
    for r in res["round_detail"]:
        load = ", ".join(f"{x:.1f}" for x in r["load_before"])
        meds = " | ".join(fmt(r["medians"][e]) for e in cols)
        lines.append(f"| {r['round']} | {', '.join(r['order'])} | {meds} | {load} |")
    lines += ["", "## Statements", ""]
    for e in ("C", "D", "Dp", "U"):
        if e in eng and eng[e].get("statement"):
            lines += [
                f"{e}, as run for the first random pair (its two labels, at most 4 hops):",
                "",
                "```cypher",
            ]
            lines += [eng[e]["statement"], "```", ""]
    if "C" in eng:
        lines += [
            "C's parameters: `$rid` the region, `$a` and `$b` the two ends, `$out_types` and `$in_types` "
            "the allowed types, `$labels` the allowed labels. D's: `$rid`, `$a`, `$b`. Dp's: those and "
            "`$own`, the store's own ids of the region's members.",
            "",
        ]
    lines += ["## PROFILE: the shortest-path rung", ""]
    for e in ("C", "D", "Dp", "U"):
        if e in res["profile"]:
            p = res["profile"][e]
            kinds = ", ".join(f"`{k}` on {v}" for k, v in sorted(p["rungs"].items()))
            lines.append(
                f"- {e}: profiled on {p['profiled']} calls in round 1 (separately from the timed run). "
                f"The path `Expand` reported rung and frontier decline: {kinds}."
            )
    lines += [
        "",
        "Relate 1.6.0's `PROFILE` names the rung under the `Expand` operator's `actual.kernel.rung`, "
        "and the frontier engine's reason not to serve it under `actual.frontier_decline`.",
        "",
        "## Limits of this measurement",
        "",
        "- The scopes measured allow every type in both directions, so a type list in the pattern keeps "
        "the direction rule. A scope with a one-way type cannot be written as D: a relationship predicate "
        "on an undirected step does not know which way the step is walked. The script refuses that case.",
        "- In D and Dp the inline `WHERE` must sit inside a parenthesised group: written on a quantified "
        "relationship (`-[r WHERE id(startNode(r)) IN own]-{1,4}`), Relate 1.6.0 reads `r` as a list "
        "and refuses `startNode(r)`.",
        "- A `WHERE` on the group's nodes (`((x)-[r]-(y) WHERE (g)-[:SEES]->(y))`, or `id(y) IN $own`) "
        "was tried on three pairs before this run: `PROFILE` showed the walker rung and each call took "
        "longer than D's slowest here. Those trials are not in results.json.",
        "- Times are on a shared machine; the per-call times of every round are in results.json. They "
        "are not comparable with bench/results/path-timing-2026-12-04, which ran on an Apple M2 laptop.",
        "",
    ]
    return "\n".join(lines)


def run_worker(py: str, args: list[str]) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    subprocess.run([py, str(Path(__file__).resolve()), *args], check=True, cwd=ROOT, env=env)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store15", default=STORE15, help="world v2 built under Relate 1.5.0")
    ap.add_argument("--store16", default=STORE16, help="world v2 built under Relate 1.6.0")
    ap.add_argument("--py15", default=PY15, help="Python with Relate 1.5.0")
    ap.add_argument("--py16", default=PY16, help="Python with Relate 1.6.0")
    ap.add_argument("--out", default="bench/results/relate-1.6-shortest-2026-12-09")
    ap.add_argument("--pairs", type=int, default=200, help="random pairs of crew-region members")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--engines", default=",".join(ENGINES))
    ap.add_argument("--summary-only", action="store_true", help="rewrite summary.md from results.json")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--members", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--mode", help=argparse.SUPPRESS)
    ap.add_argument("--profile", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--home", help=argparse.SUPPRESS)
    ap.add_argument("--store", help=argparse.SUPPRESS)
    ap.add_argument("--calls", help=argparse.SUPPRESS)
    ap.add_argument("--old-src", help=argparse.SUPPRESS)
    ap.add_argument("--result", dest="out_file", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        worker(args)
        return
    if args.members:
        members_worker(args)
        return
    if args.summary_only:
        res = json.loads((ROOT / args.out / "results.json").read_text(encoding="utf-8"))
        (ROOT / args.out / "summary.md").write_text(summary_md(res), encoding="utf-8")
        return

    engines = [e for e in ENGINES if e in args.engines.split(",")]
    assert "A" in engines, "A is the reference"
    started = time.strftime("%Y-%m-%d", time.gmtime())
    out = ROOT / args.out
    py = {"15": args.py15, "16": args.py16}
    with tempfile.TemporaryDirectory(prefix="shortest16-") as tmp_name:
        tmp = Path(tmp_name)
        stores = {}
        for v, src in (("15", args.store15), ("16", args.store16)):
            stores[v] = tmp / f"store{v}.rl"
            shutil.copyfile(src, stores[v])  # a copy: a read-write open under 1.6.0 would migrate it
            stores[v].chmod(0o444)
        old_src = tmp / "old"
        old_src.mkdir()
        archive = subprocess.run(
            ["git", "archive", mp.OLD_REV, "src"], cwd=ROOT, capture_output=True, check=True
        )
        subprocess.run(["tar", "-x", "-C", str(old_src)], input=archive.stdout, check=True)

        sys.path.insert(0, str(ROOT / "src"))
        digests = {}
        members = {}
        for v in ("15", "16"):
            dest = tmp / f"members{v}.json"
            run_worker(
                py[v],
                [
                    "--members",
                    "--home",
                    str(tmp / f"home-m{v}"),
                    "--store",
                    str(stores[v]),
                    "--result",
                    str(dest),
                ],
            )
            got = json.loads(dest.read_text(encoding="utf-8"))
            assert got["relate"] == {"15": "1.5.0", "16": "1.6.0"}[v], got["relate"]
            members[v] = got["members"]
            dest = tmp / f"digest{v}.txt"
            subprocess.run(
                [
                    py[v],
                    "-c",
                    "import sys; from edgewise.bench.runner_v2 import store_digest; "
                    "open(sys.argv[2], 'w').write(store_digest(__import__('pathlib').Path(sys.argv[1])))",
                    str(stores[v]),
                    str(dest),
                ],
                check=True,
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            )
            digests[v] = dest.read_text()
        assert members["15"] == members["16"], "the two stores' crew regions differ"
        assert digests["15"] == digests["16"], digests

        calls = mp.recorded_calls(ROOT / "bench" / "results")
        n_recorded = len(calls)
        rng = random.Random(args.seed)
        for _ in range(args.pairs):
            a, b = rng.sample(members["16"], 2)
            calls.append({"source": "random", "arm": "E", "from": a, "to": b, "types": None})
        calls_file = tmp / "calls.json"
        calls_file.write_text(json.dumps(calls), encoding="utf-8")

        runs: dict[str, list[dict[str, Any]]] = {e: [] for e in engines}
        detail = []
        for rnd in range(1, args.rounds + 1):
            k = (rnd - 1) % len(engines)
            order = engines[k:] + engines[:k]
            row: dict[str, Any] = {
                "round": rnd,
                "order": order,
                "load_before": [round(x, 2) for x in os.getloadavg()],
                "medians": {},
            }
            for e in order:
                dest = tmp / f"{e}-{rnd}.json"
                v = VENV[e]
                cmd = [
                    "--worker",
                    "--mode",
                    MODE[e],
                    "--home",
                    str(tmp / f"home-{e}"),
                    "--store",
                    str(stores[v]),
                    "--calls",
                    str(calls_file),
                    "--old-src",
                    str(old_src / "src"),
                    "--result",
                    str(dest),
                    *(["--profile"] if rnd == 1 else []),
                ]
                print(f"round {rnd} {e}: {len(calls)} calls", flush=True)
                t0 = time.time()
                run_worker(py[v], cmd)
                got = json.loads(dest.read_text(encoding="utf-8"))
                assert got["engine_from"] == str(ROOT / "src" / "edgewise"), got["engine_from"]
                assert got["relate"] == {"15": "1.5.0", "16": "1.6.0"}[v], got["relate"]
                runs[e].append(got)
                row["medians"][e] = statistics.median(c["ms"] for c in got["calls"])
                print(f"  median {row['medians'][e]:.1f} ms, {time.time() - t0:.0f} s", flush=True)
            detail.append(row)

    n = len(calls)
    different: dict[str, list[dict[str, int]]] = {e: [] for e in engines}
    fence_where = []
    per_call = []
    for i, c in enumerate(calls):
        entry: dict[str, Any] = {k: c[k] for k in ("source", "arm", "from", "to", "types")} | {"i": i}
        for e in engines:
            entry[f"{e}_ms"] = [round(r["calls"][i]["ms"], 3) for r in runs[e]]
            entry[f"{e}_found"] = [r["calls"][i]["found"] for r in runs[e]]
            if "rows" in runs[e][0]["calls"][i]:
                entry[f"{e}_rows"] = [r["calls"][i]["rows"] for r in runs[e]]
            for rnd, r in enumerate(runs[e], 1):
                rc = r["calls"][i]
                if rc["sha256"] != runs["A"][rnd - 1]["calls"][i]["sha256"]:
                    different[e].append({"call": i, "round": rnd})
                if rc.get("row_fence_breaks") or rc.get("path_fence_ok") is False:
                    fence_where.append({"engine": e, "call": i, "round": rnd})
        per_call.append(entry)

    def side(e: str) -> dict[str, Any]:
        pooled = [c["ms"] for r in runs[e] for c in r["calls"]]
        meds = [statistics.median(c["ms"] for c in r["calls"]) for r in runs[e]]
        d: dict[str, Any] = mp.describe(pooled)
        d["round_medians"] = meds
        d["round_medians_min"], d["round_medians_max"] = min(meds), max(meds)
        d["identical"] = n * args.rounds - len(different[e])
        d["found"] = sum(c["found"] for r in runs[e] for c in r["calls"])
        d["row_fence_breaks"] = sum(c.get("row_fence_breaks", 0) for r in runs[e] for c in r["calls"])
        d["path_fence_breaks"] = sum(c.get("path_fence_ok") is False for r in runs[e] for c in r["calls"])
        d["paths_checked"] = sum("path_fence_ok" in c for r in runs[e] for c in r["calls"])
        d["rows_checked"] = sum(c.get("rows", 0) for r in runs[e] for c in r["calls"])
        d["rows_at_limit"] = sum(c.get("rows", 0) >= 256 for r in runs[e] for c in r["calls"])
        return d

    profile = {}
    engine_info = {}
    for e in engines:
        first = runs[e][0]
        stmt = next((c["statement"] for c in first["calls"] if c.get("statement")), None)
        engine_info[e] = {"name": NAME[e], "mode": MODE[e], "relate": first["relate"], "statement": stmt}
        if first["profiles"]:
            rungs: dict[str, int] = {}
            for p in first["profiles"]:
                for r in p["rungs"]:
                    key = f"{r['rung']} / {r['frontier_decline']}"
                    rungs[key] = rungs.get(key, 0) + 1
            profile[e] = {"profiled": len(first["profiles"]), "rungs": rungs, "calls": first["profiles"]}

    summary = {e: side(e) for e in engines}
    res: dict[str, Any] = {
        "started": started,
        "command": (
            f"python scripts/measure_shortest_16.py --pairs {args.pairs} --seed {args.seed} "
            f"--rounds {args.rounds} --engines {','.join(engines)} --out {args.out}"
        ),
        "stores": {
            "15": {"path": args.store15, "graph_digest": digests["15"]},
            "16": {"path": args.store16, "graph_digest": digests["16"]},
        },
        "old_rev": mp.OLD_REV,
        "old_commit": _git("rev-parse", mp.OLD_REV),
        "commit": _git("rev-parse", "HEAD"),
        "src_dirty": bool(_git("status", "--porcelain", "--untracked-files=no", "--", "src")),
        "seed": args.seed,
        "rounds": args.rounds,
        "calls_total": n,
        "calls_recorded": n_recorded,
        "calls_random": args.pairs,
        "machine": machine(py),
        "engines": engine_info,
        "summary": summary,
        "fence": {
            "engines": [e for e in engines if e in FENCED],
            "row_breaks": sum(summary[e]["row_fence_breaks"] for e in engines if e in FENCED),
            "path_breaks": sum(summary[e]["path_fence_breaks"] for e in engines if e in FENCED),
            "where": [w for w in fence_where if w["engine"] in FENCED],
            "control_where": [w for w in fence_where if w["engine"] not in FENCED],
        },
        "profile": profile,
        "round_detail": detail,
        "different": different,
        "calls": per_call,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(summary_md(res), encoding="utf-8")
    (out / "command.txt").write_text(res["command"] + "\n", encoding="utf-8")
    (out / "machine.json").write_text(json.dumps(res["machine"], indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
