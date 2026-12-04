"""How fast the relate world opens and answers: Python open times, and find, walk and path latency.

The inputs come from the world itself, not from questions: a fixed sample of the grant's region (the
same nodes for the same seed), each node's own title as the text to find. Per sampled node, one new
question: ``find`` on the title, ``path`` from the top result to the second at the walker's default
hop limit, and ``walk`` from the top result (all its links, then ranked for the title). Every call
is timed whole, as an agent waits for it, query embedding included.

The machine's load average is recorded with the numbers, since a busy machine slows every call.
"""

from __future__ import annotations

import math
import os
import random
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..embed import Embedder
from ..grants import Home, grant_for_store
from ..store import Store
from ..walker import Edgewise, EdgewiseError
from . import planted

AGENT = "timing"
TITLE_WORDS = 8


def percentile(values: Sequence[float], q: float) -> float:
    """The nearest-rank percentile (q in 0..100) of ``values``."""
    if not values:
        return math.nan
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def spread(values: Sequence[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "median_ms": round(statistics.median(values), 1) if values else None,
        "p95_ms": round(percentile(values, 95), 1) if values else None,
    }


@dataclass
class Timing:
    role: str
    store_bytes: int
    members: int
    store_open_ms: list[float] = field(default_factory=list)
    walker_open_ms: list[float] = field(default_factory=list)
    find_ms: list[float] = field(default_factory=list)
    walk_ms: list[float] = field(default_factory=list)
    path_ms: list[float] = field(default_factory=list)
    load: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def record(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "store_bytes": self.store_bytes,
            "region_members": self.members,
            "store_open": spread(self.store_open_ms),
            "walker_open": spread(self.walker_open_ms),
            "find": spread(self.find_ms),
            "walk": spread(self.walk_ms),
            "path": spread(self.path_ms),
            "load_average": [round(x, 1) for x in self.load],
        }


def _titles(store: Store, ids: Sequence[str]) -> dict[str, str]:
    """Each node's title text: its title properties other than the key, else its key."""
    out: dict[str, str] = {}
    by_label: dict[str, list[str]] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id)
        if label is not None:
            by_label.setdefault(label, []).append(node_id)
    for label, label_ids in by_label.items():
        spec = store.schema.label(label)
        props = [p for p in spec.title if p != spec.key] or [spec.key]
        rows = store.run(
            f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id, "
            + ", ".join(f"n.{p} AS p{i}" for i, p in enumerate(props)),
            {"ids": label_ids},
        )
        for row in rows:
            parts = [str(row[f"p{i}"]) for i in range(len(props)) if row[f"p{i}"] not in (None, "")]
            text = " ".join(" ".join(parts).split()[:TITLE_WORDS])
            if text:
                out[str(row["id"])] = text
    return out


def _timed(fn: Any, *args: Any, **kwargs: Any) -> tuple[Any, float]:
    t = time.perf_counter()
    try:
        result = fn(*args, **kwargs)
    except EdgewiseError:
        result = None
    return result, (time.perf_counter() - t) * 1000


def measure(
    store_path: Path,
    scope_path: Path,
    home: Home,
    *,
    samples: int = 100,
    seed: int = 7,
    opens: int = 5,
    embedder: Embedder | None = None,
) -> Timing:
    """Open times (``opens`` each) and the latency of every call over ``samples`` sampled nodes."""
    grant = grant_for_store(home, store_path, agent=AGENT, scope_path=scope_path, ttl_seconds=3600)
    timing = Timing(role=grant.scope_id, store_bytes=store_path.stat().st_size, members=0)
    for _ in range(opens):
        t = time.perf_counter()
        Store.open(store_path, read_only=True).close()
        timing.store_open_ms.append((time.perf_counter() - t) * 1000)
    for _ in range(opens):
        t = time.perf_counter()
        Edgewise.open(store_path, grant=grant, home=home, embedder=embedder).close()
        timing.walker_open_ms.append((time.perf_counter() - t) * 1000)

    with Edgewise.open(store_path, grant=grant, home=home, embedder=embedder) as ew:
        timing.members = len(ew.members)
        pool = sorted(m for m in ew.members if m not in planted.BY_ID)
        chosen = random.Random(seed).sample(pool, min(samples, len(pool)))  # noqa: S311 - a fixed sample
        titles = _titles(ew.store, chosen)
        ew.find("warm up", session=ew.start())  # the first call loads the embedding model
        for node in chosen:
            text = titles.get(node)
            if text is None:
                continue
            s = ew.start()
            found, ms = _timed(ew.find, text, session=s)
            timing.find_ms.append(ms)
            if found is None or not found.nodes:
                continue
            top = found.nodes[0].id
            if len(found.nodes) > 1:
                _, ms = _timed(ew.path, top, found.nodes[1].id, session=s)
                timing.path_ms.append(ms)
            for kwargs in ({}, {"goal": text}):
                _, ms = _timed(ew.walk, top, session=s, **kwargs)
                timing.walk_ms.append(ms)
    timing.load = os.getloadavg()
    return timing
