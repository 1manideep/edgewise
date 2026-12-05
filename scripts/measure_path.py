#!/usr/bin/env python3
"""Time ``path`` on the counted store under the old statement and the new one.

The old statement is Relate's ``ALL SHORTEST`` over a quantified pattern whose every step carries a
``WHERE`` (``query.shortest_paths``, as of the commit before 7b96d7c). The new one is the level-by-level
search from both ends (``query.path_level``), which is what this checkout runs. Both run the same calls:

* the ``path`` calls recorded in the dev-set pilot runs (bench/results/pilot-dev-1-* and pilot-dev-2-*;
  no test question is read), and
* a seeded sweep of random pairs of members of the crew region.

Every call runs in a fresh session on a read-only copy of the store, so a call never sees what an earlier
one opened. The two engines run in separate processes (one per engine per round, interleaved, so a slow
minute on a shared laptop hits both). The rendered text of each call is compared between the engines; the
timings are written next to it.

    python scripts/measure_path.py --out bench/results/path-timing-2026-12-04

writes results.json (every call's time, every round), summary.md, command.txt and machine.json there.
"""

# ruff: noqa: S603, S607, S311
# (fixed git, tar and sysctl commands and this file itself; a seeded sample, not a secret)
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OLD_REV = "7b96d7c^"  # the commit before the level-by-level search
SESSION = re.compile(r"^session [0-9a-f]+", re.M)
SCOPES = {"E": "bench/v2/scope-crew.toml", "B": "bench/v2/scope-open.toml"}
RECORDED = ("pilot-dev-1-*", "pilot-dev-2-*")  # dev-set pilot runs only


def recorded_calls(results: Path) -> list[dict[str, Any]]:
    """Every successful ``path`` call in the dev pilot runs' transcripts, in a fixed order."""
    calls = []
    for pattern in RECORDED:
        for f in sorted(glob.glob(str(results / pattern / "runs" / "r1" / "*" / "*.jsonl"))):
            path = Path(f)
            for line in path.read_text(encoding="utf-8").splitlines():
                rec = json.loads(line)
                if rec.get("event") == "tool" and rec.get("name") == "path" and not rec.get("is_error"):
                    i = rec["input"]
                    calls.append(
                        {
                            "source": f"{path.parents[3].name}/{path.parent.name}",
                            "arm": path.parent.name,
                            "from": i["from_id"],
                            "to": i["to_id"],
                            "types": i.get("types"),
                        }
                    )
    return calls


# ---------------------------------------------------------------------------------------- one worker


def worker(args: argparse.Namespace) -> None:
    """Run every call once with the engine under ``--src`` and write the times and output digests."""
    sys.path.insert(0, args.src)
    import edgewise
    from edgewise import Edgewise, Home, grant_for_store
    from edgewise.render import render

    home = Home(Path(args.home))
    store = Path(args.store)
    calls = json.loads(Path(args.calls).read_text(encoding="utf-8"))
    grants = {
        arm: grant_for_store(
            home, store, agent=f"path-timing-{arm.lower()}", scope_path=ROOT / p, ttl_seconds=86400
        )
        for arm, p in SCOPES.items()
    }
    out = []
    for arm in ("E", "B"):
        mine = [(i, c) for i, c in enumerate(calls) if c["arm"] == arm]
        with Edgewise.open(store, grant=grants[arm], home=home) as ew:
            for i, c in mine:
                session = ew.start()
                session.seen.update((c["from"], c["to"]))
                kw = {"types": c["types"]} if c["types"] else {}
                t0 = time.perf_counter()
                result = ew.path(c["from"], c["to"], session=session.id, **kw)
                ms = (time.perf_counter() - t0) * 1000
                text = SESSION.sub("session X", render(result))
                out.append(
                    {
                        "i": i,
                        "ms": ms,
                        "sha256": hashlib.sha256(text.encode()).hexdigest(),
                        "found": result.path is not None,
                    }
                )
    Path(args.out).write_text(
        json.dumps(
            {"engine_from": str(Path(edgewise.__file__).parent), "calls": sorted(out, key=lambda r: r["i"])}
        ),
        encoding="utf-8",
    )


def members_of(home: Path, store: Path) -> list[str]:
    """The crew region's members, from this checkout's engine."""
    sys.path.insert(0, str(ROOT / "src"))
    from edgewise import Edgewise, Home, grant_for_store

    h = Home(home)
    grant = grant_for_store(
        h, store, agent="path-timing-members", scope_path=ROOT / SCOPES["E"], ttl_seconds=3600
    )
    with Edgewise.open(store, grant=grant, home=h) as ew:
        return sorted(ew.members)


# -------------------------------------------------------------------------------------- orchestration


def _git(*cmd: str) -> str:
    return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def _sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def machine() -> dict[str, Any]:
    mem = _sh("sysctl", "-n", "hw.memsize")
    return {
        "platform": platform.platform(),
        "chip": _sh("sysctl", "-n", "machdep.cpu.brand_string") or platform.processor(),
        "cpus": os.cpu_count(),
        "memory_gb": round(int(mem) / 2**30) if mem.isdigit() else None,
        "python": platform.python_version(),
        "shared": "a laptop shared with other jobs while this ran; load averages are recorded per round",
    }


