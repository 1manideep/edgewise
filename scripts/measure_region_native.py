#!/usr/bin/env python3
"""Region compute on Relate 1.6.0: the one-statement walk (``region.level_walk``) and the native walk
(``region.native_walk``) against the levels.

``region.compute`` walks a region in one ``ALL SHORTEST`` statement where that gives the levels' map
exactly, in one ``region.level_walk`` statement otherwise, and level by level past the caps;
``EDGEWISE_REGION=levels`` runs the levels for every walk. ``ENGINES`` names the four runs. This
script computes, on each store given:

* every scope file of the repository that compiles on the store and whose start nodes it holds
  (``scopes/``, ``bench/v2/scope-*.toml``, ``src/edgewise/runner/scope-*.toml``);
* on world v1, whose scope files name no start node, each of ``scopes/*.toml`` from each project, 3
  steps, with and without an exclude of the next project's tickets;
* on world v2, the crew rule from its first 1, 2, 3, 4 and 7 start nodes with the native walk let past
  ``NATIVE_MAX_STARTS`` and ``NATIVE_MAX_PATHS`` (the measurement behind those caps), and as it ships.

Each case runs once per engine untimed, then once per engine per round, the order rotating. The member
map of every run is compared with the levels' map of the same round (members digest and a digest of
every member with its depth). A spy records which engine answered the region walk and the exclude walk.
For the first case per store the native walk answers, the statement runs once more under ``PROFILE``,
for the rung Relate 1.6.0 ran its ``Expand`` on. A few regions are also asked of the quantified pattern
``STEP`` (spec section 6), each in a process of its own stopped after ``--step-timeout`` seconds (none
with ``--step-timeout 0``).

    python scripts/measure_region_native.py --out bench/results/relate-1.6-region-native-2026-12-10

writes results.json, summary.md, command.txt and machine.json there. Every store is read from a copy in
a temporary directory.
"""

# ruff: noqa: S603, S607
# (fixed commands: git, and this file itself)
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from edgewise import RegionError, Store, query, region  # noqa: E402
from edgewise.scope import CompiledScope, Scope, ScopeError, compile_scope  # noqa: E402

LAB = Path.home() / "work/lanes/RELATE16-scratch"
STORES = {
    "v1": str(LAB / "b16/demo.rl"),
    "v2": str(LAB / "b16/demo-v2-compact.rl"),
    "relate": str(LAB / "rr/relate-repo-16.rl"),
}
STORE_NAME = {"v1": "world v1", "v2": "world v2", "relate": "the relate repository"}
SCOPE_GLOBS = ("scopes/**/*.toml", "bench/v2/scope-*.toml", "src/edgewise/runner/scope-*.toml")
CURVE = (1, 2, 3, 4, 7)
# levels: ``EDGEWISE_REGION=levels``. shortest: ``ALL SHORTEST`` where it applies, the levels otherwise
# (the walk before ``region.level_walk``). statement: ``region.level_walk`` for every walk (``ALL SHORTEST``
# turned off). native: as shipped, ``ALL SHORTEST`` where it applies and the statement otherwise.
ENGINES = ("levels", "shortest", "statement", "native")


# ------------------------------------------------------------------------------------------- the cases


@dataclasses.dataclass
class Case:
    store: str
    name: str
    scope: CompiledScope
    file: str  # the scope file it comes from
    starts_cap: int | None = None  # NATIVE_MAX_STARTS for this case, when not the shipped one


def scope_files() -> list[Path]:
    return sorted({p for g in SCOPE_GLOBS for p in ROOT.glob(g)})


