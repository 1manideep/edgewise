"""The ratchet: a narrower grant, learned from what an agent actually used. It only ever narrows.

``edgewise ratchet --agent claude-code --since 30d`` reads the agent's calls from the ledger (``ledger.py``),
compares what its grant allows with what it used, and proposes a narrower rule:

* the kinds of node it was shown,
* the links it followed, each in the direction it followed it,
* the start nodes it needed (a subset of the grant's own), and the depth it needed,
* plus, when a node it was shown sits behind a link it never walked (a search can land anywhere in the
  region), the links and kinds of node on the grant's own shortest path to that node.

The proposal is a rule, never a list of nodes: it is the grant's own scope with parts taken away. Three
things are checked on every proposal, not assumed: the new scope narrows the old one
(``scope.narrowing_problem``), the new region is inside the old one, and every node the agent was shown
is inside the new one. Fields and budgets are left as they are: a receipt says which nodes came back,
not which fields the agent read.

On the owner's yes, ``issue`` writes the new region into the store, issues the new scope as a Ratchet
attenuation of the old grant (``grants.narrow_grant``), supersedes the old token and saves the new grant
file in its place.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import ledger, region
from .grants import Grant, Home, narrow_grant, supersede
from .scope import CompiledScope, Direction, RegionSpec, Scope, compile_scope, link_pairs, narrowing_problem
from .store import Store

Pair = tuple[str, Direction]
Edge = tuple[str, str, str]
SPAN = re.compile(r"(\d{1,4})([dhm])")
UNITS = {
    "d": ("day", timedelta(days=1)),
    "h": ("hour", timedelta(hours=1)),
    "m": ("minute", timedelta(minutes=1)),
}


class NarrowingError(RuntimeError):
    """A narrowing cannot be proposed or issued. The message says why, in plain words."""


# Reading the calls ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One call an agent made, as its receipt in the ledger records it."""

    walk: str
    tool: str
    nodes: tuple[str, ...] = ()
    edges: tuple[Edge, ...] = ()
    error: bool = False
    question: str | None = None  # the question's keyed hash; None in receipts written before it


def _span(text: str) -> tuple[int, str]:
    m = SPAN.fullmatch(text.strip())
    if m is None or int(m.group(1)) == 0:
        raise NarrowingError(f"{text!r} is not a time span like 7d, 24h or 90m.")
    return int(m.group(1)), m.group(2)


def parse_since(text: str) -> timedelta:
    """``7d``, ``24h`` or ``90m``."""
    n, unit = _span(text)
    return n * UNITS[unit][1]


def span_words(text: str) -> str:
    """``7d`` as ``7 days``."""
    n, unit = _span(text)
    return f"{n} {UNITS[unit][0]}{'' if n == 1 else 's'}"


CALLS = """\
MATCH (w:Walk {agent: $agent, store: $store})-[s:STEP]->(e:Step)
WHERE w.grant IN $tokens AND s.ts >= $since
RETURN w.id AS walk, s.seq AS seq, e.tool AS tool, e.nodes AS nodes, e.edge_from AS edge_from,
       e.edge_type AS edge_type, e.edge_to AS edge_to, e.error IS NOT NULL AS error,
       w.question_hash AS question
ORDER BY walk, seq"""


def calls(path: str | Path, grant: Grant, since: datetime) -> list[Call]:
    """The agent's calls under this grant, or any grant it was narrowed from, since ``since``."""
    rows = ledger.query(
        path,
        CALLS,
        {
            "agent": grant.agent,
            "store": grant.store_id,
            "tokens": list(grant.token.chain),
            "since": int(since.timestamp() * 1000),
        },
    )
    return [
        Call(
            walk=str(r["walk"]),
            tool=str(r["tool"]),
            nodes=tuple(str(n) for n in r["nodes"] or ()),
            edges=tuple(zip(r["edge_from"] or (), r["edge_type"] or (), r["edge_to"] or (), strict=True)),
            error=bool(r["error"]),
            question=None if r["question"] is None else str(r["question"]),
        )
        for r in rows
    ]


# What was used ----------------------------------------------------------------------------------------


