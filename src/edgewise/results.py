"""What the walker returns: views of nodes and links, and one result model per tool.

These are the library's return values. An agent never sees them as data: ``render.render`` turns each
into the text an MCP client or the bench reads, and the walker charges a question's budget with the
length of that text. Library callers (tests, the bench's scorer, the explorer export) read the models.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .scope import Direction

Way = Literal["out", "in", "both"]  # which ways a relationship type may be walked under a grant


class NodeView(BaseModel):
    id: str
    label: str
    title: str  # the visible title properties other than the key, whole (query.node_title)
    # The other visible properties, in schema order (query.node_fields); empty on a title-only view.
    fields: dict[str, Any] = Field(default_factory=dict)


class EdgeView(BaseModel):
    """A link seen from the node it was reached from: ``out`` leaves that node, ``in`` points into it."""

    type: str
    direction: Direction
    node: NodeView
    score: float | None = None  # the goal score, kept for library callers; agents see only the order


class PathView(BaseModel):
    nodes: list[NodeView]
    edges: list[tuple[str, str, str]]  # (from_id, type, to_id), in the relationship's own direction


class Budget(BaseModel):
    hops_left: int
    items_left: int
    chars_left: int


class Spent(BaseModel):
    """What one call, or a whole question, charged: nodes shown, characters of their lines, hops."""

    nodes: int = 0
    chars: int = 0
    hops: int = 0


class Opening(BaseModel):
    """What the first result of a question adds: the whole budget, and what the region holds."""

    hops: int
    nodes: int
    chars: int
    region: int
    labels: list[str]
    links: list[tuple[str, Way]]


class Result(BaseModel):
    session_id: str
    budget: Budget
    spent: Spent = Field(default_factory=Spent)
    budget_exhausted: bool = False
    message: str | None = None
    opening: Opening | None = None


class FindResult(Result):
    nodes: list[NodeView]
    neighbors: list[EdgeView] = Field(default_factory=list)  # with a goal: the top node's best links for it


class WalkResult(Result):
    node_id: str
    goal: bool  # ranked for a goal, with fields; or every link, titles only
    links: int | None  # how many allowed links the node has; None when no hop was left to look
    edges: list[EdgeView]
    more: int = 0  # allowed links not shown because of the per-call limit or k


class PathResult(Result):
    path: PathView | None


class AnswerResult(Result):
    answer_id: str
    cites: list[str]
    path: PathView  # the walked links that join the cited nodes
    calls: int  # the calls of the question that returned a result, this one included
    total: Spent  # what the whole question charged


class BriefResult(Result):
    """A one-call brief: the evidence lines an agent reads, and the nodes and links they show."""

    text: str
    shape: str  # "typed", "reach", "linked", "weak", "join", "count" or "none"
    nodes: list[NodeView] = Field(default_factory=list)  # every item the text names, in order
    edges: list[tuple[str, str, str]] = Field(default_factory=list)  # (from_id, type, to_id), as stored


class WhyResult(BaseModel):
    answer_id: str
    session_id: str
    text: str
    cites: list[str]
    path: PathView
    message: str | None = None


# What a tool call returns: one of these, rendered by ``render.render``.
AnyResult = FindResult | WalkResult | PathResult | AnswerResult | WhyResult | BriefResult


__all__ = [
    "AnswerResult",
    "AnyResult",
    "BriefResult",
    "Budget",
    "EdgeView",
    "FindResult",
    "NodeView",
    "Opening",
    "PathResult",
    "PathView",
    "Result",
    "Spent",
    "WalkResult",
    "Way",
    "WhyResult",
]
