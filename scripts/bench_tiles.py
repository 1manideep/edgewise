"""Tiles at scale: build world v2 at any size with its region computed in pieces, fingerprint the DEV
briefs on the full store, cut tiles, then serve the same briefs from tiles in a fresh process that never
opens the store, and compare. Each step is its own process; run each through the heavy-job semaphore.

    python scripts/bench_tiles.py world --scale 50 --out DIR
        World v2 (seed 7) at that scale in DIR/world.rl with no vectors, written in chunked commits, and
        the crew region computed and written by ``tiles_region`` (in pieces under Relate's 256 MB value
        limit, commits under its write-ahead cap). DIR/world.json says how long each step took.

    python scripts/bench_tiles.py master --store DIR/world.rl --out MASTER.json
        A copy of the store under the crew grant: the sha256 of every DEV brief as arm P attaches it
        (never the text), the brief time per question, and the process's resident size.

    python scripts/bench_tiles.py build --store DIR/world.rl --root TILES [--vectors] [--relate PATH]
        Tiles of the crew region, gated (everything the crew scope excludes is the forbidden set).
        ``--vectors`` builds against world v2's full schema with one 384-dimension hashing vector per
        item that embeds (so tiles hold vectors as a real 1M build would), computed at build time.

    python scripts/bench_tiles.py serve --root TILES --out SERVE.json [--vectors] [--budget-mb 256]
                                         [--search N]
        A fresh process: open the map, brief every DEV question cold then warm, and report per question
        the time, the tiles it read, the loads, and the resident size at each stage. ``--search N`` also
        times N vector searches over every tile (what a brief that names no item costs).

    python scripts/bench_tiles.py compare MASTER.json SERVE.json
        Digests side by side: the count that match and every one that does not (ids only).

    python scripts/bench_tiles.py hubs --tickets 300000 --hubs 3 --out DIR [--hub-chunk 4096]
        A synthetic world in files with a few hubs of 100,000 links and more: the region computed from the
        files, tiles built, and briefs naming hubs and tickets served from tiles and compared with the
        same briefer built in memory over the same links.

The 30 DEV questions only; question text never leaves the process.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SEED = 7
CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
NODE_CHUNK = 2000
EDGE_CHUNK = 20_000


def rss_mb() -> float:
    """This process's resident size now (ps), in MB."""
    out = subprocess.run(  # noqa: S603 - a fixed tool and this process's id
        ["/bin/ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, check=True
    )
    return round(int(out.stdout.strip()) / 1024, 1)


def peak_mb() -> float:
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


def digest(question: str, text: str) -> str:
    from edgewise import prebrief
    from edgewise.bench.arm_attached import attach

    return hashlib.sha256(attach(question, [prebrief.block(text)]).encode()).hexdigest()


def dev() -> list[tuple[str, str]]:
    from edgewise.bench.v2 import load_questions

    _, qs = load_questions(DEV)
    return [(q.id, q.question) for q in qs]


def schema(vectors: bool) -> Any:
    """World v2's schema: without embed lines (the store holds no vectors), or whole with the 384-wide
    hashing embedder named in place of the model (tiles then hold one vector per item that embeds)."""
    from edgewise.schema import Schema

    text = (ROOT / "world-v2.schema.toml").read_text(encoding="utf-8")
    if vectors:
        text = re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-384"', text)
    else:
        text = re.sub(r"(?m)^embed = .*\n", "", text)
    return Schema.from_toml(text)


def crew(vectors: bool) -> Any:
    from edgewise.scope import Scope, compile_scope

    return compile_scope(Scope.load(CREW), schema(vectors))


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))], 2)


# world ------------------------------------------------------------------------------------------------


class _NoVectors:
    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name, self.dimensions = model_name, dimensions

    def embed_passages(self, texts: Any) -> Any:
        raise AssertionError("this store holds no vectors")

    def embed_query(self, text: str) -> Any:
        raise AssertionError("this store holds no vectors")


