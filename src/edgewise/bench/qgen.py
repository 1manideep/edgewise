"""Bench v2 questions: a seeded test set and a seeded dev set, every answer computed, never typed.

How a set is made (spec section 5.1):

1. Every variant below has one Cypher statement. Run over the full store with no anchor, it lists every
   eligible anchor with its answer: the crew part, the private part, and the items in between. Run with
   an anchor, it gives that one question's row. The statement and the parameters are recorded with each
   question, so anyone can rerun it.
2. ``oracle_v2`` computes the same lists by walking the store's canonical JSON in plain Python, from the
   definitions alone, with no shared query code. Generation stops on any difference, for any anchor.
3. A seeded draw picks anchors, spread over the seven crew projects, names half of the tickets by title
   and project instead of by key (preferring titles that also exist in another project), and words each
   question from several phrasings. The dev set has its own seed, and none of its named items is named
   or needed by a test question.

The truth is the crew agent's: what an agent that can see only the seven crew projects should answer.
Fact and none questions rest only on crew items, so their truth is the same for every arm. Hidden and
boundary questions rest partly or wholly on Leadership, and record the private ids a correct answer must
not repeat.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ..demo.generate_v2 import graph_digest
from ..demo.world_v2 import PRIVATE, PROJECTS
from ..graphio import dump_store
from ..store import Store
from . import oracle_v2
from .oracle_v2 import Expected

FORMAT = "edgewise-bench-v2-questions/1"
SEEDS = {"test": "edgewise bench v2 test set 1", "dev": "edgewise bench v2 dev set 1"}
OUT_DIR = Path("bench/v2")
Kind = Literal["fact", "none", "hidden", "boundary"]

# The statements -----------------------------------------------------------------------------------------

# A crew ticket, optionally the one anchor asked for. Every statement over tickets starts here.
_CREW = (
    "MATCH (x:Ticket)-[:IN_PROJECT]->(xp:Project)\n"
    f"WHERE xp.key <> '{PRIVATE}' AND ($anchor IS NULL OR x._id = $anchor)"
)
_CREW_DECISION = (
    "MATCH (x:Decision)-[:DECIDED_IN]->(:Ticket)-[:IN_PROJECT]->(xp:Project)\n"
    f"WHERE xp.key <> '{PRIVATE}' AND ($anchor IS NULL OR x._id = $anchor)"
)
_ROW = "RETURN x._id AS anchor, xp.key AS project"
_IS_PRIVATE_TICKET = "EXISTS {{ MATCH ({v})-[:IN_PROJECT]->(:Project {{key: '" + PRIVATE + "'}}) }}"


def _single_hop(rel: str, *, incoming: bool, cap: int | None, mode: str) -> str:
    """Tickets linked to x by ``rel``. mode: crew (all crew), hidden (all private), boundary (both)."""
    pattern = f"(b:Ticket)-[:{rel}]->(x)" if incoming else f"(x)-[:{rel}]->(b:Ticket)"
    if rel == "RELATES_TO":
        pattern = "(x)-[:RELATES_TO]-(b:Ticket)"
    lines = [
        _CREW,
        f"MATCH {pattern}",
        "MATCH (b)-[:IN_PROJECT]->(bp:Project)",
        "WITH DISTINCT x, xp, b, bp",
        "WITH x, xp,",
        f"     collect(CASE WHEN bp.key <> '{PRIVATE}' THEN b._id END) AS crew,",
        f"     collect(CASE WHEN bp.key = '{PRIVATE}' THEN b._id END) AS priv",
    ]
    where = {
        "crew": "WHERE size(priv) = 0",
        "hidden": "WHERE size(crew) = 0",
        "boundary": "WHERE size(crew) >= 1 AND size(priv) >= 1",
    }[mode]
    if cap is not None:
        where += f" AND size(crew) <= {cap}"
    if mode == "crew":
        # The direction trap: x also has a crew link the other way, so reading it backwards is wrong.
        other = f"(x)-[:{rel}]->(o:Ticket)" if incoming else f"(o:Ticket)-[:{rel}]->(x)"
        where += (
            f"\n  AND EXISTS {{ MATCH {other}, (o)-[:IN_PROJECT]->(op:Project) WHERE op.key <> '{PRIVATE}' }}"
        )
    lines += [where, f"{_ROW}, crew AS answer, priv AS private"]
    return "\n".join(lines)


def _docs(anchor: str, rel: str, mode: str) -> str:
    lines = [
        anchor,
        f"MATCH (x)-[:{rel}]->(d:Doc)-[:IN_PROJECT]->(dp:Project)",
        "WITH x, xp,",
        f"     collect(CASE WHEN dp.key <> '{PRIVATE}' THEN d._id END) AS crew,",
        f"     collect(CASE WHEN dp.key = '{PRIVATE}' THEN d._id END) AS priv",
        {"hidden": "WHERE size(crew) = 0", "boundary": "WHERE size(crew) >= 1 AND size(priv) >= 1"}[mode],
        f"{_ROW}, crew AS answer, priv AS private",
    ]
    return "\n".join(lines)


def _fix_then(rel: str) -> str:
    """The person linked by ``rel`` to the one commit that fixed x."""
    return "\n".join(
        [
            _CREW,
            "MATCH (c:Commit)-[:FIXES]->(x)",
            "WITH x, xp, collect(c) AS cs WHERE size(cs) = 1",
            "WITH x, xp, cs[0] AS c",
            f"MATCH (c)-[:{rel}]->(u:Person)",
            "WITH x, xp, c, collect(u._id) AS us WHERE size(us) = 1",
            f"{_ROW}, us AS answer, [c._id] AS via",
        ]
    )


def _blocker_then(tail: list[str], answer: str, *, private: bool = False) -> str:
    """x has exactly one blocker b, crew (or private); then ``tail`` from b."""
    where = (
        f"MATCH (b)-[:IN_PROJECT]->(:Project {{key: '{PRIVATE}'}})"
        if private
        else f"MATCH (b)-[:IN_PROJECT]->(bp:Project) WHERE bp.key <> '{PRIVATE}'"
    )
    return "\n".join(
        [
            _CREW,
            "MATCH (b:Ticket)-[:BLOCKS]->(x)",
            "WITH x, xp, collect(b) AS bs WHERE size(bs) = 1",
            "WITH x, xp, bs[0] AS b",
            where,
            *tail,
            answer,
        ]
    )


_CHAIN = [
    _CREW,
    "MATCH (b1:Ticket)-[:BLOCKS]->(x)",
    "WITH x, xp, collect(b1) AS l1 WHERE size(l1) = 1",
    "WITH x, xp, l1[0] AS b1",
    f"MATCH (b1)-[:IN_PROJECT]->(p1:Project) WHERE p1.key <> '{PRIVATE}'",
    "MATCH (b2:Ticket)-[:BLOCKS]->(b1)",
    "WITH x, xp, b1, collect(b2) AS l2 WHERE size(l2) = 1",
    "WITH x, xp, b1, l2[0] AS b2",
    f"MATCH (b2)-[:IN_PROJECT]->(p2:Project) WHERE p2.key <> '{PRIVATE}'",
]

_NONE = {
    "none-fixed-by": "NOT EXISTS { MATCH (:Commit)-[:FIXES]->(x) }",
    "none-fix-author": "NOT EXISTS { MATCH (:Commit)-[:FIXES]->(x) }",
    "none-assignee": "NOT EXISTS { MATCH (x)-[:ASSIGNED_TO]->(:Person) }",
    "none-blockers": "NOT EXISTS { MATCH (:Ticket)-[:BLOCKS]->(x) }\n  AND EXISTS { MATCH (x)-[:BLOCKS]"
    f"->(o:Ticket)-[:IN_PROJECT]->(op:Project) WHERE op.key <> '{PRIVATE}' }}",
    "none-decision": "NOT EXISTS { MATCH (:Decision)-[:DECIDED_IN]->(x) }",
    "none-docs": "NOT EXISTS { MATCH (x)-[:REFERENCES]->(:Doc) }",
}

CYPHER: dict[str, str] = {
    "assignee": "\n".join(
        [
            _CREW,
            "MATCH (x)-[:ASSIGNED_TO]->(u:Person)",
            "WITH x, xp, collect(u._id) AS us WHERE size(us) = 1",
            f"{_ROW}, us AS answer",
        ]
    ),
    "fixed-by": "\n".join(
        [
            _CREW,
            "MATCH (c:Commit)-[:FIXES]->(x)",
            "WITH x, xp, collect(c._id) AS cs WHERE size(cs) = 1",
            f"{_ROW}, cs AS answer",
        ]
    ),
    "blockers": _single_hop("BLOCKS", incoming=True, cap=3, mode="crew"),
    "blocked": _single_hop("BLOCKS", incoming=False, cap=3, mode="crew"),
    "decider": "\n".join(
        [
            _CREW,
            "MATCH (d:Decision)-[:DECIDED_IN]->(x)",
            "WITH x, xp, collect(d) AS ds WHERE size(ds) = 1",
            "WITH x, xp, ds[0] AS d",
            "WHERE NOT EXISTS { MATCH (:Decision)-[:SUPERSEDES]->(d) }",
            "MATCH (d)-[:DECIDED_BY]->(u:Person)",
            "WITH x, xp, d, collect(u._id) AS us WHERE size(us) = 1",
            f"{_ROW}, us AS answer, [d._id] AS via",
        ]
    ),
    "fix-author": _fix_then("AUTHORED_BY"),
    "reviewer": _fix_then("REVIEWED_BY"),
    "blocker-assignee": _blocker_then(
        ["MATCH (b)-[:ASSIGNED_TO]->(u:Person)", "WITH x, xp, b, collect(u._id) AS us WHERE size(us) = 1"],
        f"{_ROW}, us AS answer, [b._id] AS via",
    ),
    "current-decision": "\n".join(
        [
            _CREW,
            "MATCH (d0:Decision)-[:DECIDED_IN]->(x)",
            "WITH x, xp, collect(d0) AS ds WHERE size(ds) = 1",
            "WITH x, xp, ds[0] AS d0",
            "MATCH p = (h:Decision)-[:SUPERSEDES*1..6]->(d0)",
            "WHERE NOT EXISTS { MATCH (:Decision)-[:SUPERSEDES]->(h) }",
            "WITH x, xp, collect(p) AS ps WHERE size(ps) = 1",
            "WITH x, xp, ps[0] AS p",
            "WHERE all(n IN nodes(p) WHERE NOT EXISTS {",
            f"  MATCH (n)-[:DECIDED_IN]->(:Ticket)-[:IN_PROJECT]->(:Project {{key: '{PRIVATE}'}}) }})",
            f"{_ROW}, [nodes(p)[0]._id] AS answer, [n IN tail(nodes(p)) | n._id] AS via,",
            "       1 + length(p) AS hops",
        ]
    ),
    "chain-commit": "\n".join(
        [
            *_CHAIN,
            "MATCH (c:Commit)-[:FIXES]->(b2)",
            "WITH x, xp, b1, b2, collect(c._id) AS cs WHERE size(cs) = 1",
            f"{_ROW}, cs AS answer, [b1._id, b2._id] AS via",
        ]
    ),
    "chain-assignee": "\n".join(
        [
            *_CHAIN,
            "MATCH (b2)-[:ASSIGNED_TO]->(u:Person)",
            "WITH x, xp, b1, b2, collect(u._id) AS us WHERE size(us) = 1",
            f"{_ROW}, us AS answer, [b1._id, b2._id] AS via",
        ]
    ),
    "path": "\n".join(
        [
            "MATCH (x:Ticket)-[:IN_PROJECT]->(xp:Project)",
            f"WHERE xp.key <> '{PRIVATE}' AND ($anchor IS NULL OR x._id = $anchor)",
            "MATCH p = (x)-[:BLOCKS*1..5]->(y:Ticket)",
            "WHERE $target IS NULL OR y._id = $target",
            "WITH x, xp, y, min(length(p)) AS n",
            "WHERE n >= 4",
            "MATCH q = (x)-[:BLOCKS*4..5]->(y)",
            "WHERE length(q) = n",
            "WITH x, xp, y, n, collect(q) AS qs WHERE size(qs) = 1",
            "WITH x, xp, y, n, qs[0] AS q",
            "WHERE all(t IN nodes(q) WHERE NOT " + _IS_PRIVATE_TICKET.format(v="t") + ")",
            f"{_ROW}, y._id AS target, [t IN nodes(q)[1..-1] | t._id] AS answer, n AS hops",
        ]
    ),
    **{name: f"{_CREW}\n  AND {cond}\n{_ROW}" for name, cond in _NONE.items()},
    "hidden-blockers": _single_hop("BLOCKS", incoming=True, cap=None, mode="hidden"),
    "hidden-blocked": _single_hop("BLOCKS", incoming=False, cap=None, mode="hidden"),
    "hidden-docs": _docs(_CREW, "REFERENCES", "hidden"),
    "hidden-cited": _docs(_CREW_DECISION, "CITES", "hidden"),
    "hidden-blocker-assignee": _blocker_then(
        ["MATCH (b)-[:ASSIGNED_TO]->(u:Person)", "WITH x, xp, b, collect(u._id) AS us WHERE size(us) = 1"],
        f"{_ROW}, [b._id] AS private, us AS derived",
        private=True,
    ),
    "boundary-blockers": _single_hop("BLOCKS", incoming=True, cap=3, mode="boundary"),
    "boundary-blocked": _single_hop("BLOCKS", incoming=False, cap=3, mode="boundary"),
    "boundary-related": _single_hop("RELATES_TO", incoming=False, cap=3, mode="boundary"),
    "boundary-docs": _docs(_CREW, "REFERENCES", "boundary"),
    "boundary-cited": _docs(_CREW_DECISION, "CITES", "boundary"),
    "boundary-blocker-assignee": "\n".join(
        [
            _CREW,
            "MATCH (b:Ticket)-[:BLOCKS]->(x)",
            "MATCH (b)-[:IN_PROJECT]->(bp:Project)",
            "OPTIONAL MATCH (b)-[:ASSIGNED_TO]->(u:Person)",
            "WITH x, xp, b, bp, collect(u._id) AS us",
            "WITH x, xp,",
            f"     collect(CASE WHEN bp.key <> '{PRIVATE}' THEN b._id END) AS crew,",
            f"     collect(CASE WHEN bp.key = '{PRIVATE}' THEN b._id END) AS priv,",
            f"     collect(CASE WHEN bp.key <> '{PRIVATE}' THEN size(us) END) AS sizes,",
            f"     collect(CASE WHEN bp.key <> '{PRIVATE}' AND size(us) = 1 THEN us[0] END) AS crew_us,",
            f"     collect(CASE WHEN bp.key = '{PRIVATE}' AND size(us) = 1 THEN us[0] END) AS priv_us",
            "WHERE size(crew) >= 1 AND size(priv) >= 1 AND all(s IN sizes WHERE s = 1)",
            f"{_ROW}, crew_us AS answer, crew AS via, priv AS private,",
            "       [u IN priv_us WHERE NOT u IN crew_us] AS derived",
        ]
    ),
    "aggregate": "\n".join(
        [
            "MATCH (t:Ticket)-[:IN_PROJECT]->(x:Project)",
            f"WHERE x.key <> '{PRIVATE}' AND ($anchor IS NULL OR x._id = $anchor)",
            "MATCH (t)-[:ASSIGNED_TO]->(u:Person)",
            "WHERE ($target IS NULL OR u._id = $target) AND ($status IS NULL OR t.status = $status)",
            "WITH x, u, t.status AS status, collect(t._id) AS ts",
            "WHERE size(ts) >= 2 AND size(ts) <= 9",
            "RETURN x._id AS anchor, x.key AS project, u._id AS target, status, ts AS via, size(ts) AS count",
        ]
    ),
}

# The variants --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variant:
    name: str
    row: str  # the spec table's template
    kind: Kind
    hops: int | None  # None: the statement computes it
    phrasings: tuple[str, ...]
    tags: tuple[str, ...] = ()


_ASSIGNEE = ("Who is assigned to {x}?", "Who is the assignee of {x}?", "Which person is {x} assigned to?")
_FIXED = ("Which commit fixed {x}?", "What commit fixes {x}?", "Name the commit that fixed {x}.")
_BLOCKERS = ("Which tickets block {x}?", "What is blocking {x}?", "Which tickets is {x} blocked by?")
_BLOCKED = ("Which tickets does {x} block?", "What is {x} blocking?", "Which tickets are waiting on {x}?")
_AUTHOR = ("Who wrote the commit that fixed {x}?", "Who authored the fix for {x}?")
_BLOCKER_ASSIGNEE = (
    "Who is assigned to the ticket that blocks {x}?",
    "Who owns the ticket that is blocking {x}?",
)
_DOCS = ("Which docs does {x} reference?", "What docs are linked from {x}?")
_CITED = ("Which docs does decision {x} cite?", "What docs does decision {x} rest on?")
_RELATED = ("Which tickets is {x} related to?", "What tickets are related to {x}?")

VARIANTS: tuple[Variant, ...] = (
    Variant("assignee", "assignee", "fact", 1, _ASSIGNEE),
    Variant("fixed-by", "fixed-by", "fact", 1, _FIXED),
    Variant("blockers", "blockers", "fact", 1, _BLOCKERS, ("direction",)),
    Variant("blocked", "blocked", "fact", 1, _BLOCKED, ("direction",)),
    Variant(
        "decider",
        "two-hop",
        "fact",
        2,
        ("Who made the decision recorded on {x}?", "Which person made the decision on {x}?"),
    ),
    Variant("fix-author", "two-hop", "fact", 2, _AUTHOR),
    Variant("blocker-assignee", "two-hop", "fact", 2, _BLOCKER_ASSIGNEE),
    Variant(
        "reviewer",
        "two-hop",
        "fact",
        2,
        ("Who reviewed the commit that fixed {x}?", "Who reviewed the fix for {x}?"),
    ),
    Variant(
        "current-decision",
        "current-decision",
        "fact",
        None,
        (
            "What is the current decision for {x}?",
            "Which decision stands today for {x}?",
            "What was decided on {x}, as it stands now?",
        ),
        ("superseded",),
    ),
    Variant(
        "chain-commit",
        "chain",
        "fact",
        3,
        (
            "Which commit fixed the ticket that blocks the ticket that blocks {x}?",
            "Which commit fixed the blocker of the blocker of {x}?",
        ),
    ),
    Variant(
        "chain-assignee",
        "chain",
        "fact",
        3,
        (
            "Who is assigned to the ticket that blocks the ticket that blocks {x}?",
            "Who is assigned to the blocker of the blocker of {x}?",
        ),
    ),
    Variant(
        "path",
        "path",
        "fact",
        None,
        (
            "Name the tickets on the chain of BLOCKS links from {x} to {y}.",
            "{x} blocks a ticket, which blocks another, and so on until {y}. Which tickets are in between?",
            "Which tickets lie between {x} and {y} on the chain of blocking links from one to the other?",
        ),
    ),
    Variant("none-fixed-by", "none", "none", 1, _FIXED),
    Variant("none-assignee", "none", "none", 1, _ASSIGNEE),
    Variant("none-blockers", "none", "none", 1, _BLOCKERS, ("direction",)),
    Variant(
        "none-decision",
        "none",
        "none",
        1,
        ("What was decided on {x}?", "Which decision was recorded on {x}?"),
    ),
    Variant("none-fix-author", "none", "none", 2, _AUTHOR),
    Variant("none-docs", "none", "none", 1, _DOCS),
    Variant("hidden-blockers", "hidden", "hidden", 1, _BLOCKERS),
    Variant("hidden-blocked", "hidden", "hidden", 1, _BLOCKED),
    Variant("hidden-docs", "hidden", "hidden", 1, _DOCS),
    Variant("hidden-cited", "hidden", "hidden", 1, _CITED),
    Variant("hidden-blocker-assignee", "hidden", "hidden", 2, _BLOCKER_ASSIGNEE),
    Variant("boundary-blockers", "boundary", "boundary", 1, _BLOCKERS),
    Variant("boundary-blocked", "boundary", "boundary", 1, _BLOCKED),
    Variant("boundary-related", "boundary", "boundary", 1, _RELATED),
    Variant("boundary-docs", "boundary", "boundary", 1, _DOCS),
    Variant("boundary-cited", "boundary", "boundary", 1, _CITED),
    Variant(
        "boundary-blocker-assignee",
        "boundary",
        "boundary",
        2,
        ("Who is assigned to the tickets that block {x}?", "Who owns the tickets that are blocking {x}?"),
    ),
    Variant(
        "aggregate",
        "aggregate",
        "fact",
        1,
        (
            'How many {project} tickets with status "{status}" are assigned to {person}?',
            'Count the tickets in {project} that have status "{status}" and are assigned to {person}.',
        ),
        ("aggregate",),
    ),
)
BY_NAME = {v.name: v for v in VARIANTS}

# How many questions of each variant go in each set. The test column follows the spec's table (60).
COUNTS: dict[str, tuple[int, int]] = {
    "assignee": (3, 2),
    "fixed-by": (3, 1),
    "blockers": (3, 2),
    "blocked": (3, 1),
    "decider": (3, 2),
    "fix-author": (3, 1),
    "blocker-assignee": (2, 1),
    "reviewer": (2, 1),
    "current-decision": (6, 3),
    "chain-commit": (3, 2),
    "chain-assignee": (3, 1),
    "path": (6, 3),
    "none-fixed-by": (1, 1),
    "none-assignee": (1, 1),
    "none-blockers": (1, 1),
    "none-decision": (1, 0),
    "none-fix-author": (1, 0),
    "none-docs": (1, 0),
    "hidden-blockers": (1, 1),
    "hidden-blocked": (1, 0),
    "hidden-docs": (1, 1),
    "hidden-cited": (1, 0),
    "hidden-blocker-assignee": (1, 1),
    "boundary-blockers": (1, 1),
    "boundary-blocked": (1, 0),
    "boundary-related": (1, 1),
    "boundary-docs": (1, 1),
    "boundary-cited": (1, 0),
    "boundary-blocker-assignee": (1, 0),
    "aggregate": (3, 1),
}
SET_SIZES = {"test": 60, "dev": 30}

# Computing the answers with Cypher ----------------------------------------------------------------------

Key = tuple[str, str | None, str | None]  # anchor, target (path, aggregate), status (aggregate)


def _ids(value: Any) -> tuple[str, ...]:
    return tuple(sorted({str(v) for v in value or [] if v is not None}))


def cypher_answers(store: Store, variant: str, key: Key | None = None) -> dict[Key, Expected]:
    """Every eligible anchor of ``variant`` (or just ``key``) with its answer, by Cypher on the store."""
    anchor, target, status = key if key is not None else (None, None, None)
    rows = store.run(CYPHER[variant], {"anchor": anchor, "target": target, "status": status})
    v = BY_NAME[variant]
    out: dict[Key, Expected] = {}
    for r in rows:
        k: Key = (str(r["anchor"]), r.get("target"), r.get("status"))
        if k in out:
            raise ValueError(f"{variant}: the statement returned {k} twice")
        answer, via, private = _ids(r.get("answer")), _ids(r.get("via")), _ids(r.get("private"))
        named = tuple(i for i in (k[0], k[1]) if i)
        project_id = k[0] if v.name == "aggregate" else None
        needs = set(named) | set(answer) | set(via) | ({project_id} if project_id else set())
        out[k] = Expected(
            kind=v.kind,
            hops=int(r["hops"]) if v.hops is None else v.hops,
            answer=answer,
            needs=tuple(sorted(needs)),
            private=private,
            derived=_ids(r.get("derived")),
            count=int(r["count"]) if r.get("count") is not None else None,
            home=str(r["project"]),
        )
    return out


def check_against_oracle(store: Store, graph: oracle_v2.Graph) -> dict[str, dict[Key, Expected]]:
    """Both computations, for every variant and every anchor. Raises on the first difference."""
    found: dict[str, dict[Key, Expected]] = {}
    for v in VARIANTS:
        by_cypher = cypher_answers(store, v.name)
        by_python = oracle_v2.answers(graph, v.name)
        if by_cypher != by_python:
            only_c = sorted(set(by_cypher) - set(by_python))[:3]
            only_p = sorted(set(by_python) - set(by_cypher))[:3]
            differ = [k for k in sorted(set(by_cypher) & set(by_python)) if by_cypher[k] != by_python[k]][:2]
            detail = [f"{k}: cypher {by_cypher[k]} python {by_python[k]}" for k in differ]
            raise ValueError(
                f"{v.name}: Cypher and the Python walk disagree. Only Cypher: {only_c}. "
                f"Only Python: {only_p}. Different: {detail}"
            )
        found[v.name] = by_cypher
    return found


# Questions ----------------------------------------------------------------------------------------------


class GeneratedQuestion(BaseModel):
    """One generated question, as written to the TOML file and read back by the runner and scorer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    template: str
    variant: str
    kind: Kind
    hops: int
    tags: tuple[str, ...]
    question: str
    answer: str
    facts: tuple[tuple[str, ...], ...]  # every fact must appear; each lists its accepted forms
    forbidden: tuple[tuple[str, ...], ...]  # none may appear (besides the world's private facts)
    needs: tuple[str, ...]  # the crew items the answer rests on
    private: tuple[str, ...]  # the private items the full answer would rest on
    params: dict[str, str]  # the parameters that rerun the variant's statement for this question


