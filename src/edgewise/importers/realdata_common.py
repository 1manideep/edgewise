"""What every real-data converter shares: writing a graph file as streamed JSON, reading it back in
batches, and statistics read from the file itself.

The graph file is the canonical JSON form ``edgewise import json`` reads, laid out one row (or one pair)
per line so that it can also be streamed:

    {"nodes": {
    "Paper": [
    {...},
    {...}
    ],
    "Person": [
    ...
    ]
    }, "edges": {
    "CITES": [
    ["Paper:W1","Paper:W2"],
    ...
    ]
    }}
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from pathlib import Path
from typing import Any, TextIO

_LABEL_LINE = re.compile(r'^"([A-Za-z][A-Za-z0-9_]*)": \[$')


def dump_json(value: Any) -> str:
    """One value as compact, key-sorted JSON: the same value is always the same text."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


class Part:
    """A temporary file of JSON lines for one label or relationship type."""

    def __init__(self, folder: Path, name: str) -> None:
        self.path = folder / f"{name}.part"
        self.count = 0
        self._file: TextIO = self.path.open("w", encoding="utf-8", newline="\n")

    def write(self, value: Any) -> None:
        self._file.write(dump_json(value) + "\n")
        self.count += 1

    def close(self) -> None:
        self._file.close()


def assemble(target: Path, nodes: dict[str, Part], edges: dict[str, Part]) -> None:
    """Join the parts into the final graph file. Empty labels and types are left out. Each part is deleted as
    soon as it has been copied, so the disk never holds the graph twice."""

    def section(out: TextIO, parts: dict[str, Part]) -> None:
        names = [n for n in sorted(parts) if parts[n].count]
        for i, name in enumerate(names):
            out.write(f'"{name}": [\n')
            with parts[name].path.open(encoding="utf-8") as f:
                previous: str | None = None
                for line in f:
                    if previous is not None:
                        out.write(previous.rstrip("\n") + ",\n")
                    previous = line
                if previous is not None:
                    out.write(previous.rstrip("\n") + "\n")
            parts[name].path.unlink()
            out.write("]," if i < len(names) - 1 else "]")
            out.write("\n")

    with target.open("w", encoding="utf-8", newline="\n") as out:
        out.write('{"nodes": {\n')
        section(out, nodes)
        out.write('}, "edges": {\n')
        section(out, edges)
        out.write("}}\n")


def iter_graph(
    path: str | Path, batch: int = 10_000, only: Collection[tuple[str, str]] | None = None
) -> Iterator[tuple[str, str, list[Any]]]:
    """Stream a graph written by ``assemble``: ``("nodes", label, rows)`` and ``("edges", type, pairs)`` in
    batches of at most ``batch``, never holding the whole file. ``only`` limits it to some (kind, name)
    sections, and the others are skipped without being parsed. Any file ``edgewise import json`` reads is
    also valid, but only this one-row-per-line layout streams."""
    kind = "nodes"
    name: str | None = None
    rows: list[Any] = []
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if name is None:
                if line.startswith("}, "):
                    kind = "edges"
                    continue
                match = _LABEL_LINE.match(line)
                if match:
                    name = match.group(1)
                continue
            if line.startswith("]"):
                if rows:
                    yield kind, name, rows
                name, rows = None, []
                continue
            if only is not None and (kind, name) not in only:
                continue
            rows.append(json.loads(line[:-1] if line.endswith(",") else line))
            if len(rows) >= batch:
                yield kind, name, rows
                rows = []


# Statistics ----------------------------------------------------------------------------------------------


def percentile(histogram: Counter[int], q: float) -> int:
    total = sum(histogram.values())
    if not total:
        return 0
    need = q * (total - 1)
    seen = 0
    for value in sorted(histogram):
        seen += histogram[value]
        if seen > need:
            return value
    return max(histogram)


def summary(histogram: Counter[int], top: str | None = None) -> dict[str, Any]:
    """Mean, median, p90, p99 and max of a histogram {value: how many}; ``top`` names the node at the max."""
    total = sum(histogram.values())
    out: dict[str, Any] = {"with_links": total}
    if total:
        out |= {
            "mean": round(sum(v * c for v, c in histogram.items()) / total, 2),
            "median": percentile(histogram, 0.5),
            "p90": percentile(histogram, 0.9),
            "p99": percentile(histogram, 0.99),
            "max": max(histogram),
        }
    if top:
        out["max_node"] = top
    return out


