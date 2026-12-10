"""Recompute a region from its scope file in one Cypher statement, and diff it against ``SEES``.

Anyone with the store can check a stored region with nothing but Relate: this module turns a scope file
into one read-only statement that walks the graph by the file's rule, finds the stored region built from
that rule, and prints how many items each side holds and how many only one side holds.

    python -m edgewise.region_recompute scopes/v2/qa.toml
    relate --read-only --database data/demo-v2.rl --markdown \\
      "$(python -m edgewise.region_recompute scopes/v2/qa.toml)"

It is a check, so it shares no code with the region builder (``region.py``, ``scope.py``): it reads the
TOML with ``tomllib`` alone and writes the rule out again from its definition
(docs/specs/regions-and-protocol-v2.md):

* The exclude is every node its own start nodes reach through its own link types, in their directions,
  through any label, in at most its depth steps, the start nodes included.
* The region is every node its start nodes reach in at most its depth steps, where a step follows an
  allowed link type in an allowed direction and lands on a node of an allowed label that the exclude does
  not reach and no fence keeps out, so a walk never passes through one. A scope with no ``[region]``
  holds every node of its labels that no fence keeps out.
* Fences are walls: an item an ``EwFence`` keeps out (a ``FENCES`` link, or an id the fence names as
  ``absent``) is never a member and never a step, and a fenced start node starts no walk. The exclude is
  worked out on the whole store, fences or not.
* The stored region is the ``EwRegion`` node whose ``rule_digest`` is the SHA-256 of the rule's canonical
  JSON. The statement finds it by that digest, not by its id, so a scope file renamed since its region
  was stored (same rule, another scope id) still finds it, and a store that holds the rule under two ids
  gets a row for each. A row names its region by the first twelve hex digits of that digest, the part of
  the region's id that says what it holds (the rest is the scope name it was first stored under). With no
  such region, the one row's rule is null.

A quantified path pattern lists every trail. That is cheap for a few steps and explodes on a deep rule
over many link types (world v2's crew region follows 30 link directions 12 steps out). So a walk of at
most ``QPP_DEPTH`` steps is one pattern, ``(s) ((a)-[r]-(b) WHERE ...){0,d} (n)``, and a deeper one goes
level by level, one ``CALL`` per step that keeps only the nodes not reached before: the same set, in time
linear in the links it touches.

A scope with a ``[region.select]`` is refused: its members come from the owner's rules engine and
lifecycle log, not from a walk.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

# A walk of at most this many steps is one quantified path pattern; a deeper one goes level by level.
QPP_DEPTH = 3

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")
NODE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}:[^\"\\\n]+")
DIRECTIONS = ("out", "in", "both")
AND = "\n  AND "  # each condition of a WHERE on a line of its own
AND_IN_CALL = "\n    AND "

# Every item a fence keeps out of every region: what its FENCES links reach, and the ids it names that
# the store did not hold when the fence was written. Relate 1.5.0 lets a quantified path pattern's
# predicate read an outer list only when an aggregation bound it, so every list here comes from collect().
FENCED = [
    "// Fenced items: never a member, never a step.",
    "OPTIONAL MATCH (f:EwFence)",
    "OPTIONAL MATCH (f)-[:FENCES]->(w)",
    "UNWIND [w._id] + coalesce(f.absent, []) AS id",
    "WITH collect(DISTINCT id) AS fenced",
]


class RecomputeError(ValueError):
    """The scope file cannot be turned into a recompute statement."""


def _name(value: object, what: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise RecomputeError(f"{what} {value!r} is not a plain name")
    return value


def _starts(value: object, what: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise RecomputeError(f"{what} is not a list of node ids")
    for node_id in value:
        if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
            raise RecomputeError(f"{what}: {node_id!r} is not a node id like Project:QRY")
    return sorted(value)


def _depth(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise RecomputeError(f"{what} {value!r} is not a whole number of steps")
    return value


def _links(table: object, what: str) -> dict[str, str]:
    """``{type: "out" | "in" | "both"}``, checked."""
    if not isinstance(table, Mapping):
        raise RecomputeError(f"{what} is not a table of link types")
    out: dict[str, str] = {}
    for rel, direction in table.items():
        if direction not in DIRECTIONS:
            raise RecomputeError(f"{what}: {rel} = {direction!r} is not out, in or both")
        out[_name(rel, "the link type")] = str(direction)
    return out


def _pairs(links: Mapping[str, str]) -> list[list[str]]:
    """``[type, direction]`` pairs, sorted, ``both`` written as one ``out`` and one ``in``."""
    return sorted([rel, d] for rel, way in links.items() for d in ("out", "in") if way in (d, "both"))


class Rule:
    """The region rule of one scope file, read with ``tomllib`` alone."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        labels = data.get("labels")
        if not isinstance(labels, list) or not labels:
            raise RecomputeError("the scope names no labels")
        self.labels = sorted(_name(label, "the label") for label in labels)
        self.links = _links(data.get("relationships", {}), "[relationships]")
        self.start: list[str] | None = None
        self.depth: int | None = None
        self.exclude: tuple[list[str], int, dict[str, str]] | None = None
        region = data.get("region")
        if region is None:
            return
        if not isinstance(region, Mapping):
            raise RecomputeError("[region] is not a table")
        if "select" in region:
            raise RecomputeError(
                "the scope selects its members with [region.select], which the owner's rules engine works "
                "out; only a walk from start nodes, or a scope with no [region], is recomputed here"
            )
        self.start = _starts(region.get("start"), "region.start")
        self.depth = _depth(region.get("depth"), "region.depth")
        exclude = region.get("exclude")
        if exclude is not None:
            if not isinstance(exclude, Mapping):
                raise RecomputeError("[region.exclude] is not a table")
            self.exclude = (
                _starts(exclude.get("start"), "region.exclude.start"),
                _depth(exclude.get("depth"), "region.exclude.depth"),
                _links(exclude.get("relationships", {}), "region.exclude.relationships"),
            )

    def canonical(self) -> str:
        """The rule as the canonical JSON a stored region keeps (``EwRegion.rule``): start, depth, labels
        and ``[type, direction]`` pairs, and the exclude only when there is one."""
        body: dict[str, Any] = {
            "start": self.start,
            "depth": self.depth,
            "labels": self.labels,
            "relationships": _pairs(self.links),
        }
        if self.exclude is not None:
            start, depth, links = self.exclude
            body["exclude"] = {"start": start, "depth": depth, "relationships": _pairs(links)}
        return json.dumps(body, sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()


def read_rule(scope_path: str | Path) -> Rule:
    try:
        return Rule(tomllib.loads(Path(scope_path).read_text(encoding="utf-8")))
    except tomllib.TOMLDecodeError as e:
        raise RecomputeError(f"{scope_path} is not valid TOML: {e}") from e


def _list(items: Sequence[str]) -> str:
    return "[" + ", ".join(json.dumps(i) for i in items) + "]"


def _step(links: Mapping[str, str]) -> tuple[str, list[str]]:
    """One step from ``a`` to ``b`` over ``r``: the pattern, and the condition on the direction each type
    may be followed in (none when the pattern's own arrow says it, as when every type goes one way)."""
    types = "|".join(sorted(links))
    way = {d: sorted(t for t, w in links.items() if w == d) for d in DIRECTIONS}
    if not (way["out"] or way["both"]):
        return f"(a)<-[r:{types}]-(b)", []
    if not (way["in"] or way["both"]):
        return f"(a)-[r:{types}]->(b)", []
    if not (way["in"] or way["out"]):
        return f"(a)-[r:{types}]-(b)", []

    def typed(group: list[str]) -> str:
        return f'type(r) = "{group[0]}"' if len(group) == 1 else f"type(r) IN {_list(group)}"

    either = [typed(way["both"])] if way["both"] else []
    either += [f"({typed(way['out'])} AND startNode(r) = a)"] if way["out"] else []
    either += [f"({typed(way['in'])} AND endNode(r) = a)"] if way["in"] else []
    return f"(a)-[r:{types}]-(b)", [f"({' OR '.join(either)})"]


def _walk(
    starts: Sequence[str],
    depth: int,
    links: Mapping[str, str],
    *,
    labels: Sequence[str] | None,
    avoid: Sequence[str],
    into: str,
    levels: bool,
    then: Sequence[str],
) -> list[str]:
    """The lines that bind ``into`` to the ids of every node ``starts`` reach in at most ``depth`` steps
    over ``links``, landing only on ``labels`` (any label when None) and never on an id in one of the
    lists named in ``avoid`` (a start node in one starts no walk): one quantified path pattern, or with
    ``levels`` one ``CALL`` per step. The lists bound before (``fenced``, and ``excluded`` for the
    region's walk) are kept by every ``WITH`` of the walk, and its last one keeps only ``then``. Each match
    is optional, so a walk that finds no start node binds an empty list and the statement still returns
    its row."""
    keep = "".join(f"{v}, " for v in dict.fromkeys(["fenced", *avoid]))
    last = "".join(f"{v}, " for v in then)
    kinds = "|".join(sorted({s.split(":", 1)[0] for s in starts}))
    where_s = [f"s._id IN {_list(starts)}", *(f"NOT s._id IN {a}" for a in avoid)]
    lines = [f"OPTIONAL MATCH (s:{kinds}) WHERE {AND.join(where_s)}"]
    if depth == 0 or not links:
        return [*lines, f"WITH {last}collect(DISTINCT s._id) AS {into}"]
    pattern, where = _step(links)
    if labels is not None:
        where.append(f"b:{'|'.join(labels)}")
    where += [f"NOT b._id IN {a}" for a in avoid]
    if not levels:
        cond = f"\n  WHERE {AND.join(where)}" if where else ""
        return [
            *lines,
            f"OPTIONAL MATCH (s) ({pattern}{cond}){{0,{depth}}} (n)",
            f"WITH {last}collect(DISTINCT n._id) AS {into}",
        ]
    # ``frontier`` holds the nodes first reached on the last step, ``seen`` every id reached so far.
    inner = keep + "frontier, seen"
    lines.append(f"WITH {keep}collect(s) AS frontier, collect(s._id) AS seen")
    for _ in range(depth):
        lines += [
            f"CALL ({inner}) {{",
            "  UNWIND frontier AS a",
            f"  MATCH {pattern}",
            f"  WHERE {AND_IN_CALL.join([*where, 'NOT b._id IN seen'])}",
            "  RETURN collect(DISTINCT b) AS next",
            "}",
            f"WITH {keep}next AS frontier, seen + [b IN next | b._id] AS seen",
        ]
    return [*lines, f"WITH {last}seen AS {into}"]


def _steps(n: int) -> str:
    return f"{n} step{'' if n == 1 else 's'}"


def recompute_cypher(scope_path: str | Path, *, levels: bool | None = None) -> str:
    """One read-only Cypher statement that recomputes the region of the scope file at ``scope_path`` and
    diffs it against ``SEES``. It returns a row per stored region with the file's rule (one row whose
    region is null when there is none): ``region``, ``recomputed`` (the items the rule reaches), ``sees``
    (the region's ``SEES`` links), ``not_in_sees`` (reached, not linked) and ``only_in_sees`` (linked, not
    reached).

    ``levels`` forces every walk level by level (True) or into one pattern (False). By default a walk of
    more than ``QPP_DEPTH`` steps goes level by level, and so does the region's walk when its exclude's
    does: Relate 1.5.0 lets a pattern's predicate read an outer list only when an aggregation bound it."""
    rule = read_rule(scope_path)
    lines = list(FENCED)
    if rule.start is None:
        lines += [
            f"// The region: every {', '.join(rule.labels)} that no fence keeps out.",
            f"MATCH (n:{'|'.join(rule.labels)}) WHERE NOT n._id IN fenced",
            "WITH collect(n._id) AS recomputed",
        ]
    else:
        assert rule.depth is not None
        avoid = ["fenced"]
        deep = False
        if rule.exclude is not None:
            start, depth, links = rule.exclude
            deep = levels if levels is not None else depth > QPP_DEPTH
            lines.append(
                f"// The exclude, {_steps(depth)} from {', '.join(start)}: the region never enters it."
            )
            lines += _walk(
                start, depth, links, labels=None, avoid=[], into="excluded", levels=deep, then=["fenced"]
            )
            avoid.append("excluded")
        lines.append(f"// The region, {_steps(rule.depth)} from {', '.join(rule.start)}.")
        walk_levels = levels if levels is not None else (deep or rule.depth > QPP_DEPTH)
        lines += _walk(
            rule.start,
            rule.depth,
            rule.links,
            labels=rule.labels,
            avoid=avoid,
            into="recomputed",
            levels=walk_levels,
            then=[],
        )
    lines += [
        "// The stored region with this rule, and the diff with its SEES links.",
        f'OPTIONAL MATCH (g:EwRegion {{rule_digest: "{rule.digest}"}})',
        "CALL (g) { MATCH (g)-[:SEES]->(m) RETURN collect(m._id) AS sees }",
        "RETURN substring(g.rule_digest, 0, 12) AS rule, size(recomputed) AS recomputed, size(sees) AS sees,",
        "       size([i IN recomputed WHERE NOT i IN sees]) AS not_in_sees,",
        "       size([i IN sees WHERE NOT i IN recomputed]) AS only_in_sees",
        "ORDER BY rule",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str]) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        print("usage: python -m edgewise.region_recompute SCOPE.toml", file=sys.stderr)
        return 2
    try:
        print(recompute_cypher(argv[0]))
    except (RecomputeError, OSError) as e:
        print(f"edgewise.region_recompute: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
