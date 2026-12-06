"""Export the star map's layers for the Edgewise mockup, computed by the engine itself (read only).

Every number here comes from Edgewise's own code over world v2's nodes and links (data/world.json, which
export_world.py took from the store):

* region and depth  tiles_region.compute_links(scope-crew)        the crew region and each member's step
* fence             tiles_region.excluded_links(scope-crew)       what [region.exclude] keeps out
* hubs              connect.RegionGraph.build (and tiles_build.costs, checked equal)
* tiles             tiles_build.build_rows + tiles_build.partition (ITEMS_PER_TILE, HUB_CHUNK_LINKS)
* floods            connect.reach from Ticket:QRY-49, both graphs, the engine's ceiling and hop limit
* routes            connect.connect on each graph

    PYTHONPATH=~/Downloads/Edgewise-integ/src python export_layers.py WORLD_JSON OUT_JSON
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

from edgewise import connect, tiles, tiles_build, tiles_region
from edgewise.schema import Schema
from edgewise.scope import load_scope

INTEG = Path.home() / "Downloads/Edgewise-integ"
SCHEMA = INTEG / "world-v2.schema.toml"
CREW = INTEG / "bench/v2/scope-crew.toml"
OPEN = INTEG / "bench/v2/scope-open.toml"
ANCHOR = "Ticket:QRY-49"
ROUTES = {
    "scoped": ["Ticket:QRY-112", "Ticket:TLY-7", "Ticket:QRY-234"],
    "open": ["Ticket:LDR-13", "Ticket:QRY-112", "Ticket:TLY-7", "Ticket:QRY-234"],
}


def graph(ids, label_of, links, scope, p=None):
    inside = set(ids)
    own = [(a, t, b) for a, t, b in links if a in inside and b in inside]
    g = connect.RegionGraph.build(ids, label_of.__getitem__, own, tiles_build.walkable(scope), p)
    return g, own


def flood(g, s_id, at):
    """connect.reach from ``s_id`` with the engine's own ceiling and hop limit, as [node, cost, step back]
    rows (node numbers in world.json order), cheapest first: the order the search settles them."""
    s = g.index[s_id]
    dist, pred = connect.reach(g, s, g.ceiling, g.p.hops)
    order = sorted(dist, key=lambda u: (dist[u], g.ids[u]))
    out = []
    for u in order:
        step = pred.get(u)
        out.append([at[g.ids[u]], dist[u], at[g.ids[step[0]]] if step else -1])
    return out


def layout(world, links, centres):
    """Where each star sits (presentation only; the only data in it is which project an item belongs to
    and what it links to). Each project is a loose cluster: its tickets and docs scattered like a real
    star field (a rotated, stretched Student-t cloud, so the density thins out unevenly), each commit and
    decision placed close to the ticket it fixes or was decided in, and each person between the projects it
    links to. Seeded, so every run gives the same sky."""
    import numpy as np

    rng = np.random.default_rng(49)
    home = {n["id"]: n.get("p") for n in world["nodes"]}
    label = {n["id"]: n["l"] for n in world["nodes"]}
    near: dict[str, str] = {}
    for x, rel, y in links:
        if rel == "FIXES" and label[x] == "Commit":
            near.setdefault(x, y)
        if rel == "DECIDED_IN" and label[x] == "Decision":
            near.setdefault(x, y)
    pos = {}
    for proj, (cx, cy) in centres.items():
        ids = sorted(i for i, h in home.items() if h == proj and i != proj)
        n = len(ids)
        size = 0.078 * np.sqrt(n / 520)
        th = rng.uniform(0, np.pi)
        rot = np.array([[np.cos(th), -np.sin(th)], [np.sin(th), np.cos(th)]])
        stretch = np.array([1.0, rng.uniform(0.6, 0.85)])

        def cloud(m, stretch=stretch, rot=rot, size=size):
            z = rng.standard_t(5, size=(m, 2)) * stretch
            z = np.clip(z, -2.9, 2.9)
            return z @ rot.T * size

        free = [i for i in ids if i not in near or near[i] not in ids]
        for i, (px, py) in zip(free, cloud(len(free)), strict=True):
            pos[i] = [cx + px, cy + py]
        for i in ids:
            if i not in pos:
                ax, ay = pos[near[i]]
                j = rng.normal(scale=0.011, size=2)
                pos[i] = [ax + j[0], ay + j[1]]
        pos[proj] = [cx, cy]
    for person in sorted(i for i, h in home.items() if h is None):
        others = [
            pos[b if a == person else a]
            for a, _, b in links
            if (a == person) != (b == person) and (b if a == person else a) in pos
        ]
        c = np.mean(np.array(others), 0)
        j = rng.normal(scale=0.045, size=2)
        pos[person] = [float(c[0] + j[0]), float(c[1] + j[1])]
    return {i: [round(float(v[0]), 4), round(float(v[1]), 4)] for i, v in pos.items()}


# Where each project's constellation sits on a 1.5 by 1 sky: Exports and reports (the anchor's) in the
# middle, Leadership (private) on the right with the fence between.
CENTRES = {
    "Project:QRY": (0.60, 0.50),
    "Project:LDR": (1.24, 0.50),
    "Project:TLY": (0.27, 0.27),
    "Project:HLP": (0.22, 0.74),
    "Project:IDN": (0.57, 0.14),
    "Project:SRH": (0.60, 0.86),
    "Project:OPS": (1.02, 0.18),
    "Project:LNT": (1.0, 0.84),
}


def chain(g, s_id, t_id):
    c = connect.connect(g, g.index[s_id], g.index[t_id])
    return {
        "status": c.status,
        "nodes": [g.ids[u] for u in c.nodes],
        "steps": [[e.type, e.back, e.w] for e in c.steps],
        "cost": c.cost,
        "shared_hub": None if c.shared_hub is None else g.ids[c.shared_hub],
    }


def hubs_of(g, at):
    hubs = [u for u in range(len(g.ids)) if g.hub[u]]
    return {
        "cap": g.hub_cap,
        "ceiling": g.ceiling,
        "params": {"lam": g.p.lam, "hops": g.p.hops, "hub_q": g.p.hub_q, "hub_min": g.p.hub_min},
        "hubs": [at[g.ids[u]] for u in hubs],
        "hub_degree": [g.degree[u] for u in hubs],
        "hub_h": [g.h[u] for u in hubs],
        "degree": [g.degree[g.index[i]] if i in g.index else 0 for i in sorted(at, key=at.get)],
    }


def main(world_path: str, out_path: str) -> None:
    world = json.loads(Path(world_path).read_text())
    label_of = {n["id"]: n["l"] for n in world["nodes"]}
    links = [tuple(e) for e in world["edges"]]
    schema = Schema.load(SCHEMA)
    crew, opened = load_scope(CREW, schema), load_scope(OPEN, schema)

    lg = tiles_region.LinkGraph(sorted(label_of), links)
    depth = tiles_region.compute_links(crew, label_of, lg)
    fence = sorted(tiles_region.excluded_links(crew, lg))
    stored = next(v for k, v in world["regions"].items() if k.startswith("v2-crew@"))
    assert set(depth) == set(stored), (len(depth), len(stored))

    members = sorted(depth)
    g_s, own_s = graph(members, label_of, links, crew)
    g_o, _ = graph(sorted(label_of), label_of, links, opened)
    g_plain, _ = graph(sorted(label_of), label_of, links, opened, replace(connect.Params(), hub_doors=False))

    # tiles_build works the same degrees, hubs and ceiling out of packed rows: check they agree.
    labels = [label_of[i] for i in members]
    rows = tiles_build.build_rows(members, labels, own_s, tiles_build.walkable(crew), sorted(crew.all_types))
    costs = tiles_build.costs(rows, len(members), connect.Params())
    assert list(costs.hub) == [int(x) for x in g_s.hub]
    assert costs.hub_cap == g_s.hub_cap
    plan = tiles_build.partition(rows, costs.hub, len(members), tiles.ITEMS_PER_TILE, tiles.HUB_CHUNK_LINKS)
    tile_of = {members[u]: int(plan.tile_of[u]) for u in range(len(members))}
    tile_kind = ["hub" if h >= 0 else "items" for h in plan.hub_of]

    at = {n["id"]: k for k, n in enumerate(world["nodes"])}
    g_s_plain, _ = graph(members, label_of, links, crew, replace(connect.Params(), hub_doors=False))
    pos = layout(world, links, CENTRES)
    out = {
        "source": "Edgewise engine (src/edgewise, branch integ-dec4) over world v2, read only",
        "anchor": ANCHOR,
        "note": "node numbers index world.json nodes; -1 means none",
        "pos": [pos[n["id"]] for n in world["nodes"]],
        "depth": {
            "starts": list(crew.start or ()),
            "max": crew.depth,
            "of": [depth.get(n["id"], -1) if depth.get(n["id"]) is not None else -1 for n in world["nodes"]],
        },
        "fence": {
            "starts": list(crew.exclude.start),
            "depth": crew.exclude.depth,
            "ids": sorted(at[i] for i in fence),
        },
        "hubs": {"scoped": hubs_of(g_s, at), "open": hubs_of(g_o, at)},
        "tiles": {
            "items_per_tile": tiles.ITEMS_PER_TILE,
            "hub_chunk": tiles.HUB_CHUNK_LINKS,
            "count": len(plan.owned),
            "kind": tile_kind,
            "size": [len(o) for o in plan.owned],
            "of": [tile_of.get(n["id"], -1) for n in world["nodes"]],
        },
        "flood": {
            "scoped": flood(g_s, ANCHOR, at),
            "open": flood(g_o, ANCHOR, at),
            "scoped_no_doors": flood(g_s_plain, ANCHOR, at),
            "open_no_doors": flood(g_plain, ANCHOR, at),
        },
        "routes": {
            "scoped": {t: chain(g_s, ANCHOR, t) for t in ROUTES["scoped"]},
            "open": {t: chain(g_o, ANCHOR, t) for t in ROUTES["open"]},
        },
        "shortcuts": "none: no scope of world v2 (scopes/v2, bench/v2) declares a [shortcuts] pattern",
    }
    Path(out_path).write_text(json.dumps(out, separators=(",", ":")))
    fl = out["flood"]
    print(
        "region",
        len(depth),
        "fence",
        len(fence),
        "tiles",
        len(plan.owned),
        "hub tiles",
        tile_kind.count("hub"),
    )
    print("scoped hubs", len(out["hubs"]["scoped"]["hubs"]), "cap", g_s.hub_cap, "ceiling", g_s.ceiling)
    print("open hubs", len(out["hubs"]["open"]["hubs"]), "cap", g_o.hub_cap, "ceiling", g_o.ceiling)
    priv = set(out["fence"]["ids"])
    for k, v in fl.items():
        ids = [x[0] for x in v]
        print("flood", k, len(ids), "private", sum(1 for i in ids if i in priv), "last cost", v[-1][1])
    for side, r in out["routes"].items():
        for t, c in r.items():
            print(side, t, c["status"], c["nodes"], c["cost"], c["shared_hub"])


if __name__ == "__main__":
    main(*sys.argv[1:])
