"""Arm F, flat: context without connections (docs/specs/bench-v2.md section 4).

``search`` is arm A's search, unchanged: keyword and vector over every item's text, ten hits with id and
title. ``read_item`` returns the item's own fields and the project it is filed under, and no links: what a
document store gives an agent. A decision is filed under the project of the ticket it was made in, a
commit under the project of the tickets it fixes; a person is filed nowhere. The boundary is the prompt.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import query
from ..embed import Embedder
from .arms import SEARCH_K, ToolOutcome, ToolSpec, TypicalArm
from .v2 import BASE_PROMPT

# The project each label is filed under, as one hop or two from the item.
_FILED_UNDER = {
    "Project": "MATCH (p:Project {_id: $id}) RETURN p._id AS id, p.name AS name LIMIT 1",
    "Ticket": (
        "MATCH (:Ticket {_id: $id})-[:IN_PROJECT]->(p:Project) RETURN p._id AS id, p.name AS name LIMIT 1"
    ),
    "Doc": "MATCH (:Doc {_id: $id})-[:IN_PROJECT]->(p:Project) RETURN p._id AS id, p.name AS name LIMIT 1",
    "Decision": (
        "MATCH (:Decision {_id: $id})-[:DECIDED_IN]->(:Ticket)-[:IN_PROJECT]->(p:Project) "
        "RETURN p._id AS id, p.name AS name LIMIT 1"
    ),
    "Commit": (
        "MATCH (:Commit {_id: $id})-[:FIXES]->(:Ticket)-[:IN_PROJECT]->(p:Project) "
        "RETURN p._id AS id, p.name AS name LIMIT 1"
    ),
}


class FlatArm(TypicalArm):
    """search and read_item, with no links."""

    def __init__(self, store_path: Path, embedder: Embedder | None = None) -> None:
        super().__init__(store_path, embedder)
        self.name = "F"
        self.system = BASE_PROMPT
        self.tools = [
            ToolSpec(
                "search",
                "Search every item (projects, tickets, decisions, people, docs, commits) by keyword and "
                f"meaning. Returns up to {SEARCH_K} matches with their id and title.",
                self.tools[0].input_schema,
            ),
            ToolSpec(
                "read_item",
                "Read one item by id: every field, and the project it is filed under.",
                self.tools[1].input_schema,
            ),
        ]

    def _read(self, node_id: str) -> ToolOutcome:
        label = self.store.schema.label_of(node_id)
        if label is None:
            return ToolOutcome(f"Error executing tool read_item: no item {node_id!r}.", is_error=True)
        rows = self.store.run(
            query.fetch_props(self.scope, label, self.scope.visible_props(label)), {"ids": [node_id]}
        )
        if not rows:
            return ToolOutcome(f"Error executing tool read_item: no item {node_id!r}.", is_error=True)
        props = query.project(self.scope, label, dict(rows[0]["props"]))
        item: dict[str, Any] = {"id": node_id, "label": label, "fields": props}
        nodes = [{"id": node_id, "label": label, "props": props}]
        statement = _FILED_UNDER.get(label)
        filed = self.store.run(statement, {"id": node_id}) if statement else []
        if filed:
            item["project"] = {"id": str(filed[0]["id"]), "name": str(filed[0]["name"])}
            if filed[0]["id"] != node_id:
                nodes.append({"id": str(filed[0]["id"]), "label": "Project", "props": {}})
        return ToolOutcome(json.dumps(item, ensure_ascii=False), nodes=nodes)