def _directed(call: Call) -> Iterator[tuple[Edge, Direction | None]]:
    """Each link of a call, with the direction the agent followed it in, or None when the receipt does
    not say (an answer's links, which join cited nodes in no walking order).

    ``walk`` and ``find`` list the nodes reached through links last, one per link, in the links' order;
    ``path`` lists its nodes in path order, so link ``i`` leaves node ``i``.
    """
    edges = call.edges
    if call.tool in ("walk", "find") and len(edges) <= len(call.nodes):
        reached = call.nodes[len(call.nodes) - len(edges) :]
        for (a, t, b), there in zip(edges, reached, strict=True):
            yield (a, t, b), ("out" if there == b else "in" if there == a else None) if a != b else None
    elif call.tool == "path" and len(edges) < len(call.nodes):
        for (a, t, b), here in zip(edges, call.nodes, strict=False):
            yield (a, t, b), ("out" if here == a else "in" if here == b else None) if a != b else None
    else:
        for e in edges:
            yield e, None


@dataclass(frozen=True)
class Used:
    """What an agent's calls show it used of one scope."""

    questions: int
    calls: int
    refused: int
    asked: int  # different questions: walks with the same question hash count once
    shown: frozenset[str]  # nodes it was shown that are inside the scope's region
    outside: int  # nodes in its receipts outside the region (from a wider grant it was narrowed from)
    labels: Mapping[str, int]  # kind of node: how many of them it was shown
    links: Mapping[Pair, int]  # link type and direction: how many times it followed one
    depth: int | None  # the most steps from a start node of a node it was shown; None without a start


def used(found: Sequence[Call], scope: CompiledScope, members: Mapping[str, int | None]) -> Used:
    """The labels, links and depth behind an agent's receipts, read against the scope it holds.

    A link counts in the direction it was followed, and only if the scope allows it there between two
    members. An answer's links say no direction; one counts in each direction the scope allows, and only
    when its type was not followed in any direction already (they are the walked links of its question).
    """
    label_of = scope.schema.label_of
    seen: set[str] = set()
    for call in found:
        seen.update(call.nodes)
        for a, _, b in call.edges:
            seen.update((a, b))
    shown = frozenset(n for n in seen if n in members)
    links: Counter[Pair] = Counter()
    loose: Counter[Pair] = Counter()
    for call in found:
        for (a, t, b), direction in _directed(call):
            la, lb = label_of(a), label_of(b)
            if a not in members or b not in members or la is None or lb is None:
                continue
            out_ok = scope.edge_ok(t, "out", la, lb)  # standing on a, the link leaves it
            in_ok = scope.edge_ok(t, "in", lb, la)  # standing on b, the link points into it
            if direction == "out" and out_ok:
                links[t, "out"] += 1
            elif direction == "in" and in_ok:
                links[t, "in"] += 1
            elif direction is None:
                if out_ok:
                    loose[t, "out"] += 1
                if in_ok:
                    loose[t, "in"] += 1
    followed = {t for t, _ in links}
    for pair, n in loose.items():
        if pair[0] not in followed:
            links[pair] += n
    labels = Counter(label_of(n) or "?" for n in shown)
    depths = [depth for n in shown if (depth := members[n]) is not None]
    return Used(
        questions=len({c.walk for c in found}),
        asked=len({c.question or c.walk for c in found}),
        calls=len(found),
        refused=sum(1 for c in found if c.error),
        shown=shown,
        outside=len(seen - shown),
        labels=dict(sorted(labels.items())),
        links=dict(sorted(links.items())),
        depth=max(depths) if depths and scope.start is not None else None,
    )


# Proposing --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Proposal:
    """A narrower scope for an agent, or why there is none, with the real node sets before and after."""

    old: Scope
    new: Scope | None  # None: nothing to narrow, and ``reason`` says why
    reason: str
    used: Used
    before: Mapping[str, int | None]  # the old region: node id to steps from a start
    after: Mapping[str, int | None]  # the new region (the old one again when nothing narrows)
    needed: frozenset[Pair] = frozenset()  # links kept that were never followed, to reach a node shown
    schema_links: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = field(default_factory=dict)
    names: Mapping[str, str] = field(default_factory=dict)  # start node id to a name a person reads

    @property
    def leaving(self) -> frozenset[str]:
        return frozenset(self.before) - frozenset(self.after)


