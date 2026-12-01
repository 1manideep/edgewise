"""Graphs in and out of stores: the plain form every importer produces, and the canonical JSON form.

A ``Workspace`` is plain data: rows of properties per label, and ``(from_id, to_id)`` pairs per
relationship type. ``write_store`` checks it against the schema while writing. ``dump_store`` reads a
store back into the canonical JSON form, which the JSON importer reads and the tests compare.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .embed import Embedder
from .schema import Schema
from .store import Store


@dataclass
class Workspace:
    nodes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    edges: dict[str, list[tuple[str, str]]] = field(default_factory=dict)

    def add(self, label: str, props: dict[str, Any]) -> None:
        self.nodes.setdefault(label, []).append(props)

    def link(self, rel: str, a: str, b: str) -> None:
        self.edges.setdefault(rel, []).append((a, b))

    def to_json(self, schema: Schema) -> dict[str, Any]:
        """The canonical form: labels and types sorted, rows sorted by key, values as JSON."""
        return canonical(self.nodes, self.edges, {label: spec.key for label, spec in schema.labels.items()})

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Workspace:
        if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
            raise ValueError('expected {"nodes": {Label: [rows]}, "edges": {TYPE: [[from_id, to_id]]}}')
        nodes = {str(label): [dict(row) for row in rows] for label, rows in data["nodes"].items()}
        edges = {
            str(rel): [(str(a), str(b)) for a, b in pairs] for rel, pairs in data.get("edges", {}).items()
        }
        return cls(nodes=nodes, edges=edges)


def canonical(
    nodes: dict[str, list[dict[str, Any]]], edges: dict[str, list[tuple[str, str]]], keys: dict[str, str]
) -> dict[str, Any]:
    def value(v: Any) -> Any:
        return v.isoformat().replace("+00:00", "Z") if isinstance(v, datetime) else v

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
    return canonical(nodes, edges, keys)