def percentile(sorted_values: list[float], q: float) -> float:
    """Nearest rank: the smallest value with at least a share q of the values at or below it."""
    rank = -(-len(sorted_values) * q // 1)
    return sorted_values[max(int(rank), 1) - 1]


def describe(values: list[float]) -> dict[str, float]:
    v = sorted(values)
    q = statistics.quantiles(v, n=4, method="inclusive")
    return {
        "n": len(v),
        "min": v[0],
        "p25": q[0],
        "median": statistics.median(v),
        "p75": q[2],
        "p95": percentile(v, 0.95),
        "max": v[-1],
    }


def fmt(ms: float) -> str:
    return f"{ms:,.0f}" if ms >= 100 else f"{ms:,.1f}"


def _span(side: dict[str, float], lo: str, hi: str) -> str:
    return f"{fmt(side[lo])} to {fmt(side[hi])}"


def summary_md(res: dict[str, Any]) -> str:
    old, new = res["summary"]["old"], res["summary"]["new"]
    rounds, n = res["rounds"], res["calls_total"]
    total = n * rounds
    m = res["machine"]
    local = " (with local changes)" if res["new_dirty"] else ""
    same = res["summary"]["identical"]
    differ = "." if same == total else f"; the {total - same} that differ are listed in results.json."
    ratios = ", ".join(f"{r:,.0f}" for r in res["summary"]["round_ratios"])
    lines = [
        "# Path timing: ALL SHORTEST against the level-by-level search",
        "",
        f"Measured {res['started']} on {m['chip']}, {m['memory_gb']} GB, Python {m['python']}. "
        "The laptop was shared with other jobs while this ran.",
        "",
        f"- Store: a read-only copy of `{res['store']['path']}`, "
        f"graph digest `{res['store']['graph_digest']}`.",
        "- Old statement: `query.shortest_paths`, Relate's `ALL SHORTEST` over a quantified pattern with a "
        f"`WHERE` on every step; the code at `{res['old_rev']}` ({res['old_commit'][:7]}), "
        "the commit before 7b96d7c.",
        "- New statement: `query.path_level`, one statement per level, growing from the end with the "
        f"smaller frontier; this checkout, `{res['new_commit'][:7]}`{local}.",
        f"- Calls: {n} per engine per round. {res['calls_recorded']} are `path` calls recorded in the dev "
        f"pilot runs (pilot-dev-1, pilot-dev-2 before and after), {res['calls_random']} are random pairs of "
        f"crew-region members (seed {res['seed']}). Each call opens its own session. The recorded calls "
        "run under the crew scope (arm E) or the open scope (arm B), as they were recorded.",
        f"- Rounds: {rounds}, each engine once per round, interleaved (old, new, old, new, ...).",
        f"- Command: `{res['command']}`",
        "",
        "## Result",
        "",
        "| | Old (ALL SHORTEST) | New (level by level) |",
        "|---|---|---|",
        f"| Median per call, ms, all {total} timings | {fmt(old['median'])} | {fmt(new['median'])} |",
        f"| Median per call, ms, by round (lowest to highest of {rounds}) "
        f"| {_span(old, 'round_medians_min', 'round_medians_max')} "
        f"| {_span(new, 'round_medians_min', 'round_medians_max')} |",
        f"| 95th percentile, ms (nearest rank) | {fmt(old['p95'])} | {fmt(new['p95'])} |",
        f"| Quartiles, ms | {_span(old, 'p25', 'p75')} | {_span(new, 'p25', 'p75')} |",
        f"| Fastest and slowest call, ms | {_span(old, 'min', 'max')} | {_span(new, 'min', 'max')} |",
        "",
        f"Speed-up of the median: {old['median'] / new['median']:,.0f} times "
        f"(median ratio by round: {ratios}).",
        "",
        "## Same answers",
        "",
        "The rendered text of every call (session ids masked) was compared between the engines in every "
        f"round: {same} of {total} are byte-identical{differ}",
        f"Calls with a path found: {res['summary']['found']} of {n}.",
        "",
        "## Rounds",
        "",
        "| Round | Old median, ms | New median, ms | Load average before (1, 5, 15 min) |",
        "|---|---|---|---|",
    ]
    for r in res["round_detail"]:
        load = ", ".join(f"{x:.1f}" for x in r["load_before"])
        lines.append(f"| {r['round']} | {fmt(r['old_median'])} | {fmt(r['new_median'])} | {load} |")
    lines += [
        "",
        "Per-call times for every round are in results.json (`calls[i].old_ms`, `calls[i].new_ms`).",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default="data/demo-v2.rl", help="the counted store (opened from a copy)")
    ap.add_argument("--store-label", default="data/demo-v2.rl", help="how the store is named in the results")
    ap.add_argument("--out", default="bench/results/path-timing-2026-12-04")
    ap.add_argument("--pairs", type=int, default=200, help="random pairs of crew-region members")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--src", help=argparse.SUPPRESS)
    ap.add_argument("--home", help=argparse.SUPPRESS)
    ap.add_argument("--calls", help=argparse.SUPPRESS)
    ap.add_argument("--result", dest="out_file", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        args.out = args.out_file
        worker(args)
        return

    started = time.strftime("%Y-%m-%d", time.localtime())
    out = ROOT / args.out
    store_src = Path(args.store).expanduser()
    if not store_src.is_absolute():
        store_src = ROOT / store_src
    if not store_src.is_file():
        sys.exit(f"No store at {store_src}")
    with tempfile.TemporaryDirectory(prefix="path-timing-") as tmp_name:
        tmp = Path(tmp_name)
        store = tmp / "store.rl"
        shutil.copyfile(store_src, store)
        store.chmod(0o444)
        home = tmp / "home"
        old_src = tmp / "old"
        old_src.mkdir()
        archive = subprocess.run(
            ["git", "archive", OLD_REV, "src"], cwd=ROOT, capture_output=True, check=True
        )
        subprocess.run(["tar", "-x", "-C", str(old_src)], input=archive.stdout, check=True)

        sys.path.insert(0, str(ROOT / "src"))
        from edgewise.bench.runner_v2 import store_digest

        digest = store_digest(store)
        members = members_of(home, store)
        calls = recorded_calls(ROOT / "bench" / "results")
        n_recorded = len(calls)
        rng = random.Random(args.seed)
        for _ in range(args.pairs):
            a, b = rng.sample(members, 2)
            calls.append({"source": "random", "arm": "E", "from": a, "to": b, "types": None})
        calls_file = tmp / "calls.json"
        calls_file.write_text(json.dumps(calls), encoding="utf-8")

        runs: dict[str, list[dict[str, Any]]] = {"old": [], "new": []}
        detail = []
        for rnd in range(1, args.rounds + 1):
            row: dict[str, Any] = {"round": rnd, "load_before": [round(x, 2) for x in os.getloadavg()]}
            for engine, src in (("old", old_src / "src"), ("new", ROOT / "src")):
                dest = tmp / f"{engine}-{rnd}.json"
                cmd = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worker",
                    *("--src", str(src), "--home", str(home), "--store", str(store)),
                    *("--calls", str(calls_file), "--result", str(dest)),
                ]
                print(f"round {rnd} {engine}: {len(calls)} calls", flush=True)
                subprocess.run(cmd, check=True, cwd=ROOT)
                got = json.loads(dest.read_text(encoding="utf-8"))
                where = got["engine_from"]
                assert where.startswith(str(old_src if engine == "old" else ROOT / "src")), (
                    f"{engine} ran {where}"
                )
                runs[engine].append(got)
                row[f"{engine}_median"] = statistics.median(c["ms"] for c in got["calls"])
                print(f"  median {row[f'{engine}_median']:.1f} ms", flush=True)
            detail.append(row)

    n = len(calls)
    per_call = []
    different = []
    for i, c in enumerate(calls):
        old_ms = [r["calls"][i]["ms"] for r in runs["old"]]
        new_ms = [r["calls"][i]["ms"] for r in runs["new"]]
        for rnd, (o, w) in enumerate(zip(runs["old"], runs["new"], strict=True), 1):
            if o["calls"][i]["sha256"] != w["calls"][i]["sha256"]:
                different.append({"call": i, "round": rnd})
        per_call.append(
            {
                "i": i,
                "source": c["source"],
                "arm": c["arm"],
                "from": c["from"],
                "to": c["to"],
                "types": c["types"],
                "found": runs["new"][0]["calls"][i]["found"],
                "old_ms": [round(x, 3) for x in old_ms],
                "new_ms": [round(x, 3) for x in new_ms],
            }
        )

    def side(engine: str) -> dict[str, float]:
        pooled = [c["ms"] for r in runs[engine] for c in r["calls"]]
        meds = [statistics.median(c["ms"] for c in r["calls"]) for r in runs[engine]]
        d = describe(pooled)
        d["round_medians_min"], d["round_medians_max"] = min(meds), max(meds)
        return d

    res: dict[str, Any] = {
        "started": started,
        "command": (
            f"python scripts/measure_path.py --store {args.store_label} --pairs {args.pairs} "
            f"--seed {args.seed} --rounds {args.rounds} --out {args.out}"
        ),
        "store": {"path": args.store_label, "graph_digest": digest},
        "old_rev": OLD_REV,
        "old_commit": _git("rev-parse", OLD_REV),
        "new_commit": _git("rev-parse", "HEAD"),
        "new_dirty": bool(_git("status", "--porcelain", "--untracked-files=no", "--", "src")),
        "seed": args.seed,
        "rounds": args.rounds,
        "calls_total": n,
        "calls_recorded": n_recorded,
        "calls_random": args.pairs,
        "machine": machine(),
        "summary": {
            "old": side("old"),
            "new": side("new"),
            "round_ratios": [d["old_median"] / d["new_median"] for d in detail],
            "identical": n * args.rounds - len(different),
            "found": sum(1 for c in per_call if c["found"]),
        },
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
