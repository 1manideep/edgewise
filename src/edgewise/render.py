"""Results as text, one line per node: what an agent reads (protocol v2, spec section 10.3).

The MCP server and the bench both send ``render(result)``, so a model reads the same text either way.
The walker charges a question's character budget with the length of exactly the node lines drawn here
(``node_line``, ``link_line``, ``path_lines``), so the budget counts what the agent reads. Headers,
the line that opens a walk, and notes are not charged.

    result    = header { NL line } [ NL note ] [ NL left ]
    node-line = ID [ " | " TITLE ] { " | " FIELD ": " VALUE }
    link-line = "  " ( "-" TYPE "->" | "<-" TYPE "-" ) " " node-line

Ids are written as they are, so an agent can copy them back. In titles and values every run of white
space becomes one space and ``|`` becomes ``\\|``, so a value can never pass for a field of its own.
Characters that would not show on a screen (zero-width, bidi controls, the tag block: ``visible.py``)
are dropped from titles, values and answer text, and escaped in ids, so nothing reaches an agent that a
person reading the same text could not see.
"""

from __future__ import annotations

from .results import (
    AnswerResult,
    AnyResult,
    BriefResult,
    EdgeView,
    FindResult,
    NodeView,
    PathResult,
    PathView,
    Result,
    WalkResult,
    WhyResult,
)
from .scope import Direction
from .visible import escape_id, visible

TITLE_CHARS = 100
# Below these, a result ends with what is left of the budget, so an agent can plan its last calls.
LOW_HOPS = 1
LOW_NODES = 5
LOW_CHARS = 2000


def _clean(text: str) -> str:
    return " ".join(visible(text).split()).replace("|", "\\|")


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return _clean(str(value))


def count(n: int, word: str) -> str:
    """``1 hop``, ``2 hops``: every count an agent reads goes through here."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def node_line(view: NodeView, *, full: bool) -> str:
    """A node on one line. A full line adds the fields and keeps the title whole; a title-only line
    cuts the title at 100 characters."""
    title = " ".join(visible(view.title).split())
    if not full and len(title) > TITLE_CHARS:
        title = title[: TITLE_CHARS - 3].rstrip() + "..."
    parts = [escape_id(view.id)]
    if title:
        parts.append(title.replace("|", "\\|"))
    if full:
        parts += [f"{name}: {_value(value)}" for name, value in view.fields.items()]
    return " | ".join(parts)


def arrow(type_: str, direction: Direction) -> str:
    """``-TYPE->`` for a link that leaves the node above, ``<-TYPE-`` for one that points into it."""
    return f"-{type_}->" if direction == "out" else f"<-{type_}-"


def link_line(edge: EdgeView, *, full: bool) -> str:
    return f"  {arrow(edge.type, edge.direction)} {node_line(edge.node, full=full)}"


def path_lines(path: PathView) -> list[str]:
    """A chain of title-only lines, first node first; each arrow reads from the line above it."""
    lines = [node_line(path.nodes[0], full=False)]
    for i, (start, type_, _) in enumerate(path.edges):
        direction: Direction = "out" if start == path.nodes[i].id else "in"
        lines.append(f"  {arrow(type_, direction)} {node_line(path.nodes[i + 1], full=False)}")
    return lines


def walk_head(result: WalkResult) -> str:
    """The line that opens a walk: the node and how many allowed links it has."""
    node = escape_id(result.node_id)
    if not result.links:
        return f"{node}, no links."
    return f"{node}, {count(result.links, 'link')}{', best first' if result.goal else ''}:"


def lines(result: FindResult | WalkResult | PathResult) -> list[str]:
    """The node lines of a result: exactly what the walker charged for, in order."""
    if isinstance(result, FindResult):
        out: list[str] = []
        for i, node in enumerate(result.nodes):
            out.append(node_line(node, full=True))
            if i == 0:
                out += [link_line(e, full=True) for e in result.neighbors]
        return out
    if isinstance(result, WalkResult):
        return [link_line(e, full=result.goal) for e in result.edges]
    return path_lines(result.path) if result.path is not None else []


def _header(result: Result) -> str:
    head = f"session {result.session_id}"
    o = result.opening
    if o is None:
        return head
    links = "links " + ", ".join(f"{type_} {way}" for type_, way in o.links) if o.links else "no links"
    return (
        f"{head}. Budget: {count(o.hops, 'hop')}, {count(o.nodes, 'node')}, {count(o.chars, 'character')}. "
        f"Region: {count(o.region, 'node')}; {', '.join(o.labels)}; {links}."
    )


def _left(result: Result) -> list[str]:
    b = result.budget
    if b.hops_left > LOW_HOPS and b.items_left > LOW_NODES and b.chars_left >= LOW_CHARS:
        return []
    return [
        f"Left: {count(b.hops_left, 'hop')}, {count(b.items_left, 'node')}, "
        f"{count(b.chars_left, 'character')}."
    ]


def _rests(cites: list[str]) -> str:
    return ", ".join(escape_id(c) for c in cites) if cites else "nothing Edgewise returned"


def _answer(result: AnswerResult) -> str:
    t = result.total
    rests = _rests(result.cites)
    return (
        f"session {result.session_id} ended: {count(result.calls, 'call')}, {count(t.nodes, 'node')}, "
        f"{count(t.hops, 'hop')}. Answer {result.answer_id} rests on {rests}."
    )


def _why(result: WhyResult) -> list[str]:
    rests = _rests(result.cites)
    out = [f"answer {result.answer_id}, from session {result.session_id}, rests on {rests}."]
    out.append(" ".join(visible(result.text).split()))
    out += [node_line(n, full=False) for n in result.path.nodes]
    out += [f"{escape_id(a)} -{type_}-> {escape_id(b)}" for a, type_, b in result.path.edges]
    if result.message:
        out.append(result.message)
    return out


def render(result: AnyResult) -> str:
    """The text an agent reads for a result."""
    if isinstance(result, WhyResult):
        return "\n".join(_why(result))
    if isinstance(result, AnswerResult):
        return _answer(result)
    if isinstance(result, BriefResult):
        return result.text  # no header, no budget line: the brief is the whole reply
    out = [_header(result)]
    if isinstance(result, WalkResult) and result.links is not None:
        out.append(walk_head(result))
    out += lines(result)
    if result.message:
        out.append(result.message)
    out += _left(result)
    return "\n".join(out)


__all__ = ["arrow", "count", "lines", "link_line", "node_line", "path_lines", "render", "walk_head"]