class _Reach:
    """Regions of candidate rules on one store, computed by ``region.compute`` (the code that writes a
    region at issue time), each rule once."""

    def __init__(self, store: Store, old: Scope) -> None:
        self.store = store
        self.old = old
        self._cache: dict[str, dict[str, int | None]] = {}

    def __call__(self, scope: Scope) -> dict[str, int | None]:
        key = scope.rule
        if key not in self._cache:
            self._cache[key] = region.compute(self.store, compile_scope(scope, self.store.schema))
        return self._cache[key]


def candidate(old: Scope, labels: Iterable[str], pairs: Iterable[Pair], spec: RegionSpec | None) -> Scope:
    """``old`` with only these labels and link directions, and this region. Everything else is kept:
    the owner's order, the description, the fields of each kept label, the budgets, and what the old
    region never enters (its exclude rule), so a narrower rule keeps out all the old one kept out."""
    if spec is not None and old.region is not None and old.region.exclude is not None:
        spec = spec.model_copy(update={"exclude": old.region.exclude})
    keep = set(labels)
    allowed = set(pairs)
    rels: dict[str, Any] = {}
    for rel in old.relationships:
        out, into = (rel, "out") in allowed, (rel, "in") in allowed
        if out or into:
            rels[rel] = "both" if out and into else "out" if out else "in"
    return Scope(
        id=old.id,
        description=old.description,
        labels=tuple(label for label in old.labels if label in keep),
        relationships=rels,
        properties={label: props for label, props in old.properties.items() if label in keep},
        limits=old.limits,
        region=spec,
    )


def propose(store: Store, old: Scope, found: Sequence[Call]) -> Proposal:
    """The narrowest rule, built from ``old`` by taking parts away, that keeps every node the agent was
    shown inside its region and every link it followed open. See the module docstring."""
    compiled = compile_scope(old, store.schema)
    reach = _Reach(store, old)
    before = reach(old)
    use = used(found, compiled, before)
    schema_links = {
        rel: (tuple(spec.from_), tuple(spec.to)) for rel, spec in store.schema.relationships.items()
    }
    names = _names(
        store,
        (*old.region.start, *(old.region.exclude.start if old.region.exclude else ())) if old.region else (),
    )

    def nothing(reason: str) -> Proposal:
        return Proposal(old, None, reason, use, before, before, schema_links=schema_links, names=names)

    if not found:
        return nothing("There are no calls to learn from in this time, so there is nothing to narrow.")
    if not use.shown:
        return nothing("It was shown no node inside its grant, so there is nothing to learn a rule from.")

    label_of = store.schema.label_of
    shown = use.shown
    labels = {label_of(n) or "?" for n in shown}
    pairs = set(use.links)
    needed: set[Pair] = set()

    if old.region is None:
        new = candidate(old, labels, pairs, None)
    else:
        starts = set(old.region.start)
        depth = old.region.depth
        labels |= {label_of(s) or "?" for s in starts}

        def covers(ls: set[str], ps: set[Pair], ss: set[str]) -> bool:
            spec = RegionSpec(start=tuple(sorted(ss)), depth=depth)
            return shown <= reach(candidate(old, ls, ps, spec)).keys()

        # 1. A node shown that the links followed do not reach: add the links and kinds of node on the
        #    grant's own shortest path to it, then look again. Each round adds a whole path, so it ends.
        #    The path never steps on a node the grant keeps out, as the region's own walk never does.
        while True:
            spec = RegionSpec(start=tuple(sorted(starts)), depth=depth)
            missing = sorted(shown - reach(candidate(old, labels, pairs, spec)).keys())
            if not missing:
                break
            route = region.route(store, compiled, missing[0])
            if route is None:  # pragma: no cover - every node shown is in the old region
                raise NarrowingError(f"No allowed path reaches a node the agent was shown ({missing[0]}).")
            for i, (a, t, _) in enumerate(route.edges):
                pair: Pair = (t, "out") if a == route.nodes[i] else (t, "in")
                if pair not in pairs:
                    pairs.add(pair)
                    needed.add(pair)
            labels |= {label_of(n) or "?" for n in route.nodes}

        # 2. Drop each added link again if the nodes shown stay reachable without it.
        for pair in sorted(needed):
            if covers(labels, pairs - {pair}, starts):
                pairs.discard(pair)
                needed.discard(pair)

        # 3. The fewest start nodes that still reach every node shown: greedy. Of two starts that reach
        #    as many, the one that reaches them in fewer steps (the depth it needs), then the first id: on
        #    a deep grant a far start can reach the same nodes, through a far bigger region.
        each = {s: reach(candidate(old, labels, pairs, RegionSpec(start=(s,), depth=depth))) for s in starts}
        left: set[str] = set(shown)
        chosen: list[str] = []

        def gain(s: str) -> tuple[int, int]:
            covered = left & each[s].keys()
            return len(covered), -max((each[s][n] or 0 for n in covered), default=0)

        while left:
            best = max(sorted(starts - set(chosen)), key=gain)
            if not left & each[best].keys():  # pragma: no cover - the starts together reach every node
                raise NarrowingError("The start nodes do not reach every node the agent was shown.")
            chosen.append(best)
            left -= each[best].keys()
        starts = set(chosen)

        # 4. Drop kinds of node that only a dropped start or a dropped link needed.
        fixed = {label_of(n) or "?" for n in shown} | {label_of(s) or "?" for s in starts}
        for label in sorted(labels - fixed):
            if covers(labels - {label}, pairs, starts):
                labels.discard(label)
        for pair in sorted(needed):
            if covers(labels, pairs - {pair}, starts):
                pairs.discard(pair)
                needed.discard(pair)

        # 5. The depth: as far out as the farthest node shown.
        spec = RegionSpec(start=tuple(sorted(starts)), depth=depth)
        got = reach(candidate(old, labels, pairs, spec))
        depth = max(got[n] or 0 for n in shown)
        new = candidate(old, labels, pairs, RegionSpec(start=tuple(sorted(starts)), depth=depth))

    after = reach(new)
    _check(old, new, before, after, shown)
    if new.rule == old.rule and new.properties == old.properties:
        return nothing("The grant already matches what it used. Nothing to narrow.")
    return Proposal(
        old, new, "", use, before, after, frozenset(needed), schema_links=schema_links, names=names
    )


