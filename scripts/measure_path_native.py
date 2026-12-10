#!/usr/bin/env python3
"""The walker's two ``path`` engines on Relate 1.6.0: native ``ALL SHORTEST`` and the levels.

Since lane RELATE16 the walker's ``path`` asks Relate 1.6.0 for every shortest path in one statement
(``query.path_native``) whenever that gives the level-by-level search's path exactly, and runs the levels
(``shortest.py``, ``query.path_level``) otherwise; ``EDGEWISE_PATH=levels`` runs the levels for every
call. This script runs the same 211 ``path`` calls as ``scripts/measure_shortest_16.py`` (the 11 ``path``
calls recorded in the dev pilot runs, under the scope each was recorded with, and 200 random pairs of
crew-region members, seed 20261202) on both, with the walker as it ships:

* ``L``: ``EDGEWISE_PATH=levels``;
* ``N``: the default, the native engine where it applies.

Every engine runs in its own process, once per round, the order rotating from round to round. Every call
opens its own session on a read-only copy of the store, and is timed from the request to the rendered
result. The rendered outputs are compared byte for byte, the session id written as ``session X``.

Every path returned is checked on its own: each node a region member (by the store's ``SEES`` links) of
an allowed label, each link of a type the call may follow, in an allowed direction, between its two
nodes. In round 1, after each timed native call, the native statement runs again untimed with no row
cap, and every row it returns is checked the same way: the rows count, the fence breaks among them, and
how many rows the cap (``walker.PATH_ROWS``) would have to hold.

    python scripts/measure_path_native.py --out bench/results/relate-1.6-path-native-2026-12-10

writes results.json, summary.md, command.txt and machine.json there.
"""

# ruff: noqa: S603, S311
# (fixed Python commands and this file itself; a seeded sample, not a secret)
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import measure_path as mp  # noqa: E402  (the calls, the scopes, the session mask, the statistics)
import measure_shortest_16 as m16  # noqa: E402  (the fence check and the machine)

PY16 = str(Path.home() / "work/lanes/RELATE16-venv16/bin/python")
STORE16 = str(Path.home() / "work/lanes/RELATE16-scratch/b16/demo-v2-compact.rl")
ENGINES = ("L", "N")
NAME = {"L": "Levels (EDGEWISE_PATH=levels)", "N": "Native where it applies (the default)"}
ENV = {"L": "levels", "N": "native"}


# ------------------------------------------------------------------------------------------ one worker


def worker(args: argparse.Namespace) -> None:
    """Run every call once with the engine ``EDGEWISE_PATH`` names; write times, digests and checks."""
    import relate

    import edgewise
    from edgewise import Edgewise, Home, grant_for_store, query
    from edgewise import walker as walker_module
    from edgewise.render import render

    home = Home(Path(args.home))
    store = Path(args.store)
    calls = json.loads(Path(args.calls).read_text(encoding="utf-8"))
    grants = {
        arm: grant_for_store(
            home, store, agent=f"path-native-{arm.lower()}", scope_path=ROOT / p, ttl_seconds=86400
        )
        for arm, p in mp.SCOPES.items()
    }
    out = []
    for arm in ("E", "B"):
        mine = [(i, c) for i, c in enumerate(calls) if c["arm"] == arm]
        with Edgewise.open(store, grant=grants[arm], home=home) as ew:
            assert ew.path_engine == os.environ["EDGEWISE_PATH"], ew.path_engine
            region = ew.store.run(
                "MATCH (g:EwRegion {id: $rid})-[:SEES]->(n) RETURN n._id AS m", {"rid": ew.region.id}
            )
            members = {str(r["m"]) for r in region}
            label_of = ew.store.schema.label_of
            for i, c in mine:
                session = ew.start()
                session.seen.update((c["from"], c["to"]))
                kw = {"types": c["types"]} if c["types"] else {}
                t0 = time.perf_counter()
                result = ew.path(c["from"], c["to"], session=session.id, **kw)
                ms = (time.perf_counter() - t0) * 1000
                text = mp.SESSION.sub("session X", render(result))
                wanted = set(c["types"] or ew.scope.all_types)
                out_types = set(ew.scope.types("out")) & wanted
                in_types = set(ew.scope.types("in")) & wanted
                rec: dict[str, Any] = {
                    "i": i,
                    "ms": ms,
                    "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "found": result.path is not None,
                    "hops": len(result.path.edges) if result.path is not None else None,
                    "by": ew.path_by,
                    "fallback": ew.path_fallback,
                }
                if result.path is not None:
                    rec["path_fence_ok"] = m16.fence_ok(
                        [n.id for n in result.path.nodes],
                        [tuple(e) for e in result.path.edges],
                        members,
                        ew.scope,
                        out_types,
                        in_types,
                        label_of,
                    )
                if args.rows and ew.path_by == "native":  # untimed: the same call again, every row kept
                    rec.update(native_rows(ew, walker_module, c, kw, members, out_types, in_types, label_of))
                    if not any("statement" in r for r in out):
                        rec["statement"] = rec.pop("cypher")
                    else:
                        rec.pop("cypher")
                out.append(rec)
    Path(args.out_file).write_text(
        json.dumps(
            {
                "engine_from": str(Path(edgewise.__file__).parent),
                "relate": relate.__version__,
                "engine": os.environ["EDGEWISE_PATH"],
                "path_rows": walker_module.PATH_ROWS,
                "native_max_hops": query.NATIVE_MAX_HOPS,
                "calls": sorted(out, key=lambda r: r["i"]),
            }
        ),
        encoding="utf-8",
    )


