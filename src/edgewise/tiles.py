"""Tiles (prototype): serve one region's briefs from many small stores, loading only the tiles a question walks.

Relate keeps a whole store in RAM (no buffer pool), so the RAM a walker needs is the size of the store it
opens. Tiles cut a region (already cut to the grant by ``export_region``) into small Relate stores and keep
only a small map resident:

* **The map** (resident, built once from the walker's own view of the region): every member's id, label
  and tile, its walkable degree with the hub flags, hub cap and ceiling worked out on the whole region, and
  the lexicon the planner reads (keys and titles). Nothing else of any item.
* **A tile** (paged): a Relate store holding its members with their visible properties, the links between
  them, and an id-only ghost for each member of another tile one of its members links to. A ghost carries
  ``_id`` and nothing else, so a tile holds nothing its members could not already name.
* **The cache**: tiles in least-recently-used order under a memory budget. A walk that steps onto a ghost
  loads the ghost's own tile (``LazyAdj``), so a brief is computed on exactly the links the full region
  would give it, and the cost model (degrees, hubs, ceiling) is the region's, not the tile's.

``brief`` here is ``Briefer.brief`` unchanged, on a ``RegionGraph`` whose adjacency is fetched tile by tile.
"""

from __future__ import annotations

import json
import os
import pickle
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import relate

from . import brief as briefing
from . import connect, query
from .connect import BASE_COST, DEFAULT_BASE, Entry, RegionGraph

GHOST = "EwGhost"
BATCH = 2000


# The map --------------------------------------------------------------------------------------------


@dataclass
class TileMap:
    ids: list[str]
    labels: list[str]
    tile_of: list[int]
    degree: list[int]
    h: list[int]
    hub: list[bool]
    hub_cap: int
    ceiling: int
    lex: briefing.Lexicon
    schema_types: tuple[str, ...]
    allowed_types: tuple[str, ...]
    label_order: tuple[str, ...]
    ends: dict[str, tuple[frozenset[str], frozenset[str]]]
    tiles: list[dict[str, Any]]  # per tile: file, nodes, ghosts, bytes
    index: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.index:
            self.index = {node_id: i for i, node_id in enumerate(self.ids)}

    def save(self, path: Path) -> None:
        d = dict(self.__dict__)
        d.pop("index")
        path.write_bytes(pickle.dumps(d, protocol=5))

    @classmethod
    def load(cls, path: Path) -> TileMap:
        return cls(**pickle.loads(path.read_bytes()))


# Partition ------------------------------------------------------------------------------------------


def partition(g: RegionGraph, max_nodes: int, hubs_per_tile: int = 1) -> list[int]:
    """Tiles grown breadth first over the non-hub links from seeds in id order, each filled up to
    ``max_nodes``: neighbours share a tile where they can, and ids that sort together (one project's
    tickets) fill the same tile. Hubs (doors, never hallways) get tiles of their own, since a walk never
    passes through one."""
    n = len(g.ids)
    tile = [-1] * n
    t = -1
    hubs = [u for u in range(n) if g.hub[u]]
    for k in range(0, len(hubs), hubs_per_tile):  # a hub's row is as long as its degree: one per tile
        t += 1
        for u in hubs[k : k + hubs_per_tile]:
            tile[u] = t
    size = max_nodes  # start a new tile at the first seed
    for seed in range(n):
        if tile[seed] != -1:
            continue
        if size >= max_nodes:  # small pieces (a ticket and its decisions) share a tile with the next seeds
            t += 1
            size = 0
        frontier = [seed]
        tile[seed] = t
        size += 1
        while frontier and size < max_nodes:
            nxt: list[int] = []
            for u in frontier:
                for e in g.adj[u]:
                    v = e.to
                    if tile[v] == -1 and not g.hub[v] and size < max_nodes:
                        tile[v] = t
                        size += 1
                        nxt.append(v)
            frontier = nxt
    return tile


# Build ----------------------------------------------------------------------------------------------


