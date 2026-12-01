"""Answers and their provenance.

When an agent answers, it names the ids the answer rests on (``cites``). Every cited id must have been
returned in the same session. The provenance is the smallest set of edges this session actually walked
that joins the cited nodes: each cited node is joined to the ones before it by a shortest path over the
walked edges, or stands alone if the agent reached it some other way (by ``find``). The answer and its
provenance are kept under the home's ``answers/`` folder; ``why`` replays them.
"""

from __future__ import annotations

import json
import secrets
from collections import deque
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

Edge = tuple[str, str, str]  # (from_id, type, to_id), in the relationship's own direction


class AnswerRecord(BaseModel):
    answer_id: str
    session_id: str
    agent: str
    store_id: str
    scope_id: str
    text: str
    cites: list[str]
    nodes: list[str]
    edges: list[Edge]
    created_at: str


def connect(cites: Sequence[str], walked: Iterable[Edge]) -> tuple[list[str], list[Edge]]:
    """The nodes and edges that join ``cites`` over the edges a session walked, in a stable order."""
    adjacency: dict[str, list[tuple[str, Edge]]] = {}
    for edge in sorted(set(walked)):
        a, _, b = edge
        adjacency.setdefault(a, []).append((b, edge))
        adjacency.setdefault(b, []).append((a, edge))
    nodes: list[str] = []
    edges: list[Edge] = []
    in_tree: set[str] = set()

    def add_node(node: str) -> None:
        if node not in in_tree:
            in_tree.add(node)
            nodes.append(node)

    for cited in cites:
        if cited in in_tree:
            continue
        if not in_tree:
            add_node(cited)
            continue
        # Breadth-first from the new cited node until it meets the tree.
        came_from: dict[str, tuple[str, Edge] | None] = {cited: None}
        queue = deque([cited])
        meet: str | None = None
        while queue and meet is None:
            here = queue.popleft()
            for there, edge in adjacency.get(here, []):
                if there in came_from:
                    continue
                came_from[there] = (here, edge)
                if there in in_tree:
                    meet = there
                    break
                queue.append(there)
        if meet is None:
            add_node(cited)
            continue
        step: str = meet
        chain: list[tuple[str, Edge]] = []
        while came_from[step] is not None:
            prev, edge = came_from[step]  # type: ignore[misc]
            chain.append((prev, edge))
            step = prev
        # chain runs from the node next to the tree out to the new cited node: path order.
        for node, edge in chain:
            add_node(node)
            if edge not in edges:
                edges.append(edge)
    return nodes, edges


def new_answer_id() -> str:
    return secrets.token_hex(8)


def save(folder: Path, record: AnswerRecord) -> Path:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"{record.answer_id}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record.model_dump(mode="json"), indent=2), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)
    return path


def load(folder: Path, answer_id: str) -> AnswerRecord | None:
    if (
        not isinstance(answer_id, str)
        or len(answer_id) != 16
        or any(c not in "0123456789abcdef" for c in answer_id)
    ):
        return None
    path = folder / f"{answer_id}.json"
    if not path.is_file():
        return None
    return AnswerRecord.model_validate_json(path.read_text(encoding="utf-8"))


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()