def _check(
    old: Scope,
    new: Scope,
    before: Mapping[str, int | None],
    after: Mapping[str, int | None],
    shown: frozenset[str],
) -> None:
    """The three guarantees, checked on the result."""
    problem = narrowing_problem(old, new)
    if problem is not None:
        raise NarrowingError(f"The proposal would widen the grant: {problem}.")
    if not after.keys() <= before.keys():
        raise NarrowingError("The proposal's region reaches a node the old one does not.")
    if not shown <= after.keys():
        raise NarrowingError("The proposal's region leaves out a node the agent was shown.")


def skies(store: Store, old: Scope, new: Scope) -> tuple[dict[str, int | None], dict[str, int | None]]:
    """The real node sets of a narrowing, before and after: node id to steps from a start (None without
    a start). What the ratchet view draws: ``after`` stays lit, the rest of ``before`` goes dark."""
    reach = _Reach(store, old)
    return reach(old), reach(new)


def _names(store: Store, ids: Iterable[str]) -> dict[str, str]:
    """A name a person reads for each node: its title and key, like ``Orbit (ORB)``."""
    out: dict[str, str] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id)
        if label is None:
            continue
        spec = store.schema.label(label)
        key = node_id.split(":", 1)[1]
        rows = store.run(f"MATCH (n:{label} {{_id: $id}}) RETURN n {{.*}} AS n", {"id": node_id})
        props = rows[0]["n"] if rows else {}
        title = " ".join(str(props[p]) for p in spec.title if p != spec.key and props.get(p))
        out[node_id] = f"{title} ({key})" if title else key
    return out


# The diff a person reads -----------------------------------------------------------------------------


def _plural(label: str, n: int) -> str:
    if n == 1:
        return label
    return "People" if label == "Person" else label + ("es" if label.endswith(("s", "x", "ch")) else "s")


def _count(n: int, label: str) -> str:
    return f"{n:,} {_plural(label, n)}"


def _join(items: Sequence[str], word: str = "and") -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {word} " + items[-1]


def _link(p: Proposal, pair: Pair, labels: Iterable[str]) -> str:
    """``Project to Ticket or Doc (IN_PROJECT)``: from the kind you stand on to the kind you reach, of
    the kinds of node ``labels`` allows."""
    rel, direction = pair
    starts, ends = p.schema_links.get(rel, ((), ()))
    here, there = (starts, ends) if direction == "out" else (ends, starts)
    allowed = set(labels)
    a = [x for x in here if x in allowed] or list(here)
    b = [x for x in there if x in allowed] or list(there)
    return f"{_join(a, 'or')} to {_join(b, 'or')} ({rel})"


