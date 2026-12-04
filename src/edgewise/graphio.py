"""Graphs in and out of stores: the plain form every importer produces, and the canonical JSON form.

A ``Workspace`` is plain data: rows of properties per label, and ``(from_id, to_id)`` pairs per
relationship type. ``write_store`` checks it against the schema while writing. ``dump_store`` reads a
store back into the canonical JSON form, which the JSON importer reads and the tests compare.

Lifecycle marks travel beside the graph: ``facts`` (what notes say about their own life, as ``EwFact``
rows) and ``fences`` (items every region leaves out, as ``EwFence`` rows). The canonical form carries
a ``facts`` and a ``fences`` section only when there are any, so a graph without marks has exactly
the form, and the digest, it always had.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .embed import Embedder
from .schema import Schema
from .store import Store


@dataclass(frozen=True)
class ImportProblem:
    """Something an importer could not read or had to leave out, with where: a note's path, the line in it
    (0 when the whole note), and what is wrong. The note itself still imports; ``rules check`` lists these."""

    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}" if self.line else f"{self.path}: {self.message}"


@dataclass
class Workspace:
    nodes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    edges: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    # Lifecycle marks (spec 2.2): ``EwFact`` rows (``Fact.store_props()``) and ``EwFence`` rows
    # (``{"id", "selector", "origin", "items"}``). Empty for every importer that reads no marks.
    facts: list[dict[str, Any]] = field(default_factory=list)
    fences: list[dict[str, Any]] = field(default_factory=list)
    # What the importer could not read; never written to the store and not part of the canonical form.
    problems: list[ImportProblem] = field(default_factory=list)

    def add(self, label: str, props: dict[str, Any]) -> None:
        self.nodes.setdefault(label, []).append(props)

    def link(self, rel: str, a: str, b: str) -> None:
        self.edges.setdefault(rel, []).append((a, b))

    def to_json(self, schema: Schema) -> dict[str, Any]:
        """The canonical form: labels and types sorted, rows sorted by key, values as JSON."""
        return canonical(
            self.nodes,
            self.edges,
            {label: spec.key for label, spec in schema.labels.items()},
            facts=self.facts,
            fences=self.fences,
        )

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Workspace:
        if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
            raise ValueError('expected {"nodes": {Label: [rows]}, "edges": {TYPE: [[from_id, to_id]]}}')
        nodes = {str(label): [dict(row) for row in rows] for label, rows in data["nodes"].items()}
        edges = {
            str(rel): [(str(a), str(b)) for a, b in pairs] for rel, pairs in data.get("edges", {}).items()
        }
        return cls(
            nodes=nodes,
            edges=edges,
            facts=_rows(data, "facts", FACT_KEYS),
            fences=[{**row, "items": sorted(row["items"])} for row in _rows(data, "fences", FENCE_KEYS)],
        )


# The properties of an EwFact row (lifecycle.facts.STORE_PROPS) and of an EwFence row; a test keeps the
# first equal to the lifecycle package's own list.
FACT_KEYS = ("seq", "source", "actor", "subject", "field", "op", "value", "at", "origin", "digest")
FENCE_KEYS = ("id", "selector", "origin", "items")


def _rows(data: Mapping[str, Any], name: str, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    """The ``facts`` or ``fences`` section of a canonical JSON graph: absent is none; anything else must be
    a list of rows with exactly the section's keys, or the file is refused."""
    raw = data.get(name)
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
        raise ValueError(f'"{name}" must be a list of rows')
    rows = [dict(r) for r in raw]
    for row in rows:
        if set(row) != set(keys):
            extra = sorted(set(row) ^ set(keys))
            raise ValueError(f'a "{name}" row must have exactly {", ".join(keys)}; check {", ".join(extra)}')
    if name == "fences" and not all(isinstance(r["items"], list) for r in rows):
        raise ValueError('a "fences" row\'s items must be a list of node ids')
    return rows


def canonical(
    nodes: dict[str, list[dict[str, Any]]],
    edges: dict[str, list[tuple[str, str]]],
    keys: dict[str, str],
    *,
    facts: list[dict[str, Any]] | None = None,
    fences: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    def value(v: Any) -> Any:
        return v.isoformat().replace("+00:00", "Z") if isinstance(v, datetime) else v

    out = _graph(nodes, edges, keys, value)
    if facts:
        out["facts"] = sorted(
            ({k: row[k] for k in sorted(row)} for row in facts),
            key=lambda r: (str(r["source"]), int(r["seq"])),
        )
    if fences:
        out["fences"] = sorted(
            (
                {**{k: row[k] for k in sorted(row) if k != "items"}, "items": sorted(row["items"])}
                for row in fences
            ),
            key=lambda r: str(r["id"]),
        )
    return out


def _graph(
    nodes: dict[str, list[dict[str, Any]]],
    edges: dict[str, list[tuple[str, str]]],
    keys: dict[str, str],
    value: Any,
) -> dict[str, Any]:
    return {
        "nodes": {
            label: sorted(
                ({k: value(v) for k, v in sorted(row.items()) if v is not None} for row in rows),
                key=lambda r: str(r[keys[label]]),
            )
            for label, rows in sorted(nodes.items())
            if rows
        },
        "edges": {
            rel: [list(e) for e in sorted({(a, b) for a, b in pairs})]
            for rel, pairs in sorted(edges.items())
            if pairs
        },
    }


def write_store(
    ws: Workspace, path: str | Path, schema: Schema, embedder: Embedder, *, store_id: str | None = None
) -> None:
    """Create a store from a workspace. Unknown labels or types are refused before anything is written."""
    unknown = [label for label in ws.nodes if label not in schema.labels]
    unknown += [rel for rel in ws.edges if rel not in schema.relationships]
    if unknown:
        raise ValueError(f"not in the schema: {', '.join(sorted(unknown))}")
    with Store.create(path, schema, embedder, store_id=store_id) as store:
        for label in schema.labels:
            if ws.nodes.get(label):
                store.add_nodes(label, ws.nodes[label])
        for rel in schema.relationships:
            if ws.edges.get(rel):
                store.add_edges(rel, ws.edges[rel])
        if ws.facts:
            store.add_facts(ws.facts)
        if ws.fences:
            store.add_fences(ws.fences)


def dump_store(store: Store) -> dict[str, Any]:
    """A store's graph in the canonical JSON form, without system properties."""
    nodes: dict[str, list[dict[str, Any]]] = {}
    for label in store.schema.labels:
        rows = store.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p")
        nodes[label] = [{k: v for k, v in dict(r["p"]).items() if not k.startswith("_")} for r in rows]
    edges: dict[str, list[tuple[str, str]]] = {}
    for rel in store.schema.relationships:
        rows = store.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
        edges[rel] = [(str(r["a"]), str(r["b"])) for r in rows]
    keys = {label: spec.key for label, spec in store.schema.labels.items()}
    return canonical(nodes, edges, keys, facts=store.fact_rows(), fences=store.fence_rows())