def world(scale: float, out: Path) -> dict[str, Any]:
    from edgewise import region, tiles_region
    from edgewise.demo import generate_v2
    from edgewise.store import Store

    out.mkdir(parents=True, exist_ok=True)
    path = out / "world.rl"
    if path.exists():
        path.unlink()
    sch = schema(False)
    r: dict[str, Any] = {"scale": scale, "seed": SEED}
    t0 = time.perf_counter()
    ws = generate_v2.build_world(SEED, scale).workspace
    r["generate_s"] = round(time.perf_counter() - t0, 2)
    r["nodes"] = sum(len(v) for v in ws.nodes.values())
    r["links"] = sum(len(v) for v in ws.edges.values())
    store_id = f"world-v2-seed-{SEED}-scale-{scale:g}".replace(".", "p")
    t0 = time.perf_counter()
    emb = _NoVectors(sch.store.embedding_model, sch.store.embedding_dimensions)
    with Store.create(path, sch, emb, store_id=store_id) as store:
        for label in sch.labels:
            rows = ws.nodes.get(label) or []
            for k in range(0, len(rows), NODE_CHUNK):
                store.add_nodes(label, rows[k : k + NODE_CHUNK])
        for rel in sch.relationships:
            pairs = list(ws.edges.get(rel) or [])
            for k in range(0, len(pairs), EDGE_CHUNK):
                store.add_edges(rel, pairs[k : k + EDGE_CHUNK])
    del ws
    r["write_s"] = round(time.perf_counter() - t0, 2)
    scope = crew(False)
    with Store.open(path, read_only=False) as store:
        t0 = time.perf_counter()
        members = tiles_region.compute(store, scope)
        r["region_compute_s"] = round(time.perf_counter() - t0, 2)
        t0 = time.perf_counter()
        tiles_region.write(store, scope, members)
        r["region_write_s"] = round(time.perf_counter() - t0, 2)
        r["members"] = len(members)
        _, ids = region.open_region(store, scope)
        r["region_opens"] = len(ids) == len(members)
    r["file_mb"] = round(path.stat().st_size / 2**20, 1)
    r["peak_mb"] = peak_mb()
    (out / "world.json").write_text(json.dumps(r, indent=1))
    return r


# master -----------------------------------------------------------------------------------------------


def master(store: Path, out: Path) -> dict[str, Any]:
    from edgewise import prebrief
    from edgewise.grants import Home, grant_for_store
    from edgewise.walker import Edgewise

    r: dict[str, Any] = {"store": str(store), "rss_imports_mb": rss_mb()}
    work = Path(tempfile.mkdtemp(prefix="tiles-master-", dir=out.parent))
    try:
        copy = work / "store.rl"
        shutil.copyfile(store, copy)  # a grant writes into the store
        home = Home(work / "home")
        grant = grant_for_store(
            home, copy, agent="tiles-bench", scope_path=CREW, ttl_seconds=3600, brief=True
        )
        t0 = time.perf_counter()
        ew = Edgewise.open(copy, grant=grant, home=home)
        r["open_s"] = round(time.perf_counter() - t0, 2)
        r["rss_open_mb"] = rss_mb()
        try:
            t0 = time.perf_counter()
            _ = ew.briefer
            r["briefer_s"] = round(time.perf_counter() - t0, 2)
            r["rss_briefer_mb"] = rss_mb()
            r["members"] = len(ew.members)
            digests: dict[str, str] = {}
            ms: list[float] = []
            for qid, q in dev():
                t0 = time.perf_counter()
                res = prebrief.brief_once(ew, q)
                ms.append((time.perf_counter() - t0) * 1000)
                digests[qid] = digest(q, res.text)
            r["brief_ms_p50"], r["brief_ms_p95"] = pct(ms, 0.5), pct(ms, 0.95)
            r["rss_after_mb"] = rss_mb()
            r["digests"] = digests
        finally:
            ew.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    r["peak_mb"] = peak_mb()
    out.write_text(json.dumps(r, indent=1))
    return r


# build ------------------------------------------------------------------------------------------------


def build(store: Path, root: Path, vectors: bool, cli: str | None, items: int | None) -> dict[str, Any]:
    from dataclasses import asdict

    from edgewise import tiles_build
    from edgewise.embed import HashEmbedder
    from edgewise.store import Store

    r: dict[str, Any] = {"store": str(store), "vectors": vectors, "rss_imports_mb": rss_mb()}
    t0 = time.perf_counter()
    with Store.open(store) as st:
        r["open_s"] = round(time.perf_counter() - t0, 2)
        scope = crew(vectors)
        src = tiles_build.StoreSource(st, scope)
        t0 = time.perf_counter()
        forbidden = src.excluded()
        r["forbidden"] = len(forbidden)
        r["forbidden_s"] = round(time.perf_counter() - t0, 2)
        kw: dict[str, Any] = {"forbidden": forbidden, "cli": cli, "log": lambda m: print(m, file=sys.stderr)}
        if vectors:
            kw["embedder"] = HashEmbedder(384)
        if items:
            kw["items_per_tile"] = items
        t0 = time.perf_counter()
        rep = tiles_build.build(src, root, **kw)
        r["build_s"] = round(time.perf_counter() - t0, 2)
    r["report"] = asdict(rep)
    r["peak_mb"] = peak_mb()
    return r