def cases_for(key: str, store: Store) -> list[Case]:
    out: list[Case] = []
    for path in scope_files():
        try:
            scope = compile_scope(Scope.from_toml(path.read_text()), store.schema)
        except ScopeError:
            continue
        named = [*(scope.start or ()), *(scope.exclude.start if scope.exclude else ())]
        if region._present(store, named) != named:
            continue
        out.append(Case(key, path.relative_to(ROOT).as_posix(), scope, path.relative_to(ROOT).as_posix()))
    if key == "v1":
        projects = sorted(str(r["id"]) for r in store.run("MATCH (n:Project) RETURN n._id AS id"))
        for path in sorted(ROOT.glob("scopes/*.toml")):
            try:
                text = Scope.from_toml(path.read_text())
                compile_scope(text, store.schema)
            except ScopeError:
                continue
            for i, start in enumerate(projects):
                other = projects[(i + 1) % len(projects)]
                for exclude in (False, True):
                    rule: dict[str, Any] = {"start": [start], "depth": 3}
                    if exclude:
                        rule["exclude"] = {
                            "start": [other],
                            "depth": 1,
                            "relationships": {"IN_PROJECT": "in"},
                        }
                    made = Scope.model_validate({**text.model_dump(by_alias=True), "region": rule})
                    name = f"{path.relative_to(ROOT).as_posix()} from {start}, 3 steps"
                    name += f", less {other}'s tickets" if exclude else ""
                    out.append(
                        Case(key, name, compile_scope(made, store.schema), path.relative_to(ROOT).as_posix())
                    )
    if key == "v2":
        crew = compile_scope(Scope.from_toml((ROOT / "bench/v2/scope-crew.toml").read_text()), store.schema)
        assert crew.start is not None
        for n in CURVE:
            if n <= len(crew.start):
                cut = dataclasses.replace(crew, start=crew.start[:n])
                first = "its first start node" if n == 1 else f"its first {n} start nodes"
                name = f"crew from {first}, no start cap"
                out.append(Case(key, name, cut, "bench/v2/scope-crew.toml", starts_cap=64))
    return out


# --------------------------------------------------------------------------------------------- one run


class Spy:
    """Which walks the native statement answered, and the statements it ran."""

    def __init__(self) -> None:
        self.walks: list[dict[str, Any]] = []
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self._reach_native = region._reach_native
        self._reach_statement = region._reach_statement
        self._native_walk = region.native_walk
        self.off: str | None = None  # "statement" or "shortest": that engine never runs

    def __enter__(self) -> Spy:
        def reach_native(store: Store, starts: Any, params: Any, *args: Any) -> Any:
            found = self._reach_native(store, starts, params, *args)
            self.walks.append({"starts": list(starts), "answered": found is not None, "by": "shortest"})
            return found

        def reach_statement(store: Store, starts: Any, params: Any, *args: Any) -> Any:
            if self.off == "statement":
                return None
            found = self._reach_statement(store, starts, params, *args)
            self.walks.append({"starts": list(starts), "answered": found is not None, "by": "statement"})
            return found

        def native_walk(*args: Any, **kwargs: Any) -> str:
            cypher = self._native_walk(*args, **kwargs)
            self.statements.append((cypher, {}))
            return cypher

        region._reach_native = reach_native  # type: ignore[assignment]
        region._reach_statement = reach_statement  # type: ignore[assignment]
        region.native_walk = native_walk
        return self

    def __exit__(self, *exc: object) -> None:
        region._reach_native = self._reach_native
        region._reach_statement = self._reach_statement
        region.native_walk = self._native_walk


def depths_digest(members: dict[str, int | None]) -> str:
    return hashlib.sha256(json.dumps(sorted(members.items()), default=str).encode()).hexdigest()[:16]


def walked_by(walks: list[dict[str, Any]]) -> str:
    """Which engine answered a walk: the last one tried, when it answered, or the levels."""
    return walks[-1]["by"] if walks and walks[-1]["answered"] else "levels"