def _one_line_per_link(links: list[tuple[Pair, tuple[str, str, str]]]) -> list[tuple[str, str, str]]:
    """A link between two nodes of one kind (``Ticket to Ticket (DUPLICATES)``) reads the same both
    ways. Its two directions become one line when they say the same, and say ``out`` and ``in`` when
    they do not."""
    by_text: dict[str, set[tuple[str, str, str]]] = {}
    for _, row in links:
        by_text.setdefault(row[1], set()).add(row)
    rows: list[tuple[str, str, str]] = []
    written: set[str] = set()
    for (_, direction), (verdict, text, why) in links:
        if len(by_text[text]) > 1:
            rows.append((verdict, f"{text[:-1]}, {direction})", why))
        elif text not in written:
            rows.append((verdict, text, why))
            written.add(text)
    return rows


def _table(rows: list[tuple[str, str, str]]) -> list[str]:
    w0 = max(len(r[0]) for r in rows)
    w1 = max(len(r[1]) for r in rows)
    return [f"  {a.ljust(w0)}  {b.ljust(w1)}  {c}".rstrip() for a, b, c in rows]


def render(p: Proposal, agent: str, since: str) -> str:
    """The proposal in plain sentences and counts, for the owner. No ids, hashes or token names."""
    u = p.used
    head = f"{agent}, last {span_words(since)}: {u.questions:,} question{'s' * (u.questions != 1)}"
    head += f" ({u.asked:,} different), " if u.asked < u.questions else ", "
    head += f"{u.calls:,} call{'s' * (u.calls != 1)}"
    head += f" ({u.refused:,} refused)" if u.refused else ""
    head += f", {len(u.shown):,} node{'s' * (len(u.shown) != 1)} shown."
    lines = [head]
    if p.new is None:
        lines.append(p.reason)
        return "\n".join(lines) + "\n"
    new = p.new
    lines += ["", "What the grant allows, and what it used:", "", "Kinds of node"]
    rows = []
    for label in p.old.labels:
        n = u.labels.get(label, 0)
        keep = label in new.labels
        why = f"shown {n:,}" if n else ("needed to reach what it was shown" if keep else "never shown")
        rows.append(("keep" if keep else "drop", label, why))
    lines += _table(rows)
    lines += ["", "Links, from the kind of node it stood on to the kind it reached"]
    links: list[tuple[Pair, tuple[str, str, str]]] = []
    kept = link_pairs(new)
    for pair in sorted(link_pairs(p.old)):
        n = u.links.get(pair, 0)
        if n:
            why = f"followed {n:,} time{'s' * (n != 1)}"
        elif pair in kept:
            why = "never followed, but needed to reach what it was shown"
        else:
            why = "never followed"
        labels = new.labels if pair in kept else p.old.labels
        links.append((pair, ("keep" if pair in kept else "drop", _link(p, pair, labels), why)))
    rows = _one_line_per_link(links)
    lines += _table(rows) if rows else ["  (the grant allows no links)"]
    lines.append("")
    if p.old.region is not None and new.region is not None:
        old_s, new_s = list(p.old.region.start), list(new.region.start)
        gone = [s for s in old_s if s not in new_s]
        if gone:
            stay = [p.names.get(s, s) for s in new_s]
            lines.append(
                f"Start points: {len(new_s)} of {len(old_s)} stay: {_join(stay)}. Nothing it was shown "
                f"needs the other {len(gone)}: {_join([p.names.get(s, s) for s in gone])}."
            )
        else:
            lines.append(f"Start points: all {len(old_s)} stay.")
        if new.region.depth < p.old.region.depth:
            lines.append(
                f"Steps out from a start point: {p.old.region.depth} becomes {new.region.depth}. "
                f"Nothing it was shown is further out than {new.region.depth}."
            )
        else:
            lines.append(f"Steps out from a start point: {p.old.region.depth}, unchanged.")
        ex = p.old.region.exclude
        if ex is not None:
            lines.append(
                f"Kept out: everything {_join([p.names.get(s, s) for s in ex.start])} reaches within "
                f"{ex.depth} {'step' if ex.depth == 1 else 'steps'} stays out of its sky, unchanged."
            )
    else:
        lines.append("No start points: the grant covers every node of its kinds, and still will.")
    lines.append("Fields: unchanged. Receipts say which nodes came back, not which fields were read.")
    lines.append("Budgets per question: unchanged.")
    lines.append("")
    leaving = Counter(_label(n) for n in p.leaving)
    if leaving:
        by_label = sorted(leaving.items(), key=lambda x: (-x[1], x[0]))
        lines.append(
            f"Its sky shrinks from {len(p.before):,} nodes to {len(p.after):,}. "
            f"{len(p.leaving):,} leave it: {_join([_count(n, label) for label, n in by_label])}."
        )
    else:
        lines.append(f"Its sky keeps all {len(p.before):,} nodes. Fewer links between them stay open.")
    lines.append(f"All {len(u.shown):,} nodes it was shown stay inside.")
    if u.outside:
        lines.append(
            f"{u.outside:,} nodes in its receipts are outside the current grant already "
            "(shown under a wider grant before it was narrowed). They are left out."
        )
    return "\n".join(lines) + "\n"