# serve ------------------------------------------------------------------------------------------------


def serve(root: Path, out: Path, vectors: bool, budget_mb: float, searches: int) -> dict[str, Any]:
    r: dict[str, Any] = {"root": str(root), "budget_mb": budget_mb, "rss_start_mb": rss_mb()}
    from edgewise import tiles
    from edgewise.embed import HashEmbedder

    qs = dev()
    scope = crew(vectors)
    r["rss_imports_mb"] = rss_mb()
    t0 = time.perf_counter()
    tb = tiles.TiledBriefs(root, scope, budget_mb=budget_mb, embedder=HashEmbedder(384) if vectors else None)
    r["open_s"] = round(time.perf_counter() - t0, 3)
    m = tb.m
    r["members"] = m.n
    r["tiles"] = len(m.tiles)
    r["tiles_with_vectors"] = sum(1 for t in m.tiles if t.vectors)
    r["map_file_mb"] = round((tiles.resolve_set(root) / tiles.MAP_NAME).stat().st_size / 2**20, 2)
    r["map_bytes_per_member"] = round(m.nbytes() / max(1, m.n), 1)
    r["rss_map_mb"] = rss_mb()
    passes: dict[str, Any] = {}
    digests: dict[str, str] = {}
    for name in ("cold", "warm"):
        per: list[dict[str, Any]] = []
        for qid, q in qs:
            b = tb.brief(q)
            d = digest(q, b.text)
            if name == "cold":
                digests[qid] = d
            elif digests[qid] != d:
                r.setdefault("unstable", []).append(qid)
            s = tb.last
            per.append(
                {
                    "id": qid,
                    "ms": round(s.ms, 2),
                    "tiles": len(s.tiles),
                    "loads": s.loads,
                    "load_ms": round(s.load_ms, 2),
                    "mb_read": round(s.bytes_read / 2**20, 2),
                    "searched": s.searched,
                }
            )
        ms = [p["ms"] for p in per]
        passes[name] = {
            "ms_p50": pct(ms, 0.5),
            "ms_p95": pct(ms, 0.95),
            "ms_max": round(max(ms), 2),
            "tiles_p50": pct([p["tiles"] for p in per], 0.5),
            "tiles_max": max(p["tiles"] for p in per),
            "loads_total": sum(p["loads"] for p in per),
            "searched": sum(1 for p in per if p["searched"]),
            "rss_after_mb": rss_mb(),
            "per_question": per,
        }
    r["passes"] = passes
    r["cache"] = {
        "peak_est_mb": round(tb.cache.peak / 2**20, 1),
        "evictions": tb.cache.stats.evictions,
        "open_now": len(tb.cache.live),
    }
    r["digests"] = digests
    if searches and vectors:
        emb = HashEmbedder(384)
        times: list[float] = []
        opened = 0
        for _, q in qs[:searches]:
            v = emb.embed_query(q)
            before = tb.last.search_tiles
            t0 = time.perf_counter()
            tb.vector_search(v, 5)
            times.append((time.perf_counter() - t0) * 1000)
            opened = tb.last.search_tiles - before
        r["search"] = {
            "n": len(times),
            "ms_p50": pct(times, 0.5),
            "ms_max": round(max(times), 1),
            "tiles_opened_each": opened,
            "rss_after_mb": rss_mb(),
        }
    tb.close()
    r["rss_closed_mb"] = rss_mb()
    r["peak_mb"] = peak_mb()
    out.write_text(json.dumps(r, indent=1))
    return r


def compare(a: Path, b: Path) -> dict[str, Any]:
    x = json.loads(a.read_text())["digests"]
    y = json.loads(b.read_text())["digests"]
    diff = sorted(k for k in x if x[k] != y.get(k))
    return {
        "questions": len(x),
        "same": len(x) - len(diff),
        "different": diff,
        "missing": sorted(set(x) - set(y)),
    }


# hubs -------------------------------------------------------------------------------------------------


HUB_SCOPE = """id = "hubs"
labels = ["Project", "Ticket", "Person"]

[relationships]
ASSIGNED_TO = "both"
IN_PROJECT = "both"
BLOCKS = "out"

[region]
start = ["Project:BIG"]
depth = 4
"""