def build(ew: Any, out: Path, *, max_nodes: int) -> TileMap:
    """Cut the walker's region into tiles under ``out``: one ``.rl`` per tile plus ``map.pkl``.

    Reads only through the walker (members, the region's links, visible properties), so a tile can never
    hold more than the grant's region; ``check`` verifies that again on the files."""
    out.mkdir(parents=True, exist_ok=True)
    bf = ew.briefer
    g = bf.graph
    tile_of = partition(g, max_nodes)
    n_tiles = max(tile_of) + 1
    members: list[list[int]] = [[] for _ in range(n_tiles)]
    for u, t in enumerate(tile_of):
        members[t].append(u)
    links = ew.region_links()
    by_tile: list[list[tuple[str, str, str]]] = [[] for _ in range(n_tiles)]
    for a, rel, b in links:
        ta, tb = tile_of[g.index[a]], tile_of[g.index[b]]
        by_tile[ta].append((a, rel, b))
        if tb != ta:
            by_tile[tb].append((a, rel, b))
    scope = ew.scope
    tiles: list[dict[str, Any]] = []
    for t in range(n_tiles):
        ids = [g.ids[u] for u in members[t]]
        path = out / f"tile-{t:05d}.rl"
        if path.exists():
            path.unlink()
        ghosts = _write_tile(ew, scope, path, ids, by_tile[t])
        tiles.append({"file": path.name, "nodes": len(ids), "ghosts": ghosts, "links": len(by_tile[t]),
                      "bytes": path.stat().st_size})
    m = TileMap(
        ids=list(g.ids),
        labels=list(g.labels),
        tile_of=tile_of,
        degree=list(g.degree),
        h=list(g.h),
        hub=list(g.hub),
        hub_cap=g.hub_cap,
        ceiling=g.ceiling,
        lex=bf.lex,
        schema_types=bf.schema_types,
        allowed_types=bf.allowed_types,
        label_order=bf.labels,
        ends={k: v for k, v in bf.ends.items()},
        tiles=tiles,
    )
    m.save(out / "map.pkl")
    return m


def _write_tile(ew: Any, scope: Any, path: Path, ids: list[str], links: list[tuple[str, str, str]]) -> int:
    mine = set(ids)
    by_label: dict[str, list[str]] = {}
    for node_id in ids:
        by_label.setdefault(ew._label(node_id), []).append(node_id)
    db = relate.connect(str(path))
    try:
        cur = db.cursor()
        for label, label_ids in by_label.items():
            props = scope.visible_props(label)
            rows = ew._q(query.fetch_props(scope, label, props), {"ids": label_ids})
            rows = [{"id": str(r["id"]), "props": {k: v for k, v in dict(r["props"]).items() if v is not None}}
                    for r in ew._admit(rows)]
            cur.execute(f"CREATE INDEX {label}_id IF NOT EXISTS FOR (n:{label}) ON (n._id)")
            for k in range(0, len(rows), BATCH):
                cur.execute(f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props, n._id = r.id",
                            {"rows": rows[k : k + BATCH]})
        ghost_ids = sorted({x for a, _, b in links for x in (a, b)} - mine)
        cur.execute(f"CREATE INDEX {GHOST}_id IF NOT EXISTS FOR (n:{GHOST}) ON (n._id)")
        for k in range(0, len(ghost_ids), BATCH):
            cur.execute(f"UNWIND $ids AS i CREATE (:{GHOST} {{_id: i}})", {"ids": ghost_ids[k : k + BATCH]})
        lab = {i: (ew._label(i) if i in mine else GHOST) for x in links for i in (x[0], x[2])}
        groups: dict[tuple[str, str, str], list[dict[str, str]]] = {}
        for a, rel, b in links:
            groups.setdefault((lab[a], rel, lab[b]), []).append({"a": a, "b": b})
        for (la, rel, lb), rows2 in groups.items():
            for k in range(0, len(rows2), BATCH):
                cur.execute(
                    f"UNWIND $rows AS r MATCH (a:{la} {{_id: r.a}}) MATCH (b:{lb} {{_id: r.b}}) "
                    f"CREATE (a)-[:{rel}]->(b)",
                    {"rows": rows2[k : k + BATCH]},
                )
    finally:
        db.close()
    return len(ghost_ids)


# Serve ----------------------------------------------------------------------------------------------