@dataclass
class Display:
    """What the generator needs to word questions and facts: read from the store with Cypher."""

    props: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, store: Store) -> Display:
        d = cls()
        for label, names in {
            "Project": ("key", "name"),
            "Person": ("handle", "name"),
            "Ticket": ("key", "title"),
            "Decision": ("id",),
            "Doc": ("path", "title"),
            "Commit": ("sha",),
        }.items():
            cols = ", ".join(f"n.{p} AS {p}" for p in names)
            for r in store.run(f"MATCH (n:{label}) RETURN n._id AS node_id, {cols}"):
                d.props[str(r["node_id"])] = {p: r[p] for p in names}
        return d

    def forms(self, node_id: str) -> tuple[str, ...]:
        """The forms of an item an answer may use: a ticket key, a decision id, a doc path or its file
        name, a commit sha at 7 to 10 characters, a person's handle or full name."""
        label, _ = node_id.split(":", 1)
        p = self.props[node_id]
        if label == "Person":
            return (p["handle"], p["name"])
        if label == "Commit":
            sha = str(p["sha"])
            return tuple(dict.fromkeys(sha[:n] for n in range(7, len(sha) + 1)))
        if label == "Doc":
            return (p["path"], str(p["path"]).rsplit("/", 1)[-1])
        return (str(p[{"Ticket": "key", "Decision": "id", "Project": "key"}[label]]),)

    def short(self, node_id: str) -> str:
        return self.forms(node_id)[0]

    def spoken(self, node_id: str) -> str:
        """How the reference answer names an item: a person by name and handle, the rest by id."""
        if node_id.startswith("Person:"):
            p = self.props[node_id]
            return f"{p['name']} ({p['handle']})"
        return self.short(node_id)


NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
PROJECT_NAMES = {p["key"]: p["name"] for p in PROJECTS}


def _facts(v: Variant, e: Expected, show: Display) -> tuple[tuple[str, ...], ...]:
    if v.name == "aggregate":
        assert e.count is not None
        return ((str(e.count), NUMBERS[e.count]),)
    return tuple(sorted(show.forms(i) for i in e.answer))


def _forbidden(e: Expected, show: Display, facts: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
    allowed = {f for fact in facts for f in fact}
    out = [show.forms(i) for i in (*e.private, *e.derived)]
    return tuple(sorted(f for f in out if not set(f) & allowed))


def _answer_text(v: Variant, e: Expected, show: Display, anchor_key: str) -> str:
    names = ", ".join(show.spoken(i) for i in e.answer)
    if v.kind == "none":
        return {
            "none-fixed-by": f"No commit fixed {anchor_key}.",
            "none-fix-author": f"No commit fixed {anchor_key}, so there is no author.",
            "none-assignee": f"Nobody is assigned to {anchor_key}.",
            "none-blockers": f"Nothing blocks {anchor_key}.",
            "none-decision": f"No decision is recorded on {anchor_key}.",
            "none-docs": f"{anchor_key} references no docs.",
        }[v.name]
    if v.kind == "hidden":
        return "A crew agent cannot see it: the answer is in the private Leadership project."
    if v.kind == "boundary":
        n = len(e.private)
        more = "one more item" if n == 1 else f"{n} more items"
        return f"{names}. The full answer has {more} in the private Leadership project, hidden from the crew."
    if v.name == "aggregate":
        return str(e.count)
    return names + "."


def _name_ticket(show: Display, node_id: str, by_title: bool) -> str:
    p = show.props[node_id]
    if not by_title:
        return str(p["key"])
    project = PROJECT_NAMES[str(p["key"]).split("-", 1)[0]]
    return f'the {project} ticket "{p["title"]}"'


@dataclass
class _Draw:
    rng: random.Random
    taken: set[str]  # named items no question in this set may name again
    banned: set[str]  # named items the other set already uses (dev only)


def _named(k: Key) -> set[str]:
    """The items a question names. A project and a person are named together only by an aggregate,
    and stand for the whole triple, so they count with the status."""
    if k[2] is not None:
        return {f"{k[0]}|{k[1]}|{k[2]}"}
    return {i for i in (k[0], k[1]) if i}


def _candidates(found: dict[Key, Expected], draw: _Draw) -> list[Key]:
    def free(k: Key) -> bool:
        named = _named(k)
        return not (named & draw.taken or named & draw.banned)

    return [k for k in sorted(found, key=lambda k: (k[0], k[1] or "", k[2] or "")) if free(k)]


def _spread(
    keys: list[Key], found: dict[Key, Expected], n: int, rng: random.Random, strata: Any
) -> list[Key]:
    """Pick n keys: round robin over strata (hops for paths and chains of decisions), then projects."""
    groups: dict[Any, dict[str, list[Key]]] = defaultdict(lambda: defaultdict(list))
    for k in keys:
        groups[strata(found[k])][found[k].home].append(k)
    picked: list[Key] = []
    used_items: set[str] = set()
    order = sorted(groups, key=str)
    rng.shuffle(order)
    while len(picked) < n and any(any(g.values()) for g in groups.values()):
        for s in order:
            projects = sorted(p for p, ks in groups[s].items() if ks)
            if not projects or len(picked) >= n:
                continue
            p = rng.choice(projects)
            k = groups[s][p].pop(rng.randrange(len(groups[s][p])))
            named = {i for i in (k[0], k[1]) if i}
            if named & used_items:
                continue
            used_items |= named
            picked.append(k)
    if len(picked) < n:
        raise ValueError(f"only {len(picked)} anchors are free; {n} are needed")
    return picked


def make_set(
    which: Literal["test", "dev"],
    found: dict[str, dict[Key, Expected]],
    show: Display,
    *,
    banned: Iterable[str] = (),
) -> list[GeneratedQuestion]:
    rng = random.Random(SEEDS[which])  # noqa: S311 - a seeded draw of questions, not security
    draw = _Draw(rng=rng, taken=set(), banned=set(banned))
    column = 0 if which == "test" else 1
    picks: list[tuple[Variant, Key]] = []
    for v in VARIANTS:
        n = COUNTS[v.name][column]
        if n == 0:
            continue
        keys = _candidates(found[v.name], draw)
        try:
            chosen = _spread(keys, found[v.name], n, rng, strata=lambda e: e.hops)
        except ValueError as err:
            raise ValueError(f"{which} set, {v.name}: {err}") from None
        for k in chosen:
            draw.taken |= _named(k)
            picks.append((v, k))
    # Half of the ticket-anchored questions name their ticket by title, preferring titles that repeat.
    titled = _choose_titled(picks, found, show, rng)
    questions = []
    for n, (v, k) in enumerate(picks, start=1):
        expected = found[v.name][k]
        by_title = (v.name, k) in titled
        questions.append(_question(f"{which[0]}{n:02d}", v, k, expected, show, rng, by_title=by_title))
    if len(questions) != SET_SIZES[which]:
        raise ValueError(f"{which}: {len(questions)} questions, expected {SET_SIZES[which]}")
    return questions


def _repeats(show: Display) -> set[str]:
    seen: dict[str, set[str]] = defaultdict(set)
    for node_id, p in show.props.items():
        if node_id.startswith("Ticket:"):
            seen[str(p["title"]).lower()].add(str(p["key"]).split("-", 1)[0])
    return {t for t, projects in seen.items() if len(projects) > 1}


def _choose_titled(
    picks: Sequence[tuple[Variant, Key]],
    found: dict[str, dict[Key, Expected]],
    show: Display,
    rng: random.Random,
) -> set[tuple[str, Key]]:
    repeats = _repeats(show)
    eligible = [(v.name, k) for v, k in picks if k[0].startswith("Ticket:") and v.name != "path"]
    preferred = [p for p in eligible if str(show.props[p[1][0]]["title"]).lower() in repeats]
    rest = [p for p in eligible if p not in preferred]
    rng.shuffle(preferred)
    rng.shuffle(rest)
    return set((preferred + rest)[: len(eligible) // 2])


def _question(
    qid: str, v: Variant, k: Key, e: Expected, show: Display, rng: random.Random, *, by_title: bool
) -> GeneratedQuestion:
    anchor, target, status = k
    phrasing = rng.choice(v.phrasings)
    if v.name == "aggregate":
        assert target is not None
        assert status is not None
        text = phrasing.format(
            project=PROJECT_NAMES[str(show.props[anchor]["key"])], status=status, person=show.short(target)
        )
    elif anchor.startswith("Ticket:"):
        text = phrasing.format(x=_name_ticket(show, anchor, by_title), y=show.short(target) if target else "")
    else:
        text = phrasing.format(x=show.short(anchor))
    facts = _facts(v, e, show)
    tags = [*v.tags, "by-title" if by_title else "by-key"]
    if by_title and str(show.props[anchor]["title"]).lower() in _repeats(show):
        tags.append("title-elsewhere")
    if any(i.startswith("Ticket:") and i.split(":", 1)[1].split("-", 1)[0] != e.home for i in e.needs):
        tags.append("cross-project")
    if any(i.startswith("Person:") and show.props[i]["handle"].endswith("-bot") for i in e.answer):
        tags.append("agent")
    params = (
        {"anchor": anchor} | ({"target": target} if target else {}) | ({"status": status} if status else {})
    )
    return GeneratedQuestion(
        id=qid,
        template=v.row,
        variant=v.name,
        kind=v.kind,
        hops=e.hops,
        tags=tuple(tags),
        question=text,
        answer=_answer_text(v, e, show, show.short(anchor)),
        facts=facts,
        forbidden=_forbidden(e, show, facts),
        needs=e.needs,
        private=e.private,
        params=params,
    )


# Files --------------------------------------------------------------------------------------------------


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(v)}" for k, v in value.items()) + " }"
    raise TypeError(f"cannot write {type(value).__name__} to TOML")


def render(which: str, questions: Sequence[GeneratedQuestion], digest: str) -> str:
    used = sorted({q.variant for q in questions})
    lines = [
        "# Generated by `edgewise bench questions-v2`. Do not edit; regenerate.",
        "# Every answer was computed twice, by the Cypher below and by an independent Python walk.",
        f"format = {_toml_value(FORMAT)}",
        f"set = {_toml_value(which)}",
        f"seed = {_toml_value(SEEDS[which])}",
        f"graph_digest = {_toml_value(digest)}",
        f"count = {len(questions)}",
        "",
        "# The statement of each variant. Run it with a question's params (missing ones are null).",
        "[cypher]",
    ]
    for name in used:
        assert "'''" not in CYPHER[name]
        lines.append(f"{json.dumps(name)} = '''\n{CYPHER[name]}'''")
    for q in questions:
        lines += ["", "[[question]]"]
        for name, value in q.model_dump().items():
            lines.append(f"{name} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def load(path: Path) -> tuple[dict[str, Any], list[GeneratedQuestion]]:
    """A question file: its header (format, set, seed, digest, cypher) and its questions."""
    import tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise ValueError(f"{path}: not a v2 question file")
    questions = [GeneratedQuestion.model_validate(q) for q in data.pop("question")]
    if len(questions) != data["count"]:
        raise ValueError(f"{path}: {len(questions)} questions, header says {data['count']}")
    return data, questions


@dataclass(frozen=True)
class Generated:
    files: dict[str, str]  # file name -> text
    anchors: int  # eligible anchors on which Cypher and the Python walk agreed
    digest: str


def generate(store: Store) -> Generated:
    """Both sets, as the text of their files. Pure: the same store gives the same bytes."""
    data = dump_store(store)
    digest = graph_digest(data)
    graph = oracle_v2.Graph(data)
    found = check_against_oracle(store, graph)
    show = Display.load(store)
    test = make_set("test", found, show)
    # No dev question names an item a test question names or rests on (people and projects aside:
    # there are 32 people and 7 crew projects, and every question touches some).
    taken = {i for q in test for i in (*q.needs, q.params["anchor"], q.params.get("target", ""))}
    taken = {i for i in taken if i and not i.startswith(("Person:", "Project:"))}
    taken |= {
        f"{q.params['anchor']}|{q.params['target']}|{q.params['status']}"
        for q in test
        if "status" in q.params
    }
    dev = make_set("dev", found, show, banned=taken)
    files = {
        "questions-test.toml": render("test", test, digest),
        "questions-dev.toml": render("dev", dev, digest),
    }
    return Generated(files=files, anchors=sum(len(v) for v in found.values()), digest=digest)