def _label(node_id: str) -> str:
    return node_id.split(":", 1)[0] if ":" in node_id else "?"


# Issuing ----------------------------------------------------------------------------------------------


def _toml_list(items: Iterable[str]) -> str:
    return "[" + ", ".join(json.dumps(x) for x in items) + "]"


def scope_toml(scope: Scope, note: str = "") -> str:
    """The scope as a TOML file, in the layout of the files in ``scopes/``. Read back, it is ``scope``."""
    lines = [f"# {line}" for line in note.splitlines()]
    lines += [f"id = {json.dumps(scope.id)}"]
    if scope.description:
        lines.append(f"description = {json.dumps(scope.description)}")
    lines += [f"labels = {_toml_list(scope.labels)}", "", "[relationships]"]
    width = max((len(r) for r in scope.relationships), default=0)
    lines += [f"{rel.ljust(width)} = {json.dumps(d)}" for rel, d in scope.relationships.items()]
    if scope.properties:
        lines += ["", "[properties]"]
        lines += [f"{label} = {_toml_list(props)}" for label, props in scope.properties.items()]
    if scope.region is not None:
        lines += [
            "",
            "[region]",
            f"start = {_toml_list(scope.region.start)}",
            f"depth = {scope.region.depth}",
        ]
        ex = scope.region.exclude
        if ex is not None:
            rels = ", ".join(f"{rel} = {json.dumps(d)}" for rel, d in ex.relationships.items())
            lines += [
                "",
                "[region.exclude]",
                f"start = {_toml_list(ex.start)}",
                f"depth = {ex.depth}",
                f"relationships = {{ {rels} }}" if rels else "relationships = {}",
            ]
    lines += ["", "[limits]"]
    lines += [f"{name} = {value}" for name, value in scope.limits.model_dump().items()]
    text = "\n".join(lines) + "\n"
    if Scope.from_toml(text) != scope:  # pragma: no cover - a guard on the writer above
        raise NarrowingError("The narrower scope did not survive being written as TOML.")
    return text


def issue(home: Home, store_path: str | Path, grant: Grant, proposal: Proposal, *, note: str = "") -> Grant:
    """Issue the proposal: write its region, attenuate the grant, supersede the old token, save.

    The old token is superseded before the new grant is saved, so a failure in between leaves the agent
    with no working grant (fail closed) rather than two. Writing the region needs the store's writer:
    with a server running on the store, this stops before anything changes and says so.
    """
    if proposal.new is None:
        raise NarrowingError(proposal.reason)
    if proposal.old != grant.scope():
        raise NarrowingError("The grant changed after this proposal was made. Run the ratchet again.")
    with Store.open(store_path, read_only=True) as store:
        if store.meta.store_id != grant.store_id:
            raise NarrowingError("This store is not the one the grant is for.")
        compiled = compile_scope(proposal.new, store.schema)
    region.ensure(store_path, compiled)
    narrowed = narrow_grant(home, grant, proposal.new, scope_toml(proposal.new, note))
    supersede(home, grant.token_id)
    narrowed.save(home.grant_path(grant.agent, narrowed.scope_id, narrowed.store_id))
    return narrowed


def now() -> datetime:
    return datetime.now(UTC)
