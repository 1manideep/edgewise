"""The large-scale check: build a world, cut its region into tiles, serve briefs from the tiles and from
the full store, and check that nothing silently degrades, measuring wall time, peak memory and disk for
every phase. One command runs it end to end, at any size, on world v2 or on real data.

    python scripts/check_1m.py run --dataset v2 --scale 256 --out DIR
        World v2 (seed 7) at that scale; scale 2.5 is about 10k items, 25 about 100k, 256 about 1M.
    python scripts/check_1m.py run --dataset se --data SE_DIR --out DIR [--private SITE]
    python scripts/check_1m.py run --dataset oa --data OA_DIR --out DIR [--private SUBFIELD]
        A real-data world written by ``edgewise.importers.realdata_*`` (``graph.json`` and
        ``schema.toml``). The scope sees every project but one, which plays the private project.
    python scripts/check_1m.py report DIR [DIR ...]
        One markdown table of every measured number across the runs given (the scaling curve).

Options for ``run``: ``--phases a,b,c`` (default: all that fit the dataset, in order), ``--vectors
none|hash|model`` (vectors in the store and tiles; default none), ``--timeout-min PHASE=MIN`` (repeatable),
``--mem-limit-gb`` (a phase whose processes together pass it is stopped; default 52), ``--budget-mb``
(tile cache, 256), ``--force`` (rerun phases that already have a result).

Phases (each runs in its own process; its wall time, CPU time, peak memory of the whole process tree and
the disk it leaves are recorded in DIR/check.json, its own numbers in DIR/phase-NAME.json):

    world      the world: a store (chunked commits, region by ``tiles_region``) plus nodes.jsonl and
               links.jsonl; for real data the JSON lines and the scope only (the store is ``store``)
    store      real data only: the store from the JSON lines, region written in chunked commits
    region     correctness: the region recomputed by an independent breadth-first search over the
               links file, compared id for id with the stored region and with ``tiles_region``'s
    tiles      tiles cut from the store (``tiles_build.StoreSource``), gated, compacted with ``relate``
    tilesj     tiles cut from the JSON lines (``tiles_build.JsonlSource``): the build that never opens
               a store; its members must equal the store build's
    serve      a fresh process serving briefs from tiles: cold and warm, per question time, tiles read
    walker     the full store under a grant: grant, open, first brief, warm briefs, first and warm find
    compare    brief digests from the walker and from tiles, side by side
    hubs       supernodes: degree spread, hub cap and hubs; find, a brief and connect timed at the 20
               busiest and 20 median members (not in the default list; name it with --phases)
    counts     real data: counts inside the store, each with its query, checked against the JSON lines
               (Stack Exchange duplicates and their answers; OpenAlex retractions when the data has them)
    leak       world v2 only: lane I's lifecycle canary sweep on a copy of the store
    embed      embedding throughput of the pinned model on a fixed sample (texts per second)
    vectors    every text the store would embed, embedded once by N worker processes into DIR/vec
               (resumable shards); with ``--vectors model`` the store and tile builds then read their
               vectors from there and embed only what is missing, so the build measures the writes

``--world-from DIR`` reuses another run's world (its JSON lines and, for real data, its scope): the
world phase only links them in, and ``store`` builds the store from the JSON lines. Its default phases:
world, vectors, store, region, tiles, tilesj, serve, walker, compare.

Questions: world v2 uses the 30 DEV questions (text never leaves the process; results hold ids and
sha256 digests). Real data uses questions made from region members' own titles, chosen by a fixed seed,
plus questions naming the busiest members (the hubs).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import Counter, deque
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SEED = 7
NODE_CHUNK = 2000
EDGE_CHUNK = 20_000
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
V2_SCHEMA = ROOT / "world-v2.schema.toml"
AGENT = "check-1m"
REAL_QUESTIONS = 30
HUB_QUESTIONS = 10
LOOSE_QUESTIONS = 5
PHASES_V2 = ["world", "region", "tiles", "tilesj", "serve", "walker", "compare", "leak"]
PHASES_REAL = ["world", "store", "region", "tiles", "tilesj", "serve", "walker", "compare"]
PHASES_FROM = ["world", "vectors", "store", "region", "tiles", "tilesj", "serve", "walker", "compare"]
DEFAULT_TIMEOUT_MIN = 150.0


# Small helpers ----------------------------------------------------------------------------------------


def pct(xs: Sequence[float], q: float) -> float:
    """The q-quantile by nearest rank (the same rule as bench_tiles), rounded to 0.01."""
    if not xs:
        return 0.0
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))], 2)


def spread(ms: Sequence[float]) -> dict[str, float]:
    if not ms:
        return {}
    return {
        "n": len(ms),
        "p50": pct(ms, 0.5),
        "p95": pct(ms, 0.95),
        "max": round(max(ms), 2),
        "mean": round(statistics.fmean(ms), 2),
    }


def rss_mb() -> float:
    """This process's resident size now, in MB (from /proc on Linux, ps elsewhere)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    out = subprocess.run(  # noqa: S603 - a fixed tool and this process's id
        ["/bin/ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, check=True
    )
    return round(int(out.stdout.strip()) / 1024, 1)


def peak_mb() -> float:
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


def disk_mb(path: Path) -> float:
    """Bytes actually allocated under ``path`` (like ``du``), in MB."""
    if not path.exists():
        return 0.0
    if path.is_file():
        return round(path.stat().st_blocks * 512 / 2**20, 1)
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_blocks * 512
        except OSError:
            continue
    return round(total / 2**20, 1)


class Clock:
    def __init__(self) -> None:
        self.t0 = time.perf_counter()

    def s(self) -> float:
        return round(time.perf_counter() - self.t0, 2)


def digest(question: str, text: str) -> str:
    """The sha256 of a brief as arm P attaches it (``brief_digest.py``'s rule); never the text."""
    from edgewise import prebrief
    from edgewise.bench.arm_attached import attach

    return hashlib.sha256(attach(question, [prebrief.block(text)]).encode()).hexdigest()


# The world spec: what every phase needs to know about the dataset ------------------------------------


def spec_path(out: Path) -> Path:
    return out / "spec.json"


