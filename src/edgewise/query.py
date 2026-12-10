"""Cypher templates for everything an agent can cause, and the projection of their results.

Agents never send Cypher. Every statement here is a fixed template. The only identifiers written into
the text are labels, relationship types and property names, and each one is inserted only after an
exact match against the compiled scope (which was itself checked against the schema). Agent input
travels as parameters: ``$q`` (keyword terms, sanitized first), ``$v`` (a vector), ``$id``, ``$ids``.
Allowed labels and types are also passed as parameters and checked again in ``WHERE`` clauses, or,
in a path search level, written into its patterns and label tests after the same exact match.

Every template that reads the store reads nodes only through the grant's region, ``$rid``: each node
it matches must be the end of a ``SEES`` link from that region node. This is the first of two
independent checks; the walker checks every returned id against the region's members again in Python.
The join is written by three small functions (``member``, ``region_match``, ``in_region``) so the forms
stay the ones that were timed, and so a test can build every template without the join to prove the
second check holds alone.

The search templates never run on the store. They run on the region index (``region_index.py``), which
holds the region's members only, copied through the join (``region_rows``) and the second check. A score
depends on more than the node it scores (how rare each word is, how long documents run on average, which
nodes fill a window before a filter), and there every one of those counts members only.

First verified against relate-db 1.5.0 (see ``docs/spike/search_check.py``, ``docs/spike/region_check.py``
and ``docs/specs/regions-and-protocol-v2.md`` sections 7 and 13). They run on relate-db 1.6.0, the version
``pyproject.toml`` pins; ``docs/relate.md`` (section "Edgewise on Relate 1.6.0") has every check of the move.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from . import phrase_gate
from .schema import IDENT, fulltext_index, vector_index, vector_property
from .scope import CompiledScope, Direction

REGION_LABEL = "EwRegion"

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


def keyword_query(terms: Iterable[str], analyzer: str = "english", limit: object = None) -> str:
    """Quote each term so it is literal (``"and"`` is the word, not the operator).

    Every full-text query Edgewise sends is built here, so this is where the phrase gate stands
    (``phrase_gate``): a term that ``analyzer`` (the store's, ``english`` unless the caller knows another)
    reads as several tokens raises ``relate.ProgrammingError`` with Relate 1.5.0's message, as 1.5.0 did,
    where Relate 1.6.0 would search it as a phrase. A caller that knows the search's ``limit`` passes it:
    at limit 0, Relate 1.5.0 returned no rows and refused no such word, and both versions return no rows
    (``scripts/check_phrase_gate.py``), so the gate stands aside. A query Relate's parser refuses is
    returned as it is, for Relate to refuse."""
    words = list(terms)
    if not (type(limit) is int and limit == 0):
        phrase_gate.refuse(words, analyzer)
    return " ".join(f'"{t}"' for t in words)


# The region join -----------------------------------------------------------------------------------


def member(var: str, label: str) -> str:
    """A pattern for the region's members of one label, the join first, so a statement starts from
    members only. ``region_rows`` copies them into the region index with it."""
    return f"(:{REGION_LABEL} {{id: $rid}})-[:SEES]->({var}:{label})"


def region_match() -> str:
    """Binds ``g``, the grant's region node, for the ``in_region`` checks that follow."""
    return f"MATCH (g:{REGION_LABEL} {{id: $rid}}) "


def in_region(var: str) -> str:
    """True when ``var`` is a member. Written after an index lookup of ``var`` by ``_id``, which is ten
    times faster than expanding ``SEES`` from the region node first (0.12 ms against 1.18 ms at 100k)."""
    return f"(g)-[:SEES]->({var})"


# Search, on the region index ------------------------------------------------------------------------
#
# ``region_rows`` reads the store, through the region, to fill the region index. Every other template in
# this section runs on the region index only, so none carries the join: each node it can reach is a
# member, and so is each node that a word count, an average length, a window or a tie-break counts.


def region_rows(scope: CompiledScope, label: str) -> str:
    """What the region index keeps of one label: each member's id, with the search properties the scope
    shows and the vectors it allows, and nothing else. Params: ``$rid``. Rows: ``id``, ``props``."""
    label = _ident(label, scope.labels, "label")
    names = [*scope.search_props(label), *(vector_property(s) for s in scope.vector_sources(label))]
    projection = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
    return f"MATCH {member('n', label)} RETURN n._id AS id, {projection} AS props"


def fulltext_search(scope: CompiledScope, label: str, prop: str) -> str:
    """Keyword search over one visible property of one visible label, on the region index. Params:
    ``$q``, ``$k``."""
    label = _ident(label, scope.labels, "label")
    return (
        f"MATCH (n:{label}) SEARCH n IN ({_keyword_source(scope, label, prop)}) "
        f"SCORE AS score RETURN n._id AS id, score"
    )


def vector_search(scope: CompiledScope, label: str, prop: str | None) -> str:
    """Nearest neighbours of ``$v`` in one vector index the scope allows, on the region index.

    Params: ``$v``, ``$k``. Every vector index turns quantization off (``store.vector_index_ddl``), so
    Relate scores every vector of the index exactly, and reports cosine similarity as ``(1 + cos) / 2``,
    in [0, 1].
    """
    label = _ident(label, scope.labels, "label")
    return (
        f"MATCH (n:{label}) SEARCH n IN ({_meaning_source(scope, label, prop)}) "
        f"SCORE AS score RETURN n._id AS id, score"
    )


MEANING, KEYWORD = 0, 1


def _meaning_source(scope: CompiledScope, label: str, prop: str | None) -> str:
    label = _ident(label, scope.labels, "label")
    if prop not in scope.vector_sources(label):
        raise QueryError(f"vector index {vector_index(label, prop)} is not allowed here")
    return f"VECTOR INDEX {vector_index(label, prop)} FOR $v LIMIT $k"


def _keyword_source(scope: CompiledScope, label: str, prop: str) -> str:
    label = _ident(label, scope.labels, "label")
    prop = _ident(prop, scope.search_props(label), "property")
    return f"FULLTEXT INDEX {fulltext_index(label, prop)} FOR $q LIMIT $k"


def hybrid_search(
    scope: CompiledScope,
    meaning: Sequence[tuple[str, str | None]],
    keyword: Sequence[tuple[str, str]],
) -> str:
    """Keyword and meaning search on the region index, fused by reciprocal rank in one plain Cypher
    statement.

    ``meaning`` and ``keyword`` name the sources as (label, property) pairs; each is one index on a
    property the scope shows (a meaning pair's property is ``None`` for the index over every embed
    property, allowed only when all of them are visible). Each source returns up to ``$k`` members.
    Within a kind, a node keeps its best score over the kind's sources; each kind is ranked by that
    score, ties by id; rank ``i`` (from 0) adds ``1 / ($c + i + 1)``. That is the walker's Python fusion
    step for step, and the scores agree to the last digit: a node gets at most one term per kind, and
    the sum of two floats does not depend on their order. Params: ``$v``, ``$q``, ``$k``, ``$c``. Rows:
    ``id``, ``score``, best first, ties by id.
    """
    arms = [
        f"MATCH (n:{label}) SEARCH n IN ({_meaning_source(scope, label, prop)}) "
        f"SCORE AS s RETURN {MEANING} AS kind, n._id AS id, s"
        for label, prop in meaning
    ] + [
        f"MATCH (n:{label}) SEARCH n IN ({_keyword_source(scope, label, prop)}) "
        f"SCORE AS s RETURN {KEYWORD} AS kind, n._id AS id, s"
        for label, prop in keyword
    ]
    if not arms:
        raise QueryError("hybrid search needs at least one source")
    return (
        f"CALL {{ {' UNION ALL '.join(arms)} }} "
        "WITH kind, id, max(s) AS best ORDER BY kind, best DESC, id "
        "WITH kind, collect(id) AS ids UNWIND range(0, size(ids) - 1) AS i "
        "WITH ids[i] AS id, 1.0 / ($c + i + 1) AS part "
        "WITH id, sum(part) AS score RETURN id, score ORDER BY score DESC, id"
    )


# Templates on the store ----------------------------------------------------------------------------


def exact_keys(scope: CompiledScope, label: str) -> str:
    """Members of one label whose key is one of some words. Params: ``$rid``, ``$words``.

    A scope always shows a label's key (``compile_scope`` refuses one that hides it), so matching on
    the key reads nothing hidden.
    """
    label = _ident(label, scope.labels, "label")
    key = _ident(scope.schema.label(label).key, scope.visible_props(label), "property")
    return (
        f"{region_match()}MATCH (n:{label}) WHERE n.{key} IN $words AND {in_region('n')} "
        f"RETURN n._id AS id, n.{key} AS key"
    )


def region_links() -> str:
    """Every stored link between two members whose type is one of ``$types``, in one scan: each member's
    outgoing links, kept when the far end is a member too. What the walker loads its region graph from
    (``Edgewise.region_links``). Params: ``$rid``, ``$types``. Rows: ``a``, ``type``, ``b``."""
    return (
        f"{region_match()}MATCH (g)-[:SEES]->(a)-[r]->(b) WHERE type(r) IN $types AND {in_region('b')} "
        f"RETURN a._id AS a, type(r) AS type, b._id AS b"
    )


def fetch_props(scope: CompiledScope, label: str, props: Iterable[str]) -> str:
    """Selected visible properties of members by id. Params: ``$rid``, ``$ids``."""
    label = _ident(label, scope.labels, "label")
    names = [_ident(p, scope.visible_props(label), "property") for p in props]
    projection = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
    return (
        f"{region_match()}MATCH (n:{label}) WHERE n._id IN $ids AND {in_region('n')} "
        f"RETURN n._id AS id, {projection} AS props"
    )


def neighbor_edges(scope: CompiledScope, label: str) -> str:
    """Edges at one member that the scope allows, in the directions it allows, to other members.

    Params: ``$rid``, ``$id``, ``$out_types``, ``$in_types``, ``$labels``.
    """
    label = _ident(label, scope.labels, "label")
    return (
        f"{region_match()}MATCH (a:{label} {{_id: $id}}) WHERE {in_region('a')} "
        f"MATCH (a)-[r]-(b) "
        f"WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types)) "
        f"AND any(l IN labels(b) WHERE l IN $labels) AND {in_region('b')} "
        f"RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels"
    )


def goal_scores(scope: CompiledScope, label: str, prop: str | None, dimensions: int) -> str:
    """How well each of some members matches a goal vector, by one vector the scope allows.

    Params: ``$rid``, ``$ids``, ``$g``. Like ``SEARCH``, ``vector.similarity.cosine`` returns
    ``(1 + cos) / 2``.
    """
    label = _ident(label, scope.labels, "label")
    if prop not in scope.vector_sources(label):
        raise QueryError(f"vector {vector_index(label, prop)} is not allowed here")
    if isinstance(dimensions, bool) or not isinstance(dimensions, int) or not 0 < dimensions <= 4096:
        raise QueryError("dimensions must be a positive whole number")
    vec = vector_property(prop)
    return (
        f"{region_match()}MATCH (n:{label}) WHERE n._id IN $ids AND {in_region('n')} "
        f"AND n.{vec} IS NOT NULL "
        f"RETURN n._id AS id, vector.similarity.cosine(n.{vec}, vector($g, {dimensions}, FLOAT32)) AS score"
    )


def shortest_level(
    frontier: Sequence[str] | None,
    out_types: Sequence[str],
    in_types: Sequence[str],
    labels: Sequence[str] | None,
    *,
    back: bool,
    region: bool,
    first: bool,
    ids: bool = False,
) -> str:
    """One level of a breadth first search (``shortest.py``): every link at the frontier nodes ``h``
    whose type is in ``out_types`` and leaves h, or is in ``in_types`` and arrives at h, to a node ``n``.
    ``frontier`` names the frontier's labels, so each node is looked up by its label's ``_id`` index.
    Params: ``$f0``, ``$f1``, ... (the frontier's ids, one list per label), and ``$rid`` with ``region``.
    Each row is ``h``, the link's type ``t``, ``n``, and ``out``: true when the link leaves h.

    With ``ids`` each row also carries ``i``, the store's own id of n, and with ``frontier`` None the
    frontier is ``$f``, a list of those ids, in one lookup for every label. Looking a node up by the
    store's own id costs a third of a lookup by the ``_id`` index, so a search that found its frontier
    on one level looks it up that way on the next. Those ids hold only while the store stays open.

    One branch per label and direction, joined by ``UNION ALL``, each a directed pattern of its types
    only: the store walks just the links a step may take, and no row tests a direction or a type. A
    single undirected pattern that tested both in ``WHERE`` was three to four times slower.

    With ``labels``, the node a step lands on has one of them: ``n`` when the search grows from the
    start, and ``h`` when it grows back from the target (``back``), as each link is then walked from n
    to h. With ``region``, n is a member of the region, and on the ``first`` level so is h, the end the
    search starts from. A test on h runs once per frontier node, where it is looked up.
    """
    if (frontier is not None and not frontier) or not (out_types or in_types):
        raise QueryError("a search level needs a frontier and a relationship type")
    for name in (*(frontier or ()), *out_types, *in_types, *(labels or ())):
        if not IDENT.fullmatch(name):
            raise QueryError(f"{name!r} is not a label or relationship type")
    at_h: list[str] = []
    at_n: list[str] = []
    if labels is not None:
        var = "h" if back else "n"
        (at_h if back else at_n).append(f"({' OR '.join(f'{var}:{label}' for label in labels) or 'false'})")
    if region:
        at_n.append(in_region("n"))
        if first:
            at_h.append(in_region("h"))
    n_where = f" WHERE {' AND '.join(at_n)}" if at_n else ""
    if frontier is None:
        heads = [(f"MATCH (h) WHERE {' AND '.join(['id(h) IN $f', *at_h])}", "h._id")]
    else:
        h_where = f" WHERE {' AND '.join(at_h)}" if at_h else ""
        heads = [
            (f"UNWIND $f{i} AS id MATCH (h:{label} {{_id: id}}){h_where}", "id")
            for i, label in enumerate(frontier)
        ]
    own = ", id(n) AS i" if ids else ""
    branches = [
        f"{region_match() if region else ''}{head} "
        f"MATCH (h){left}[r:{'|'.join(types)}]{right}(n){n_where} "
        f"RETURN {h} AS h, type(r) AS t, n._id AS n{own}, {out} AS out"
        for head, h in heads
        for types, left, right, out in ((out_types, "-", "->", "true"), (in_types, "<-", "-", "false"))
        if types
    ]
    return " UNION ALL ".join(branches)


def path_level(
    scope: CompiledScope,
    frontier: Sequence[str],
    out_types: Sequence[str],
    in_types: Sequence[str],
    labels: Sequence[str],
    *,
    back: bool,
    first: bool,
) -> str:
    """One level of the walker's ``path`` search: ``shortest_level`` through the region, every step
    landing on a member of ``labels``. Params as there, with ``$rid``.

    Each step follows its type only in a direction the scope allows from the node it leaves, so a type
    allowed only "out" is never walked backwards, and lands on a member, so no path passes outside the
    region even for one step.
    """
    frontier = [_ident(label, scope.labels, "label") for label in frontier]
    out_types = [_ident(rel, scope.all_types, "relationship type") for rel in out_types]
    in_types = [_ident(rel, scope.all_types, "relationship type") for rel in in_types]
    labels = [_ident(label, scope.labels, "label") for label in labels]
    return shortest_level(frontier, out_types, in_types, labels, back=back, region=True, first=first)


MAX_CHAIN_LINKS = 32  # the longest chain a ``chain`` statement may be written for


def chain(scope: CompiledScope, label: str, rel: str, back: bool, links: int) -> str:
    """Every trail (a path that takes no link twice) from one member along links of one type, walked one
    way, through members only, 1 to ``links`` links long: one bounded quantified path pattern
    (``brief_chain.chain_to_end``). ``back`` walks against the stored direction (``b -rel-> a`` for each
    step from ``a`` to ``b``). Params: ``$rid``, ``$id``, ``$limit``. Rows: ``chain``, the path's ids from
    the anchor on.

    Each step lands on a member (the join is written inside the pattern, so it holds at every step, not
    only at the end) with a label the scope shows that ``rel`` may reach, walked this way, from a label
    it shows. The scope must allow ``rel`` walked this way from ``label``; else ``QueryError``."""
    label = _ident(label, scope.labels, "label")
    rel = _ident(rel, scope.all_types, "relationship type")
    if isinstance(links, bool) or not isinstance(links, int) or not 1 <= links <= MAX_CHAIN_LINKS:
        raise QueryError(f"a chain is 1 to {MAX_CHAIN_LINKS} links long")
    way: Direction = "in" if back else "out"
    lands = sorted(b for b in scope.labels if any(scope.edge_ok(rel, way, a, b) for a in scope.labels))
    if not any(scope.edge_ok(rel, way, label, b) for b in lands):
        raise QueryError(f"{rel} is not walked {way} from {label} here")
    step = f"(a)<-[:{rel}]-(b)" if back else f"(a)-[:{rel}]->(b)"
    on = " OR ".join(f"b:{_ident(b, scope.labels, 'label')}" for b in lands)
    return (
        f"{region_match()}MATCH (s:{label} {{_id: $id}}) WHERE {in_region('s')} "
        f"MATCH p = (s) ({step} WHERE ({on}) AND {in_region('b')}){{1,{links}}} (e) "
        f"RETURN [n IN nodes(p) | n._id] AS chain LIMIT $limit"
    )


# The longest ``path_native`` search: Relate 1.6.0 refused an ``ALL SHORTEST`` bound of 998 on world v2
# (``TraversalDepthExceeded``) and took 500. A longer search runs level by level.
NATIVE_MAX_HOPS = 64
# The most store ids ``path_native`` tests ``$own`` against. Relate 1.6.0 indexes an ``IN`` list up to
# 65,536 elements and scans it linearly past that (``idlist.py``), and a membership test in a path pattern
# cannot be split in pieces: a region with more nodes a path may stand on runs level by level.
NATIVE_MAX_MEMBERS = 65_536


def path_members(scope: CompiledScope) -> str:
    """Every member of the region with the store's own id, read once per open for ``path_native``.
    Params: ``$rid``. Rows: ``id``; ``i``, the store's own id, which holds while the store stays open;
    and ``ok``, true when the member has a label of the scope, the test ``path_level`` makes of every
    node a step lands on, written the same way."""
    labels = sorted(_ident(label, scope.labels, "label") for label in scope.labels)
    test = " OR ".join(f"n:{label}" for label in labels) or "false"
    return f"MATCH (:{REGION_LABEL} {{id: $rid}})-[:SEES]->(n) RETURN n._id AS id, id(n) AS i, ({test}) AS ok"


def path_native(
    scope: CompiledScope, from_label: str, to_label: str, types: Sequence[str], bound: int
) -> str:
    """The walker's whole ``path`` search as one statement: Relate 1.6.0's ``ALL SHORTEST`` from ``$a``
    to ``$b`` in 1 to ``bound`` steps, each step a link of ``types`` walked either way whose two ends are
    both in ``$own``. Params: ``$rid``, ``$a``, ``$b``, ``$own`` (store ids, from ``path_members``) and
    ``$cap``, the most rows to return. Rows: ``nodes``, the path's node ids, and ``edges``, its links as
    ``[from id, type, to id]``; one row per shortest path, none when there is none within ``bound``.

    It is the level search (``path_level``) only when every type of ``types`` may be followed both ways:
    a relationship predicate on an undirected step does not know which way the step is walked, so a
    one-way type cannot be written here, and the walker runs the levels for it. The two ends are matched
    by their labels' ``_id`` index and joined to the region, as a level's frontier is. Every other node of
    a path is an end of one of its links, so it is in ``$own``: the walker passes the members a step may
    land on (a label of the scope, nothing it avoids) and the start, the region join read once per open.
    The ``WHERE`` sits inside a parenthesised group: on a quantified relationship, Relate 1.6.0 reads
    ``r`` as a list and refuses ``startNode(r)``.
    """
    a = _ident(from_label, scope.labels, "label")
    b = _ident(to_label, scope.labels, "label")
    names = [_ident(rel, scope.all_types, "relationship type") for rel in types]
    if not names:
        raise QueryError("a path search needs a relationship type")
    step = f"()-[r:{'|'.join(names)} WHERE id(startNode(r)) IN $own AND id(endNode(r)) IN $own]-()"
    return _all_shortest(
        f"{region_match()}MATCH (a:{a} {{_id: $a}}) WHERE {in_region('a')} "
        f"MATCH (b:{b} {{_id: $b}}) WHERE {in_region('b')} ",
        step,
        bound,
    )


def shortest_native(
    start_label: str,
    to_label: str,
    types: Sequence[str],
    labels: Sequence[str] | None,
    bound: int,
    *,
    avoid: bool,
) -> str:
    """The owner's shortest path search (``region._shortest``) as one statement: Relate 1.6.0's
    ``ALL SHORTEST`` from each start node of ``start_label`` to ``$b`` in 1 to ``bound`` steps, each step
    a link of ``types`` walked either way onto a node ``y`` of ``labels`` (any label when None) and, with
    ``avoid``, not in ``$avoid``. Params: ``$starts`` (node ids), ``$b``, ``$avoid`` with ``avoid``, and
    ``$cap``. Rows as ``path_native``'s: one per shortest path from each start node, so a start farther
    away adds longer paths, which the pick drops.

    It is the level search (``shortest_level`` with no region) when the search may follow every type
    of ``types`` both ways. The step names the node it lands on, ``y``, and tests it in its own pattern,
    as a level tests the node it reaches; the start node is tested by nothing but its ``_id``, as the
    levels' first frontier is. A shortest path never passes through another start node: the part after
    it would be a shorter path. The tests sit in the node pattern, where Relate 1.6.0 applies them as it
    expands: the same tests in a ``WHERE`` on the group took 66 ms a search where these take 4 on world
    v2's crew region. Every label and type must be an identifier, as ``shortest_level`` checks, and
    ``labels`` must name one at least.
    """
    for name in (*types, *(labels or ()), start_label, to_label):
        if not IDENT.fullmatch(name):
            raise QueryError(f"{name!r} is not a label or relationship type")
    if not types:
        raise QueryError("a path search needs a relationship type")
    if labels is not None and not labels:
        raise QueryError("a path search that names its labels needs one at least")
    land = f"y:{'|'.join(labels)}" if labels is not None else "y"
    if avoid:
        land += " WHERE NOT y._id IN $avoid"
    return _all_shortest(
        f"UNWIND $starts AS s MATCH (a:{start_label} {{_id: s}}) MATCH (b:{to_label} {{_id: $b}}) ",
        f"()-[r:{'|'.join(types)}]-({land})",
        bound,
    )


def _all_shortest(head: str, step: str, bound: int) -> str:
    """``head``, which matches the ends ``a`` and ``b``, then every shortest path from a to b of 1 to
    ``bound`` repeats of ``step``, as node ids and links, at most ``$cap`` rows."""
    if isinstance(bound, bool) or not isinstance(bound, int) or not 1 <= bound <= NATIVE_MAX_HOPS:
        raise QueryError(f"bound must be a whole number from 1 to {NATIVE_MAX_HOPS}")
    return (
        f"{head}MATCH p = ALL SHORTEST (a) ({step}){{1,{bound}}} (b) "
        "RETURN [n IN nodes(p) | n._id] AS nodes, "
        "[r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges LIMIT $cap"
    )


def edge_exists(scope: CompiledScope, rel: str, from_label: str, to_label: str) -> str:
    """Whether one relationship still exists between two members. Params: ``$rid``, ``$a``, ``$b``."""
    rel = _ident(rel, scope.all_types, "relationship type")
    a = _ident(from_label, scope.labels, "label")
    b = _ident(to_label, scope.labels, "label")
    return (
        f"{region_match()}MATCH (a:{a} {{_id: $a}}) WHERE {in_region('a')} "
        f"MATCH (a)-[r:{rel}]->(b:{b} {{_id: $b}}) WHERE {in_region('b')} RETURN count(r) AS n"
    )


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


def node_title(scope: CompiledScope, label: str, props: Mapping[str, Any]) -> str:
    """A node's title in protocol v2: its visible title properties other than the key, on one line.

    The key is left out because the node id already carries it. The title is whole here; a line that
    shows titles only cuts it (``render.node_line``), a line with fields keeps it whole, because for some
    labels (a decision's text) the title is the content."""
    key = scope.schema.label(label).key
    parts = [
        str(jsonable(props[p]))
        for p in scope.title_props(label)
        if p != key and props.get(p) not in (None, "")
    ]
    return " ".join(" ".join(parts).split())


def node_fields(scope: CompiledScope, label: str, props: Mapping[str, Any]) -> dict[str, Any]:
    """The visible properties a full line shows after the title, in schema order: everything the scope
    shows except the key and the title properties, which the id and the title already carry."""
    spec = scope.schema.label(label)
    shown = {spec.key, *spec.title}
    return {
        name: value
        for name, value in project(scope, label, props).items()
        if name not in shown and value != ""
    }


def title_line(scope: CompiledScope, label: str, props: Mapping[str, Any], fallback: str) -> str:
    """A node's title properties, key included, on one line of at most 100 characters. Arm A of the
    bench lists search hits this way, and the owner's status page names nodes with it; agents of the
    walker see ``node_title`` instead, which leaves out the key their id already carries."""
    parts = [str(jsonable(props[p])) for p in scope.title_props(label) if props.get(p) not in (None, "")]
    line = " ".join(" ".join(parts).split())
    if len(line) > 100:
        line = line[:97].rstrip() + "..."
    return line or fallback


__all__ = [
    "MAX_TERMS",
    "NATIVE_MAX_HOPS",
    "NATIVE_MAX_MEMBERS",
    "REGION_LABEL",
    "QueryError",
    "edge_exists",
    "exact_keys",
    "fetch_props",
    "fulltext_search",
    "goal_scores",
    "hybrid_search",
    "in_region",
    "jsonable",
    "keyword_query",
    "keyword_terms",
    "member",
    "neighbor_edges",
    "node_fields",
    "node_title",
    "path_level",
    "path_members",
    "path_native",
    "project",
    "region_match",
    "region_rows",
    "shortest_level",
    "shortest_native",
    "title_line",
    "vector_search",
]