class Tile:
    def __init__(self, path: Path, m: TileMap, allowed: Callable[[str, str, str, str], bool]) -> None:
        t0 = time.perf_counter()
        self.db = relate.connect(str(path), read_only=True)
        cur = self.db.cursor()
        cur.execute("MATCH (a)-[r]->(b) RETURN a._id AS a, type(r) AS t, b._id AS b")
        raw: dict[int, set[tuple[int, str, bool]]] = {}
        index, labels, h = m.index, m.labels, m.h
        for row in cur.fetchall():
            i, j, rel = index[row["a"]], index[row["b"]], row["t"]
            if i == j:
                continue
            if allowed(rel, "out", labels[i], labels[j]):
                raw.setdefault(i, set()).add((j, rel, False))
            if allowed(rel, "in", labels[j], labels[i]):
                raw.setdefault(j, set()).add((i, rel, True))
        self.rows = {
            i: [Entry(j, rel, back, BASE_COST.get(rel, DEFAULT_BASE) + h[i] + h[j]) for j, rel, back in sorted(r)]
            for i, r in raw.items()
        }
        self.load_ms = (time.perf_counter() - t0) * 1000

    def props(self, label: str, ids: list[str], names: Sequence[str]) -> list[dict[str, Any]]:
        proj = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
        cur = self.db.cursor()
        cur.execute(f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id, {proj} AS props", {"ids": ids})
        return cur.fetchall()

    def close(self) -> None:
        self.db.close()


class TileCache:
    """Tiles in least-recently-used order, evicted past ``budget`` tiles (the prototype budgets in tiles;
    ``est_mb`` turns that into memory with the measured per-node cost)."""

    def __init__(self, root: Path, m: TileMap, allowed: Callable[[str, str, str, str], bool], budget: int) -> None:
        self.root, self.m, self.allowed, self.budget = root, m, allowed, budget
        self.live: OrderedDict[int, Tile] = OrderedDict()
        self.loads = 0
        self.hits = 0
        self.evictions = 0
        self.load_ms = 0.0
        self.touched: set[int] = set()

    def get(self, t: int) -> Tile:
        self.touched.add(t)
        tile = self.live.get(t)
        if tile is not None:
            self.hits += 1
            self.live.move_to_end(t)
            return tile
        tile = Tile(self.root / self.m.tiles[t]["file"], self.m, self.allowed)
        self.loads += 1
        self.load_ms += tile.load_ms
        self.live[t] = tile
        while len(self.live) > self.budget:
            _, old = self.live.popitem(last=False)
            old.close()
            self.evictions += 1
        return tile

    def prefetch(self, ids: Iterable[str]) -> None:
        for node_id in ids:
            u = self.m.index.get(node_id)
            if u is not None:
                self.get(self.m.tile_of[u])

    def close(self) -> None:
        for tile in self.live.values():
            tile.close()
        self.live.clear()


class LazyAdj:
    """``g.adj[u]``: the row of ``u`` from its tile, loading the tile on first use."""

    def __init__(self, cache: TileCache) -> None:
        self.cache = cache
        self.tile_of = cache.m.tile_of

    def __getitem__(self, u: int) -> list[Entry]:
        return self.cache.get(self.tile_of[u]).rows.get(u, [])

    def __len__(self) -> int:
        return len(self.tile_of)


def write_csr(root: Path, m: TileMap, allowed: Callable[[str, str, str, str], bool]) -> dict[str, Any]:
    """The region's walkable links as flat arrays, one row per member in id order, read back from the
    tiles themselves (each member's row is whole in its own tile). Served memory-mapped: the OS pages in
    the rows a walk touches and can drop them again, so graph work holds no heap per link."""
    n = len(m.ids)
    rows: list[list[Entry]] = [[] for _ in range(n)]
    for t, info in enumerate(m.tiles):
        tile = Tile(root / info["file"], m, allowed)
        for u, row in tile.rows.items():
            if m.tile_of[u] == t:
                rows[u] = row
        tile.close()
    types = sorted(m.schema_types)
    tix = {name: i for i, name in enumerate(types)}
    offs = np.zeros(n + 1, dtype=np.int64)
    offs[1:] = np.cumsum([len(r) for r in rows])
    total = int(offs[-1])
    to = np.empty(total, dtype=np.int32)
    ty = np.empty(total, dtype=np.uint8)
    bk = np.empty(total, dtype=np.bool_)
    k = 0
    for r in rows:
        for e in r:
            to[k], ty[k], bk[k] = e.to, tix[e.type], e.back
            k += 1
    for name, arr in (("offs", offs), ("to", to), ("type", ty), ("back", bk)):
        np.save(root / f"csr-{name}.npy", arr)
    (root / "csr-types.json").write_text(json.dumps(types))
    return {"entries": total, "mb": round(sum((root / f"csr-{x}.npy").stat().st_size for x in ("offs", "to", "type", "back")) / 2**20, 2)}


class CsrAdj:
    """``g.adj[u]`` from the memory-mapped arrays, with the last ``keep`` rows held as Python entries."""

    def __init__(self, root: Path, m: TileMap, keep: int = 4096) -> None:
        self.offs = np.load(root / "csr-offs.npy", mmap_mode="r")
        self.to = np.load(root / "csr-to.npy", mmap_mode="r")
        self.ty = np.load(root / "csr-type.npy", mmap_mode="r")
        self.bk = np.load(root / "csr-back.npy", mmap_mode="r")
        self.types = json.loads((root / "csr-types.json").read_text())
        self.base = [BASE_COST.get(t, DEFAULT_BASE) for t in self.types]
        self.h = m.h
        self.keep = keep
        self.rows: OrderedDict[int, list[Entry]] = OrderedDict()
        self.built = 0

    def __getitem__(self, u: int) -> list[Entry]:
        row = self.rows.get(u)
        if row is not None:
            self.rows.move_to_end(u)
            return row
        a, b = int(self.offs[u]), int(self.offs[u + 1])
        hu, h, types, base = self.h[u], self.h, self.types, self.base
        row = [
            Entry(j, types[t], x, base[t] + hu + h[j])
            for j, t, x in zip(self.to[a:b].tolist(), self.ty[a:b].tolist(), self.bk[a:b].tolist())
        ]
        self.built += 1
        self.rows[u] = row
        if len(self.rows) > self.keep:
            self.rows.popitem(last=False)
        return row

    def __len__(self) -> int:
        return len(self.offs) - 1


class TiledBriefs:
    """Briefs for one region served from its tiles."""

    def __init__(
        self, root: Path, scope: Any, budget: int, search: Callable[[str], str | None] | None = None,
        *, csr: bool = False,
    ):
        self.m = TileMap.load(root / "map.pkl")
        self.scope = scope
        allowed = self._walkable
        self.cache = TileCache(root, self.m, allowed, budget)
        m = self.m
        self.graph = RegionGraph(
            m.ids, m.index, m.labels, CsrAdj(root, m) if csr else LazyAdj(self.cache), m.degree, m.h, m.hub, m.hub_cap, m.ceiling,
            connect.Params(),
        )
        self.briefer = briefing.Briefer(
            graph=self.graph, lex=m.lex, schema_types=m.schema_types, allowed_types=m.allowed_types,
            labels=m.label_order, ends=m.ends,
        )
        self.search = search
        self.searched = 0

    def _walkable(self, rel: str, direction: str, here: str, there: str) -> bool:
        if here not in self.scope.labels or there not in self.scope.labels:
            return False
        return self.scope.edge_ok(rel, "out" if direction == "out" else "in", here, there)

    def _fields(self, ids: list[str]) -> dict[str, dict[str, object]]:
        by_tile: dict[tuple[int, str], list[str]] = {}
        for node_id in ids:
            u = self.m.index[node_id]
            by_tile.setdefault((self.m.tile_of[u], self.m.labels[u]), []).append(node_id)
        out: dict[str, dict[str, object]] = {}
        for (t, label), label_ids in by_tile.items():
            names = self.scope.visible_props(label)
            for row in self.cache.get(t).props(label, label_ids, names):
                out[str(row["id"])] = dict(query.node_fields(self.scope, label, dict(row["props"])))
        return {i: out[i] for i in ids if i in out}

    def _search(self, question: str) -> str | None:
        self.searched += 1
        return self.search(question) if self.search else None

    def brief(self, question: str) -> briefing.Brief:
        self.cache.touched = set()
        return self.briefer.brief(question, fields=self._fields, search=self._search)

    def close(self) -> None:
        self.cache.close()


def file_mb(path: Path) -> float:
    return round(os.path.getsize(path) / 2**20, 2)


__all__ = ["GHOST", "CsrAdj", "LazyAdj", "Tile", "TileCache", "TileMap", "TiledBriefs", "build", "partition", "write_csr"]