def native_rows(
    ew: Any,
    walker_module: Any,
    c: dict[str, Any],
    kw: dict[str, Any],
    members: set[str],
    out_types: set[str],
    in_types: set[str],
    label_of: Any,
) -> dict[str, Any]:
    """Run the call again in a new session with no row cap, and keep what the native statement returned:
    its rows, the rows that fail the fence check, and the statement. The walker builds the statement and
    its parameters as it does for the timed call; only ``PATH_ROWS`` is lifted, so every row comes back."""
    seen: list[tuple[str, list[dict[str, Any]]]] = []
    run = ew._q

    def keep(cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        rows = run(cypher, params)
        if "ALL SHORTEST" in cypher:
            seen.append((cypher, rows))
        return rows

    cap = walker_module.PATH_ROWS
    walker_module.PATH_ROWS = 10**9
    ew._q = keep
    try:
        session = ew.start()
        session.seen.update((c["from"], c["to"]))
        ew.path(c["from"], c["to"], session=session.id, **kw)
    finally:
        del ew._q
        walker_module.PATH_ROWS = cap
    assert len(seen) == 1, len(seen)
    assert ew.path_by == "native", ew.path_by
    cypher, rows = seen[0]
    breaks = sum(
        not m16.fence_ok(
            [str(n) for n in r["nodes"]],
            [(str(e[0]), str(e[1]), str(e[2])) for e in r["edges"]],
            members,
            ew.scope,
            out_types,
            in_types,
            label_of,
        )
        for r in rows
    )
    return {"rows": len(rows), "row_fence_breaks": breaks, "cypher": cypher}


def members_worker(args: argparse.Namespace) -> None:
    """The crew region's members, sorted, as ``measure_shortest_16`` draws its pairs from them."""
    from edgewise import Edgewise, Home, grant_for_store

    home = Home(Path(args.home))
    store = Path(args.store)
    grant = grant_for_store(
        home, store, agent="path-native-members", scope_path=ROOT / mp.SCOPES["E"], ttl_seconds=3600
    )
    with Edgewise.open(store, grant=grant, home=home) as ew:
        members = sorted(ew.members)
    Path(args.out_file).write_text(json.dumps({"members": members}), encoding="utf-8")


# ---------------------------------------------------------------------------------------- orchestration


def fmt(ms: float) -> str:
    return f"{ms:,.0f}" if ms >= 100 else f"{ms:,.1f}"


def summary_md(res: dict[str, Any]) -> str:
    s, n, rounds, m = res["summary"], res["calls_total"], res["rounds"], res["machine"]
    total = n * rounds
    nat, lev = s["N"], s["L"]
    rows = res["rows"]
    dirty = " with uncommitted changes under src" if res["src_dirty"] else ""
    lines = ["# The walker's path engines on Relate 1.6.0: native ALL SHORTEST and the levels", ""]
    breaks = nat["path_fence_breaks"] + lev["path_fence_breaks"] + rows["fence_breaks"]
    if breaks:
        lines.append(
            f"FENCE BREAK: {breaks} returned paths or native rows failed the fence check; see "
            "`fence_where` in results.json."
        )
    else:
        lines.append(
            f"Fence check: no path either engine returned, and none of the {rows['checked']:,} rows the "
            f"native statement returned on its {rows['calls']} native calls in round 1, leaves the region "
            "or takes a link the scope does not allow."
        )
    lines += [
        f"Outputs: {nat['identical']} of {total} native outputs are byte-identical to the levels' output "
        f"of the same call and round.",
        (
            f"The native engine answered all {total} calls."
            if nat["native"] == total
            else f"The native engine answered {nat['native']} of {total} calls; the levels answered the "
            f"other {total - nat['native']} ({_reasons(nat['fallbacks'])})."
        ),
        f"Time per call: median {fmt(nat['median'])} ms native against {fmt(lev['median'])} ms levels "
        f"({nat['median'] / lev['median']:.2f} times), 95th percentile {fmt(nat['p95'])} ms against "
        f"{fmt(lev['p95'])} ms, over all {total} timings each.",
        "",
        f"Measured {res['started']} on {m['chip']}, {m['cpus']} CPUs, {m['memory_gb']} GB. The machine was "
        "shared with other jobs while this ran; each round's load average is below.",
        "",
        f"- Store: a read-only copy of `{res['store']['path']}` (world v2, built by Relate 1.6.0), graph "
        f"digest `{res['store']['graph_digest']}`.",
        f"- Code: this checkout, `{res['commit'][:7]}`{dirty}.",
        f"- Calls: {n} per engine per round. {res['calls_recorded']} are `path` calls recorded in the dev "
        f"pilot runs, under the scope each was recorded with; {res['calls_random']} are random pairs of "
        f"crew-region members (seed {res['seed']}), the pairs of "
        "bench/results/relate-1.6-shortest-2026-12-09. Each call opens its own session; the time is the "
        "whole `path` call, from the request to the rendered result.",
        f"- Rounds: {rounds}. Each engine runs once per round in its own process, the order rotating.",
        f"- Command: `{res['command']}`",
        "",
        "## Engines",
        "",
        "- L: `EDGEWISE_PATH=levels`: `query.path_level` and `shortest.py`, one statement per level.",
        "- N: the default: `query.path_native`, one `ALL SHORTEST` statement, wherever the call may follow "
        "each of its types both ways and its bound is at most "
        f"{res['native_max_hops']}; the levels otherwise, and when the statement returns more than "
        f"{res['path_rows']} paths.",
        "",
        "## Result",
        "",
        "| | " + " | ".join(f"{e}: {NAME[e]}" for e in ENGINES) + " |",
        "|---|---|---|",
        f"| Outputs byte-identical to L's, of {total} | {lev['identical']} | {nat['identical']} |",
        f"| Calls answered natively, of {total} | {lev['native']} | {nat['native']} |",
        f"| Paths found, of {total} | {lev['found']} | {nat['found']} |",
        f"| Returned paths that fail the fence check | {lev['path_fence_breaks']} | "
        f"{nat['path_fence_breaks']} |",
        f"| Median per call, ms, all {total} timings | {fmt(lev['median'])} | {fmt(nat['median'])} |",
        f"| Median per call, ms, by round (lowest to highest) | {fmt(lev['round_medians_min'])} to "
        f"{fmt(lev['round_medians_max'])} | {fmt(nat['round_medians_min'])} to "
        f"{fmt(nat['round_medians_max'])} |",
        f"| 95th percentile, ms (nearest rank) | {fmt(lev['p95'])} | {fmt(nat['p95'])} |",
        f"| Quartiles, ms | {fmt(lev['p25'])} to {fmt(lev['p75'])} | {fmt(nat['p25'])} to "
        f"{fmt(nat['p75'])} |",
        f"| Fastest and slowest call, ms | {fmt(lev['min'])} to {fmt(lev['max'])} | {fmt(nat['min'])} to "
        f"{fmt(nat['max'])} |",
        "",
        "## The native statement's rows (round 1, untimed, no cap)",
        "",
        f"- Native calls: {rows['calls']}. Rows: {rows['checked']:,} in all, at most {rows['max']} on one "
        f"call (median {rows['median']:g}); calls with more rows than the cap of {res['path_rows']}: "
        f"{rows['over_cap']}.",
        f"- Rows that fail the fence check: {rows['fence_breaks']}.",
        "",
        "## Rounds",
        "",
        "| Round | Order | L median, ms | N median, ms | Load average before (1, 5, 15 min) |",
        "|---|---|---|---|---|",
    ]
    for d in res["round_detail"]:
        load = ", ".join(f"{x:.1f}" for x in d["load_before"])
        lines.append(
            f"| {d['round']} | {', '.join(d['order'])} | {fmt(d['medians']['L'])} | "
            f"{fmt(d['medians']['N'])} | {load} |"
        )
    stmt = res["statement"]
    lines += [
        "",
        "## Statement",
        "",
        "The native statement, as the walker ran it for the first call it answered natively. `$own` holds "
        "the store ids of the nodes a path may stand on, and `$cap` is the walker's `PATH_ROWS` plus one:",
        "",
        "```cypher",
        stmt or "(none)",
        "```",
        "",
        "## Limits of this measurement",
        "",
        "- Both scopes measured allow every type in both directions, so every call here may be answered "
        "natively; a scope with a one-way type runs the levels, and this measures nothing of it.",
        "- Times are on a shared machine, its load average above its CPU count in every round "
        "(the table above); every call's time in every round is in results.json.",
        "- In round 1, after each timed native call, the same call runs again untimed for the row count. "
        "Rounds 2 and 3 run no such second call.",
        "",
    ]
    return "\n".join(lines)


def _reasons(fallbacks: dict[str, int]) -> str:
    if not fallbacks:
        return "none"
    return ", ".join(f"{k}: {v}" for k, v in sorted(fallbacks.items()))


def run_worker(py: str, args: list[str], engine: str) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "EDGEWISE_PATH": engine}
    subprocess.run([py, str(Path(__file__).resolve()), *args], check=True, cwd=ROOT, env=env)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--store", default=STORE16, help="world v2 built under Relate 1.6.0 (copied, never written)"
    )
    ap.add_argument("--py", default=PY16, help="Python with Relate 1.6.0")
    ap.add_argument("--out", default="bench/results/relate-1.6-path-native-2026-12-10")
    ap.add_argument("--pairs", type=int, default=200, help="random pairs of crew-region members")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--summary-only", action="store_true", help="rewrite summary.md from results.json")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--members", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--rows", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--home", help=argparse.SUPPRESS)
    ap.add_argument("--calls", help=argparse.SUPPRESS)
    ap.add_argument("--result", dest="out_file", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        worker(args)
        return
    if args.members:
        members_worker(args)
        return
    out = ROOT / args.out
    if args.summary_only:
        res = json.loads((out / "results.json").read_text(encoding="utf-8"))
        (out / "summary.md").write_text(summary_md(res), encoding="utf-8")
        return

    started = time.strftime("%Y-%m-%d", time.gmtime())
    with tempfile.TemporaryDirectory(prefix="path-native-") as tmp_name:
        tmp = Path(tmp_name)
        store = tmp / "store.rl"
        shutil.copyfile(args.store, store)  # a copy, read-only: the 1.6.0 build is never written
        store.chmod(0o444)
        dest = tmp / "members.json"
        run_worker(
            args.py,
            ["--members", "--home", str(tmp / "home-m"), "--store", str(store), "--result", str(dest)],
            "levels",
        )
        members = json.loads(dest.read_text(encoding="utf-8"))["members"]
        digest_file = tmp / "digest.txt"
        subprocess.run(
            [
                args.py,
                "-c",
                "import sys, pathlib; from edgewise.bench.runner_v2 import store_digest; "
                "pathlib.Path(sys.argv[2]).write_text(store_digest(pathlib.Path(sys.argv[1])))",
                str(store),
                str(digest_file),
            ],
            check=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        )
        digest = digest_file.read_text()

        calls = mp.recorded_calls(ROOT / "bench" / "results")
        n_recorded = len(calls)
        rng = random.Random(args.seed)
        for _ in range(args.pairs):
            a, b = rng.sample(members, 2)
            calls.append({"source": "random", "arm": "E", "from": a, "to": b, "types": None})
        calls_file = tmp / "calls.json"
        calls_file.write_text(json.dumps(calls), encoding="utf-8")

        runs: dict[str, list[dict[str, Any]]] = {e: [] for e in ENGINES}
        detail = []
        for rnd in range(1, args.rounds + 1):
            k = (rnd - 1) % len(ENGINES)
            order = list(ENGINES[k:] + ENGINES[:k])
            row: dict[str, Any] = {
                "round": rnd,
                "order": order,
                "load_before": [round(x, 2) for x in os.getloadavg()],
                "medians": {},
            }
            for e in order:
                dest = tmp / f"{e}-{rnd}.json"
                cmd = [
                    "--worker",
                    "--home",
                    str(tmp / f"home-{e}"),
                    "--store",
                    str(store),
                    "--calls",
                    str(calls_file),
                    "--result",
                    str(dest),
                    *(["--rows"] if rnd == 1 and e == "N" else []),
                ]
                print(f"round {rnd} {e}: {len(calls)} calls", flush=True)
                run_worker(args.py, cmd, ENV[e])
                got = json.loads(dest.read_text(encoding="utf-8"))
                assert got["engine_from"] == str(ROOT / "src" / "edgewise"), got["engine_from"]
                assert got["relate"] == "1.6.0", got["relate"]
                assert got["engine"] == ENV[e], got["engine"]
                runs[e].append(got)
                row["medians"][e] = statistics.median(c["ms"] for c in got["calls"])
                print(f"  median {row['medians'][e]:.1f} ms", flush=True)
            detail.append(row)

    n = len(calls)
    different: dict[str, list[dict[str, int]]] = {e: [] for e in ENGINES}
    fence_where = []
    per_call = []
    for i, c in enumerate(calls):
        entry: dict[str, Any] = {k: c[k] for k in ("source", "arm", "from", "to", "types")} | {"i": i}
        for e in ENGINES:
            entry[f"{e}_ms"] = [round(r["calls"][i]["ms"], 3) for r in runs[e]]
            entry[f"{e}_found"] = [r["calls"][i]["found"] for r in runs[e]]
            entry[f"{e}_by"] = [r["calls"][i]["by"] for r in runs[e]]
            entry[f"{e}_fallback"] = [r["calls"][i]["fallback"] for r in runs[e]]
            for rnd, r in enumerate(runs[e], 1):
                rc = r["calls"][i]
                if rc["sha256"] != runs["L"][rnd - 1]["calls"][i]["sha256"]:
                    different[e].append({"call": i, "round": rnd})
                if rc.get("row_fence_breaks") or rc.get("path_fence_ok") is False:
                    fence_where.append({"engine": e, "call": i, "round": rnd})
        first = runs["N"][0]["calls"][i]
        if "rows" in first:
            entry["N_rows"], entry["N_row_fence_breaks"] = first["rows"], first["row_fence_breaks"]
        per_call.append(entry)

    def side(e: str) -> dict[str, Any]:
        done = [c for r in runs[e] for c in r["calls"]]
        meds = [statistics.median(c["ms"] for c in r["calls"]) for r in runs[e]]
        d: dict[str, Any] = mp.describe([c["ms"] for c in done])
        d["round_medians"] = meds
        d["round_medians_min"], d["round_medians_max"] = min(meds), max(meds)
        d["identical"] = n * args.rounds - len(different[e])
        d["found"] = sum(c["found"] for c in done)
        d["native"] = sum(c["by"] == "native" for c in done)
        fallbacks: dict[str, int] = {}
        for c in done:
            if c["fallback"] is not None:
                fallbacks[c["fallback"]] = fallbacks.get(c["fallback"], 0) + 1
        d["fallbacks"] = fallbacks
        d["path_fence_breaks"] = sum(c.get("path_fence_ok") is False for c in done)
        d["paths_checked"] = sum("path_fence_ok" in c for c in done)
        return d

    summary = {e: side(e) for e in ENGINES}
    counted = [c for c in runs["N"][0]["calls"] if "rows" in c]
    path_rows = runs["N"][0]["path_rows"]
    rows = {
        "calls": len(counted),
        "checked": sum(c["rows"] for c in counted),
        "max": max((c["rows"] for c in counted), default=0),
        "median": statistics.median([c["rows"] for c in counted]) if counted else 0,
        "over_cap": sum(c["rows"] > path_rows for c in counted),
        "fence_breaks": sum(c["row_fence_breaks"] for c in counted),
    }
    statement = next((c["statement"] for c in runs["N"][0]["calls"] if c.get("statement")), None)
    res: dict[str, Any] = {
        "started": started,
        "command": (
            f"python scripts/measure_path_native.py --pairs {args.pairs} --seed {args.seed} "
            f"--rounds {args.rounds} --out {args.out}"
        ),
        "store": {"path": args.store, "graph_digest": digest},
        "commit": m16._git("rev-parse", "HEAD"),
        "src_dirty": bool(m16._git("status", "--porcelain", "--untracked-files=no", "--", "src")),
        "seed": args.seed,
        "rounds": args.rounds,
        "calls_total": n,
        "calls_recorded": n_recorded,
        "calls_random": args.pairs,
        "path_rows": path_rows,
        "native_max_hops": runs["N"][0]["native_max_hops"],
        "machine": m16.machine({"16": args.py}),
        "engines": {e: {"name": NAME[e], "EDGEWISE_PATH": ENV[e]} for e in ENGINES},
        "statement": statement,
        "summary": summary,
        "rows": rows,
        "fence_where": fence_where,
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
