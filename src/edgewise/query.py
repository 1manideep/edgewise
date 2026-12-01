"""Cypher templates for everything an agent can cause, and the projection of their results.

Agents never send Cypher. Every statement here is a fixed template. The only identifiers written into
the text are labels, relationship types and property names, and each one is inserted only after an
exact match against the compiled scope (which was itself checked against the schema). Agent input
travels as parameters: ``$q`` (keyword terms, sanitized first), ``$v`` (a vector), ``$id``, ``$ids``.
Allowed labels and types are also passed as parameters and checked again in ``WHERE`` clauses.

Verified against relate-db 1.5.0 (see ``spike/search_check.py`` and ``docs/DESIGN.md`` section 5).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time
from typing import Any

from .schema import IDENT, fulltext_index, vector_index, vector_property
from .scope import CompiledScope

MAX_TERMS = 32
MAX_TERM_CHARS = 64
_WORD = re.compile(r"\w+")
# Scripts written without spaces: Relate's tokenizer makes one term per character (Han, Hiragana) or
# per run (Katakana). A quoted run of several such characters reads as several terms, which is a
# syntax error, so these are split into single characters before quoting.
_UNSPACED = re.compile(r"[぀-ゟ㐀-䶿一-鿿豈-﫿\U00020000-\U0003134f]")


class QueryError(ValueError):
    """A template was asked for something outside the scope. Never caused by agent text alone."""


def _ident(name: str, allowed: Iterable[str], kind: str) -> str:
    if name not in set(allowed) or not IDENT.fullmatch(name):
        raise QueryError(f"{kind} {name!r} is not allowed here")
    return name


# Keyword text --------------------------------------------------------------------------------------


def keyword_terms(text: str) -> list[str]:
    """Plain words from agent text, lowercased, deduplicated, at most ``MAX_TERMS``.

    Every operator, bracket, quote, colon (field restriction), wildcard and backslash is dropped, so
    the query that reaches the full-text index is a plain OR of literal words.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for word in _WORD.findall(unicodedata.normalize("NFKC", text).lower()):
        pieces = _split_unspaced(word.strip("_"))
        for piece in pieces:
            piece = piece[:MAX_TERM_CHARS]
            if piece and piece not in seen:
                seen.add(piece)
                terms.append(piece)
                if len(terms) == MAX_TERMS:
                    return terms
    return terms


def _split_unspaced(word: str) -> list[str]:
    if not _UNSPACED.search(word):
        return [word]
    out: list[str] = []
    buf = ""
    for ch in word:
        if _UNSPACED.match(ch):
            if buf:
                out.append(buf)
                buf = ""
            out.append(ch)
        else:
            buf += ch
    if buf:
        out.append(buf)
    return out


def keyword_query(terms: Iterable[str]) -> str:
    """Quote each term so it is literal (``"and"`` is the word, not the operator)."""
    return " ".join(f'"{t}"' for t in terms)


# Templates -----------------------------------------------------------------------------------------


def fulltext_search(scope: CompiledScope, label: str, prop: str) -> str:
    """Keyword search over one visible property of one visible label. Params: ``$q``, ``$k``."""
    label = _ident(label, scope.labels, "label")
    prop = _ident(prop, scope.search_props(label), "property")
    return (
        f"MATCH (n:{label}) SEARCH n IN (FULLTEXT INDEX {fulltext_index(label, prop)} FOR $q LIMIT $k) "
        f"SCORE AS score RETURN n._id AS id, score"
    )


def vector_search(scope: CompiledScope, label: str, prop: str | None) -> str:
    """Nearest neighbours of ``$v`` in one vector index the scope allows. Params: ``$v``, ``$k``.

    Relate reports cosine similarity as ``(1 + cos) / 2``, so scores are in [0, 1].
    """
    label = _ident(label, scope.labels, "label")
    if prop not in scope.vector_sources(label):
        raise QueryError(f"vector index {vector_index(label, prop)} is not allowed here")
    return (
        f"MATCH (n:{label}) SEARCH n IN (VECTOR INDEX {vector_index(label, prop)} FOR $v LIMIT $k) "
        f"SCORE AS score RETURN n._id AS id, score"
    )


def fetch_props(scope: CompiledScope, label: str, props: Iterable[str]) -> str:
    """Selected visible properties of nodes by id. Params: ``$ids``."""
    label = _ident(label, scope.labels, "label")
    names = [_ident(p, scope.visible_props(label), "property") for p in props]
    projection = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
    return f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id, {projection} AS props"