def hubs(tickets: int, n_hubs: int, out: Path, hub_chunk: int | None, check_items: int) -> dict[str, Any]:
    """A world in files where ``n_hubs`` people are each assigned about 40% of ``tickets`` (over 100,000
    links each from 250,000 tickets), around ordinary people, projects and blocking links. Briefs naming
    hubs and tickets are served from tiles; up to ``check_items`` members, the same briefer is also built
    in memory over the same links and every hub's row and every brief must be identical."""
    from edgewise import brief as briefing
    from edgewise import connect, query, tiles, tiles_build
    from edgewise.scope import Scope, compile_scope

    rng = random.Random(11)  # noqa: S311 - a reproducible synthetic world
    out.mkdir(parents=True, exist_ok=True)
    nodes, links = out / "nodes.jsonl", out / "links.jsonl"
    hub_names = [f"hub{i}" for i in range(n_hubs)]
    people = [*hub_names, *[f"p{i}" for i in range(max(50, tickets // 200))]]
    projects = ["BIG", *[f"P{i}" for i in range(max(4, tickets // 5000))]]
    words = ["export", "login", "search", "billing", "sync", "retry", "cache", "upload", "audit", "queue"]
    r: dict[str, Any] = {"tickets": tickets, "hubs": n_hubs}
    t0 = time.perf_counter()
    with nodes.open("w") as f:
        for p in projects:
            f.write(json.dumps({"label": "Project", "props": {"key": p, "name": f"Project {p}"}}) + "\n")
        for h in people:
            f.write(json.dumps({"label": "Person", "props": {"handle": h, "name": h.title()}}) + "\n")
        for i in range(tickets):
            t = f"{rng.choice(words)} {rng.choice(words)} issue {i}"
            f.write(json.dumps({"label": "Ticket", "props": {"key": f"T-{i}", "title": t}}) + "\n")
    n_links = 0
    with links.open("w") as f:
        for i in range(tickets):
            rows = [(f"Ticket:T-{i}", "IN_PROJECT", f"Project:{projects[i % len(projects)]}")]
            rows += [(f"Ticket:T-{i}", "ASSIGNED_TO", f"Person:{h}") for h in hub_names if rng.random() < 0.4]
            rows.append((f"Ticket:T-{i}", "ASSIGNED_TO", f"Person:{rng.choice(people[n_hubs:])}"))
            if i and rng.random() < 0.4:
                rows.append((f"Ticket:T-{i}", "BLOCKS", f"Ticket:T-{rng.randrange(i)}"))
            for a, ty, b in rows:
                f.write(json.dumps({"from": a, "type": ty, "to": b}) + "\n")
            n_links += len(rows)
    r["links"] = n_links
    r["write_files_s"] = round(time.perf_counter() - t0, 2)
    sch = schema(False)
    scope = compile_scope(Scope.from_toml(HUB_SCOPE), sch)
    t0 = time.perf_counter()
    src = tiles_build.JsonlSource(nodes, links, sch, scope, store_id="hub-world")
    r["region_s"] = round(time.perf_counter() - t0, 2)
    r["members"] = len(src.members())
    root = out / "tiles"
    kw: dict[str, Any] = {"log": lambda m: print(m, file=sys.stderr)}
    if hub_chunk:
        kw["hub_chunk"] = hub_chunk
    t0 = time.perf_counter()
    rep = tiles_build.build(src, root, **kw)
    r["build_s"] = round(time.perf_counter() - t0, 2)
    keep = ("tiles", "hub_tiles", "hubs", "hub_cap", "max_degree", "entries", "stored_links", "tile_bytes")
    r["build"] = {k: getattr(rep, k) for k in keep}
    r["build"]["seconds"] = rep.seconds
    r["build"]["gate"] = rep.gate
    r["build_peak_mb"] = peak_mb()
    qs = [
        *(f"What is {h} working on?" for h in hub_names),
        *(f"How is T-{rng.randrange(tickets)} related to T-{rng.randrange(tickets)}?" for _ in range(8)),
        *(f"Who is assigned T-{rng.randrange(tickets)}?" for _ in range(4)),
        *(f"How many tickets is {h} assigned to?" for h in hub_names[:2]),
        *(f"Which tickets block T-{rng.randrange(tickets)}?" for _ in range(4)),
    ]
    tb = tiles.TiledBriefs(root, scope)
    try:
        m = tb.m
        hub_ids = [m.index[f"Person:{h}"] for h in hub_names]
        r["hub_degrees"] = [int(m.degree[u]) for u in hub_ids]
        r["hub_pieces"] = [len(m.hub_tiles[u]) for u in hub_ids]
        served: list[dict[str, Any]] = []
        texts: list[str] = []
        for q in qs:
            texts.append(tb.brief(q).text)
            s = tb.last
            served.append(
                {"ms": round(s.ms, 2), "tiles": len(s.tiles), "loads": s.loads, "searched": s.searched}
            )
        r["rss_served_mb"] = rss_mb()
        r["served"] = {
            "questions": len(qs),
            "ms_p50": pct([x["ms"] for x in served], 0.5),
            "ms_max": max(x["ms"] for x in served),
            "tiles_p50": pct([x["tiles"] for x in served], 0.5),
            "tiles_max": max(x["tiles"] for x in served),
            "searched": sum(1 for x in served if x["searched"]),
            "per_question": served,
        }
        if check_items and r["members"] <= check_items:
            t0 = time.perf_counter()
            ids = src.members()
            gists: dict[str, str] = {}
            props: dict[str, Any] = {}
            for item in src.items():
                gists[item.id] = query.node_title(scope, src.label_of(item.id), item.props)
                props[item.id] = item.props
            bf = briefing.Briefer(
                graph=connect.RegionGraph.build(ids, src.label_of, src.links(), tiles_build.walkable(scope)),
                lex=briefing.Lexicon.build(gists),
                schema_types=tuple(sch.relationships),
                allowed_types=tuple(t for t in sch.relationships if t in scope.all_types),
                labels=tuple(label for label in sch.labels if label in scope.labels),
                ends={t: (frozenset(s.from_), frozenset(s.to)) for t, s in sch.relationships.items()},
            )
            r["in_memory_build_s"] = round(time.perf_counter() - t0, 2)
            g = bf.graph
            r["degrees_equal"] = list(m.degree) == g.degree
            r["hub_rows_equal"] = all(list(tb.graph.adj[u]) == g.adj[u] for u in hub_ids)

            def fields(want: list[str]) -> dict[str, dict[str, object]]:
                return {
                    i: dict(query.node_fields(scope, src.label_of(i), props[i])) for i in want if i in props
                }

            same = sum(bf.brief(q, fields=fields).text == texts[k] for k, q in enumerate(qs))
            r["identical_briefs"] = f"{same}/{len(qs)}"
    finally:
        tb.close()
    r["peak_mb"] = peak_mb()
    (out / "hubs.json").write_text(json.dumps(r, indent=1))
    shutil.rmtree(root, ignore_errors=True)
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("world")
    w.add_argument("--scale", type=float, required=True)
    w.add_argument("--out", type=Path, required=True)
    ma = sub.add_parser("master")
    ma.add_argument("--store", type=Path, required=True)
    ma.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("build")
    b.add_argument("--store", type=Path, required=True)
    b.add_argument("--root", type=Path, required=True)
    b.add_argument("--vectors", action="store_true")
    b.add_argument("--relate")
    b.add_argument("--items-per-tile", type=int)
    s = sub.add_parser("serve")
    s.add_argument("--root", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--vectors", action="store_true")
    s.add_argument("--budget-mb", type=float, default=256)
    s.add_argument("--search", type=int, default=0)
    c = sub.add_parser("compare")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    h = sub.add_parser("hubs")
    h.add_argument("--tickets", type=int, required=True)
    h.add_argument("--hubs", type=int, default=3)
    h.add_argument("--out", type=Path, required=True)
    h.add_argument("--hub-chunk", type=int)
    h.add_argument("--check-up-to", type=int, default=400_000)
    a = ap.parse_args()
    if a.cmd == "world":
        res = world(a.scale, a.out)
    elif a.cmd == "master":
        res = master(a.store, a.out)
        res = {k: v for k, v in res.items() if k != "digests"}
    elif a.cmd == "build":
        res = build(a.store, a.root, a.vectors, a.relate, a.items_per_tile)
    elif a.cmd == "serve":
        res = serve(a.root, a.out, a.vectors, a.budget_mb, a.search)
        res = {k: v for k, v in res.items() if k not in ("digests",)}
        for p in res.get("passes", {}).values():
            p.pop("per_question", None)
    elif a.cmd == "compare":
        res = compare(a.a, a.b)
    else:
        res = hubs(a.tickets, a.hubs, a.out, a.hub_chunk, a.check_up_to)
        res["served"].pop("per_question", None)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