def run_once(store: Store, case: Case, engine: str) -> dict[str, Any]:
    os.environ[region.REGION_ENV] = "levels" if engine == "levels" else "native"
    shipped = region.NATIVE_MAX_STARTS, region.NATIVE_MAX_PATHS
    if case.starts_cap is not None:
        region.NATIVE_MAX_STARTS = case.starts_cap
        region.NATIVE_MAX_PATHS = 10**9
    if engine == "statement":
        region.NATIVE_MAX_STARTS = 0
    paths: list[int] = []
    real = store.run

    def counted(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        rows = real(cypher, params)
        if "ALL SHORTEST" in cypher:
            paths.append(sum(int(r["paths"]) for r in rows))
        return rows

    store.run = counted  # type: ignore[method-assign]
    try:
        with Spy() as spy:
            spy.off = "statement" if engine == "shortest" else None
            t0 = time.perf_counter()
            try:
                members: dict[str, int | None] | None = region.compute(store, case.scope)
                error = None
            except RegionError as e:
                members, error = None, str(e)
            ms = (time.perf_counter() - t0) * 1000
    finally:
        region.NATIVE_MAX_STARTS, region.NATIVE_MAX_PATHS = shipped
        store.run = real  # type: ignore[method-assign]
        os.environ.pop(region.REGION_ENV, None)
    own = set(case.scope.start or ())
    region_walks = [w for w in spy.walks if set(w["starts"]) <= own]
    exclude_walks = [w for w in spy.walks if not set(w["starts"]) <= own]
    return {
        "ms": round(ms, 2),
        "members": len(members) if members is not None else None,
        "digest": region.members_digest(members) if members is not None else None,
        "depths": depths_digest(members) if members is not None else None,
        "error": error,
        "region_walk": walked_by(region_walks) if case.scope.start else None,
        "exclude_walk": (
            None if case.scope.exclude is None or case.scope.exclude.depth == 0 else walked_by(exclude_walks)
        ),
        "native_statements": len(spy.statements),
        "native_paths": paths,
    }


def plan_rungs(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        actual = node.get("actual") or {}
        if node.get("operator") == "Expand":
            out.append(
                {
                    "rung": (actual.get("kernel") or {}).get("rung"),
                    "frontier_decline": actual.get("frontier_decline"),
                }
            )
        for child in node.get("children") or []:
            walk(child)

    if plan:
        walk(plan["root"])
    return out


def profile(store: Store, case: Case) -> list[dict[str, Any]]:
    """Every native statement ``compute`` runs for ``case``, run again under ``PROFILE``: the rung of each
    Expand."""
    seen: list[tuple[str, dict[str, Any]]] = []
    real = store.run

    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if "ALL SHORTEST" in cypher:
            seen.append((cypher, dict(params or {})))
        return real(cypher, params)

    store.run = run  # type: ignore[method-assign]
    try:
        region.compute(store, case.scope)
    finally:
        store.run = real  # type: ignore[method-assign]
    out = []
    for cypher, params in seen:
        cur = store._conn.execute("PROFILE " + cypher, params)
        rows = cur.fetchall()
        out.append(
            {
                "case": case.name,
                "statement": cypher,
                "starts": len(params.get("starts", [])),
                "blocked": len(params.get("blocked", [])),
                "rows": len(rows),
                "expand": plan_rungs(cur.consume().plan),
            }
        )
    return out


# -------------------------------------------------------------------------------------- the STEP form


def step_cases(key: str, cases: list[Case]) -> Iterator[Case]:
    """Regions the quantified pattern ``STEP`` is asked for: rules without an exclude, one per kind."""
    wanted = {
        "v1": ("scopes/open.toml from Project:LNT, 3 steps",),
        "v2": ("scopes/v2/contractor.toml", "crew from its first start node, no start cap"),
        "relate": (),
    }[key]
    for case in cases:
        if case.name in wanted:
            yield case


def step_cypher(scope: CompiledScope) -> str:
    return (
        "MATCH (s) WHERE s._id IN $start "
        f"MATCH (s) {region.STEP}{{1,{scope.depth}}} (b) RETURN DISTINCT b._id AS id"
    )


def step_worker(args: argparse.Namespace) -> None:
    """One STEP statement, in its own process: print its time and the ids it returns."""
    spec = json.loads(args.step)
    with Store.open(spec["store"]) as store:
        scope = compile_scope(Scope.from_toml((ROOT / spec["file"]).read_text()), store.schema)
        scope = dataclasses.replace(scope, start=tuple(spec["start"]), depth=spec["depth"])
        params = {**region.step_params(scope), "start": list(scope.start or ())}
        t0 = time.perf_counter()
        rows = store.run(step_cypher(scope), params)
        ms = (time.perf_counter() - t0) * 1000
    print(json.dumps({"ms": round(ms, 2), "ids": sorted({str(r["id"]) for r in rows})}))


def run_step(store_path: str, case: Case, timeout: float) -> dict[str, Any]:
    spec = {
        "store": store_path,
        "file": case.file,
        "start": list(case.scope.start or ()),
        "depth": case.scope.depth,
    }
    cmd = [sys.executable, __file__, "--step", json.dumps(spec)]
    t0 = time.perf_counter()
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=True)
    except subprocess.TimeoutExpired:
        return {"case": case.name, "ms": None, "stopped_after_s": timeout}
    wall = (time.perf_counter() - t0) * 1000
    got = json.loads(done.stdout.strip().splitlines()[-1])
    return {"case": case.name, "ms": got["ms"], "process_ms": round(wall, 1), "ids": got["ids"]}


# -------------------------------------------------------------------------------------------- the runs


def load() -> list[float]:
    return [round(x, 2) for x in os.getloadavg()]


def measure_store(key: str, path: str, rounds: int, step_timeout: float) -> dict[str, Any]:
    out: dict[str, Any] = {"store": path, "cases": [], "profile": [], "step": []}
    with Store.open(path) as store:
        cases = cases_for(key, store)
        for case in cases:
            row: dict[str, Any] = {"name": case.name, "starts_cap": case.starts_cap, "runs": {}, "warm": {}}
            for engine in ENGINES:
                row["warm"][engine] = run_once(store, case, engine)
            for r in range(rounds):
                k = r % len(ENGINES)
                order = ENGINES[k:] + ENGINES[:k]
                for engine in order:
                    got = run_once(store, case, engine)
                    got["round"], got["load"] = r + 1, load()
                    row["runs"].setdefault(engine, []).append(got)
            lv = row["runs"]["levels"]
            every = [x for e in ENGINES for x in [row["warm"][e], *row["runs"][e]]]
            row["identical"] = all(
                (x["digest"], x["depths"], x["error"]) == (lv[0]["digest"], lv[0]["depths"], lv[0]["error"])
                for x in every
            )
            row["members"] = lv[0]["members"]
            row["walks"] = {
                e: {"region": row["runs"][e][0]["region_walk"], "exclude": row["runs"][e][0]["exclude_walk"]}
                for e in ENGINES
            }
            row["region_walk"] = row["walks"]["native"]["region"]
            row["exclude_walk"] = row["walks"]["native"]["exclude"]
            row["native_statements"] = row["runs"]["shortest"][0]["native_statements"]
            row["native_paths"] = row["runs"]["shortest"][0]["native_paths"]
            row["levels_ran_native"] = any(x["native_statements"] for x in lv)
            row["median_ms"] = {
                e: round(statistics.median(x["ms"] for x in row["runs"][e]), 2) for e in ENGINES
            }
            row["ratio"] = {
                e: round(row["median_ms"][e] / row["median_ms"]["levels"], 2)
                for e in ENGINES
                if e != "levels"
            }
            out["cases"].append(row)
            print(
                f"{key} {case.name}: {row['members']} members, walks {row['walks']}, "
                f"median ms {row['median_ms']}, identical {row['identical']}",
                flush=True,
            )
        out["profile"] = []
        walked = {r["name"]: r for r in out["cases"]}
        for walk in ("region_walk", "exclude_walk"):
            first = next(
                (c for c in cases if c.starts_cap is None and walked[c.name][walk] == "shortest"), None
            )
            if first is not None and first.name not in {p["case"] for p in out["profile"]}:
                out["profile"] += profile(store, first)
        steps = list(step_cases(key, cases)) if step_timeout > 0 else []
        levels_map = {}
        for case in steps:
            os.environ[region.REGION_ENV] = "levels"
            try:
                levels_map[case.name] = region.compute(store, case.scope)
            finally:
                os.environ.pop(region.REGION_ENV, None)
    for case in steps:
        got = run_step(path, case, step_timeout)
        members = levels_map[case.name]
        past = sorted(set(members) - set(case.scope.start or ()))
        if got.get("ids") is not None:
            ids = got.pop("ids")
            got["ids_returned"] = len(ids)
            got["equals_region"] = sorted(set(ids) - set(case.scope.start or ())) == past
        got["region_members_past_start"] = len(past)
        got["levels_ms"] = next(r["median_ms"]["levels"] for r in out["cases"] if r["name"] == case.name)
        out["step"].append(got)
        print(f"{key} STEP {case.name}: {got}", flush=True)
    return out


# ----------------------------------------------------------------------------------------- the summary


def git(*cmd: str) -> str:
    return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()


def machine() -> dict[str, Any]:
    cpu, mem_gb = "", None
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemTotal"):
            mem_gb = round(int(line.split()[1]) / 2**20)
    import relate

    return {
        "platform": platform.platform(),
        "chip": cpu or platform.processor(),
        "cpus": os.cpu_count(),
        "memory_gb": mem_gb,
        "python": {f"relate {relate.__version__}": platform.python_version()},
        "shared": (
            "a cloud machine shared with other jobs while this ran (the run waited for a machine-wide "
            "slot); load averages are recorded per run"
        ),
    }


def fmt(ms: float | None) -> str:
    if ms is None:
        return "-"
    return f"{ms:,.0f}" if ms >= 100 else f"{ms:,.1f}"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def summary_md(res: dict[str, Any]) -> str:
    m = res["machine"]
    allcases = [c for st in res["stores"].values() for c in st["cases"]]
    shipped = [c for c in allcases if c["starts_cap"] is None]
    files = [c for c in shipped if " from " not in c["name"]]
    same = sum(c["identical"] for c in allcases)
    loads = [r["load"][0] for c in allcases for e in ENGINES for r in c["runs"][e]]
    cap = res["native_max_starts"]

    def count(cases: list[dict[str, Any]], engine: str, walk: str, by: str) -> int:
        return sum(c["walks"][engine][walk] == by for c in cases)

    excl = [c for c in shipped if c["exclude_walk"] is not None]
    by_files = {by: count(files, "native", "region", by) for by in ("shortest", "statement", "levels", None)}
    lines = [
        "# Region compute on Relate 1.6.0: one statement per region against ALL SHORTEST and the levels",
        "",
        f"Outputs: in {same} of {len(allcases)} cases every engine gave the same member map, with the same "
        f"depths, in the untimed run and every one of {res['rounds']} rounds.",
        f"Region walks as shipped (native): of the {len(files)} scope files as written, the one statement "
        f"(`region.level_walk`) walked {by_files['statement']}, `ALL SHORTEST` {by_files['shortest']} and "
        f"the levels {by_files['levels']}; the other {by_files[None]} have no start node, so no walk. Over "
        f"all {len(shipped)} cases as they ship, the statement walked "
        f"{count(shipped, 'native', 'region', 'statement')}, `ALL SHORTEST` "
        f"{count(shipped, 'native', 'region', 'shortest')} and the levels "
        f"{count(shipped, 'native', 'region', 'levels')}.",
        f"Exclude walks as shipped: of the {len(excl)} cases that walk an exclude, the statement walked "
        f"{count(excl, 'native', 'exclude', 'statement')} and `ALL SHORTEST` "
        f"{count(excl, 'native', 'exclude', 'shortest')}.",
        "",
        f"Measured {res['started']} on {m['chip']}, {m['cpus']} CPUs, {m['memory_gb']} GB. The machine "
        f"was shared with other jobs while this ran: its 1-minute load average was {min(loads):.1f} to "
        f"{max(loads):.1f} over the timed runs (every run's load is in results.json).",
        "",
        f"- Code: `{res['commit']}`{' with local changes' if res['src_dirty'] else ''}.",
        f"- Rounds: {res['rounds']} per case, after one untimed run per engine. The engine order "
        "rotates each round. Every engine runs in one process per store, on a copy of the store; each "
        "run is one `region.compute` call.",
        f"- Command: `{res['command']}`",
        "",
        "## Engines",
        "",
        "- levels: `EDGEWISE_REGION=levels`: `shortest.expander` and `query.shortest_level`, one statement "
        "per level.",
        "- shortest: `region.native_walk`, one `ALL SHORTEST` statement, where every type of the walk goes "
        f"the same way, the walk takes {res['native_min_depth']} steps or more, and it has at most "
        f"{plural(cap, 'start node')}; the levels otherwise. It reads every shortest path from a start to "
        f"each node, at most {res['native_max_paths']:,}; a walk that reaches that many runs the levels. "
        "This is the walk before `region.level_walk`.",
        "- statement: `region.level_walk`, one statement that walks every level inside Relate, for every "
        "walk of 1 step or more whose start nodes and nodes to leave out are at most "
        f"{res['native_max_members']:,} store ids; `ALL SHORTEST` is turned off.",
        "- native: as shipped. `ALL SHORTEST` where it applies, the statement otherwise, the levels past "
        "the caps.",
        "",
        "Each walk column names the engine that answered the region walk and, after the slash, the "
        "exclude walk (`-` where there is none: no start node, or no exclude). The ratios are each "
        "engine's median over the levels' median.",
        "",
    ]
    for key, store in res["stores"].items():
        lines += [
            f"## {STORE_NAME[key][0].upper()}{STORE_NAME[key][1:]}",
            "",
            f"Store: a copy of `{store['store']}`.",
            "",
            "| Case | Members | Walks, shortest | Walks, statement | Walks, native | Levels, ms "
            "| Shortest, ms | Statement, ms | Native, ms | Shortest / levels | Statement / levels "
            "| Native / levels | Same |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for c in store["cases"]:
            w = {e: f"{c['walks'][e]['region'] or '-'} / {c['walks'][e]['exclude'] or '-'}" for e in ENGINES}
            ms = c["median_ms"]
            lines.append(
                f"| {c['name']} | {c['members'] if c['members'] is not None else 'refused'} | "
                f"{w['shortest']} | {w['statement']} | {w['native']} | {fmt(ms['levels'])} | "
                f"{fmt(ms['shortest'])} | {fmt(ms['statement'])} | {fmt(ms['native'])} | "
                f"{c['ratio']['shortest']:.2f} | {c['ratio']['statement']:.2f} | "
                f"{c['ratio']['native']:.2f} | "
                f"{'yes' if c['identical'] else 'NO'} |"
            )
        lines.append("")
        for p in store["profile"]:
            rungs = ", ".join(
                f"{e['rung']}" + (f" ({e['frontier_decline']})" if e["frontier_decline"] else "")
                for e in p["expand"]
            )
            lines += [
                f"PROFILE of an `ALL SHORTEST` statement of {p['case']} "
                f"({plural(p['starts'], 'start node')}, "
                f"{plural(p['blocked'], 'id')} in `$blocked`, {plural(p['rows'], 'row')}): Expand rung "
                f"{rungs}.",
                "",
            ]
        for st in store["step"]:
            if st["ms"] is None:
                got = f"stopped after {st['stopped_after_s']:.0f} s"
            else:
                got = f"{fmt(st['ms'])} ms, {'exactly' if st['equals_region'] else 'NOT'} the region's nodes"
            lines.append(f"- `STEP` for {st['case']}: {got}; the levels took {fmt(st['levels_ms'])} ms.")
        if store["step"]:
            lines.append("")
    lines += [
        "## Limits of this measurement",
        "",
        f"- Times are medians of {res['rounds']} runs on a shared, loaded machine; every run's time is in "
        "results.json. Differences of a few milliseconds are within the noise.",
        f"- The crew rows with no start cap let `ALL SHORTEST` run past the shipped caps of "
        f"{plural(cap, 'start node')} and {res['native_max_paths']:,} paths; they measure the caps, and "
        "no scope ships that way.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--step-timeout", type=float, default=60.0)
    parser.add_argument("--stores", default=",".join(STORES))
    parser.add_argument("--step", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.step:
        step_worker(args)
        return
    if args.out is None:
        parser.error("--out is required")
    command = (
        "python scripts/measure_region_native.py "
        + " ".join(
            f"--{k.replace('_', '-')} {v}"
            for k, v in (("rounds", args.rounds), ("step_timeout", args.step_timeout))
        )
        + f" --out {args.out}"
    )
    res: dict[str, Any] = {
        "started": time.strftime("%Y-%m-%d", time.gmtime()),
        "command": command,
        "commit": git("rev-parse", "--short", "HEAD"),
        "src_dirty": bool(git("status", "--porcelain", "src", "scripts")),
        "rounds": args.rounds,
        "native_max_starts": region.NATIVE_MAX_STARTS,
        "native_max_paths": region.NATIVE_MAX_PATHS,
        "native_min_depth": region.NATIVE_MIN_DEPTH,
        "native_max_members": query.NATIVE_MAX_MEMBERS,
        "machine": machine(),
        "stores": {},
    }
    with tempfile.TemporaryDirectory(prefix="region-native-") as tmp:
        for key in args.stores.split(","):
            copy = Path(tmp) / f"{key}.rl"
            shutil.copyfile(STORES[key], copy)
            res["stores"][key] = measure_store(key, str(copy), args.rounds, args.step_timeout)
            res["stores"][key]["store"] = STORES[key]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(res, indent=1) + "\n")
    (args.out / "summary.md").write_text(summary_md(res))
    (args.out / "command.txt").write_text(command + "\n")
    (args.out / "machine.json").write_text(json.dumps(res["machine"], indent=1) + "\n")


if __name__ == "__main__":
    main()
