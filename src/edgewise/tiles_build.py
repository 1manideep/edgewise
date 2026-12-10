"""Cut a region into tiles (see ``tiles``): streamed, in commits far under Relate's limits, gated by a leak
check, and swapped in whole.

The steps, each bounded in memory by the number of members (never by the size of their properties or
vectors):

1. **Rows.** The region's links are read once, as a stream, into packed arrays of walkable entries
   (about 11 bytes an entry): each member's row exactly as ``connect.RegionGraph.build`` makes it (the
   scope's walking rule, both ways where allowed, no self links, duplicates once, sorted). Degrees, the
   cost term, the hub cap and the ceiling come from these rows, over the whole region.
2. **Partition.** Hubs (degree above the cap) get tiles of their own, and a hub whose row is longer than
   ``hub_chunk`` entries spans several, one slice of its sorted row each. Every other member is packed
   breadth first over non-hub links from seeds in id order, ``items_per_tile`` to a tile.
3. **Spool.** Members' visible properties and allowed vectors are read as a stream and spooled to disk
   in buckets of tiles, so no more than one bucket is ever in memory.
4. **Tiles.** Each tile is its own Relate store: its members whole, an id-only ghost for each far end,
   and each walkable link of its members (a link between two tiles is in both). Statements carry at most
   ``BATCH`` rows and commit one by one: a tile's largest commit is a few megabytes. With the ``relate``
   command line tool, each tile is then compacted (``relate clone``), ``jobs`` tiles at a time while
   the next ones are written.
5. **Map.** The resident map (``tiles.TileMap``): ids, labels, tile of each id, degrees, cost terms, hub
   flags, the hub chunk table and the lexicon, bound to the store, scope, rule, region and members, and
   to the tile set by digest.
6. **Gate.** Every tile is opened again and checked against what the build meant to write: every node
   a member (and none of ``forbidden``), every member whole in exactly one tile (its owner) with exactly
   its visible properties and allowed vectors, ghosts with ``_id`` and ``_n`` only, every link one the
   rows call for and every one of those present. A doctored copy of one tile (the control) must fail the
   same check, or the build stops.
7. **Swap.** The set is built in a staging folder and moved under ``sets/``; ``current`` is a symlink
   replaced atomically, so a server that resolved the old set keeps it and the next one opens the new.

Two sources: ``StoreSource`` (an Edgewise store with the region written) and ``JsonlSource`` (a world in
files: nodes and links as JSON lines, never loaded into one store; its region is computed with
``tiles_region.compute_links``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import pickle
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from array import array
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Protocol

import relate

from . import connect, postings_store, query, region_index, tiles
from . import region as regions
from . import relate_cli as _relate_cli
from .connect import Params
from .schema import Schema, vector_property
from .store import embed_text, vector_index_ddl
from .tiles import GHOST, HUB_CHUNK_LINKS, ITEMS_PER_TILE, MAP_NAME, TileInfo

if TYPE_CHECKING:
    from .embed import Embedder
    from .scope import CompiledScope
    from .store import Store

BATCH = 1000  # rows per statement in a tile
READ_BATCH = 5000  # ids per statement when reading a store
BUCKET_TILES = 32  # tiles spooled together
COMPACT_JOBS = max(1, min(4, os.cpu_count() or 1))  # relate clone processes at once
MAX_BUCKETS = 128
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class BuildError(RuntimeError):
    """A tile set could not be built, or failed its gate."""


@dataclass(frozen=True)
class Item:
    """One member as a tile holds it: its visible properties (no nulls) and its vectors by property name
    (``_embedding``, ``_emb_<prop>``), only those of the sources the scope allows."""

    id: str
    props: Mapping[str, Any]
    vectors: Mapping[str, Sequence[float]] = field(default_factory=dict)


class Source(Protocol):
    scope: CompiledScope
    store_id: str
    dimensions: int

    def members(self) -> list[str]:
        """The region's members, sorted."""
        ...

    def label_of(self, node_id: str) -> str: ...

    def links(self) -> Iterable[tuple[str, str, str]]:
        """Stored links between two members, of a type the scope names, as (from id, type, to id)."""
        ...

    def items(self) -> Iterable[Item]:
        """Every member once, in any order."""
        ...


class Extras(Protocol):
    """What a lifecycle build (``tiles_life``) adds around the plain steps. ``build`` calls these in order
    and does nothing else with them; with no ``extras`` the build is exactly the plain one, so a store with
    no lifecycle gives the same tiles and the same map, byte for byte."""

    def after_rows(self, ids: Sequence[str], labels: Sequence[str], rows: Rows, cost: Costs) -> None:
        """The region's walkable rows and costs are known; nothing is written yet."""
        ...

    def write(self, work: Path, say: Callable[[str], None]) -> None:
        """Write extra files (a history set) into the staging folder, after the tiles passed their gate."""
        ...

    def check(self, work: Path, ids: Sequence[str], labels: Sequence[str]) -> list[str]:
        """The extra gate: the failures it finds (none when the build may go on)."""
        ...

    def control(self) -> bool:
        """True when a doctored copy of the extras fails ``check``'s rules, as the gate's control must."""
        ...

    def header(self) -> dict[str, Any]: ...

    def binding(self) -> dict[str, str]: ...

    def sections(self) -> dict[str, bytes | array[Any]]: ...


# Sources ----------------------------------------------------------------------------------------------------