def load_spec(out: Path) -> dict[str, Any]:
    return json.loads(spec_path(out).read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def v2_schema_text(vectors: str) -> str:
    """World v2's schema: no embed lines without vectors; the 384-wide hashing embedder named with
    ``hash`` (so a build needs no model); the pinned model itself with ``model``."""
    text = V2_SCHEMA.read_text(encoding="utf-8")
    if vectors == "none":
        return re.sub(r"(?m)^embed = .*\n", "", text)
    if vectors == "hash":
        return re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-384"', text)
    return text


def real_schema_text(data: Path, vectors: str) -> str:
    text = (data / "schema.toml").read_text(encoding="utf-8")
    if vectors == "none":
        return re.sub(r"(?m)^embed = .*\n", "", text)
    if vectors == "hash":
        return re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-384"', text)
    return text


def questions(spec: dict[str, Any]) -> list[tuple[str, str]]:
    """(id, text) pairs: the DEV set for world v2; for real data, the ones the serve phase chose."""
    if spec["dataset"] == "v2":
        from edgewise.bench.v2 import load_questions

        _, qs = load_questions(DEV)
        return [(q.id, q.question) for q in qs]
    chosen = Path(spec["out"]) / "questions.json"
    return [(q["id"], q["text"]) for q in json.loads(chosen.read_text(encoding="utf-8"))]


def embedder(spec: dict[str, Any], schema: Any = None) -> Any:
    """The embedder a store or tile build uses: none (a stand-in that names the schema's model and
    refuses to embed), the hashing one, or the pinned model."""
    from edgewise.embed import FastEmbedder, HashEmbedder

    if spec["vectors"] == "hash":
        return HashEmbedder(384)
    if spec["vectors"] == "model":
        vec = Path(spec["out"]) / "vec"
        return CachedEmbedder(vec) if (vec / "done.json").exists() else FastEmbedder()
    assert schema is not None, "a world without vectors still needs its schema's model name"
    return _NoVectors(schema.store.embedding_model, int(schema.store.embedding_dimensions))


class _NoVectors:
    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name, self.dimensions = model_name, dimensions

    def embed_passages(self, texts: Any) -> Any:
        raise AssertionError("this world holds no vectors")

    def embed_query(self, text: str) -> Any:
        raise AssertionError("this world holds no vectors")


# Phase: world (v2) ------------------------------------------------------------------------------------


def _write_store(path: Path, sch: Any, emb: Any, store_id: str, nodes: Any, edges: Any, r: dict) -> None:
    from edgewise.store import Store

    if path.exists():
        path.unlink()
    c = Clock()
    with Store.create(path, sch, emb, store_id=store_id) as store:
        for label in sch.labels:
            rows = nodes.get(label) or []
            for k in range(0, len(rows), NODE_CHUNK):
                store.add_nodes(label, rows[k : k + NODE_CHUNK])
        r["write_nodes_s"] = c.s()
        c2 = Clock()
        for rel in sch.relationships:
            pairs = list(edges.get(rel) or [])
            for k in range(0, len(pairs), EDGE_CHUNK):
                store.add_edges(rel, pairs[k : k + EDGE_CHUNK])
        r["write_links_s"] = c2.s()
    r["write_s"] = c.s()


def _region_into_store(path: Path, scope_path: Path, r: dict) -> None:
    from edgewise import region, tiles_region
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    with Store.open(path, read_only=False) as store:
        scope = compile_scope(Scope.load(scope_path), store.schema)
        c = Clock()
        members = tiles_region.compute(store, scope)
        r["region_compute_s"] = c.s()
        c = Clock()
        tiles_region.write(store, scope, members)
        r["region_write_s"] = c.s()
        r["members"] = len(members)
        _, ids = region.open_region(store, scope)
        r["region_opens"] = len(ids) == len(members)
    r["rss_after_region_mb"] = rss_mb()


def _jsonl(out: Path, sch: Any, nodes: dict[str, list[dict]], edges: dict[str, list]) -> dict[str, int]:
    """nodes.jsonl and links.jsonl, the files source ``tiles_build.JsonlSource`` reads."""
    n = links = 0
    with (out / "nodes.jsonl").open("w", encoding="utf-8") as f:
        for label in sch.labels:
            for props in nodes.get(label) or []:
                f.write(json.dumps({"label": label, "props": props}, default=str) + "\n")
                n += 1
    with (out / "links.jsonl").open("w", encoding="utf-8") as f:
        for rel in sch.relationships:
            for a, b in edges.get(rel) or []:
                f.write(json.dumps({"from": a, "type": rel, "to": b}) + "\n")
                links += 1
    return {"nodes": n, "links": links}


def phase_world_v2(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from edgewise.demo import generate_v2
    from edgewise.schema import Schema

    scale = float(spec["scale"])
    sch = Schema.from_toml(v2_schema_text(spec["vectors"]))
    (out / "schema.toml").write_text(v2_schema_text(spec["vectors"]), encoding="utf-8")
    r: dict[str, Any] = {"scale": scale, "seed": SEED}
    c = Clock()
    # build_world refuses scales over 100; the builder itself has no such limit (the story, the 32
    # people and the canaries stay fixed while everything else multiplies), so large runs call it.
    world = (
        generate_v2.build_world(SEED, scale) if scale <= 100 else generate_v2._Builder(SEED, scale).build()
    )
    ws = world.workspace
    r["generate_s"] = c.s()
    r["rss_generated_mb"] = rss_mb()
    r["nodes"] = sum(len(v) for v in ws.nodes.values())
    r["links"] = sum(len(v) for v in ws.edges.values())
    r["nodes_by_label"] = {k: len(v) for k, v in sorted(ws.nodes.items())}
    r["canaries"] = len(world.canaries)
    c = Clock()
    r["jsonl"] = _jsonl(out, sch, ws.nodes, ws.edges)
    r["jsonl_s"] = c.s()
    store_id = f"world-v2-seed-{SEED}-scale-{scale:g}".replace(".", "p")
    _write_store(out / "world.rl", sch, embedder(spec, sch), store_id, ws.nodes, ws.edges, r)
    del ws, world
    _region_into_store(out / "world.rl", Path(spec["scope"]), r)
    r["store_mb"] = disk_mb(out / "world.rl")
    r["jsonl_mb"] = round(disk_mb(out / "nodes.jsonl") + disk_mb(out / "links.jsonl"), 1)
    r["peak_mb"] = peak_mb()
    return r


# Phase: world (real data): graph.json to JSON lines, and the scope ----------------------------------


def iter_graph(path: Path) -> Iterator[tuple[str, str, Any]]:
    """Stream the canonical graph.json the real-data importers write (one row or pair a line):
    ("node", label, props) and ("link", type, (from id, to id))."""
    section = None
    current = None
    head = re.compile(r'^(?:\{"nodes": \{|\}, "edges": \{)?\s*"([^"]+)": \[\s*$')
    with path.open(encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith('{"nodes"'):
                section = "nodes"
                rest = line[len('{"nodes": {') :].strip()
                if not rest:
                    continue
                line = rest
            if line.startswith('}, "edges"'):
                section = "edges"
                rest = line[len('}, "edges": {') :].strip()
                if not rest:
                    continue
                line = rest
            m = head.match(line)
            if m:
                current = m.group(1)
                continue
            if line in ("]", "],", "}}", "}", "]}}", "] }}"):
                continue
            body = line[:-1] if line.endswith(",") else line
            if section == "nodes" and body.startswith("{"):
                yield "node", str(current), json.loads(body)
            elif section == "edges" and body.startswith("["):
                a, b = json.loads(body)
                yield "link", str(current), (a, b)
            else:
                raise ValueError(f"unexpected line in {path.name}: {line[:80]!r}")


def real_scope_text(
    dataset: str, projects: Sequence[str], private: str, depth: int, rels: Sequence[str]
) -> str:
    """Every project but ``private``; every label and link in both directions; the private project and
    what is homed in it (IN_PROJECT in; for Stack Exchange its tags too, PART_OF in) excluded."""
    start = ",\n  ".join(f'"Project:{p}"' for p in projects if p != private)
    slug = re.sub(r"[^a-z0-9-]+", "-", private.lower()).strip("-")[:40] or "private"
    rel_lines = "\n".join(f'{r} = "both"' for r in rels)
    excl = 'IN_PROJECT = "in", PART_OF = "in"'
    return (
        f'id = "{dataset}-all-but-{slug}"\n'
        f'description = "Real data ({dataset}): every project but {private}, '
        'which plays the private one."\n\n'
        f"labels = {json.dumps(_labels_for(dataset))}\n\n[relationships]\n{rel_lines}\n\n"
        f"[region]\nstart = [\n  {start},\n]\ndepth = {depth}\n\n"
        f'[region.exclude]\nstart = ["Project:{private}"]\ndepth = 1\nrelationships = {{ {excl} }}\n\n'
        "[limits]\nmax_hops_per_session  = 8\nmax_items_per_session = 25\n"
        "max_chars_per_session = 12000\nmax_items_per_call    = 10\n"
    )


def _labels_for(dataset: str) -> list[str]:
    return {
        "se": ["Project", "Question", "Answer", "Person", "Tag"],
        "oa": ["Project", "Paper", "Person", "Venue", "Topic"],
    }[dataset]


def phase_world_real(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from edgewise.schema import Schema

    data = Path(spec["data"])
    text = real_schema_text(data, spec["vectors"])
    sch = Schema.from_toml(text)
    (out / "schema.toml").write_text(text, encoding="utf-8")
    r: dict[str, Any] = {"source": str(data)}
    manifest = data / "manifest.json"
    if manifest.exists():
        r["manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    c = Clock()
    by_label: Counter[str] = Counter()
    by_type: Counter[str] = Counter()
    projects: list[str] = []
    with (
        (out / "nodes.jsonl").open("w", encoding="utf-8") as fn,
        (out / "links.jsonl").open("w", encoding="utf-8") as fl,
    ):
        for kind, name, val in iter_graph(data / "graph.json"):
            if kind == "node":
                fn.write(json.dumps({"label": name, "props": val}, ensure_ascii=False) + "\n")
                by_label[name] += 1
                if name == "Project":
                    projects.append(str(val[sch.label("Project").key]))
            else:
                fl.write(json.dumps({"from": val[0], "type": name, "to": val[1]}, ensure_ascii=False) + "\n")
                by_type[name] += 1
    r["jsonl_s"] = c.s()
    r["nodes"] = sum(by_label.values())
    r["links"] = sum(by_type.values())
    r["nodes_by_label"] = dict(sorted(by_label.items()))
    r["links_by_type"] = dict(sorted(by_type.items()))
    r["projects"] = sorted(projects)
    private = spec.get("private") or sorted(projects)[-1]
    if private not in projects:
        raise SystemExit(f"--private {private} is not a project in this world: {sorted(projects)}")
    r["private"] = private
    scope_text = real_scope_text(spec["dataset"], sorted(projects), private, 12, list(sch.relationships))
    Path(spec["scope"]).write_text(scope_text, encoding="utf-8")
    r["jsonl_mb"] = round(disk_mb(out / "nodes.jsonl") + disk_mb(out / "links.jsonl"), 1)
    r["peak_mb"] = peak_mb()
    return r


def phase_store_real(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """The real-data store from the JSON lines, in chunked commits, with its region written."""
    from edgewise.schema import Schema
    from edgewise.store import Store

    sch = Schema.load(out / "schema.toml")
    path = out / "world.rl"
    if path.exists():
        path.unlink()
    r: dict[str, Any] = {}
    c = Clock()
    pending: dict[str, list[dict]] = {}
    n = 0
    emb = embedder(spec, sch)
    with Store.create(path, sch, emb, store_id=spec["store_id"]) as store:
        with (out / "nodes.jsonl").open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                rows = pending.setdefault(rec["label"], [])
                rows.append(rec["props"])
                if len(rows) >= NODE_CHUNK:
                    store.add_nodes(rec["label"], rows)
                    n += len(rows)
                    pending[rec["label"]] = []
        for label, rows in pending.items():
            if rows:
                store.add_nodes(label, rows)
                n += len(rows)
        r["write_nodes_s"] = c.s()
        r["nodes_written"] = n
        c2 = Clock()
        batch: dict[str, list[tuple[str, str]]] = {}
        links = 0
        with (out / "links.jsonl").open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                pairs = batch.setdefault(rec["type"], [])
                pairs.append((rec["from"], rec["to"]))
                if len(pairs) >= EDGE_CHUNK:
                    store.add_edges(rec["type"], pairs)
                    links += len(pairs)
                    batch[rec["type"]] = []
        for rel, pairs in batch.items():
            if pairs:
                store.add_edges(rel, pairs)
                links += len(pairs)
        r["write_links_s"] = c2.s()
        r["links_written"] = links
    r["write_s"] = c.s()
    r["embed_cache"] = _cache_counts(emb)
    r["rss_written_mb"] = rss_mb()
    _region_into_store(path, Path(spec["scope"]), r)
    r["store_mb"] = disk_mb(path)
    r["peak_mb"] = peak_mb()
    return r


# Phase: region (independent check) --------------------------------------------------------------------


def independent_region(scope_path: Path, nodes: Path, links: Path) -> tuple[dict[str, int], dict[str, str]]:
    """The scope's region by a plain breadth-first search written here from the scope file alone (no
    Edgewise region code): the exclude's reach first (every label), then the region from its starts,
    never landing on an excluded node or a label the scope does not list. Returns depth per member and
    the label of every node."""
    rule = tomllib.loads(scope_path.read_text(encoding="utf-8"))
    labels = set(rule["labels"])
    label_of: dict[str, str] = {}
    with nodes.open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            label = rec["label"]
            label_of[f"{label}:{rec['props'][_key_of(label, nodes)]}"] = label
    out_adj: dict[str, list[tuple[str, str]]] = {}
    in_adj: dict[str, list[tuple[str, str]]] = {}
    with links.open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            out_adj.setdefault(rec["from"], []).append((rec["type"], rec["to"]))
            in_adj.setdefault(rec["to"], []).append((rec["type"], rec["from"]))

    def bfs(starts: Sequence[str], rels: dict[str, str], depth: int, ok: Any) -> dict[str, int]:
        seen = dict.fromkeys(starts, 0)
        queue = deque(starts)
        while queue:
            u = queue.popleft()
            d = seen[u]
            if d >= depth:
                continue
            for t, v in out_adj.get(u, ()):
                if rels.get(t) in ("out", "both") and v not in seen and ok(v):
                    seen[v] = d + 1
                    queue.append(v)
            for t, v in in_adj.get(u, ()):
                if rels.get(t) in ("in", "both") and v not in seen and ok(v):
                    seen[v] = d + 1
                    queue.append(v)
        return seen

    region = rule["region"]
    avoid: set[str] = set()
    if "exclude" in region:
        ex = region["exclude"]
        avoid = set(bfs(ex["start"], ex.get("relationships", {}), int(ex["depth"]), lambda v: True))
    found = bfs(
        region["start"],
        rule["relationships"],
        int(region["depth"]),
        lambda v: label_of.get(v) in labels and v not in avoid,
    )
    return found, label_of


_KEYS: dict[Path, dict[str, str]] = {}


def _key_of(label: str, nodes: Path) -> str:
    from edgewise.schema import Schema

    if nodes not in _KEYS:
        sch = Schema.load(nodes.parent / "schema.toml")
        _KEYS[nodes] = {name: sch.label(name).key for name in sch.labels}
    return _KEYS[nodes][label]


def members_digest(ids: Any) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def phase_region(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from edgewise import region, tiles_region
    from edgewise.schema import Schema
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    r: dict[str, Any] = {}
    c = Clock()
    mine, label_of = independent_region(Path(spec["scope"]), out / "nodes.jsonl", out / "links.jsonl")
    r["independent_s"] = c.s()
    r["independent_members"] = len(mine)
    r["independent_digest"] = members_digest(mine)
    r["members_by_label"] = dict(sorted(Counter(label_of[i] for i in mine).items()))
    r["depths"] = dict(sorted(Counter(mine.values()).items()))
    r["nodes_outside"] = len(label_of) - len(mine)
    sch = Schema.load(out / "schema.toml")
    scope = compile_scope(Scope.load(Path(spec["scope"])), sch)
    c = Clock()

    def links_iter() -> Iterator[tuple[str, str, str]]:
        with (out / "links.jsonl").open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                yield rec["from"], rec["type"], rec["to"]

    theirs = tiles_region.compute_links(scope, label_of, links_iter())
    r["compute_links_s"] = c.s()
    r["compute_links_equal"] = set(theirs) == set(mine)
    r["compute_links_depths_equal"] = all(theirs.get(k) == v for k, v in mine.items())
    if not r["compute_links_equal"]:
        r["compute_links_only"] = sorted(set(theirs) - set(mine))[:20]
        r["independent_only"] = sorted(set(mine) - set(theirs))[:20]
    store = out / "world.rl"
    if store.exists():
        with Store.open(store, read_only=True) as st:
            c = Clock()
            reg, ids = region.open_region(st, compile_scope(Scope.load(Path(spec["scope"])), st.schema))
            r["stored_open_s"] = c.s()
            r["stored_members"] = len(ids)
            r["stored_equal"] = set(ids) == set(mine)
            r["stored_digest_on_node"] = reg.members_digest
            if not r["stored_equal"]:
                r["stored_only"] = sorted(set(ids) - set(mine))[:20]
                r["independent_only_vs_stored"] = sorted(set(mine) - set(ids))[:20]
            # Spot check: a fixed random sample of members and of outsiders, asked of the store one by one.
            rng = random.Random(SEED)  # noqa: S311 - a fixed sample, not a secret
            inside = rng.sample(sorted(mine), min(500, len(mine)))
            outside_all = sorted(set(label_of) - set(mine))
            outside = rng.sample(outside_all, min(500, len(outside_all)))
            c = Clock()
            seen: set[str] = set()
            by_label: dict[str, list[str]] = {}
            for i in inside + outside:
                by_label.setdefault(label_of[i], []).append(i)
            for label, ids_ in sorted(by_label.items()):
                rows = st.run(
                    f"MATCH (g:EwRegion {{id: $rid}})-[:SEES]->(n:{label}) WHERE n._id IN $ids "
                    "RETURN n._id AS id",
                    {"ids": ids_, "rid": reg.id},
                )
                seen |= {str(x["id"]) for x in rows}
            r["spot_s"] = c.s()
            r["spot_inside_seen"] = sum(1 for i in inside if i in seen)
            r["spot_inside_n"] = len(inside)
            r["spot_outside_seen"] = sum(1 for i in outside if i in seen)
            r["spot_outside_n"] = len(outside)
    r["peak_mb"] = peak_mb()
    return r


# Phase: tiles (from the store) and tilesj (from the JSON lines) ---------------------------------------


def _relate_cli() -> str | None:
    from edgewise import tiles_build

    return tiles_build.relate_cli()


def phase_tiles(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from dataclasses import asdict

    from edgewise import tiles_build
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    root = out / "tiles"
    shutil.rmtree(root, ignore_errors=True)
    r: dict[str, Any] = {"relate_cli": _relate_cli()}
    c = Clock()
    with Store.open(out / "world.rl") as st:
        r["open_s"] = c.s()
        r["rss_open_mb"] = rss_mb()
        scope = compile_scope(Scope.load(Path(spec["scope"])), st.schema)
        src = tiles_build.StoreSource(st, scope)
        c = Clock()
        forbidden = src.excluded()
        r["forbidden"] = len(forbidden)
        r["forbidden_s"] = c.s()
        kw: dict[str, Any] = {"forbidden": forbidden, "cli": r["relate_cli"], "log": _log}
        if spec["vectors"] != "none":
            kw["embedder"] = embedder(spec)
        c = Clock()
        rep = tiles_build.build(src, root, **kw)
        r["build_s"] = c.s()
        r["embed_cache"] = _cache_counts(kw.get("embedder"))
    r["report"] = asdict(rep)
    r["tiles_mb"] = disk_mb(root)
    r["peak_mb"] = peak_mb()
    return r


def phase_tilesj(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from dataclasses import asdict

    from edgewise import tiles_build
    from edgewise.schema import Schema
    from edgewise.scope import Scope, compile_scope

    root = out / "tilesj"
    shutil.rmtree(root, ignore_errors=True)
    sch = Schema.load(out / "schema.toml")
    scope = compile_scope(Scope.load(Path(spec["scope"])), sch)
    r: dict[str, Any] = {"relate_cli": _relate_cli()}
    c = Clock()
    src = tiles_build.JsonlSource(
        out / "nodes.jsonl", out / "links.jsonl", sch, scope, store_id=spec["store_id"]
    )
    r["source_s"] = c.s()
    r["rss_source_mb"] = rss_mb()
    r["members"] = len(src._members)
    r["members_digest"] = members_digest(src._members)
    c = Clock()
    forbidden = src.excluded()
    r["forbidden"] = len(forbidden)
    r["forbidden_s"] = c.s()
    kw: dict[str, Any] = {"forbidden": forbidden, "cli": r["relate_cli"], "log": _log}
    if spec["vectors"] != "none":
        kw["embedder"] = embedder(spec)
    c = Clock()
    rep = tiles_build.build(src, root, **kw)
    r["build_s"] = c.s()
    r["embed_cache"] = _cache_counts(kw.get("embedder"))
    r["report"] = asdict(rep)
    r["tiles_mb"] = disk_mb(root)
    r["peak_mb"] = peak_mb()
    return r


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# Phase: serve ------------------------------------------------------------------------------------------


def choose_real_questions(out: Path, m: Any) -> list[dict[str, str]]:
    """Questions for a real-data world, made from the region's own titles as the planner indexes them
    (``Lexicon.titles``), so each one names an item: a fixed random sample of the main content label,
    and the busiest members by degree (the hubs). Plus a few loose questions that name no item (three
    words of a title), where a brief falls back to search; those are reported apart. Results hold ids
    only; the texts stay in questions.json beside the run (the data's own public titles)."""
    spec = load_spec(out)
    prefix = {"se": "Question:", "oa": "Paper:"}[spec["dataset"]]
    title_of: dict[str, str] = {}
    for title, ids in m.lex.titles.items():
        if len(ids) == 1:  # a title two items share names neither alone
            title_of[ids[0]] = title
    rng = random.Random(SEED)  # noqa: S311 - a fixed sample, not a secret
    content = sorted(i for i, t in title_of.items() if i.startswith(prefix) and 12 <= len(t) <= 160)
    picks = rng.sample(content, min(REAL_QUESTIONS, len(content)))
    qs = [{"id": f"title:{i}", "text": f"What do we know about {title_of[i]}?"} for i in picks]
    ranked = sorted(range(m.n), key=lambda k: (-int(m.degree[k]), m.ids[k]))
    hubs = [m.ids[k] for k in ranked if len(title_of.get(m.ids[k], "")) >= 4][:HUB_QUESTIONS]
    qs += [{"id": f"hub:{i}", "text": f"What is linked to {title_of[i]}?"} for i in hubs]
    for i in picks[:LOOSE_QUESTIONS]:
        words = re.findall(r"[a-z]{4,}", title_of[i])[:3]
        if words:
            qs.append({"id": f"loose:{i}", "text": f"Anything about {' '.join(words)}?"})
    write_json(out / "questions.json", qs)
    return qs


def phase_serve(out: Path, spec: dict[str, Any], root_name: str = "tiles") -> dict[str, Any]:
    from edgewise import tiles
    from edgewise.schema import Schema
    from edgewise.scope import Scope, compile_scope

    root = out / root_name
    if not root.exists() and (out / "tilesj").exists():
        root = out / "tilesj"
    r: dict[str, Any] = {"root": root.name, "budget_mb": spec["budget_mb"], "rss_start_mb": rss_mb()}
    sch = Schema.load(out / "schema.toml")
    scope = compile_scope(Scope.load(Path(spec["scope"])), sch)
    emb = embedder(spec) if spec["vectors"] != "none" else None
    c = Clock()
    tb = tiles.TiledBriefs(root, scope, budget_mb=spec["budget_mb"], embedder=emb)
    r["open_s"] = c.s()
    m = tb.m
    r["members"] = m.n
    r["tiles"] = len(m.tiles)
    r["map_file_mb"] = round((tiles.resolve_set(root) / tiles.MAP_NAME).stat().st_size / 2**20, 2)
    r["map_bytes_per_member"] = round(m.nbytes() / max(1, m.n), 1)
    r["rss_map_mb"] = rss_mb()
    if spec["dataset"] != "v2":
        choose_real_questions(out, m)
    qs = questions(spec)
    digests: dict[str, str] = {}
    unstable: list[str] = []
    for name in ("cold", "warm"):
        per: list[dict[str, Any]] = []
        for qid, q in qs:
            b = tb.brief(q)
            d = digest(q, b.text)
            if name == "cold":
                digests[qid] = d
            elif digests[qid] != d:
                unstable.append(qid)
            s = tb.last
            per.append(
                {
                    "id": qid,
                    "ms": round(s.ms, 2),
                    "tiles": len(s.tiles),
                    "loads": s.loads,
                    "mb_read": round(s.bytes_read / 2**20, 2),
                    "searched": bool(s.searched),
                    "chars": len(b.text),
                }
            )
        ms = [p["ms"] for p in per]
        r[name] = {
            **spread(ms),
            "tiles_p50": pct([p["tiles"] for p in per], 0.5),
            "tiles_max": max(p["tiles"] for p in per),
            "loads_total": sum(p["loads"] for p in per),
            "searched": sum(1 for p in per if p["searched"]),
            "empty_briefs": sum(1 for p in per if p["chars"] == 0),
            "rss_after_mb": rss_mb(),
            "per_question": per,
        }
    r["unstable"] = unstable
    r["cache"] = {
        "peak_est_mb": round(tb.cache.peak / 2**20, 1),
        "evictions": tb.cache.stats.evictions,
        "open_now": len(tb.cache.live),
    }
    r["digests"] = digests
    tb.close()
    r["peak_mb"] = peak_mb()
    return r


# Phase: walker (the full store under a grant) -----------------------------------------------------------


def fresh_find(ew: Any, text: str) -> Any:
    """``find`` as the first call of a new question, as an agent makes it: one session holds a budget
    of items, and calls past it come back empty, which would measure the budget, not the search."""
    return ew.find(text, session=ew.start(client=AGENT))


def phase_walker(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from edgewise import prebrief
    from edgewise.grants import Home, grant_for_store
    from edgewise.walker import Edgewise

    r: dict[str, Any] = {"rss_imports_mb": rss_mb()}
    qs = questions(spec)
    work = Path(tempfile.mkdtemp(prefix="walker-", dir=out))
    try:
        copy = work / "store.rl"
        c = Clock()
        shutil.copyfile(out / "world.rl", copy)  # a grant writes into the store
        r["copy_s"] = c.s()
        home = Home(work / "home")
        c = Clock()
        grant = grant_for_store(
            home, copy, agent=AGENT, scope_path=Path(spec["scope"]), ttl_seconds=6 * 3600, brief=True
        )
        r["grant_s"] = c.s()
        r["rss_grant_mb"] = rss_mb()
        c = Clock()
        ew = Edgewise.open(copy, grant=grant, home=home)
        r["open_s"] = c.s()
        r["rss_open_mb"] = rss_mb()
        try:
            r["members"] = len(ew.members)
            c = Clock()
            _ = ew.briefer
            r["first_briefer_s"] = c.s()
            r["rss_briefer_mb"] = rss_mb()
            digests: dict[str, str] = {}
            ms: list[float] = []
            for qid, q in qs:
                c = Clock()
                res = prebrief.brief_once(ew, q)
                ms.append((time.perf_counter() - c.t0) * 1000)
                digests[qid] = digest(q, res.text)
            r["brief_ms"] = spread(ms)
            r["rss_briefs_mb"] = rss_mb()
            r["digests"] = digests
            # find: the first call builds the per-walker region index; later calls are warm.
            fms: list[float] = []
            hits: list[int] = []
            for k, (_, q) in enumerate(qs):
                c = Clock()
                res = fresh_find(ew, q[:200])
                took = (time.perf_counter() - c.t0) * 1000
                if k == 0:
                    r["first_find_ms"] = round(took, 1)
                    r["rss_first_find_mb"] = rss_mb()
                else:
                    fms.append(took)
                hits.append(len(getattr(res, "nodes", []) or []))
            r["find_ms"] = spread(fms)
            r["find_hits"] = {"zero": sum(1 for h in hits if h == 0), "p50": pct(hits, 0.5)}
            # find on what an agent often types: a member's own title (a fixed sample of members).
            rng = random.Random(SEED)  # noqa: S311 - a fixed sample, not a secret
            pool = sorted(ew.members)
            picked = rng.sample(pool, min(30, len(pool)))
            titled = [t for t in (ew.briefer.lex.gists.get(i, "") for i in picked) if t]
            tms: list[float] = []
            thits: list[int] = []
            for t in titled:
                c = Clock()
                res = fresh_find(ew, t[:200])
                tms.append((time.perf_counter() - c.t0) * 1000)
                thits.append(len(getattr(res, "nodes", []) or []))
            r["find_title_ms"] = spread(tms)
            r["find_title_hits"] = {"zero": sum(1 for h in thits if h == 0), "p50": pct(thits, 0.5)}
            r["rss_finds_mb"] = rss_mb()
        finally:
            ew.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    r["peak_mb"] = peak_mb()
    return r


# Phase: hubs (supernodes) ----------------------------------------------------------------------------------

HUB_ANCHORS = 20
HUB_TARGETS = 5


def _walker_session(out: Path, spec: dict[str, Any], work: Path) -> Any:
    from edgewise.grants import Home, grant_for_store
    from edgewise.walker import Edgewise

    copy = work / "store.rl"
    shutil.copyfile(out / "world.rl", copy)  # a grant writes into the store
    home = Home(work / "home")
    grant = grant_for_store(
        home, copy, agent=AGENT, scope_path=Path(spec["scope"]), ttl_seconds=6 * 3600, brief=True
    )
    return Edgewise.open(copy, grant=grant, home=home)


def degree_spread(degrees: Sequence[int]) -> dict[str, Any]:
    xs = sorted(degrees)
    return {
        "n": len(xs),
        "max": xs[-1] if xs else 0,
        "p50": pct(xs, 0.5),
        "p90": pct(xs, 0.9),
        "p99": pct(xs, 0.99),
        "p999": pct(xs, 0.999),
        "mean": round(statistics.fmean(xs), 2) if xs else 0.0,
    }


def phase_hubs(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Supernodes, measured: the degree distribution of the whole store (every stored link) and of the
    region the walker sees, the hub cap and how many members it makes hubs; then for the 20 busiest and
    20 median members: find on the member's own title, a brief whose question names it, and connect from
    it to 5 random members (the engine's own call, and a brief that names both ends). Results are written
    after every anchor, so a stopped run keeps what it measured."""
    from edgewise import connect, prebrief

    r: dict[str, Any] = {}
    deg: Counter[str] = Counter()
    with (out / "links.jsonl").open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            deg[rec["from"]] += 1
            deg[rec["to"]] += 1
    r["store_degree"] = degree_spread(list(deg.values()))
    r["store_top5"] = [{"id": i, "degree": d} for i, d in deg.most_common(5)]
    work = Path(tempfile.mkdtemp(prefix="hubs-", dir=out))
    try:
        c = Clock()
        ew = _walker_session(out, spec, work)
        g = ew.briefer.graph
        lex = ew.briefer.lex
        r["open_and_briefer_s"] = c.s()
        r["region_degree"] = degree_spread(g.degree)
        order = sorted(range(len(g.ids)), key=lambda u: (-g.degree[u], g.ids[u]))
        r["region_top5"] = [{"id": g.ids[u], "degree": g.degree[u], "hub": g.hub[u]} for u in order[:5]]
        r["hub_cap"] = g.hub_cap
        r["hubs"] = sum(1 for h in g.hub if h)
        r["hub_doors"] = g.p.hub_doors
        r["hubs_by_label"] = dict(Counter(g.labels[u] for u in range(len(g.ids)) if g.hub[u]))

        def titled(us: Sequence[int]) -> list[int]:
            return [u for u in us if len(lex.gists.get(g.ids[u], "")) >= 3]

        busiest = titled(order)[:HUB_ANCHORS]
        mid = len(order) // 2
        median = titled(order[mid : mid + 10 * HUB_ANCHORS])[:HUB_ANCHORS]
        rng = random.Random(SEED)  # noqa: S311 - fixed targets, not a secret
        n = len(g.ids)
        rows: list[dict[str, Any]] = []
        for group, anchors in (("busiest", busiest), ("median", median)):
            for u in anchors:
                node = g.ids[u]
                name = lex.gists[node][:160]
                row: dict[str, Any] = {"group": group, "id": node, "degree": g.degree[u], "hub": g.hub[u]}
                t0 = time.perf_counter()
                found = fresh_find(ew, name)
                row["find_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                ids = [v.id for v in (getattr(found, "nodes", None) or [])]
                row["find_hits"] = len(ids)
                row["find_rank"] = ids.index(node) + 1 if node in ids else None
                t0 = time.perf_counter()
                b = prebrief.brief_once(ew, f"What is {name} connected to?")
                row["brief_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                row["brief_shape"] = b.shape
                row["brief_named"] = node in {v.id for v in b.nodes}
                row["brief_chars"] = len(b.text)
                eng: list[float] = []
                bms: list[float] = []
                kinds: Counter[str] = Counter()
                hub_mid = shared = 0
                for _ in range(HUB_TARGETS):
                    t = rng.randrange(n)
                    while t == u:
                        t = rng.randrange(n)
                    t0 = time.perf_counter()
                    ch = connect.connect(g, u, t)
                    eng.append((time.perf_counter() - t0) * 1000)
                    kinds[ch.status] += 1
                    hub_mid += sum(1 for x in ch.nodes[1:-1] if g.hub[x])
                    shared += ch.shared_hub is not None
                    other = lex.gists.get(g.ids[t], "")[:160]
                    if other:
                        t0 = time.perf_counter()
                        prebrief.brief_once(ew, f"How is {name} connected to {other}?")
                        bms.append((time.perf_counter() - t0) * 1000)
                row["connect_ms"] = {"p50": round(statistics.median(eng), 2), "p95": round(pct(eng, 0.95), 2)}
                row["connect_status"] = dict(kinds)
                row["connect_hub_in_middle"] = hub_mid
                row["connect_shared_hub"] = shared
                if bms:
                    row["connect_brief_ms"] = {
                        "p50": round(statistics.median(bms), 1),
                        "p95": round(pct(bms, 0.95), 1),
                    }
                rows.append(row)
                r["anchors"] = rows
                write_json(out / "phase-hubs.partial.json", r)
                _log(f"hubs: {group} {len(rows)} degree {row['degree']} brief {row['brief_ms']} ms")
        ew.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for group in ("busiest", "median"):
        mine = [x for x in rows if x["group"] == group]
        if not mine:
            continue
        r[f"{group}_summary"] = {
            "anchors": len(mine),
            "degree": spread([float(x["degree"]) for x in mine]),
            "find_ms": spread([x["find_ms"] for x in mine]),
            "find_anchor_found": sum(1 for x in mine if x["find_rank"]),
            "brief_ms": spread([x["brief_ms"] for x in mine]),
            "brief_named": sum(1 for x in mine if x["brief_named"]),
            "connect_ms_p50": spread([x["connect_ms"]["p50"] for x in mine]),
            "connect_ms_p95": spread([x["connect_ms"]["p95"] for x in mine]),
            "connect_brief_ms_p50": spread(
                [x["connect_brief_ms"]["p50"] for x in mine if "connect_brief_ms" in x]
            ),
            "connect_status": dict(sum((Counter(x["connect_status"]) for x in mine), Counter())),
        }
    r["peak_mb"] = peak_mb()
    return r


# Phase: counts (data findings, counting only) -------------------------------------------------------------

SE_COUNTS = {
    "questions": "MATCH (q:Question) RETURN count(q) AS n",
    "answers": "MATCH (a:Answer) RETURN count(a) AS n",
    "duplicate_links": "MATCH (:Question)-[d:DUPLICATE_OF]->(:Question) RETURN count(d) AS n",
    "duplicate_pairs": "MATCH (a:Question)-[:DUPLICATE_OF]->(b:Question) RETURN a._id AS a, b._id AS b",
    "answers_on_duplicates": (
        "MATCH (x:Answer)-[:ANSWERS]->(q:Question)-[:DUPLICATE_OF]->(:Question) RETURN count(DISTINCT x) AS n"
    ),
    "accepted_on_duplicates_flag": (
        "MATCH (x:Answer)-[:ANSWERS]->(q:Question)-[:DUPLICATE_OF]->(:Question) "
        "WHERE x.accepted = true RETURN count(DISTINCT x) AS n"
    ),
    "accepted_on_duplicates_link": (
        "MATCH (q:Question)-[:DUPLICATE_OF]->(:Question) MATCH (q)-[:ACCEPTED_ANSWER]->(x:Answer) "
        "RETURN count(DISTINCT x) AS n"
    ),
    "answers_on_canonicals": (
        "MATCH (x:Answer)-[:ANSWERS]->(q:Question)<-[:DUPLICATE_OF]-(:Question) RETURN count(DISTINCT x) AS n"
    ),
    "accepted_on_canonicals_flag": (
        "MATCH (x:Answer)-[:ANSWERS]->(q:Question)<-[:DUPLICATE_OF]-(:Question) "
        "WHERE x.accepted = true RETURN count(DISTINCT x) AS n"
    ),
    "accepted_answers_flag": "MATCH (x:Answer) WHERE x.accepted = true RETURN count(x) AS n",
}


def dup_chains(pairs: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Chains of duplicates (a -> b -> c): for every question closed as a duplicate, the links followed
    until a question that is not one (cycles counted apart)."""
    nxt: dict[str, list[str]] = {}
    for a, b in pairs:
        nxt.setdefault(a, []).append(b)
    lengths: Counter[int] = Counter()
    cycles = multi = 0
    for a in nxt:
        if len(nxt[a]) > 1:
            multi += 1
        seen = {a}
        x, n = a, 0
        while x in nxt:
            x = sorted(nxt[x])[0]
            n += 1
            if x in seen:
                cycles += 1
                break
            seen.add(x)
        else:
            lengths[n] += 1
    return {
        "closed_questions": len(nxt),
        "chain_length": {str(k): v for k, v in sorted(lengths.items())},
        "longer_than_one": sum(v for k, v in lengths.items() if k > 1),
        "cycles": cycles,
        "closed_into_several": multi,
    }


def _jsonl_se_counts(out: Path) -> dict[str, int]:
    """The same counts from the JSON lines, without the store: an independent check of the queries."""
    dup: dict[str, set[str]] = {}
    canon: set[str] = set()
    on: dict[str, str] = {}
    accepted_link: set[str] = set()
    with (out / "links.jsonl").open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            if rec["type"] == "DUPLICATE_OF":
                dup.setdefault(rec["from"], set()).add(rec["to"])
                canon.add(rec["to"])
            elif rec["type"] == "ANSWERS":
                on[rec["from"]] = rec["to"]
            elif rec["type"] == "ACCEPTED_ANSWER":
                accepted_link.add(rec["to"])
    accepted_flag: set[str] = set()
    with (out / "nodes.jsonl").open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            if rec["label"] == "Answer" and rec["props"].get("accepted") is True:
                accepted_flag.add(f"Answer:{rec['props']['id']}")
    on_dup = {a for a, q in on.items() if q in dup}
    return {
        "duplicate_links": sum(len(v) for v in dup.values()),
        "answers_with_question": len(on),
        "answers_on_duplicates": len(on_dup),
        "accepted_on_duplicates_flag": len(on_dup & accepted_flag),
        "accepted_on_duplicates_link": sum(1 for a in accepted_link if on.get(a) in dup),
        "answers_on_canonicals": sum(1 for q in on.values() if q in canon),
        "accepted_answers_flag": len(accepted_flag),
    }


def phase_counts(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Data findings, by counting inside the store (the queries are kept with the numbers) and again
    from the JSON lines. Stack Exchange: duplicates and the answers on them. OpenAlex: retractions,
    when the data holds them."""
    from edgewise.store import Store

    r: dict[str, Any] = {"queries": {}}
    with Store.open(out / "world.rl") as st:
        if spec["dataset"] == "se":
            for name, q in SE_COUNTS.items():
                c = Clock()
                rows = st.run(q, {})
                took = c.s()
                r["queries"][name] = {"cypher": q, "s": took}
                if name == "duplicate_pairs":
                    pairs = [(str(x["a"]), str(x["b"])) for x in rows]
                    r["duplicate_chains"] = dup_chains(pairs)
                else:
                    r[name] = int(next(iter(rows))["n"])
            if r["answers"]:
                r["share_of_answers_on_duplicates"] = round(r["answers_on_duplicates"] / r["answers"], 4)
            r["from_jsonl"] = _jsonl_se_counts(out)
            r["store_equals_jsonl"] = {k: r.get(k) == v for k, v in r["from_jsonl"].items() if k in r}
        elif spec["dataset"] == "oa":
            props = set(st.schema.label("Paper").properties)
            r["paper_properties"] = sorted(props)
            r["retraction_in_data"] = any("retract" in x for x in props)
            q = "MATCH (p:Paper) RETURN count(p) AS n"
            r["papers"] = int(next(iter(st.run(q, {})))["n"])
            r["queries"]["papers"] = {"cypher": q}
            manifest = Path(spec["data"]) / "fetch-manifest.json"
            if manifest.exists():
                r["fetch_filter"] = json.loads(manifest.read_text()).get("filter")
    r["peak_mb"] = peak_mb()
    return r


# Phase: compare -----------------------------------------------------------------------------------------


def phase_compare(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    r: dict[str, Any] = {}
    got = {}
    for name in ("walker", "serve"):
        p = out / f"phase-{name}.json"
        if p.exists():
            d = json.loads(p.read_text()).get("digests")
            if d:
                got[name] = d
    if len(got) == 2:
        a, b = got["walker"], got["serve"]
        named = [k for k in a if not k.startswith("loose:")]
        diff = sorted(k for k in named if a[k] != b.get(k))
        r["walker_vs_tiles"] = {"questions": len(named), "same": len(named) - len(diff), "different": diff}
        loose = [k for k in a if k.startswith("loose:")]
        if loose:
            ldiff = sorted(k for k in loose if a[k] != b.get(k))
            r["walker_vs_tiles_loose"] = {"questions": len(loose), "same": len(loose) - len(ldiff)}
    expect = spec.get("expect_digests")
    if expect:
        e = json.loads(Path(expect).read_text())
        e = e.get("digests", e)
        for name, d in got.items():
            diff = sorted(k for k in e if e[k] != d.get(k))
            r[f"{name}_vs_expected"] = {"questions": len(e), "same": len(e) - len(diff), "different": diff}
    r["have"] = sorted(got)
    return r


# Phase: leak (world v2) ---------------------------------------------------------------------------------


def phase_leak(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    from edgewise import tiles_region
    from edgewise.grants import Home
    from edgewise.relate_world import leaks
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    r: dict[str, Any] = {}
    work = Path(tempfile.mkdtemp(prefix="leak-", dir=out))
    try:
        store = work / "v2.rl"
        shutil.copyfile(out / "world.rl", store)
        scope_path = Path(spec["scope"])

        def members() -> dict[str, int | None]:
            with Store.open(store, read_only=True) as st:
                return tiles_region.compute(st, compile_scope(Scope.load(scope_path), st.schema))

        c = Clock()
        before = members()
        canaries = leaks.life_canaries(store, frozenset(before))
        facts, fenced = leaks.plant_life(store, canaries)
        after = members()
        r["plant_s"] = c.s()
        r["canaries"] = [c_.name for c_ in canaries]
        r["facts"], r["fenced"] = facts, fenced
        r["members_before"], r["members_after"] = len(before), len(after)
        r["members_unchanged"] = before == after
        c = Clock()
        sw = leaks.sweep_life(store, scope_path, Home(work / "home"), canaries, out=work / "out")
        r["sweep_s"] = c.s()
        r["armed"] = sw.armed
        r["members"] = sw.members
        r["calls"] = dict(sw.calls)
        r["refused"] = dict(sw.refused)
        r["uniform"] = sw.uniform
        r["scanned"] = dict(sw.scanned)
        r["missed_seeds"] = len(sw.missed)
        r["leaks"] = len(sw.leaks)
        r["leaks_by_tool_where"] = dict(Counter(f"{lk.tool}/{lk.where}" for lk in sw.leaks))
        r["leaked_ids"] = sorted({str(getattr(lk, "item", "")) for lk in sw.leaks})[:50]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    r["peak_mb"] = peak_mb()
    return r


# Phase: embed (throughput) ------------------------------------------------------------------------------


def _embed_jobs(sch: Any, nodes: Path) -> Iterator[str]:
    """Every text the store embeds for the nodes in ``nodes`` (one per vector it writes), in file order:
    the same properties and joins as ``Store.add_nodes``."""
    from edgewise.store import embed_text

    props_of: dict[str, list[str | None]] = {}
    for label in sch.labels:
        spec = sch.label(label)
        props_of[label] = ([None, *spec.embed] if len(spec.embed) > 1 else [None]) if spec.embed else []
    with nodes.open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            wanted = props_of.get(rec["label"])
            if not wanted:
                continue
            spec = sch.label(rec["label"])
            for prop in wanted:
                text = embed_text(spec, rec["props"], prop)
                if text:
                    yield text


def _model_schema(spec: dict[str, Any]) -> Any:
    from edgewise.schema import Schema

    return Schema.from_toml(
        v2_schema_text("model") if spec["dataset"] == "v2" else real_schema_text(Path(spec["data"]), "model")
    )


def text_key(text: str) -> bytes:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).digest()


def phase_embed(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Texts per second of the pinned model over a fixed sample of the world's own embed texts, in one
    process with the runtime's own threads, and in N single-thread worker processes."""
    from concurrent.futures import ProcessPoolExecutor

    from edgewise.embed import FastEmbedder

    texts = list(_embed_jobs(_model_schema(spec), out / "nodes.jsonl"))
    rng = random.Random(SEED)  # noqa: S311 - a fixed sample, not a secret
    n = int(spec.get("embed_sample", 8000))
    sample = rng.sample(texts, min(n, len(texts)))
    r: dict[str, Any] = {"texts_in_world": len(texts), "sample": len(sample)}
    r["chars_p50"] = pct([len(t) for t in sample], 0.5)
    e = FastEmbedder()
    c = Clock()
    e.embed_passages(sample[:64])
    r["load_and_first_batch_s"] = c.s()
    c = Clock()
    e.embed_passages(sample)
    took = time.perf_counter() - c.t0
    r["one_process_texts_per_s"] = round(len(sample) / took, 1)
    workers = int(spec.get("embed_workers", os.cpu_count() or 1))
    if workers > 1:
        parts = [sample[k::workers] for k in range(workers)]
        c = Clock()
        with ProcessPoolExecutor(workers, initializer=_embed_init) as ex:
            list(ex.map(_embed_part, parts))
        took = time.perf_counter() - c.t0
        r["workers"] = workers
        r["pool_texts_per_s_incl_load"] = round(len(sample) / took, 1)
    r["estimated_hours_whole_world_one_process"] = round(len(texts) / r["one_process_texts_per_s"] / 3600, 2)
    r["peak_mb"] = peak_mb()
    return r


VEC_SHARD = 8192
_EMB: Any = None


def _embed_init(threads: int = 1) -> None:
    """A worker's model: the pinned files, with ``threads`` runtime threads (one per worker process
    keeps 16 workers from fighting over 16 cores)."""
    global _EMB
    from fastembed import TextEmbedding

    from edgewise.embed import PINNED, FastEmbedder, pinned_files

    e = FastEmbedder()
    pin = PINNED[e.model_name]
    folder = pinned_files(pin, e._cache_dir)
    e._model = TextEmbedding(
        e.model_name,
        cache_dir=str(e._cache_dir),
        specific_model_path=str(folder),
        local_files_only=True,
        threads=threads,
    )
    _EMB = e


def _embed_part(texts: list[str]) -> int:
    _EMB.embed_passages(texts)
    return len(texts)


def _embed_shard(job: tuple[int, list[str], str]) -> tuple[int, int, float]:
    import numpy as np

    k, texts, path = job
    t0 = time.perf_counter()
    vecs = np.asarray(_EMB.embed_passages(texts), dtype=np.float32)
    tmp = Path(path + ".part.npy")
    np.save(tmp, vecs)
    tmp.replace(path)
    return k, len(texts), time.perf_counter() - t0


def phase_vectors(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Every distinct text the store would embed, embedded once by N single-thread worker processes in
    shards of at most 8192 (sorted by length so a batch pads little), each shard saved as it finishes: a
    stopped run picks up where it was. The store and tile builds then read them (``CachedEmbedder``)."""
    from concurrent.futures import ProcessPoolExecutor, as_completed

    import numpy as np

    vec = out / "vec"
    vec.mkdir(exist_ok=True)
    r: dict[str, Any] = {}
    c = Clock()
    texts: dict[bytes, str] = {}
    jobs = 0
    for t in _embed_jobs(_model_schema(spec), out / "nodes.jsonl"):
        jobs += 1
        texts.setdefault(text_key(t), t)
    order = sorted(texts, key=lambda k: (len(texts[k]), k))
    r["texts"] = jobs
    r["distinct"] = len(order)
    r["chars_p50"] = pct([len(texts[k]) for k in order], 0.5)
    r["chars_max"] = len(texts[order[-1]]) if order else 0
    # Raw bytes, 20 a row: numpy's fixed-width bytes type would drop a digest's trailing zero bytes.
    keys = np.frombuffer(b"".join(order), dtype=np.uint8).reshape(-1, 20)
    workers = int(spec.get("embed_workers", os.cpu_count() or 1))
    r["workers"] = workers
    # Shards small enough that every worker gets several, never over VEC_SHARD texts.
    size = max(64, min(VEC_SHARD, -(-len(order) // (workers * 4))))
    meta = {"distinct": len(order), "dims": 384, "shard": size}
    was = json.loads((vec / "meta.json").read_text()) if (vec / "meta.json").exists() else None
    if was != meta or not (vec / "keys.npy").exists() or not np.array_equal(np.load(vec / "keys.npy"), keys):
        shutil.rmtree(vec)
        vec.mkdir()
        np.save(vec / "keys.npy", keys)
        write_json(vec / "meta.json", meta)
    r["collect_s"] = c.s()
    r["shard_size"] = size
    shards = [(i, order[i * size : (i + 1) * size]) for i in range(-(-len(order) // size))]
    todo = [(i, [texts[k] for k in ks], str(vec / f"s{i:05d}.npy")) for i, ks in shards]
    todo = [j for j in todo if not Path(j[2]).exists()]
    r["shards"] = len(shards)
    r["shards_already_done"] = len(shards) - len(todo)
    done = 0
    busy = 0.0
    c = Clock()
    with ProcessPoolExecutor(workers, initializer=_embed_init) as ex:
        futs = [ex.submit(_embed_shard, j) for j in todo]
        for f in as_completed(futs):
            _, n, took = f.result()
            done += n
            busy += took
            el = time.perf_counter() - c.t0
            _log(f"vectors: {done}/{sum(len(j[1]) for j in todo)} texts, {done / el:.0f}/s")
    r["embed_s"] = c.s()
    r["embedded_now"] = done
    if done:
        r["texts_per_s"] = round(done / r["embed_s"], 1)
        r["texts_per_s_per_worker"] = round(done / busy, 1)
    r["vec_mb"] = disk_mb(vec)
    write_json(vec / "done.json", meta)
    r["peak_mb"] = peak_mb()
    return r


def _cache_counts(emb: Any) -> dict[str, int] | None:
    """Vectors a build read from the shards and texts it had to embed itself, when it used them."""
    if isinstance(emb, CachedEmbedder):
        return {"hits": emb.hits, "misses": emb.misses}
    return None


class CachedEmbedder:
    """The pinned model's passage vectors read from ``phase_vectors``' shards by text; a text that is not
    there is embedded by the model itself (and counted). Queries always go to the model."""

    def __init__(self, vec: Path) -> None:
        import numpy as np

        from edgewise.embed import FastEmbedder

        self._model = FastEmbedder()
        self.model_name, self.dimensions = self._model.model_name, self._model.dimensions
        raw = np.load(vec / "keys.npy").tobytes()
        self._row = {raw[i : i + 20]: i // 20 for i in range(0, len(raw), 20)}
        meta = json.loads((vec / "done.json").read_text())
        self._shard = int(meta["shard"])
        self._vec = vec
        self._open: dict[int, Any] = {}
        self.hits = self.misses = 0

    def _get(self, row: int) -> list[float]:
        import numpy as np

        k, off = divmod(row, self._shard)
        a = self._open.get(k)
        if a is None:
            a = self._open[k] = np.load(self._vec / f"s{k:05d}.npy", mmap_mode="r")
        return a[off].tolist()

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        got: list[list[float] | None] = []
        missing: list[int] = []
        for i, t in enumerate(texts):
            row = self._row.get(text_key(t))
            if row is None:
                got.append(None)
                missing.append(i)
            else:
                got.append(self._get(row))
        self.hits += len(texts) - len(missing)
        if missing:
            self.misses += len(missing)
            for i, v in zip(missing, self._model.embed_passages([texts[i] for i in missing]), strict=True):
                got[i] = v
        return [v for v in got if v is not None]

    def embed_query(self, text: str) -> list[float]:
        return self._model.embed_query(text)


# Phase: world from another run ----------------------------------------------------------------------------


def phase_world_from(out: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Another run's world, linked in: its JSON lines (hard links, so no copy), its scope for real data,
    and this run's schema (with vectors if asked)."""
    src = Path(spec["world_from"])
    for name in ("nodes.jsonl", "links.jsonl"):
        (out / name).unlink(missing_ok=True)
        os.link(src / name, out / name)
    if spec["dataset"] == "v2":
        text = v2_schema_text(spec["vectors"])
    else:
        text = real_schema_text(Path(spec["data"]), spec["vectors"])
        shutil.copyfile(src / "scope.toml", out / "scope.toml")
    (out / "schema.toml").write_text(text, encoding="utf-8")
    was = json.loads((src / "phase-world.json").read_text())
    return {
        "world_from": str(src),
        "nodes": was.get("nodes") or was.get("jsonl", {}).get("nodes"),
        "links": was.get("links") or was.get("jsonl", {}).get("links"),
        "private": was.get("private"),
        "peak_mb": peak_mb(),
    }


PHASES = {
    "world": None,  # chosen per dataset
    "store": phase_store_real,
    "region": phase_region,
    "tiles": phase_tiles,
    "tilesj": phase_tilesj,
    "serve": phase_serve,
    "walker": phase_walker,
    "compare": phase_compare,
    "leak": phase_leak,
    "embed": phase_embed,
    "vectors": phase_vectors,
    "hubs": phase_hubs,
    "counts": phase_counts,
}


def run_one_phase(name: str, out: Path) -> int:
    spec = load_spec(out)
    fn = PHASES[name]
    if name == "world":
        if spec.get("world_from"):
            fn = phase_world_from
        else:
            fn = phase_world_v2 if spec["dataset"] == "v2" else phase_world_real
    assert fn is not None
    res = fn(out, spec)
    write_json(out / f"phase-{name}.json", res)
    return 0


# The driver ---------------------------------------------------------------------------------------------


def _tree_rss_kb(pid: int) -> int:
    """Resident memory of a process and all its descendants, from /proc (0 where /proc is absent)."""
    proc = Path("/proc")
    if not proc.exists():
        return 0
    parent: dict[int, int] = {}
    rss: dict[int, int] = {}
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            status = (d / "status").read_text()
        except OSError:
            continue
        pp = kb = 0
        for line in status.splitlines():
            if line.startswith("PPid:"):
                pp = int(line.split()[1])
            elif line.startswith("VmRSS:"):
                kb = int(line.split()[1])
        parent[int(d.name)] = pp
        rss[int(d.name)] = kb
    total = 0
    for p in rss:
        q = p
        while q and q != pid:
            q = parent.get(q, 0)
        if q == pid:
            total += rss[p]
    return total


def run_phase(name: str, out: Path, timeout_s: float, mem_limit_gb: float) -> dict[str, Any]:
    log = (out / f"phase-{name}.log").open("w")
    cmd = [sys.executable, str(Path(__file__).resolve()), "phase", name, "--out", str(out)]
    c = Clock()
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)  # noqa: S603
    peak_tree = 0
    killed = ""
    stop = threading.Event()

    def watch() -> None:
        nonlocal peak_tree, killed
        while not stop.is_set():
            kb = _tree_rss_kb(p.pid)
            peak_tree = max(peak_tree, kb)
            if kb > mem_limit_gb * 2**20 and not killed:
                killed = f"memory over {mem_limit_gb} GB"
                os.killpg(p.pid, signal.SIGKILL)
            if c.s() > timeout_s and not killed:
                killed = f"timeout after {timeout_s / 60:.0f} min"
                os.killpg(p.pid, signal.SIGTERM)
                time.sleep(5)
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
            stop.wait(0.5)

    t = threading.Thread(target=watch, daemon=True)
    t.start()

    def passed_on(signum: int, _frame: Any) -> None:
        # The phase runs in its own session, so a stop sent to the driver is passed on to it.
        nonlocal killed
        killed = killed or f"driver got signal {signum}"
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGTERM)

    before = {sig: signal.signal(sig, passed_on) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        _, status, ru = os.wait4(p.pid, 0)
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)
    stop.set()
    t.join()
    log.close()
    rc = os.waitstatus_to_exitcode(status)
    rec: dict[str, Any] = {
        "phase": name,
        "rc": rc,
        "wall_s": c.s(),
        "cpu_s": round(ru.ru_utime + ru.ru_stime, 1),
        "peak_rss_mb": round(ru.ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10), 1),
        "peak_tree_rss_mb": round(peak_tree / 1024, 1),
        "stopped": killed or None,
        "disk_mb": disk_mb(out),
        "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if rc != 0:
        tail = (out / f"phase-{name}.log").read_text(errors="replace").strip().splitlines()[-3:]
        rec["error"] = tail
    return rec


def _commit() -> str | None:
    """The commit of the Edgewise code this run imports (``+dirty`` when its tree has changes)."""
    import edgewise

    src = Path(edgewise.__file__).resolve().parents[2]
    try:
        head = subprocess.run(  # noqa: S603
            ["git", "-C", str(src), "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603
            ["git", "-C", str(src), "status", "--porcelain", "--untracked-files=no", "--", "src"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return head + ("+dirty" if dirty else "")


def _find_relate(given: Path | None) -> None:
    """Tile compaction needs the ``relate`` tool: ``--relate``, else ``EDGEWISE_RELATE``, else the PATH,
    else where Relate's installer puts it (``~/.local/bin``), which a non-login shell leaves off the PATH."""
    if given is not None:
        os.environ["EDGEWISE_RELATE"] = str(given.resolve())
        return
    if os.environ.get("EDGEWISE_RELATE") or shutil.which("relate"):
        return
    local = Path.home() / ".local" / "bin" / "relate"
    if local.exists():
        os.environ["EDGEWISE_RELATE"] = str(local)


def cmd_run(a: argparse.Namespace) -> int:
    out = a.out.resolve()
    _find_relate(a.relate)
    out.mkdir(parents=True, exist_ok=True)
    if a.dataset == "v2":
        if a.scale is None:
            raise SystemExit("--dataset v2 needs --scale")
        store_id = f"world-v2-seed-{SEED}-scale-{a.scale:g}".replace(".", "p")
        scope = str(CREW)
        phases = PHASES_V2
    else:
        if a.data is None:
            raise SystemExit(f"--dataset {a.dataset} needs --data (a realdata importer's output folder)")
        store_id = f"realdata-{a.dataset}-{a.data.resolve().name}"
        scope = str(out / "scope.toml")
        phases = PHASES_REAL
    spec = {
        "dataset": a.dataset,
        "scale": a.scale,
        "data": str(a.data.resolve()) if a.data else None,
        "private": a.private,
        "vectors": a.vectors,
        "budget_mb": a.budget_mb,
        "scope": scope,
        "store_id": store_id,
        "out": str(out),
        "expect_digests": str(a.expect_digests.resolve()) if a.expect_digests else None,
        "embed_sample": a.embed_sample,
        "embed_workers": a.embed_workers,
        "world_from": str(a.world_from.resolve()) if a.world_from else None,
        "commit": _commit(),
    }
    if a.world_from:
        phases = PHASES_FROM
    write_json(spec_path(out), spec)
    wanted = a.phases.split(",") if a.phases else phases
    unknown = [p for p in wanted if p not in PHASES]
    if unknown:
        raise SystemExit(f"unknown phase {unknown[0]}; phases: {', '.join(PHASES)}")
    timeouts = {k: float(v) for k, v in (t.split("=", 1) for t in a.timeout_min)}
    book_path = out / "check.json"
    book = json.loads(book_path.read_text()) if book_path.exists() else {"spec": spec, "phases": {}}
    book["spec"] = spec
    for name in wanted:
        if (
            not a.force
            and (out / f"phase-{name}.json").exists()
            and book["phases"].get(name, {}).get("rc") == 0
        ):
            print(f"check_1m: {name} already done (use --force to rerun)", flush=True)
            continue
        print(f"check_1m: {name} ...", flush=True)
        rec = run_phase(name, out, timeouts.get(name, DEFAULT_TIMEOUT_MIN) * 60, a.mem_limit_gb)
        book["phases"][name] = rec
        write_json(book_path, book)
        print(
            f"check_1m: {name} rc={rec['rc']} wall={rec['wall_s']}s peak={rec['peak_tree_rss_mb']}MB "
            f"disk={rec['disk_mb']}MB {rec.get('stopped') or ''}",
            flush=True,
        )
        if rec["stopped"] and rec["stopped"].startswith("driver got signal"):
            return 1
        if rec["rc"] != 0 and name in ("world", "store") and not a.keep_going:
            print(f"check_1m: stopping, {name} failed", flush=True)
            return 1
    return 0


# Report ---------------------------------------------------------------------------------------------------


def _get(d: Any, *path: str) -> Any:
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


ROWS: list[tuple[str, str, tuple[str, ...]]] = [
    ("nodes", "world", ("nodes",)),
    ("links", "world", ("links",)),
    ("region members", "region", ("independent_members",)),
    ("generate s", "world", ("generate_s",)),
    ("store write s", "world", ("write_s",)),
    ("store write s (real)", "store", ("write_s",)),
    ("region compute s (tiles_region)", "world", ("region_compute_s",)),
    ("region compute s (real)", "store", ("region_compute_s",)),
    ("region write s", "world", ("region_write_s",)),
    ("store on disk MB", "world", ("store_mb",)),
    ("store on disk MB (real)", "store", ("store_mb",)),
    ("region check: independent = stored", "region", ("stored_equal",)),
    ("region check: independent = compute_links", "region", ("compute_links_equal",)),
    ("tile build s (store source)", "tiles", ("build_s",)),
    ("tiles on disk MB (store source)", "tiles", ("tiles_mb",)),
    ("tile build s (JSONL source)", "tilesj", ("build_s",)),
    ("tiles on disk MB (JSONL source)", "tilesj", ("tiles_mb",)),
    ("serve: open map s", "serve", ("open_s",)),
    ("serve: map MB", "serve", ("map_file_mb",)),
    ("serve: cold p50 ms", "serve", ("cold", "p50")),
    ("serve: cold p95 ms", "serve", ("cold", "p95")),
    ("serve: warm p50 ms", "serve", ("warm", "p50")),
    ("serve: warm p95 ms", "serve", ("warm", "p95")),
    ("serve: warm max ms", "serve", ("warm", "max")),
    ("serve: tiles per question max", "serve", ("warm", "tiles_max")),
    ("serve: RSS after warm MB", "serve", ("warm", "rss_after_mb")),
    ("walker: grant s", "walker", ("grant_s",)),
    ("walker: open s", "walker", ("open_s",)),
    ("walker: first brief (briefer build) s", "walker", ("first_briefer_s",)),
    ("walker: warm brief p50 ms", "walker", ("brief_ms", "p50")),
    ("walker: warm brief p95 ms", "walker", ("brief_ms", "p95")),
    ("walker: first find ms", "walker", ("first_find_ms",)),
    ("walker: find p50 ms", "walker", ("find_ms", "p50")),
    ("walker: find p95 ms", "walker", ("find_ms", "p95")),
    ("walker: RSS after briefs MB", "walker", ("rss_briefs_mb",)),
    ("digests: walker = tiles", "compare", ("walker_vs_tiles", "same")),
    ("leak sweep: leaks", "leak", ("leaks",)),
    ("leak sweep: members unchanged by planting", "leak", ("members_unchanged",)),
    ("embed texts/s (one process)", "embed", ("one_process_texts_per_s",)),
    ("embed texts/s (pool)", "embed", ("pool_texts_per_s_incl_load",)),
]


def cmd_report(a: argparse.Namespace) -> int:
    runs = []
    for d in a.dirs:
        book = json.loads((d / "check.json").read_text())
        res = {}
        for name in book["phases"]:
            p = d / f"phase-{name}.json"
            res[name] = json.loads(p.read_text()) if p.exists() else {}
        label = book["spec"]["dataset"] + (f" s{book['spec']['scale']:g}" if book["spec"]["scale"] else "")
        runs.append((label, book, res))
    head = "| measured | " + " | ".join(r[0] for r in runs) + " |"
    print(head)
    print("|" + "---|" * (len(runs) + 1))
    for title, phase, path in ROWS:
        vals = [_get(res.get(phase), *path) for _, _, res in runs]
        if all(v is None for v in vals):
            continue
        print(f"| {title} | " + " | ".join("" if v is None else str(v) for v in vals) + " |")
    phases = sorted({p for _, b, _ in runs for p in b["phases"]})
    for ph in phases:
        cells = []
        for _, b, _ in runs:
            rec = b["phases"].get(ph)
            if not rec:
                cells.append("")
                continue
            ok = "" if rec["rc"] == 0 else f" FAILED rc={rec['rc']} {rec.get('stopped') or ''}"
            cells.append(f"{rec['wall_s']} s, {rec['peak_tree_rss_mb']} MB{ok}")
        print(f"| phase {ph}: wall, peak RSS (tree) | " + " | ".join(cells) + " |")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dataset", choices=["v2", "se", "oa"], required=True)
    r.add_argument("--scale", type=float)
    r.add_argument("--data", type=Path)
    r.add_argument("--private")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--phases")
    r.add_argument("--vectors", choices=["none", "hash", "model"], default="none")
    r.add_argument("--budget-mb", type=float, default=256)
    r.add_argument("--timeout-min", action="append", default=[], metavar="PHASE=MIN")
    r.add_argument("--mem-limit-gb", type=float, default=52)
    r.add_argument("--expect-digests", type=Path)
    r.add_argument("--embed-sample", type=int, default=8000)
    r.add_argument("--embed-workers", type=int, default=os.cpu_count() or 1)
    r.add_argument("--relate", type=Path, help="the relate tool, to compact tiles")
    r.add_argument("--world-from", type=Path, help="reuse another run's world (its JSON lines and scope)")
    r.add_argument("--force", action="store_true")
    r.add_argument("--keep-going", action="store_true")
    p = sub.add_parser("phase")
    p.add_argument("name", choices=list(PHASES))
    p.add_argument("--out", type=Path, required=True)
    rep = sub.add_parser("report")
    rep.add_argument("dirs", type=Path, nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "phase":
        return run_one_phase(a.name, a.out.resolve())
    return cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())
