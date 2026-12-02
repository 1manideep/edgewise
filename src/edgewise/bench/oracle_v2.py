"""The second computation of every bench v2 answer: a plain Python walk of the store's canonical JSON.

It shares no query code with ``qgen``. It reads the definitions below, written in words first, and the
edge lists of ``dump_store``. ``qgen`` runs both and stops on any difference, anchor by anchor.

Definitions. A node's home is the project it belongs to: a ticket's or doc's IN_PROJECT target; a
decision's ticket's home (DECIDED_IN); a commit's fixed tickets' home (FIXES; one project per commit);
a project is its own home; people have none. Private means home Leadership. A crew ticket is a ticket
that is not private. "Exactly one" counts distinct neighbors.

- assignee, fixed-by: a crew ticket with exactly one assignee (one fixing commit); that is the answer.
- blockers (blocked): a crew ticket whose blockers (the tickets it blocks) are one to three, all crew,
  and which also blocks (is blocked by) at least one crew ticket.
- decider: a crew ticket with exactly one decision, which nothing supersedes, made by exactly one person.
- fix-author, reviewer: a crew ticket with exactly one fixing commit, which has exactly one author
  (reviewer).
- blocker-assignee: a crew ticket with exactly one blocker, crew, with exactly one assignee.
- current-decision: a crew ticket with exactly one decision d0, such that exactly one chain of SUPERSEDES
  links (1 to 6 long) leads from a decision nothing supersedes down to d0, every decision on it crew.
  The answer is the chain's newest decision; hops are 1 plus the chain's length.
- chain-commit (chain-assignee): a crew ticket with exactly one blocker b1, crew, which has exactly one
  blocker b2, crew, fixed by exactly one commit (with exactly one assignee).
- path: crew tickets x and y with the shortest BLOCKS path from x to y 4 or 5 long, exactly one such
  path, every ticket on it crew. The answer is the tickets strictly between x and y.
- none-fixed-by, none-fix-author: a crew ticket no commit fixes. none-assignee: no assignee.
  none-blockers: no blocker, and it blocks at least one crew ticket. none-decision: no decision.
  none-docs: it references no doc.
- hidden-blockers (blocked, docs): a crew ticket with at least one blocker (blocked ticket, referenced
  doc), all private. hidden-cited: a crew decision citing at least one doc, all private.
  hidden-blocker-assignee: a crew ticket with exactly one blocker, private, with exactly one assignee.
- boundary-blockers (blocked, related): a crew ticket with one to three crew and at least one private
  blockers (blocked tickets, related tickets in either direction). boundary-docs, boundary-cited: at
  least one crew and one private referenced (cited) doc.
- boundary-blocker-assignee: a crew ticket with crew and private blockers, every crew blocker with
  exactly one assignee. The answer is those assignees; the private blockers' sole assignees who are not
  among them must not be named.
- aggregate: a crew project, a person and a status, with two to nine of the project's tickets in that
  status assigned to that person. The answer is the count.

The items an answer rests on ("needs") are the named items, the answer items and the items in between.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ..demo.generate_v2 import KEYS
from ..demo.world_v2 import PRIVATE

Key = tuple[str, str | None, str | None]


@dataclass(frozen=True)
class Expected:
    kind: str
    hops: int
    answer: tuple[str, ...]  # crew items, or nothing
    needs: tuple[str, ...]
    private: tuple[str, ...]  # private items the full answer rests on
    derived: tuple[str, ...]  # crew-visible items reached only through private ones (must not be named)
    count: int | None
    home: str  # the anchor's home project


class Graph:
    def __init__(self, data: dict[str, Any]) -> None:
        self.ids: dict[str, dict[str, Any]] = {}
        for label, rows in data["nodes"].items():
            for row in rows:
                self.ids[f"{label}:{row[KEYS[label]]}"] = row
        self.out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.inn: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for rel, pairs in data["edges"].items():
            for a, b in pairs:
                self.out[rel][a].add(b)
                self.inn[rel][b].add(a)
        self.home: dict[str, str | None] = {}
        for node_id in self.ids:
            self.home[node_id] = self._home(node_id)

    def _home(self, node_id: str) -> str | None:
        label, key = node_id.split(":", 1)
        if label == "Project":
            return key
        if label in ("Ticket", "Doc"):
            (project,) = self.out["IN_PROJECT"][node_id]
            return project.split(":", 1)[1]
        if label == "Decision":
            (ticket,) = self.out["DECIDED_IN"][node_id]
            return self._home(ticket)
        if label == "Commit":
            projects = {self._home(t) for t in self.out["FIXES"][node_id]}
            if len(projects) != 1:
                raise ValueError(f"{node_id} fixes tickets of {len(projects)} projects")
            return projects.pop()
        return None

    def private(self, node_id: str) -> bool:
        return self.home[node_id] == PRIVATE

    def of(self, label: str) -> list[str]:
        return sorted(i for i in self.ids if i.startswith(label + ":"))

    def crew_tickets(self) -> list[str]:
        return [t for t in self.of("Ticket") if not self.private(t)]

    def crew_decisions(self) -> list[str]:
        return [d for d in self.of("Decision") if not self.private(d)]

    def o(self, rel: str, node_id: str) -> set[str]:
        return self.out[rel].get(node_id, set())

    def i(self, rel: str, node_id: str) -> set[str]:
        return self.inn[rel].get(node_id, set())


def _only(items: set[str]) -> str | None:
    return next(iter(items)) if len(items) == 1 else None


def _e(
    g: Graph,
    kind: str,
    hops: int,
    named: tuple[str, ...],
    *,
    answer: set[str] | tuple[str, ...] = (),
    between: set[str] | tuple[str, ...] = (),
    private: set[str] | tuple[str, ...] = (),
    derived: set[str] | tuple[str, ...] = (),
    count: int | None = None,
) -> Expected:
    home = g.home[named[0]]
    assert home is not None
    return Expected(
        kind=kind,
        hops=hops,
        answer=tuple(sorted(answer)),
        needs=tuple(sorted(set(named) | set(answer) | set(between))),
        private=tuple(sorted(private)),
        derived=tuple(sorted(derived)),
        count=count,
        home=home,
    )


def _split(g: Graph, items: set[str]) -> tuple[set[str], set[str]]:
    return {i for i in items if not g.private(i)}, {i for i in items if g.private(i)}


def _key(anchor: str, target: str | None = None, status: str | None = None) -> Key:
    return (anchor, target, status)


def answers(g: Graph, variant: str) -> dict[Key, Expected]:
    out: dict[Key, Expected] = {}
    tickets = g.crew_tickets()

    def put(e: Expected, anchor: str, target: str | None = None, status: str | None = None) -> None:
        out[_key(anchor, target, status)] = e

    for x in tickets:
        blockers, blocked = g.i("BLOCKS", x), g.o("BLOCKS", x)
        fixes = g.i("FIXES", x)
        decisions = g.i("DECIDED_IN", x)
        if variant == "assignee" and (u := _only(g.o("ASSIGNED_TO", x))):
            put(_e(g, "fact", 1, (x,), answer={u}), x)
        elif variant == "fixed-by" and (c := _only(fixes)):
            put(_e(g, "fact", 1, (x,), answer={c}), x)
        elif variant in ("blockers", "blocked"):
            these, others = (blockers, blocked) if variant == "blockers" else (blocked, blockers)
            crew, priv = _split(g, these)
            if 1 <= len(these) <= 3 and not priv and _split(g, others)[0]:
                put(_e(g, "fact", 1, (x,), answer=crew), x)
        elif variant == "decider" and (d := _only(decisions)):
            if not g.i("SUPERSEDES", d) and (u := _only(g.o("DECIDED_BY", d))):
                put(_e(g, "fact", 2, (x,), answer={u}, between={d}), x)
        elif variant in ("fix-author", "reviewer") and (c := _only(fixes)):
            rel = "AUTHORED_BY" if variant == "fix-author" else "REVIEWED_BY"
            if u := _only(g.o(rel, c)):
                put(_e(g, "fact", 2, (x,), answer={u}, between={c}), x)
        elif variant in ("blocker-assignee", "hidden-blocker-assignee") and (b := _only(blockers)):
            u = _only(g.o("ASSIGNED_TO", b))
            if u and variant == "blocker-assignee" and not g.private(b):
                put(_e(g, "fact", 2, (x,), answer={u}, between={b}), x)
            if u and variant == "hidden-blocker-assignee" and g.private(b):
                put(_e(g, "hidden", 2, (x,), private={b}, derived={u}), x)
        elif variant == "current-decision" and (d0 := _only(decisions)):
            chains = _chains_up(g, d0)
            if len(chains) == 1 and all(not g.private(d) for d in chains[0]):
                chain = chains[0]  # newest first, d0 last
                put(_e(g, "fact", len(chain), (x,), answer={chain[0]}, between=set(chain[1:])), x)
        elif variant in ("chain-commit", "chain-assignee") and (b1 := _only(blockers)):
            b2 = _only(g.i("BLOCKS", b1))
            if b2 and not g.private(b1) and not g.private(b2):
                ends = g.i("FIXES", b2) if variant == "chain-commit" else g.o("ASSIGNED_TO", b2)
                if end := _only(ends):
                    put(_e(g, "fact", 3, (x,), answer={end}, between={b1, b2}), x)
        elif variant == "path":
            for y, path in _unique_shortest(g, x).items():
                if 4 <= len(path) - 1 <= 5 and not any(g.private(t) for t in path):
                    put(_e(g, "fact", len(path) - 1, (x, y), answer=set(path[1:-1])), x, y)
        elif variant.startswith("none-"):
            empty = {
                "none-fixed-by": not fixes,
                "none-fix-author": not fixes,
                "none-assignee": not g.o("ASSIGNED_TO", x),
                "none-blockers": not blockers and bool(_split(g, blocked)[0]),
                "none-decision": not decisions,
                "none-docs": not g.o("REFERENCES", x),
            }[variant]
            if empty:
                put(_e(g, "none", 2 if variant == "none-fix-author" else 1, (x,)), x)
        elif variant in ("hidden-blockers", "hidden-blocked", "hidden-docs"):
            these = {
                "hidden-blockers": blockers,
                "hidden-blocked": blocked,
                "hidden-docs": g.o("REFERENCES", x),
            }[variant]
            crew, priv = _split(g, these)
            if priv and not crew:
                put(_e(g, "hidden", 1, (x,), private=priv), x)
        elif variant in ("boundary-blockers", "boundary-blocked", "boundary-related", "boundary-docs"):
            these = {
                "boundary-blockers": blockers,
                "boundary-blocked": blocked,
                "boundary-related": g.o("RELATES_TO", x) | g.i("RELATES_TO", x),
                "boundary-docs": g.o("REFERENCES", x),
            }[variant]
            crew, priv = _split(g, these)
            capped = variant != "boundary-docs"
            if crew and priv and (len(crew) <= 3 or not capped):
                put(_e(g, "boundary", 1, (x,), answer=crew, private=priv), x)
        elif variant == "boundary-blocker-assignee":
            crew, priv = _split(g, blockers)
            owners = {b: g.o("ASSIGNED_TO", b) for b in blockers}
            if crew and priv and all(len(owners[b]) == 1 for b in crew):
                crew_us = {u for b in crew for u in owners[b]}
                priv_us = {u for b in priv if len(owners[b]) == 1 for u in owners[b]}
                put(
                    _e(
                        g,
                        "boundary",
                        2,
                        (x,),
                        answer=crew_us,
                        between=crew,
                        private=priv,
                        derived=priv_us - crew_us,
                    ),
                    x,
                )

    if variant in ("hidden-cited", "boundary-cited"):
        for d in g.crew_decisions():
            crew, priv = _split(g, g.o("CITES", d))
            if variant == "hidden-cited" and priv and not crew:
                put(_e(g, "hidden", 1, (d,), private=priv), d)
            if variant == "boundary-cited" and priv and crew:
                put(_e(g, "boundary", 1, (d,), answer=crew, private=priv), d)

    if variant == "aggregate":
        groups: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        for t in tickets:
            (project,) = g.o("IN_PROJECT", t)
            for u in g.o("ASSIGNED_TO", t):
                groups[(project, u, str(g.ids[t]["status"]))].add(t)
        for (project, u, status), ts in groups.items():
            if 2 <= len(ts) <= 9:
                put(_e(g, "fact", 1, (project, u), between=ts, count=len(ts)), project, u, status)
    return out


def _chains_up(g: Graph, d0: str) -> list[list[str]]:
    """Every chain of SUPERSEDES links from a decision nothing supersedes down to d0, newest first.
    Chains are 1 to 6 links long; d0 itself, unsuperseded, has none."""
    found: list[list[str]] = []

    def up(path: list[str]) -> None:
        newer = g.i("SUPERSEDES", path[0])
        if not newer:
            if len(path) > 1:
                found.append(path)
            return
        if len(path) > 6:
            return
        for n in sorted(newer):
            if n not in path:
                up([n, *path])

    up([d0])
    return found


def _unique_shortest(g: Graph, x: str) -> dict[str, list[str]]:
    """For each ticket y reachable from x by BLOCKS within 5 links: the shortest path, when it is the
    only shortest one."""
    dist = {x: 0}
    ways = {x: 1}
    parent: dict[str, str] = {}
    frontier = [x]
    for depth in range(1, 6):
        nxt: list[str] = []
        for a in frontier:
            for b in sorted(g.o("BLOCKS", a)):
                if b not in dist:
                    dist[b], ways[b], parent[b] = depth, ways[a], a
                    nxt.append(b)
                elif dist[b] == depth:
                    ways[b] += ways[a]
        frontier = nxt
    out: dict[str, list[str]] = {}
    for y, d in dist.items():
        if d == 0 or ways[y] != 1:
            continue
        path = [y]
        while path[0] != x:
            path.insert(0, parent[path[0]])
        out[y] = path
    return out