def neighbor_edges(scope: CompiledScope, label: str) -> str:
    """Edges at one node that the scope allows, in the directions it allows.

    Params: ``$id``, ``$out_types``, ``$in_types``, ``$labels``.
    """
    label = _ident(label, scope.labels, "label")
    return (
        f"MATCH (a:{label} {{_id: $id}})-[r]-(b) "
        f"WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types)) "
        f"AND any(l IN labels(b) WHERE l IN $labels) "
        f"RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels"
    )


def goal_scores(scope: CompiledScope, label: str, prop: str | None, dimensions: int) -> str:
    """How well each of some nodes matches a goal vector, by one vector the scope allows.

    Params: ``$ids``, ``$g``. Like ``SEARCH``, ``vector.similarity.cosine`` returns ``(1 + cos) / 2``.
    """
    label = _ident(label, scope.labels, "label")
    if prop not in scope.vector_sources(label):
        raise QueryError(f"vector {vector_index(label, prop)} is not allowed here")
    if isinstance(dimensions, bool) or not isinstance(dimensions, int) or not 0 < dimensions <= 4096:
        raise QueryError("dimensions must be a positive whole number")
    vec = vector_property(prop)
    return (
        f"MATCH (n:{label}) WHERE n._id IN $ids AND n.{vec} IS NOT NULL "
        f"RETURN n._id AS id, vector.similarity.cosine(n.{vec}, vector($g, {dimensions}, FLOAT32)) AS score"
    )


def shortest_paths(scope: CompiledScope, from_label: str, to_label: str, max_hops: int) -> str:
    """Every shortest path between two nodes that uses only allowed types, in allowed directions,
    through allowed labels. Params: ``$a``, ``$b``, ``$out_types``, ``$in_types``, ``$labels``.

    Each step of the quantified pattern checks its own direction against the node it leaves from
    (``x``), so a type allowed only "out" is never walked backwards. The hop bound must be a literal in
    Relate's grammar, so it is a checked whole number.
    """
    a = _ident(from_label, scope.labels, "label")
    b = _ident(to_label, scope.labels, "label")
    if isinstance(max_hops, bool) or not isinstance(max_hops, int) or not 1 <= max_hops <= 64:
        raise QueryError("max_hops must be a whole number from 1 to 64")
    return (
        f"MATCH p = ALL SHORTEST (a:{a} {{_id: $a}}) "
        f"((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) "
        f"OR (endNode(r) = x AND type(r) IN $in_types)) "
        f"AND any(l IN labels(y) WHERE l IN $labels)){{1,{max_hops}}} "
        f"(b:{b} {{_id: $b}}) "
        f"RETURN [n IN nodes(p) | n._id] AS nodes, "
        f"[r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges "
        f"LIMIT 256"
    )


def edge_exists(scope: CompiledScope, rel: str, from_label: str, to_label: str) -> str:
    """Whether one relationship still exists between two nodes. Params: ``$a``, ``$b``."""
    rel = _ident(rel, scope.all_types, "relationship type")
    a = _ident(from_label, scope.labels, "label")
    b = _ident(to_label, scope.labels, "label")
    return f"MATCH (a:{a} {{_id: $a}})-[r:{rel}]->(b:{b} {{_id: $b}}) RETURN count(r) AS n"


# Projection ----------------------------------------------------------------------------------------


def jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, date | time):
        return value.isoformat()
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    raise TypeError(f"cannot return a value of type {type(value).__name__}")


def project(scope: CompiledScope, label: str, props: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only the properties the scope shows for ``label``, in schema order, as JSON values."""
    return {
        name: jsonable(props[name])
        for name in scope.visible_props(label)
        if name in props and props[name] is not None and not name.startswith("_")
    }


def title_line(scope: CompiledScope, label: str, props: Mapping[str, Any], fallback: str) -> str:
    """The short line an agent sees for a node: its visible title properties, first line, 100 chars."""
    parts = [str(jsonable(props[p])) for p in scope.title_props(label) if props.get(p) not in (None, "")]
    line = " ".join(" ".join(parts).split())
    if len(line) > 100:
        line = line[:97].rstrip() + "..."
    return line or fallback


__all__ = [
    "MAX_TERMS",
    "QueryError",
    "edge_exists",
    "fetch_props",
    "fulltext_search",
    "goal_scores",
    "jsonable",
    "keyword_query",
    "keyword_terms",
    "neighbor_edges",
    "project",
    "shortest_paths",
    "title_line",
    "vector_search",
]