class StoreSource:
    """A region read from an Edgewise store through the same templates the walker reads it with: the
    stored region (checked against its digest), its links in member batches, visible properties
    through the region, and vectors of the allowed sources."""

    def __init__(self, store: Store, scope: CompiledScope) -> None:
        self.store = store
        self.scope = scope
        self.region, members = regions.open_region(store, scope)
        self._members = sorted(members)
        self._set = members
        self.store_id = store.meta.store_id
        self.dimensions = int(store.meta.embedding_dimensions)

    def members(self) -> list[str]:
        return self._members

    def excluded(self) -> frozenset[str]:
        """What the scope's exclude reaches: the nodes no tile may hold (the gate's forbidden set)."""
        from . import tiles_region

        return tiles_region.excluded(self.store, self.scope)

    def label_of(self, node_id: str) -> str:
        label = self.store.schema.label_of(node_id)
        if label is None:
            raise BuildError(f"{node_id} names no label of the schema")
        return label

    def _by_label(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for node_id in self._members:
            out.setdefault(self.label_of(node_id), []).append(node_id)
        return out

    def _q(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        return self.store.run(cypher, {**params, "rid": self.region.id})

    def links(self) -> Iterator[tuple[str, str, str]]:
        types = sorted(self.scope.all_types)
        for label, ids in sorted(self._by_label().items()):
            for k in range(0, len(ids), READ_BATCH):
                part = ids[k : k + READ_BATCH]
                for rel in types:
                    name = query._ident(rel, self.scope.all_types, "relationship type")
                    rows = self._q(
                        f"{query.region_match()}UNWIND $ids AS id "
                        f"MATCH (a:{label} {{_id: id}})-[r:{name}]->(b) "
                        f"WHERE {query.in_region('b')} "
                        "RETURN a._id AS a, b._id AS b",
                        {"ids": part},
                    )
                    for row in rows:
                        a, b = str(row["a"]), str(row["b"])
                        if a in self._set and b in self._set:
                            yield a, rel, b

    def items(self) -> Iterator[Item]:
        for label, ids in sorted(self._by_label().items()):
            names = self.scope.visible_props(label)
            vprops = tiles.vector_props_of(self.scope, label)
            for k in range(0, len(ids), READ_BATCH):
                part = ids[k : k + READ_BATCH]
                rows = self._q(query.fetch_props(self.scope, label, names), {"ids": part})
                vecs: dict[str, dict[str, Sequence[float]]] = {}
                for vp in vprops:
                    for r in self._q(
                        f"{query.region_match()}MATCH (n:{label}) "
                        f"WHERE n._id IN $ids AND {query.in_region('n')} "
                        f"AND n.{vp} IS NOT NULL RETURN n._id AS id, n.{vp} AS v",
                        {"ids": part},
                    ):
                        vecs.setdefault(str(r["id"]), {})[vp] = _floats(r["v"])
                for row in rows:
                    node_id = str(row["id"])
                    if node_id not in self._set:
                        continue
                    props = {p: v for p, v in dict(row["props"]).items() if v is not None}
                    yield Item(node_id, props, vecs.get(node_id, {}))


class JsonlSource:
    """A world in files, never loaded into one store: ``nodes`` holds one JSON object a line,
    ``{"label": ..., "props": {...}}`` with an optional ``"vectors": {"_embedding": [...], ...}``, and
    ``links`` one ``{"from": id, "type": ..., "to": id}`` a line. Properties are checked and converted by
    the schema, as an import does. The region is the scope's rule over these links
    (``tiles_region.compute_links``), unless ``members`` names it."""

    def __init__(
        self,
        nodes: Path,
        links: Path,
        schema: Schema,
        scope: CompiledScope,
        *,
        store_id: str,
        members: Iterable[str] | None = None,
    ) -> None:
        from . import tiles_region

        self.nodes_path, self.links_path = nodes, links
        self.schema, self.scope, self.store_id = schema, scope, store_id
        self.dimensions = int(schema.store.embedding_dimensions)
        label_of: dict[str, str] = {}
        for label, props, _ in self._read_nodes():
            node_id = schema.node_id(label, props[schema.label(label).key])
            if node_id in label_of:
                raise BuildError(f"{node_id} appears twice in {nodes.name}")
            label_of[node_id] = label
        self._label_of = label_of
        self.graph = tiles_region.LinkGraph(sorted(label_of), self._read_links())
        if members is None:
            found = tiles_region.compute_links(scope, label_of, self.graph)
        else:
            found = dict.fromkeys(members)
        missing = [m for m in found if m not in label_of]
        if missing:
            raise BuildError(f"the member {missing[0]} is not in {nodes.name}")
        self._members = sorted(found)
        self.depths = found

    def _read_nodes(self) -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
        with self.nodes_path.open(encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                rec = json.loads(line)
                label = rec.get("label")
                if label not in self.schema.labels:
                    raise BuildError(f"{self.nodes_path.name} line {n}: unknown label {label!r}")
                yield label, self.schema.coerce_node(label, rec.get("props") or {}), rec.get("vectors") or {}

    def _read_links(self) -> Iterator[tuple[str, str, str]]:
        with self.links_path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    yield str(rec["from"]), str(rec["type"]), str(rec["to"])

    def members(self) -> list[str]:
        return self._members

    def excluded(self) -> frozenset[str]:
        """What the scope's exclude reaches: the nodes no tile may hold (the gate's forbidden set)."""
        from . import tiles_region

        return tiles_region.excluded_links(self.scope, self.graph)

    def label_of(self, node_id: str) -> str:
        return self._label_of[node_id]

    def links(self) -> Iterator[tuple[str, str, str]]:
        g = self.graph
        member = array("B", bytes(len(g.ids)))
        for node_id in self._members:
            member[g.index[node_id]] = 1
        names = g.type_names
        allowed = array("B", [1 if t in self.scope.all_types else 0 for t in names])
        for i in range(len(g.ids)):
            if not member[i]:
                continue
            a = g.ids[i]
            for k in range(g.out_off[i], g.out_off[i + 1]):
                j, t = g.out_to[k], g.out_ty[k]
                if member[j] and allowed[t]:
                    yield a, names[t], g.ids[j]

    def items(self) -> Iterator[Item]:
        members = set(self._members)
        for label, props, vectors in self._read_nodes():
            node_id = self.schema.node_id(label, props[self.schema.label(label).key])
            if node_id not in members:
                continue
            visible = {p: props[p] for p in self.scope.visible_props(label) if props.get(p) is not None}
            allowed = set(tiles.vector_props_of(self.scope, label))
            yield Item(node_id, visible, {k: list(v) for k, v in vectors.items() if k in allowed})


def _floats(v: Any) -> list[float]:
    values = getattr(v, "values", v)
    return [float(x) for x in values]


def walkable(scope: CompiledScope) -> Callable[[str, str, str, str], bool]:
    """The scope's rule for walking a link from ``here`` to ``there`` (the walker's ``_walkable``)."""

    def ok(rel: str, direction: str, here: str, there: str) -> bool:
        if here not in scope.labels or there not in scope.labels:
            return False
        return scope.edge_ok(rel, "out" if direction == "out" else "in", here, there)

    return ok


# Step 1: rows -----------------------------------------------------------------------------------------------


@dataclass
class Rows:
    """Every member's walkable row, packed: ``off[u]`` to ``off[u + 1]`` index ``to``, ``ty`` (a rank
    in ``types``, which are sorted, so rank order is name order) and ``back``."""

    types: list[str]
    off: array[int]
    to: array[int]
    ty: array[int]
    back: array[int]
    links_read: int = 0
    self_links: int = 0

    def degree(self, u: int) -> int:
        return int(self.off[u + 1] - self.off[u])

    def row(self, u: int) -> Iterator[tuple[int, int, int]]:
        for k in range(self.off[u], self.off[u + 1]):
            yield self.to[k], self.ty[k], self.back[k]

    def link(self, u: int, k: int) -> tuple[int, int, int]:
        """The stored link (from, type rank, to) behind ``u``'s ``k``-th entry."""
        j, t = self.to[k], self.ty[k]
        return (j, t, u) if self.back[k] else (u, t, j)


def build_rows(
    ids: Sequence[str],
    labels: Sequence[str],
    links: Iterable[tuple[str, str, str]],
    walkable: Callable[[str, str, str, str], bool],
    types: Sequence[str],
) -> Rows:
    """``RegionGraph.build``'s rows, from a stream of links, in packed arrays."""
    index = {node_id: i for i, node_id in enumerate(ids)}
    names = sorted(set(types))
    rank = {t: k for k, t in enumerate(names)}
    ok: dict[tuple[str, str, str, str], bool] = {}

    def allowed(rel: str, way: str, here: str, there: str) -> bool:
        key = (rel, way, here, there)
        got = ok.get(key)
        if got is None:
            got = ok[key] = walkable(rel, way, here, there)
        return got

    src, dst, ty, bk = array("i"), array("i"), array("H"), array("B")
    read = selfs = 0
    for a, rel, b in links:
        read += 1
        i, j = index.get(a), index.get(b)
        if i is None or j is None:
            raise BuildError(f"the link {a} -{rel}-> {b} has an end outside the region")
        if i == j:
            selfs += 1
            continue
        tr = rank.get(rel)
        if tr is None:
            raise BuildError(f"the link {a} -{rel}-> {b} has a type the scope does not name")
        if allowed(rel, "out", labels[i], labels[j]):
            src.append(i)
            dst.append(j)
            ty.append(tr)
            bk.append(0)
        if allowed(rel, "in", labels[j], labels[i]):
            src.append(j)
            dst.append(i)
            ty.append(tr)
            bk.append(1)
    n = len(ids)
    count = array("q", bytes(8 * (n + 1)))
    for i in src:
        count[i + 1] += 1
    for i in range(n):
        count[i + 1] += count[i]
    pos = array("q", count)
    order = array("q", bytes(8 * len(src)))
    for k, i in enumerate(src):
        order[pos[i]] = k
        pos[i] += 1
    del src, pos
    off = array("q", [0])
    to, tys, backs = array("i"), array("H"), array("B")
    for u in range(n):
        row = sorted({(dst[k], ty[k], bk[k]) for k in order[count[u] : count[u + 1]]})
        for e_to, e_ty, e_back in row:
            to.append(e_to)
            tys.append(e_ty)
            backs.append(e_back)
        off.append(len(to))
    return Rows(names, off, to, tys, backs, read, selfs)


@dataclass(frozen=True)
class Costs:
    degree: array[int]
    h: array[int]
    hub: array[int]
    hub_cap: int
    ceiling: int


def costs(rows: Rows, n: int, p: Params) -> Costs:
    """Degrees, cost terms, hubs and the ceiling exactly as ``RegionGraph.build`` works them out."""
    degree = array("I", [rows.degree(u) for u in range(n)])
    stat = list(degree)
    cap = max(p.hub_min, connect._quantile(stat, p.hub_q)) if stat else p.hub_min
    hub = array("B", [1 if d > cap else 0 for d in stat])
    h = array("I", [round(500.0 * p.lam * math.log2(1.0 + d)) for d in stat])
    med = connect._median(stat)
    ceiling = p.ceiling_base + round(4 * 1000 * p.lam * math.log2(1.0 + med))
    return Costs(degree, h, hub, cap, ceiling)


# Step 2: partition ------------------------------------------------------------------------------------------


@dataclass
class Plan:
    """Which tile holds what: ``tile_of[u]`` is ``u``'s owner (a hub's first chunk), ``kinds``,
    ``owned[t]`` the members a tile holds whole, and for a hub tile its hub and the slice of its row."""

    tile_of: array[int]
    owned: list[list[int]]
    hub_of: list[int]  # the hub of a hub tile, else -1
    chunk: list[int]  # which slice of the hub's row
    span: list[tuple[int, int]]  # the slice, as entry positions in rows.to
    hub_ids: array[int] = field(default_factory=lambda: array("I"))
    hub_first: array[int] = field(default_factory=lambda: array("I"))
    hub_chunks: array[int] = field(default_factory=lambda: array("I"))

    def __len__(self) -> int:
        return len(self.owned)


def partition(rows: Rows, hub: array[int], n: int, items_per_tile: int, hub_chunk: int) -> Plan:
    if items_per_tile < 1 or hub_chunk < 1:
        raise BuildError("a tile holds at least one item and a hub chunk at least one link")
    tile_of = array("i", [-1]) * n
    plan = Plan(tile_of, [], [], [], [])
    size = items_per_tile
    for seed in range(n):
        if tile_of[seed] != -1 or hub[seed]:
            continue
        if size >= items_per_tile:
            plan.owned.append([])
            plan.hub_of.append(-1)
            plan.chunk.append(0)
            plan.span.append((0, 0))
            size = 0
        t = len(plan.owned) - 1
        tile_of[seed] = t
        plan.owned[t].append(seed)
        size += 1
        frontier = [seed]
        while frontier and size < items_per_tile:
            nxt: list[int] = []
            for u in frontier:
                for k in range(rows.off[u], rows.off[u + 1]):
                    v = rows.to[k]
                    if tile_of[v] == -1 and not hub[v] and size < items_per_tile:
                        tile_of[v] = t
                        plan.owned[t].append(v)
                        size += 1
                        nxt.append(v)
            frontier = nxt
    for u in range(n):
        if not hub[u]:
            continue
        a, b = rows.off[u], rows.off[u + 1]
        chunks = max(1, math.ceil((b - a) / hub_chunk))
        plan.hub_ids.append(u)
        plan.hub_first.append(len(plan.owned))
        plan.hub_chunks.append(chunks)
        tile_of[u] = len(plan.owned)
        for c in range(chunks):
            plan.owned.append([u] if c == 0 else [])
            plan.hub_of.append(u)
            plan.chunk.append(c)
            plan.span.append((a + c * hub_chunk, min(b, a + (c + 1) * hub_chunk)))
    for t, members in enumerate(plan.owned):
        if plan.hub_of[t] < 0:
            members.sort()
    if any(t < 0 for t in tile_of):
        raise BuildError("a member was left out of every tile")
    return plan


def tile_links(rows: Rows, plan: Plan, t: int) -> list[tuple[int, int, int]]:
    """The stored links tile ``t`` holds: those behind every entry of the rows it owns, once each."""
    u = plan.hub_of[t]
    if u >= 0:
        a, b = plan.span[t]
        return sorted({rows.link(u, k) for k in range(a, b)})
    out: set[tuple[int, int, int]] = set()
    for v in plan.owned[t]:
        for k in range(rows.off[v], rows.off[v + 1]):
            out.add(rows.link(v, k))
    return sorted(out)


# Step 3: spool ----------------------------------------------------------------------------------------------


def _item_digest(props: Mapping[str, Any], vectors: Mapping[str, bytes]) -> bytes:
    h = hashlib.sha256()
    for k in sorted(props):
        h.update(json.dumps([k, props[k]], default=repr, sort_keys=True).encode())
    for k in sorted(vectors):
        h.update(k.encode() + b"\x00" + vectors[k])
    return h.digest()[:16]


def _pack_vectors(vectors: Mapping[str, Sequence[float]], dims: int, node_id: str) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for k, v in vectors.items():
        if len(v) != dims:
            raise BuildError(f"{node_id}: {k} has {len(v)} dimensions, not {dims}")
        out[k] = array("f", v).tobytes()
    return out


class Spool:
    """Items written to bucket files on disk by tile, read back one bucket at a time. Written and read by
    this process only, in its own private folder."""

    def __init__(self, folder: Path, n_tiles: int) -> None:
        self.folder = folder
        self.n_tiles = n_tiles
        self.buckets = max(1, min(MAX_BUCKETS, math.ceil(n_tiles / BUCKET_TILES)))
        self._files: list[IO[bytes]] = [(folder / f"b{k:04d}.spool").open("wb") for k in range(self.buckets)]

    def bucket(self, t: int) -> int:
        return t * self.buckets // self.n_tiles

    def add(self, t: int, record: tuple[Any, ...]) -> None:
        pickle.dump(record, self._files[self.bucket(t)], protocol=pickle.HIGHEST_PROTOCOL)

    def close(self) -> None:
        for f in self._files:
            f.close()

    def read(self, k: int) -> dict[int, list[tuple[Any, ...]]]:
        out: dict[int, list[tuple[Any, ...]]] = {}
        with (self.folder / f"b{k:04d}.spool").open("rb") as f:
            while True:
                try:
                    rec = pickle.load(f)  # noqa: S301 - this process wrote the file, in its own folder
                except EOFError:
                    break
                out.setdefault(rec[0], []).append(rec)
        (self.folder / f"b{k:04d}.spool").unlink()
        return out


# Step 4: tiles ----------------------------------------------------------------------------------------------


def _ident(name: str) -> str:
    """A label, type or property name safe to write into a statement."""
    if not _NAME.fullmatch(name):
        raise BuildError(f"{name!r} is not a name a tile can hold")
    return name


def write_tile(
    path: Path,
    nodes: Sequence[tuple[int, str, str, Mapping[str, Any], Mapping[str, bytes]]],
    ghosts: Sequence[tuple[int, str]],
    links: Sequence[tuple[int, int, int]],
    types: Sequence[str],
    dims: int,
    vector_indexes: Iterable[tuple[str, str | None]],
) -> None:
    """One tile: ``nodes`` (local number, id, label, properties, vectors), id-only ``ghosts`` (local
    number, id) and ``links`` (from, type rank, to), in statements of at most ``BATCH`` rows, each its
    own commit."""
    db = relate.connect(str(path))
    try:
        db.autocommit = True
        cur = db.cursor()
        real = {u for u, *_ in nodes}
        lab: dict[int, str] = {u: label for u, _, label, _, _ in nodes}
        for u, _ in ghosts:
            lab[u] = GHOST
        for label in sorted(set(lab.values())):
            cur.execute(f"CREATE INDEX ew_n_{_ident(label)} IF NOT EXISTS FOR (n:{_ident(label)}) ON (n._n)")
        for label, src in sorted(set(vector_indexes), key=lambda x: (x[0], x[1] or "")):
            cur.execute(vector_index_ddl(label, src, dims))
        by_label: dict[str, list[tuple[int, str, Mapping[str, Any], Mapping[str, bytes]]]] = {}
        for u, node_id, label, props, vecs in nodes:
            by_label.setdefault(label, []).append((u, node_id, props, vecs))
        for label, group in sorted(by_label.items()):
            name = _ident(label)
            for k in range(0, len(group), BATCH):
                part = group[k : k + BATCH]
                cur.execute(
                    f"UNWIND $rows AS r CREATE (n:{name}) SET n = r.props SET n._id = r.id, n._n = r.n",
                    {"rows": [{"id": i, "n": u, "props": dict(p)} for u, i, p, _ in part]},
                )
                vprops = sorted({vp for *_, vecs in part for vp in vecs})
                for vp in vprops:
                    rows = [
                        {"n": u, "v": array("f", vecs[vp]).tolist()} for u, _, _, vecs in part if vp in vecs
                    ]
                    cur.execute(
                        f"UNWIND $rows AS r MATCH (n:{name} {{_n: r.n}}) "
                        f"SET n.{_ident(vp)} = vector(r.v, {dims}, FLOAT32)",
                        {"rows": rows},
                    )
        ghost_rows = [{"id": i, "n": u} for u, i in ghosts if u not in real]
        for k in range(0, len(ghost_rows), BATCH):
            cur.execute(
                f"UNWIND $rows AS r CREATE (:{GHOST} {{_id: r.id, _n: r.n}})",
                {"rows": ghost_rows[k : k + BATCH]},
            )
        groups: dict[tuple[str, int, str], list[dict[str, int]]] = {}
        for a, t, b in links:
            groups.setdefault((lab[a], t, lab[b]), []).append({"a": a, "b": b})
        for (la, t, lb), rows2 in sorted(groups.items()):
            rel = _ident(types[t])
            for k in range(0, len(rows2), BATCH):
                cur.execute(
                    f"UNWIND $rows AS r MATCH (a:{_ident(la)} {{_n: r.a}}) "
                    f"MATCH (b:{_ident(lb)} {{_n: r.b}}) "
                    f"CREATE (a)-[:{rel}]->(b)",
                    {"rows": rows2[k : k + BATCH]},
                )
    finally:
        db.close()


def relate_cli() -> str | None:
    """The ``relate`` command line tool of the library's own version, if this machine has one
    (``EDGEWISE_RELATE`` names it; see ``relate_cli``): a tile is never written by another Relate than
    the one that opens it."""
    found = _relate_cli.relate_cli()
    return None if found is None else str(found)


def compact(cli: str, raw: Path, out: Path, home: Path) -> None:
    """``relate clone``: the tile written again from its final state, without its write history.
    ``home`` is the tool's home folder, one for each clone running at the same time."""
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "HOME": str(home)}
    done = subprocess.run(  # noqa: S603 - a fixed tool and two paths this build made
        [cli, "clone", str(raw), str(out)], env=env, capture_output=True, text=True, check=False
    )
    if done.returncode != 0 or not out.exists():
        raise BuildError(f"relate clone failed for {raw.name}: {done.stderr.strip()[:300]}")
    raw.unlink()


# Step 6: the gate -------------------------------------------------------------------------------------------


@dataclass
class GateReport:
    tiles: int = 0
    nodes: int = 0
    ghosts: int = 0
    links: int = 0
    failures: list[str] = field(default_factory=list)
    control_caught: bool | None = None
    ms: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.failures


@dataclass
class Expected:
    """What the build meant each tile to hold, for the gate."""

    ids: Sequence[str]
    labels: Sequence[str]
    plan: Plan
    rows: Rows
    digests: bytes | bytearray  # member u's item digest at [16 u, 16 u + 16)
    allowed_props: Mapping[str, frozenset[str]]  # label to visible + vector property names
    forbidden: frozenset[str] = frozenset()


def check_tile(path: Path, t: int, exp: Expected, seen: array[int] | None, report: GateReport) -> None:
    """Check one tile file against what it should hold; failures go into ``report``."""
    fail = report.failures

    def bad(msg: str) -> None:
        if len(fail) < 200:
            fail.append(f"{path.name}: {msg}")

    plan, ids, labels = exp.plan, exp.ids, exp.labels
    n = len(ids)
    owned = set(plan.owned[t])
    db = relate.connect(str(path), read_only=True)
    try:
        cur = db.cursor()
        cur.execute("MATCH (n) RETURN labels(n) AS l, properties(n) AS p")
        present: set[int] = set()
        for row in cur.fetchall():
            labs, props = list(row["l"]), dict(row["p"])
            node_id, u = props.get("_id"), props.get("_n")
            if node_id in exp.forbidden:
                bad(f"holds the forbidden node {node_id}")
            if not isinstance(u, int) or not 0 <= u < n or ids[u] != node_id:
                bad(f"holds a node that is not a member: {str(node_id)[:80]}")
                continue
            if u in present:
                bad(f"holds {node_id} twice")
            present.add(u)
            if labs == [GHOST]:
                report.ghosts += 1
                if set(props) != {"_id", "_n"}:
                    bad(f"the ghost {node_id} carries more than its id: {sorted(set(props) - {'_id', '_n'})}")
                if u in owned:
                    bad(f"{node_id} is a ghost in its own tile")
                continue
            report.nodes += 1
            if labs != [labels[u]]:
                bad(f"{node_id} has the labels {labs}, not [{labels[u]}]")
                continue
            if u not in owned:
                bad(f"{node_id} is held whole outside its owner tile")
            if seen is not None:
                seen[u] += 1
            extra = set(props) - exp.allowed_props[labels[u]] - {"_id", "_n"}
            if extra:
                bad(f"{node_id} carries properties the scope hides: {sorted(extra)}")
            vals = {k: v for k, v in props.items() if k not in ("_id", "_n") and not k.startswith("_emb")}
            vecs = {
                k: array("f", _floats(v)).tobytes()
                for k, v in props.items()
                if k.startswith("_emb") and v is not None
            }
            if _item_digest(vals, vecs) != bytes(exp.digests[16 * u : 16 * u + 16]):
                bad(f"{node_id} does not hold exactly its visible properties and allowed vectors")
        missing = owned - present
        if missing:
            bad(f"misses {len(missing)} of its members, such as {ids[min(missing)]}")
        cur.execute("MATCH (a)-[r]->(b) RETURN a._n AS a, type(r) AS t, b._n AS b")
        rank = {name: k for k, name in enumerate(exp.rows.types)}
        found: list[tuple[int, int, int]] = []
        for row in cur.fetchall():
            t_rank = rank.get(str(row["t"]))
            if t_rank is None:
                bad(f"holds a link of the type {row['t']}, which the scope does not name")
                continue
            found.append((int(row["a"]), t_rank, int(row["b"])))
        report.links += len(found)
        want = tile_links(exp.rows, plan, t)
        if sorted(found) != want:
            got = set(found)
            extra_links = len(got - set(want))
            gone = len(set(want) - got)
            dup = len(found) - len(got)
            bad(f"its links differ from the rows: {extra_links} extra, {gone} missing, {dup} twice")
    finally:
        db.close()
    report.tiles += 1


def gate(folder: Path, infos: Sequence[TileInfo], exp: Expected) -> GateReport:
    t0 = time.perf_counter()
    report = GateReport()
    seen = array("B", bytes(len(exp.ids)))
    for t, info in enumerate(infos):
        check_tile(folder / info.file, t, exp, seen, report)
    whole = [u for u in range(len(exp.ids)) if seen[u] != 1]
    if whole:
        report.failures.append(
            f"{len(whole)} members are not held whole exactly once, such as {exp.ids[whole[0]]}"
        )
    report.ms = (time.perf_counter() - t0) * 1000
    return report


def control(folder: Path, infos: Sequence[TileInfo], exp: Expected, scratch: Path) -> bool:
    """The gate's control: a copy of the smallest items tile with one hidden property added to one
    member and one non-member node added must fail the same check, on both counts."""
    items = [t for t, info in enumerate(infos) if info.kind == "items" and info.nodes]
    if not items:
        return True
    t = min(items, key=lambda k: infos[k].bytes)
    copy = scratch / ("control-" + infos[t].file)
    shutil.copyfile(folder / infos[t].file, copy)
    u = exp.plan.owned[t][0]
    db = relate.connect(str(copy))
    try:
        cur = db.cursor()
        cur.execute(
            f"MATCH (n:{_ident(exp.labels[u])} {{_n: $n}}) SET n._hidden_by_control = 'private'", {"n": u}
        )
        cur.execute(f"CREATE (:{_ident(exp.labels[u])} {{_id: 'Control:not-a-member', _n: -1}})")
    finally:
        db.close()
    report = GateReport()
    check_tile(copy, t, exp, None, report)
    copy.unlink()
    text = " ".join(report.failures)
    return "not a member" in text and "carries properties the scope hides" in text


# The build --------------------------------------------------------------------------------------------------


@dataclass
class BuildReport:
    set_id: str = ""
    folder: str = ""
    members: int = 0
    tiles: int = 0
    item_tiles: int = 0
    hub_tiles: int = 0
    hubs: int = 0
    hub_cap: int = 0
    max_degree: int = 0
    entries: int = 0
    links_read: int = 0
    self_links: int = 0
    stored_links: int = 0
    ghosts: int = 0
    vectors: int = 0
    tile_bytes: int = 0
    map_bytes: int = 0
    compacted: bool = False
    seconds: dict[str, float] = field(default_factory=dict)
    peak_rss_mb: float = 0.0
    gate: dict[str, Any] = field(default_factory=dict)
    life: dict[str, Any] = field(default_factory=dict)  # a lifecycle build's header (tiles_life)
    index: dict[str, Any] = field(default_factory=dict)  # the saved keyword postings (region_index.Ahead)


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


def build(
    source: Source,
    root: Path,
    *,
    items_per_tile: int = ITEMS_PER_TILE,
    hub_chunk: int = HUB_CHUNK_LINKS,
    params: Params | None = None,
    embedder: Embedder | None = None,
    cli: str | None = None,
    forbidden: Iterable[str] = (),
    keep: int = 2,
    log: Callable[[str], None] | None = None,
    jobs: int = COMPACT_JOBS,
    extras: Extras | None = None,
    index_dir: str | Path | None = None,
) -> BuildReport:
    """Cut ``source``'s region into a tile set under ``root`` and make it ``root/current`` (see the
    module docstring). ``embedder`` computes the vectors of members that carry none (allowed sources
    only). ``cli`` is the ``relate`` tool to compact tiles with, ``jobs`` clones at a time. ``extras`` is a
    lifecycle build's addition (``tiles_life``). Fails, swapping nothing, when the gate or its control
    fails.

    ``index_dir`` is the folder of saved keyword postings the region's walkers read (``postings_store``:
    ``<home>/index`` for a walker of that home; ``EDGEWISE_INDEX_DIR`` wins over it, and ``off`` in either
    place saves nothing). With one, and when walkers read postings (``EDGEWISE_TEXT=postings``), the
    members' search texts are spooled as they stream past, and after the swap each keyword arm of the
    region is built and saved there (``region_index.Ahead``), so a walker's first search maps it: ``index``
    in the report says what was saved, ``seconds["index"]`` what it cost. A failure there is reported,
    never fatal: the new tile set is already in place."""
    say = log or (lambda _msg: None)
    p = params or Params()
    scope = source.scope
    schema = scope.schema
    rep = BuildReport()
    clock = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal clock
        now = time.perf_counter()
        rep.seconds[name] = round(now - clock, 2)
        clock = now
        say(f"{name}: {rep.seconds[name]} s, peak RSS {_peak_rss_mb()} MB")

    root.mkdir(parents=True, exist_ok=True)
    sets = root / "sets"
    sets.mkdir(exist_ok=True)
    ahead = _ahead(scope, source, root, index_dir)
    work = Path(tempfile.mkdtemp(prefix=".staging-", dir=sets))
    try:
        ids = source.members()
        if list(ids) != sorted(set(ids)):
            raise BuildError("the source's members must be sorted and distinct")
        n = len(ids)
        rep.members = n
        labels = [source.label_of(i) for i in ids]
        label_names = [name for name in schema.labels if name in set(labels)]
        code = {name: k for k, name in enumerate(label_names)}

        rows = build_rows(ids, labels, source.links(), walkable(scope), sorted(scope.all_types))
        rep.entries, rep.links_read, rep.self_links = len(rows.to), rows.links_read, rows.self_links
        cost = costs(rows, n, p)
        if extras is not None:
            extras.after_rows(ids, labels, rows, cost)
        rep.hub_cap = cost.hub_cap
        rep.max_degree = max(cost.degree, default=0)
        lap("rows")

        plan = partition(rows, cost.hub, n, items_per_tile, hub_chunk)
        rep.tiles = len(plan)
        rep.hubs = len(plan.hub_ids)
        rep.hub_tiles = sum(1 for u in plan.hub_of if u >= 0)
        rep.item_tiles = rep.tiles - rep.hub_tiles
        lap("partition")

        dims = source.dimensions
        spool = Spool(work, len(plan))
        gists = [""] * n
        digests = bytearray(16 * n)
        have = array("B", bytes(n))
        given = 0
        index = {node_id: i for i, node_id in enumerate(ids)}
        pending: list[tuple[int, str, dict[str, Any]]] = []

        def put(u: int, node_id: str, props: Mapping[str, Any], vecs: Mapping[str, Sequence[float]]) -> None:
            packed = _pack_vectors(vecs, dims, node_id)
            nonlocal given
            gists[u] = query.node_title(scope, labels[u], props)
            digests[16 * u : 16 * u + 16] = _item_digest(props, packed)
            have[u] = 1
            given += 1
            rep.vectors += len(packed)
            spool.add(int(plan.tile_of[u]), (int(plan.tile_of[u]), u, node_id, dict(props), packed))
            if ahead is not None:
                ahead.add(labels[u], node_id, props)

        def embed_pending() -> None:
            if embedder is None or not pending:
                pending.clear()
                return
            jobs: list[tuple[int, str, dict[str, Any], str, str]] = []
            for u, node_id, props in pending:
                spec = schema.label(labels[u])
                for src in scope.vector_sources(labels[u]):
                    text = embed_text(spec, props, src)
                    if text:
                        jobs.append((u, node_id, props, vector_property(src), text))
            vectors = embedder.embed_passages([j[4] for j in jobs]) if jobs else []
            got: dict[int, dict[str, Sequence[float]]] = {}
            for (u, _, _, vp, _), v in zip(jobs, vectors, strict=True):
                got.setdefault(u, {})[vp] = [float(x) for x in v]
            for u, node_id, props in pending:
                put(u, node_id, props, got.get(u, {}))
            pending.clear()

        for item in source.items():
            u = index.get(item.id)
            if u is None:
                raise BuildError(f"the source gave {item.id}, which is not a member")
            if have[u] or any(q[0] == u for q in pending):
                raise BuildError(f"the source gave {item.id} twice")
            allowed = set(scope.visible_props(labels[u]))
            hidden = [k for k in item.props if k not in allowed]
            if hidden:
                raise BuildError(f"{item.id} came with properties the scope hides: {hidden}")
            if not item.vectors and embedder is not None and scope.vector_sources(labels[u]):
                pending.append((u, item.id, dict(item.props)))
                if len(pending) >= 256:
                    embed_pending()
                continue
            vallowed = set(tiles.vector_props_of(scope, labels[u]))
            if set(item.vectors) - vallowed:
                raise BuildError(f"{item.id} came with vectors of sources the scope hides")
            put(u, item.id, item.props, item.vectors)
        embed_pending()
        spool.close()
        if given != n:
            missing = next(ids[u] for u in range(n) if not have[u])
            raise BuildError(f"the source gave no properties for {missing} ({n - given} members)")
        del index
        lap("spool")

        infos: list[TileInfo | None] = [None] * len(plan)
        raw_dir = work / "raw"
        raw_dir.mkdir()
        relhome = work / "relate-home"
        relhome.mkdir()
        rep.compacted = cli is not None
        vec_index: dict[str, list[tuple[str, str | None]]] = {
            label: [(label, src) for src in scope.vector_sources(label)] for label in label_names
        }

        def finish(t: int, name: str, n_nodes: int, n_ghosts: int, n_links: int, n_vec: int) -> None:
            est = (
                n_nodes * tiles.NODE_BYTES
                + n_ghosts * tiles.GHOST_BYTES
                + n_links * tiles.LINK_BYTES
                + n_vec * dims * tiles.VECTOR_BYTES_PER_DIM
            )
            size = (work / name).stat().st_size
            infos[t] = TileInfo(
                file=name,
                kind="hub" if plan.hub_of[t] >= 0 else "items",
                nodes=n_nodes,
                ghosts=n_ghosts,
                links=n_links,
                vectors=n_vec,
                bytes=size,
                sha256=tiles.file_sha256(work / name),
                est=est,
                hub=plan.hub_of[t],
                chunk=plan.chunk[t],
            )
            rep.stored_links += n_links
            rep.ghosts += n_ghosts
            rep.tile_bytes += size

        def compact_one(cli: str, t: int, name: str) -> None:
            compact(cli, raw_dir / name, work / name, relhome / f"{t}")
            shutil.rmtree(relhome / f"{t}", ignore_errors=True)

        # Clones run in worker threads; what they produced is recorded here, on this thread, in order.
        pool = ThreadPoolExecutor(max_workers=max(1, jobs)) if cli else None
        running: list[tuple[Future[None], int, str, tuple[int, int, int, int]]] = []

        def settle(job: tuple[Future[None], int, str, tuple[int, int, int, int]]) -> None:
            job[0].result()
            finish(job[1], job[2], *job[3])

        try:
            for k in range(spool.buckets):
                recs = spool.read(k)
                for t in range(len(plan)):
                    if spool.bucket(t) != k:
                        continue
                    got_recs = recs.get(t, [])
                    nodes = [(u, node_id, labels[u], props, vecs) for _, u, node_id, props, vecs in got_recs]
                    nodes.sort(key=lambda x: x[0])
                    links = tile_links(rows, plan, t)
                    real = {x[0] for x in nodes}
                    ghost_set = sorted({e for a, _, b in links for e in (a, b)} - real)
                    if plan.hub_of[t] >= 0 and plan.chunk[t] > 0:
                        ghost_set = sorted(set(ghost_set) | {plan.hub_of[t]})
                    ghosts = [(u, ids[u]) for u in ghost_set]
                    name = f"tile-{t:05d}.rl"
                    raw = raw_dir / name if cli else work / name
                    vidx = [x for label in sorted({x[2] for x in nodes}) for x in vec_index.get(label, [])]
                    write_tile(raw, nodes, ghosts, links, rows.types, dims, vidx)
                    counts = (len(nodes), len(ghosts), len(links), sum(len(x[4]) for x in nodes))
                    if pool is None or cli is None:
                        finish(t, name, *counts)
                        continue
                    running.append((pool.submit(compact_one, cli, t, name), t, name, counts))
                    if len(running) >= 4 * max(1, jobs):  # bounds the raw tiles waiting on disk
                        settle(running.pop(0))
            while running:
                settle(running.pop(0))
        finally:
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(raw_dir, ignore_errors=True)
        shutil.rmtree(relhome, ignore_errors=True)
        done = [i for i in infos if i is not None]
        if len(done) != len(plan):
            raise BuildError("a tile was not written")
        lap("tiles")

        allowed_props = {
            label: frozenset(scope.visible_props(label)) | frozenset(tiles.vector_props_of(scope, label))
            for label in label_names
        }
        exp = Expected(ids, labels, plan, rows, digests, allowed_props, frozenset(forbidden))
        if exp.forbidden & set(ids):
            raise BuildError("a forbidden node is a member of the region")
        g = gate(work, done, exp)
        g.control_caught = control(work, done, exp, work)
        rep.gate = {k: v for k, v in asdict(g).items() if k != "failures"} | {"failures": g.failures[:20]}
        lap("gate")
        if not g.ok:
            raise BuildError("the leak gate failed: " + "; ".join(g.failures[:5]))
        if not g.control_caught:
            raise BuildError("the leak gate's control was not caught: the gate cannot be trusted")
        if extras is not None:
            extras.write(work, say)
            failures = extras.check(work, ids, labels)
            rep.gate["life_failures"] = failures[:20]
            if failures:
                raise BuildError("the lifecycle gate failed: " + "; ".join(failures[:5]))
            if not extras.control():
                raise BuildError("the lifecycle gate's control was not caught: the gate cannot be trusted")
            lap("life gate")

        _write_map(
            work,
            source,
            ids,
            labels,
            label_names,
            code,
            cost,
            plan,
            gists,
            done,
            p,
            items_per_tile,
            hub_chunk,
            extras,
        )
        rep.map_bytes = (work / MAP_NAME).stat().st_size
        if extras is not None:
            rep.life = extras.header()
        for f in work.glob("*.spool"):
            f.unlink()
        lap("map")

        header = tiles.read_header(work / MAP_NAME)
        rep.set_id = header["binding"]["tile_set_digest"][:16] + "-" + str(int(time.time()))
        final = sets / rep.set_id
        os.replace(work, final)
        swap(root, final, keep=keep)
        rep.folder = str(final)
        lap("swap")
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        if ahead is not None:
            ahead.close()
        raise
    if ahead is not None:
        try:
            rep.index = ahead.finish(say)
        except Exception as e:  # the tile set is in place; a walker builds what was not saved
            rep.index = {"folder": str(ahead.folder.root), "error": f"{type(e).__name__}: {e}"}
            say(f"index: not saved ({rep.index['error']})")
        finally:
            ahead.close()
        lap("index")
    rep.peak_rss_mb = _peak_rss_mb()
    return rep


def _ahead(
    scope: CompiledScope, source: Source, root: Path, index_dir: str | Path | None
) -> region_index.Ahead | None:
    """The hook that saves the region's keyword postings for its walkers, or None when they would not read
    them: the keyword engine is Relate's own (``region_index.text_engine``, the default; raises ValueError
    for an engine it does not know), saving is off (``postings_store.resolve``) or the store's analyzer is
    not ``english`` (the only one with postings). Its spool is a private folder beside the tile sets,
    deleted when the build ends."""
    if region_index.text_engine() != "postings":
        return None
    folder = postings_store.resolve(index_dir)
    if folder is None or scope.schema.store.analyzer != "english":
        return None
    spool = Path(tempfile.mkdtemp(prefix=".index-", dir=root))
    lineage = region_index.Lineage(source.store_id, scope.region_id, "plain")
    return region_index.Ahead(scope, postings_store.at(folder), spool, lineage)


def _write_map(
    folder: Path,
    source: Source,
    ids: Sequence[str],
    labels: Sequence[str],
    label_names: Sequence[str],
    code: Mapping[str, int],
    cost: Costs,
    plan: Plan,
    gists: Sequence[str],
    infos: Sequence[TileInfo],
    p: Params,
    items_per_tile: int,
    hub_chunk: int,
    extras: Extras | None = None,
) -> None:
    scope = source.scope
    schema = scope.schema
    packed_ids = tiles.Strings.pack(ids)
    packed_gists = tiles.Strings.pack(gists)
    key_codes, n_keys = tiles.KeyIndex.build(ids)
    title_order, title_first, n_titles = tiles.TitleIndex.build(gists, len(ids))
    table = [asdict(i) for i in infos]
    binding = {
        "store_id": source.store_id,
        "scope_id": scope.id,
        "rule_digest": scope.rule_digest,
        "region_id": scope.region_id,
        "members": len(ids),
        "members_digest": regions.members_digest(ids),
        "tile_set_digest": tiles.tile_set_digest(table),
    }
    header = {
        "format": tiles.FORMAT,
        "version": tiles.VERSION,
        "graph": {"n": len(ids), "hub_cap": cost.hub_cap, "ceiling": cost.ceiling, "params": asdict(p)},
        "labels": list(label_names),
        "briefer": {
            "schema_types": list(schema.relationships),
            "allowed_types": [t for t in schema.relationships if t in scope.all_types],
            "label_order": [name for name in schema.labels if name in scope.labels],
            "ends": {t: [sorted(spec.from_), sorted(spec.to)] for t, spec in schema.relationships.items()},
        },
        "lexicon": {"keys": n_keys, "titles": n_titles},
        "build": {"items_per_tile": items_per_tile, "hub_chunk": hub_chunk},
        "tiles": table,
        "binding": binding,
    }
    if extras is not None:
        header["life"] = extras.header()
        binding.update(extras.binding())
    sections: dict[str, bytes | array[Any]] = {
        "ids": packed_ids.blob,
        "id_off": packed_ids.off,
        "label": array("B", [code[x] for x in labels]),
        "tile": array("I", plan.tile_of),
        "degree": cost.degree,
        "h": cost.h,
        "hub": cost.hub,
        "hub_ids": plan.hub_ids,
        "hub_first": plan.hub_first,
        "hub_chunks": plan.hub_chunks,
        "gists": packed_gists.blob,
        "gist_off": packed_gists.off,
        "key_codes": key_codes,
        "title_order": title_order,
        "title_first": title_first,
    }
    if extras is not None:
        for name, blob in extras.sections().items():
            sections[name] = blob
    tiles.write_map(folder / MAP_NAME, header, sections)


def swap(root: Path, folder: Path, *, keep: int = 2) -> None:
    """Point ``root/current`` at ``folder`` in one rename, then remove all but the ``keep`` newest sets
    (never the one ``current`` named before)."""
    link = root / tiles.CURRENT
    before = link.resolve() if link.is_symlink() else None
    tmp = root / f".current-{os.getpid()}"
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    tmp.symlink_to(folder.relative_to(root))
    os.replace(tmp, link)
    sets = sorted(
        (d for d in (root / "sets").iterdir() if d.is_dir() and not d.name.startswith(".")),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for d in sets[max(keep, 1) :]:
        if d.resolve() not in (folder.resolve(), before):
            shutil.rmtree(d, ignore_errors=True)


__all__ = [
    "BuildError",
    "BuildReport",
    "Extras",
    "GateReport",
    "Item",
    "JsonlSource",
    "Rows",
    "Source",
    "StoreSource",
    "build",
    "build_rows",
    "compact",
    "control",
    "costs",
    "gate",
    "partition",
    "relate_cli",
    "swap",
    "tile_links",
    "write_tile",
]