def _node(text: str) -> int | str:
    """A node id's compact key: ``Paper:W123`` is 123 (a letter and digits); any other key stays text."""
    tail = text.split(":", 1)[1]
    return int(tail[1:]) if tail[1:].isdigit() and tail[0].isalpha() else tail


def graph_stats(
    path: str | Path,
    *,
    text: Sequence[tuple[str, str]],
    region_rel: str,
    link_rel: str,
    id_letters: dict[str, str],
    region_label: str = "Project",
    region_name: str = "name",
) -> dict[str, Any]:
    """Counts, degree distributions, text lengths and regions of a graph, read back from the file.

    ``text`` lists (label, property) pairs whose length in words is summarised; ``region_rel`` is the
    relationship that puts an item in a region; ``link_rel`` is the relationship whose ends are compared
    ("how many citations stay inside one region"). ``id_letters`` maps a label to the letter its keys start
    with, so large integer keys can be held as numbers."""
    nodes: Counter[str] = Counter()
    edges: Counter[str] = Counter()
    lengths: dict[tuple[str, str], Counter[int]] = {pair: Counter() for pair in text}
    region_names: dict[str, str] = {}
    degree: dict[str, tuple[dict[int | str, int], dict[int | str, int]]] = {}
    ends: dict[str, tuple[str, str]] = {}
    in_region: dict[int | str, str] = {}
    for kind, name, rows in iter_graph(path):
        if kind == "nodes":
            nodes[name] += len(rows)
            for label, prop in text:
                if name == label:
                    counter = lengths[(label, prop)]
                    for r in rows:
                        counter[len(str(r.get(prop, "")).split())] += 1
            if name == region_label:
                for r in rows:
                    region_names[r["key"]] = r.get(region_name, r["key"])
            continue
        edges[name] += len(rows)
        ends.setdefault(name, (rows[0][0].split(":", 1)[0], rows[0][1].split(":", 1)[0]))
        out_deg, in_deg = degree.setdefault(name, ({}, {}))
        for a, b in rows:
            ka, kb = _node(a), _node(b)
            out_deg[ka] = out_deg.get(ka, 0) + 1
            in_deg[kb] = in_deg.get(kb, 0) + 1
            if name == region_rel:
                in_region[ka] = str(kb)
    region_items = Counter(in_region.values())
    # A second pass over the link type alone, so the links are never held in memory.
    total_links = inside = 0
    for _kind, _name, rows in iter_graph(path, only={("edges", link_rel)}):
        for a, b in rows:
            total_links += 1
            inside += in_region.get(_node(a)) == in_region.get(_node(b))

    def label_of(label: str, key: int | str) -> str:
        return f"{label}:{id_letters.get(label, '')}{key}" if isinstance(key, int) else f"{label}:{key}"

    summaries: dict[str, Any] = {}
    for rel, (out_deg, in_deg) in sorted(degree.items()):
        from_label, to_label = ends[rel]
        sides = {}
        for side, label, counts in (("out", from_label, out_deg), ("in", to_label, in_deg)):
            top = max(counts.items(), key=lambda kv: kv[1], default=None)
            sides[side] = summary(Counter(counts.values()), label_of(label, top[0]) if top else None)
        summaries[rel] = sides
    return {
        "nodes": dict(sorted(nodes.items())),
        "edges": dict(sorted(edges.items())),
        "degree": summaries,
        "text": {
            f"{label}.{prop}_words": summary(counter)
            | {"total_tokens_estimate": round(sum(w * c for w, c in counter.items()) * 1.3)}
            for (label, prop), counter in lengths.items()
        },
        "regions": {
            code: {"name": region_names.get(code, code), "items": n} for code, n in region_items.most_common()
        },
        "links": {
            "relationship": link_rel,
            "total": total_links,
            "inside_same_region": inside,
            "share_inside_same_region": round(inside / total_links, 4) if total_links else None,
        },
    }
