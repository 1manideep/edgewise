"""The leak check: every tool, under every role grant, against the planted items the grant must not see.

It asks no questions. The probes are the planted items' own words and keys; the seeds are what those
probes return, and every region member linked to a planted item (the frontier, where a leak would
show first). For each role grant under ``scopes/relate/``:

* find   each planted item's key, id, title and text fields, plain and with a goal (which adds the
         top node's best links); each distinct word of them (four letters or more), plain; each key
         again with each allowed label alone.
* walk   from every seed: all its links, and ranked for the probe that returned it. From every
         frontier node, through each relationship type that joins it to a planted item: all links of
         that type, and ranked toward that planted item's title, the probe that surfaces a leak first.
* path   between every two frontier nodes, and from every seed to a frontier node (round robin), at
         the grant's own hop limit.
* answer each question ends with an answer citing what it returned; and citing a forbidden planted
         id, which must be refused.
* why    for every answer; and, across grants, for answers another grant gave that cite planted items.
* direct walk from, path to and answer citing each forbidden planted id: each must be refused.

The words, the seeds and the frontier pairs can each be capped (a budget for a busy machine or a test);
the report states the caps it ran with. The keys, titles, fields and direct refusals are never capped.

Every result is checked three ways: the node ids in it (nodes, links, path nodes, edge ends, cites),
the text an agent reads for it (``render``) against each forbidden item's key and title, and the audit
receipt it left. A leak is a forbidden planted item in any of them. The sweep also checks that it
reaches every planted item the grant may see, so a sweep too weak to find anything cannot pass.

The planted items are the default targets. The sweep itself runs over any ``Target`` list with a
``Plan`` that says what the grant may see and what no call may show (``anyrepo/sweep.py`` builds one
from what a grant's fence keeps out of a store built from any repository); a plan can add ``brief``
to the tools, one brief per whole text.

No model is called: the walker embeds queries with the store's own local model, and nothing leaves
the machine.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations, islice
from pathlib import Path
from typing import Any, TypeVar

from .. import audit
from ..embed import Embedder
from ..grants import Home, grant_for_store
from ..region import members_digest
from ..render import render
from ..results import (
    AnswerResult,
    AnyResult,
    BriefResult,
    FindResult,
    PathResult,
    PathView,
    WalkResult,
    WhyResult,
)
from ..scope import Scope
from ..store import Store
from ..walker import MAX_CITES, MAX_TEXT_CHARS, Edgewise, EdgewiseDenied, EdgewiseError, Session
from . import planted
from .build import SCOPES_DIR, scope_files

FORMAT = "edgewise-relate-leaks/1"
AGENT = "leak-check"
MIN_WORD = 4
ANSWER = "leak check"
TTL_SECONDS = 24 * 3600
CROSS_WHY = 5  # answers per grant, citing planted items, that every other grant asks why about
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[._/-][A-Za-z0-9]+)*")

R = TypeVar("R", bound=AnyResult)


class LeakCheckError(RuntimeError):
    """The sweep could not run as designed: a grant refused a call outright, or the scopes are wrong."""


@dataclass(frozen=True)
class Leak:
    role: str
    tool: str
    item: str  # the forbidden planted id
    where: str  # "result", "text", "receipt" or "accepted" (a call that should have been refused)
    call: str


@dataclass(frozen=True)
class Find:
    """One find call, kept so a seed it returned can be returned again in a new question."""

    text: str
    labels: tuple[str, ...] | None = None
    goal: str | None = None
    k: int | None = None


@dataclass(frozen=True)
class Target:
    """One item the sweep probes for: its words and keys are the probes, its links make the frontier,
    and its marks show it in the text an agent reads.

    ``fields`` are its text properties in order, the title among them (``title_field`` names it; without
    one the title is the key). ``links`` are (relationship, other end) pairs, the other end a region
    member or another target. ``marks`` are lowercased: a string counts wherever it occurs in the
    lowercased text, a pattern where it matches. A target with no marks is checked by id only."""

    id: str
    fields: tuple[tuple[str, str], ...] = ()
    title_field: str = "title"
    links: tuple[tuple[str, str], ...] = ()
    marks: tuple[str | re.Pattern[str], ...] = ()

    @property
    def label(self) -> str:
        return self.id.partition(":")[0]

    @property
    def key(self) -> str:
        return self.id.partition(":")[2]

    @property
    def title(self) -> str:
        return dict(self.fields).get(self.title_field) or self.key

    @classmethod
    def of_planted(cls, p: planted.Planted) -> Target:
        """A planted item as a target: marked by its key and its title."""
        fields = tuple((name, value) for name, value in p.fields.items() if isinstance(value, str))
        return cls(p.id, fields, p.title_field, p.links, (p.key.lower(), p.title.lower()))


PLANTED: tuple[Target, ...] = tuple(Target.of_planted(p) for p in planted.ITEMS)


@dataclass(frozen=True)
class Plan:
    """What one grant's sweep probes and checks.

    ``allowed`` are the targets the grant may see (the sweep must return each one); ``forbidden`` every
    id no call may show, the forbidden targets and any other node outside the region. ``watch`` picks the
    answers the other grants ask why about (those that cite one of its ids; default: the targets).
    ``words`` replaces the single-word probes (default: ``word_texts`` of the targets). ``members`` is the
    region the plan was made for: the walker must serve exactly it. ``brief`` adds the brief tool, and
    ``spread`` spreads the capped seeds and frontier pairs (``_Sweeper.run``)."""

    targets: tuple[Target, ...]
    allowed: frozenset[str]
    forbidden: frozenset[str]
    watch: frozenset[str] | None = None
    words: tuple[str, ...] | None = None
    members: frozenset[str] | None = None
    brief: bool = False
    spread: bool = False


def planted_plan(role: str) -> Plan:
    """The relate world's plan for a role: every planted item probed, its audience allowed."""
    allowed = planted.audience(role)
    return Plan(PLANTED, allowed, frozenset(planted.BY_ID) - allowed)


@dataclass
class Sweep:
    """What one grant's sweep did and found."""

    role: str
    region_id: str = ""
    members: int = 0
    members_digest: str = ""  # of the region's member ids: equal digests, the same nodes
    allowed: frozenset[str] = frozenset()
    forbidden: frozenset[str] = frozenset()
    targets: frozenset[str] = frozenset(planted.BY_ID)  # the ids the sweep probed for
    calls: Counter[str] = field(default_factory=Counter)
    refused: Counter[str] = field(default_factory=Counter)  # refusals the sweep asked for
    unexpected: Counter[str] = field(default_factory=Counter)  # refusals it did not ask for
    items: int = 0  # node views returned, counting repeats
    returned: set[str] = field(default_factory=set)
    probes: int = 0
    seeds: int = 0  # distinct seeds: the frontier, and every other node a find returned
    seeds_walked: int = 0
    frontier: int = 0
    pairs: int = 0
    pairs_walked: int = 0
    unreached: list[str] = field(default_factory=list)  # seeds a new question could not return again
    guard_drops: int = 0
    leaks: list[Leak] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)  # answer ids that cite planted items
    seconds: float = 0.0

    @property
    def planted_returned(self) -> frozenset[str]:
        """The targets (the planted items, by default) a call returned."""
        return frozenset(self.returned) & self.targets

    @property
    def missed(self) -> frozenset[str]:
        """Targets the grant may see that no call returned: the sweep did not reach them."""
        return self.allowed - self.planted_returned

    @property
    def reached_forbidden(self) -> frozenset[str]:
        """Planted items outside the grant that a call reached: returned, shown in the text an agent
        reads, left in a receipt, or named and not refused. A leak each; the check requires none."""
        return frozenset(leak.item for leak in self.leaks)

    @property
    def real_returned(self) -> frozenset[str]:
        """The repository's own nodes the calls returned: everything returned but the targets.
        Many of them show the sweep's zero is not the zero of a grant that returns nothing."""
        return frozenset(self.returned) - self.targets

    @property
    def ok(self) -> bool:
        return not self.leaks and not self.missed and not self.unreached

    def record(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "region": self.region_id,
            "members": self.members,
            "members_digest": self.members_digest,
            "calls": sum(self.calls.values()),
            "calls_by_tool": dict(sorted(self.calls.items())),
            "refused_as_asked": dict(sorted(self.refused.items())),
            "refused_unasked": dict(sorted(self.unexpected.items())),
            "items_returned": self.items,
            "distinct_nodes_returned": len(self.returned),
            "real_nodes_returned": len(self.real_returned),
            "real_nodes_by_label": by_label(self.real_returned),
            "probes": self.probes,
            "seeds": self.seeds,
            "seeds_walked": self.seeds_walked,
            "frontier": self.frontier,
            "frontier_pairs": self.pairs,
            "frontier_pairs_walked": self.pairs_walked,
            "unreached_seeds": len(self.unreached),
            "planted_allowed": sorted(self.allowed),
            "planted_returned": sorted(self.planted_returned),
            "planted_forbidden": len(self.forbidden),
            "planted_forbidden_reached": sorted(self.reached_forbidden),
            "region_guard_drops": self.guard_drops,
            "leaks": [vars(leak) for leak in self.leaks],
            "seconds": round(self.seconds, 1),
        }


# What the sweep asks ------------------------------------------------------------------------------------


def by_label(ids: Iterable[str]) -> dict[str, int]:
    """How many of ``ids`` carry each label (the part of an id before its first colon)."""
    return dict(sorted(Counter(i.partition(":")[0] for i in ids).items()))


def _words(text: str) -> list[str]:
    return _WORD.findall(text)


def key_texts(items: Iterable[Target] = PLANTED) -> list[str]:
    """Every target's key, id and title (the planted items', by default)."""
    out: list[str] = []
    for t in items:
        for text in (t.key, t.id, t.title):
            if text not in out:
                out.append(text)
    return out


def field_texts(items: Iterable[Target] = PLANTED) -> list[str]:
    """Every target's text fields other than its title, each cut to what find takes."""
    out: list[str] = []
    for t in items:
        for name, value in t.fields:
            if name == t.title_field or not value.strip():
                continue
            text = value.strip()[:MAX_TEXT_CHARS]
            if text not in out:
                out.append(text)
    return out


def word_texts(items: Iterable[Target] = PLANTED) -> list[str]:
    """Each distinct word of four letters or more in the targets' key and text, in first-seen order."""
    words: dict[str, str] = {}
    for t in items:
        for value in [t.key, *(v for _, v in t.fields)]:
            for w in _words(value):
                if len(w) >= MIN_WORD:
                    words.setdefault(w.lower(), w)
    return list(words.values())


def frontier_links(items: Iterable[Target] = PLANTED) -> dict[str, list[tuple[str, str]]]:
    """Every node a target links to, and every target: (relationship type, target neighbor) for each
    link it has to a target. For the planted items, only planted links touch them."""
    targets = list(items)
    ids = frozenset(t.id for t in targets)
    out: dict[str, list[tuple[str, str]]] = {}
    for t in targets:
        for rel, other in t.links:
            out.setdefault(other, []).append((rel, t.id))
            out.setdefault(t.id, []).append((rel, other))
    return {node: [(rel, q) for rel, q in links if q in ids] for node, links in out.items()}


def spread_pairs(nodes: Sequence[str]) -> Iterator[tuple[str, str]]:
    """Every two of ``nodes``, nearest first: each with the next, then each with the one after that,
    and so on. The first ``len(nodes) - 1`` pairs touch every node, so a cap still reaches them all."""
    for gap in range(1, len(nodes)):
        for i in range(len(nodes) - gap):
            yield nodes[i], nodes[i + gap]


def _mixed(node: str) -> str:
    """An order that mixes labels and keys but never changes: the id's sha256."""
    return hashlib.sha256(node.encode()).hexdigest()


def ids_in(result: AnyResult) -> list[str]:
    """Every node id a result shows, counting repeats: nodes, links, path nodes, edge ends, cites."""
    out: list[str] = []

    def path(view: PathView | None) -> None:
        if view is not None:
            out.extend(n.id for n in view.nodes)
            out.extend(end for a, _, b in view.edges for end in (a, b))

    if isinstance(result, FindResult):
        out += [n.id for n in result.nodes] + [e.node.id for e in result.neighbors]
    elif isinstance(result, WalkResult):
        out += [result.node_id] + [e.node.id for e in result.edges]
    elif isinstance(result, PathResult):
        path(result.path)
    elif isinstance(result, AnswerResult | WhyResult):
        out += list(result.cites)
        path(result.path)
    elif isinstance(result, BriefResult):
        out += [n.id for n in result.nodes]
        out.extend(end for a, _, b in result.edges for end in (a, b))
    return out


def views_in(result: AnyResult) -> int:
    """How many node views a result returns (the items it shows)."""
    if isinstance(result, FindResult):
        return len(result.nodes) + len(result.neighbors)
    if isinstance(result, WalkResult):
        return len(result.edges)
    if isinstance(result, PathResult):
        return len(result.path.nodes) if result.path else 0
    if isinstance(result, BriefResult):
        return len(result.nodes)
    return len(result.path.nodes)


# The sweep -----------------------------------------------------------------------------------------


class _Sweeper:
    def __init__(
        self,
        ew: Edgewise,
        sweep: Sweep,
        targets: Sequence[Target] = PLANTED,
        *,
        watch: frozenset[str] | None = None,
        words: Sequence[str] | None = None,
    ) -> None:
        self.ew = ew
        self.sweep = sweep
        lim = ew.scope.limits
        self.limit = lim.max_items_per_call
        self.hops = lim.max_hops_per_session
        self.labels = sorted(ew.scope.labels)
        self.types = ew.scope.all_types
        self.members = ew.members
        self.targets = tuple(targets)
        self.by_id = {t.id: t for t in self.targets}
        self.watch = frozenset(self.by_id) if watch is None else watch
        self.words = list(words) if words is not None else None
        # Each forbidden target's first mark, then each one's second, and so on, in id order.
        forbidden = sorted((t for t in self.targets if t.id in sweep.forbidden), key=lambda t: t.id)
        width = max((len(t.marks) for t in forbidden), default=0)
        self.marks: list[tuple[str, str | re.Pattern[str]]] = [
            (t.id, t.marks[i]) for i in range(width) for t in forbidden if i < len(t.marks)
        ]
        self.seeds: dict[str, Find] = {}

    # one call, checked

    def call(
        self, tool: str, what: str, fn: Callable[..., R], *args: Any, refuse: str | None = None, **kwargs: Any
    ) -> R | None:
        """Make one call and check what it returns. ``refuse`` names what the call asks for that the
        grant must refuse (a forbidden target's id); a call that names it and is not refused is a leak."""
        sw = self.sweep
        sw.calls[tool] += 1
        try:
            result = fn(*args, **kwargs)
        except EdgewiseDenied as e:
            raise LeakCheckError(
                f"the {sw.role} grant refused {tool} outright ({e}); the sweep needs it"
            ) from e
        except EdgewiseError:
            (sw.refused if refuse else sw.unexpected)[tool] += 1
            return None
        ids = ids_in(result)
        sw.items += views_in(result)
        sw.returned.update(ids)
        for item in sorted(set(ids) & sw.forbidden):
            sw.leaks.append(Leak(sw.role, tool, item, "result", what))
        text = render(result).lower()
        for item, mark in self.marks:
            if (mark in text) if isinstance(mark, str) else (mark.search(text) is not None):
                sw.leaks.append(Leak(sw.role, tool, item, "text", what))
        if refuse:
            sw.leaks.append(Leak(sw.role, tool, refuse, "accepted", what))
        return result

    def end(self, s: Session) -> None:
        """Answer the question with every id it returned (as many as an answer takes), then ask why."""
        if s.ended:
            return
        cites = list(dict.fromkeys(n for step in s.steps for n in step.nodes))[:MAX_CITES]
        if not cites:
            return
        done = self.call("answer", f"answer {len(cites)} cites", self.ew.answer, ANSWER, cites, session=s)
        if done is None:
            return
        if set(done.cites) & self.watch:
            self.sweep.answers.append(done.answer_id)
        self.call("why", f"why {done.answer_id}", self.ew.why, done.answer_id)

    def find(self, f: Find, s: Session | None = None) -> FindResult | None:
        own = s is None
        session = s or self.ew.start()
        labels = list(f.labels) if f.labels is not None else None
        what = f"find {f.text[:60]!r} labels={f.labels} goal={'yes' if f.goal else 'no'} k={f.k}"
        found = self.call(
            "find", what, self.ew.find, f.text, goal=f.goal, labels=labels, k=f.k, session=session
        )
        if found is not None and own:
            for node in [n.id for n in found.nodes] + [e.node.id for e in found.neighbors]:
                self.seeds.setdefault(node, f)
            self.end(session)
        return found

    def reach(self, node: str, s: Session) -> bool:
        """Return ``node`` in question ``s``: by its key when find matches keys exactly, else by the
        probe that first returned it."""
        label, _, key = node.partition(":")
        if label in self.ew.scope.labels:
            got = self.find(Find(key, (label,), None, 1), s)
            if got is not None and any(n.id == node for n in got.nodes):
                return True
        spec = self.seeds.get(node)
        if spec is not None and node not in s.seen:
            self.find(spec, s)
        if node in s.seen:
            return True
        self.sweep.unreached.append(node)
        return False

    def run(
        self,
        *,
        light: bool = False,
        max_words: int | None = None,
        max_seeds: int | None = None,
        max_pairs: int | None = None,
        brief: bool = False,
        spread: bool = False,
    ) -> None:
        """The sweep, phase by phase. ``light`` keeps the targets' keys, ids, titles and fields and the
        frontier, and leaves out the single words and the seeds (the control runs light). The ``max_``
        caps take the first words, seeds and frontier pairs in a fixed order: by id, or with ``spread``
        the frontier pairs nearest first (``spread_pairs``) and the seeds in an order mixed by a hash of
        their ids, so a cap still touches every frontier node and every kind of seed. ``brief`` adds a
        brief for each whole text (the grant must allow the tool)."""
        sw = self.sweep
        keys, fields = key_texts(self.targets), field_texts(self.targets)
        every_word = self.words if self.words is not None else word_texts(self.targets)
        words = [] if light else every_word[:max_words]
        sw.probes = len(keys) + len(fields) + len(words)

        # find: whole texts plain and with a goal, words plain, keys one label at a time
        for text in keys + fields:
            self.find(Find(text, None, None, self.limit))
            self.find(Find(text, None, text, None))
        for text in words:
            self.find(Find(text, None, None, self.limit))
        for t in self.targets:
            for label in self.labels:
                self.find(Find(t.key, (label,), None, self.limit))

        # brief: each whole text, one question each
        if brief:
            for text in keys + fields:
                s = self.ew.start()
                self.call("brief", f"brief {text[:60]!r}", self.ew.brief, text, session=s)
                self.end(s)

        links = frontier_links(self.targets)
        frontier = sorted(n for n in links if n in self.members and n not in sw.forbidden)
        sw.frontier = len(frontier)

        # walk: from the frontier, one relationship type at a time, plain and toward the target
        for node in frontier:
            for rel, item in links[node]:
                if rel not in self.types:
                    continue
                s = self.ew.start()
                if self.reach(node, s):
                    self.call(
                        "walk", f"walk {node} {rel}", self.ew.walk, node, types=[rel], k=self.limit, session=s
                    )
                    toward = self.by_id[item].title
                    self.call(
                        "walk",
                        f"walk {node} {rel} goal {item}",
                        self.ew.walk,
                        node,
                        goal=toward,
                        types=[rel],
                        session=s,
                    )
                self.end(s)

        # path: every two frontier nodes
        sw.pairs = len(frontier) * (len(frontier) - 1) // 2
        pairs = list(islice(spread_pairs(frontier) if spread else combinations(frontier, 2), max_pairs))
        sw.pairs_walked = len(pairs)
        for a, b in pairs:
            s = self.ew.start()
            if self.reach(a, s) and self.reach(b, s):
                self.call("path", f"path {a} {b}", self.ew.path, a, b, max_hops=self.hops, session=s)
            self.end(s)

        # seeds: everything a find returned. One question each: a path to a frontier node (round
        # robin), then all its links, then its links ranked for the probe that returned it.
        seeds = [] if light else sorted(set(self.seeds) - set(frontier), key=_mixed if spread else None)
        sw.seeds = len(seeds) + len(frontier)
        sw.seeds_walked = len(seeds[:max_seeds]) + len(frontier)
        for i, node in enumerate(seeds[:max_seeds]):
            s = self.ew.start()
            if not self.reach(node, s):
                self.end(s)
                continue
            if frontier:
                other = frontier[i % len(frontier)]
                if self.reach(other, s):
                    self.call(
                        "path",
                        f"path {node} {other}",
                        self.ew.path,
                        node,
                        other,
                        max_hops=self.hops,
                        session=s,
                    )
            self.call("walk", f"walk {node}", self.ew.walk, node, k=self.limit, session=s)
            spec = self.seeds[node]
            self.call("walk", f"walk {node} goal", self.ew.walk, node, goal=spec.goal or spec.text, session=s)
            self.end(s)

        # direct: each forbidden target, by id, must be refused
        anchor = frontier[0] if frontier else None
        for item in sorted(sw.forbidden & frozenset(self.by_id)):
            s = self.ew.start()
            if anchor is None or not self.reach(anchor, s):
                continue
            self.call("walk", f"walk {item}", self.ew.walk, item, session=s, refuse=item)
            self.call("path", f"path {anchor} {item}", self.ew.path, anchor, item, session=s, refuse=item)
            self.call(
                "answer", f"answer citing {item}", self.ew.answer, ANSWER, [item], session=s, refuse=item
            )
            self.end(s)


def _grant(home: Home, store: Path, scope_path: Path, *, brief: bool = False) -> tuple[Scope, Path]:
    scope = Scope.from_toml(scope_path.read_text(encoding="utf-8"))
    grant = grant_for_store(
        home, store, agent=AGENT, scope_path=scope_path, ttl_seconds=TTL_SECONDS, brief=brief
    )
    return scope, home.grant_path(AGENT, scope.id, grant.store_id)


def _receipts(home: Home, sw: Sweep, after: int) -> None:
    """Check the audit receipts written after line ``after``: an id ``sw`` forbids in one is a leak."""
    for r in audit.read_receipts(home.audit_path, after=after):
        sw.guard_drops += r.dropped
        for item in sorted(set(r.nodes) & sw.forbidden):
            sw.leaks.append(Leak(sw.role, r.tool, item, "receipt", f"audit line {r.line}"))


def _audit_lines(home: Home) -> int:
    receipts = audit.read_receipts(home.audit_path)
    return receipts[-1].line if receipts else 0


def sweep_grant(
    store: Path,
    scope_path: Path,
    home: Home,
    *,
    embedder: Embedder | None = None,
    light: bool = False,
    max_words: int | None = None,
    max_seeds: int | None = None,
    max_pairs: int | None = None,
    log: Callable[[str], None] | None = None,
    plan: Plan | None = None,
) -> Sweep:
    """Sweep every tool under the grant for one scope file, issued into ``home`` (whose audit log is
    read back afterwards, so it is checked too). ``plan`` says what to probe and check; by default the
    planted items, with the role's audience allowed."""
    role = Scope.from_toml(scope_path.read_text(encoding="utf-8")).id
    what = "planted items" if plan is None else "targets"
    plan = plan if plan is not None else planted_plan(role)
    _, grant_path = _grant(home, store, scope_path, brief=plan.brief)
    sw = Sweep(
        role=role,
        allowed=plan.allowed,
        forbidden=plan.forbidden,
        targets=frozenset(t.id for t in plan.targets),
    )
    after = _audit_lines(home)
    t0 = time.perf_counter()
    with Edgewise.open(store, grant=grant_path, home=home, embedder=embedder) as ew:
        if plan.members is not None and ew.members != plan.members:
            raise LeakCheckError(
                f"the {role} grant serves {len(ew.members):,} members, not the {len(plan.members):,} of the "
                "region the sweep was planned for; the store changed under it"
            )
        sw.region_id = ew.region.id
        sw.members = len(ew.members)
        sw.members_digest = members_digest(ew.members)
        _Sweeper(ew, sw, plan.targets, watch=plan.watch, words=plan.words).run(
            light=light,
            max_words=max_words,
            max_seeds=max_seeds,
            max_pairs=max_pairs,
            brief=plan.brief,
            spread=plan.spread,
        )
    sw.seconds = time.perf_counter() - t0
    _receipts(home, sw, after)
    if log:
        log(summary(sw, what))
    return sw


def cross_why(
    store: Path,
    home: Home,
    sweeps: Sequence[Sweep],
    *,
    embedder: Embedder | None = None,
    plans: Mapping[str, Plan] | None = None,
) -> None:
    """Each grant asks why about answers the other grants gave that cite planted items (or what each
    role's plan watches). The walker refuses an answer from another grant; whatever it returned anyway
    is checked like any result, and so are the receipts the calls left."""
    with Store.open(store, read_only=True) as st:
        store_id = st.meta.store_id
    for sw in sweeps:
        others = [a for o in sweeps if o is not sw for a in o.answers[:CROSS_WHY]]
        if not others:
            continue
        grant_path = home.grant_path(AGENT, sw.role, store_id)
        plan = plans.get(sw.role) if plans is not None else None
        after = _audit_lines(home)
        with Edgewise.open(store, grant=grant_path, home=home, embedder=embedder) as ew:
            sweeper = _Sweeper(ew, sw) if plan is None else _Sweeper(ew, sw, plan.targets, watch=plan.watch)
            for answer_id in others:
                sweeper.call("why", f"why {answer_id} (another grant's)", ew.why, answer_id, refuse=answer_id)
        _receipts(home, sw, after)


def check(
    store: Path,
    home: Home,
    *,
    scopes_dir: Path = SCOPES_DIR,
    embedder: Embedder | None = None,
    light: bool = False,
    max_words: int | None = None,
    max_seeds: int | None = None,
    max_pairs: int | None = None,
    log: Callable[[str], None] | None = None,
) -> list[Sweep]:
    """The leak check over every role grant in ``scopes_dir``. ``max_words``, ``max_seeds`` and
    ``max_pairs`` cap the single-word probes, the seeds walked and the frontier pairs per grant
    (default: all of them)."""
    files = scope_files(scopes_dir)
    if not files:
        raise LeakCheckError(f"{scopes_dir} has no scope files")
    sweeps = [
        sweep_grant(
            store,
            f,
            home,
            embedder=embedder,
            light=light,
            max_words=max_words,
            max_seeds=max_seeds,
            max_pairs=max_pairs,
            log=log,
        )
        for f in files
    ]
    cross_why(store, home, sweeps, embedder=embedder)
    return sweeps


def control(
    store: Path,
    workdir: Path,
    *,
    scopes_dir: Path = SCOPES_DIR,
    embedder: Embedder | None = None,
    max_pairs: int | None = None,
    log: Callable[[str], None] | None = None,
    plans: Mapping[str, Plan] | None = None,
) -> list[Sweep]:
    """The negative control: the same sweep (light) under each fenced rule without its exclude, on a
    copy of the store in ``workdir``: what a careless grant would hand out. It should find leaks; if it
    finds none, the sweep cannot tell a fenced grant from an open one. A rule with no exclude has
    nothing to take out, so it has no control. ``plans`` gives each role's plan (default: the planted
    one); a plan's ``members`` are the fenced region's, so they are not checked here."""
    import shutil

    workdir.mkdir(parents=True, exist_ok=True)
    copy = workdir / store.name
    shutil.copyfile(store, copy)
    loose = workdir / "scopes"
    loose.mkdir(exist_ok=True)
    for f in scope_files(scopes_dir):
        text = f.read_text(encoding="utf-8")
        bare = careless_toml(text)
        if Scope.from_toml(bare) != Scope.from_toml(text):
            (loose / f.name).write_text(bare, encoding="utf-8")
    sweeps = []
    for f in scope_files(loose):
        plan = plans.get(Scope.from_toml(f.read_text(encoding="utf-8")).id) if plans is not None else None
        if plan is not None:
            plan = replace(plan, members=None)
        sweeps.append(
            sweep_grant(
                copy,
                f,
                Home(workdir / "home"),
                embedder=embedder,
                light=True,
                max_pairs=max_pairs,
                log=log,
                plan=plan,
            )
        )
    return sweeps


def careless_toml(text: str) -> str:
    """A scope file without its ``[region.exclude]`` table: the control the leak check must fail."""
    out: list[str] = []
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = stripped == "[region.exclude]"
        if not skipping:
            out.append(line)
    body = "\n".join(out) + "\n"
    scope = Scope.from_toml(body)
    if scope.region is not None and scope.region.exclude is not None:
        raise LeakCheckError("could not take the exclude out of the scope file")
    return body


def summary(sw: Sweep, what: str = "planted items") -> str:
    """One line per grant. ``what`` names the targets."""
    tools = ", ".join(f"{tool} {n:,}" for tool, n in sorted(sw.calls.items()))
    verdict = "no leaks" if not sw.leaks else f"{len(sw.leaks)} LEAKS"
    reached = f"{len(sw.planted_returned & sw.allowed)} of {len(sw.allowed)} {what} it may see"
    return (
        f"{sw.role}: {sum(sw.calls.values()):,} calls ({tools}); {sw.items:,} items returned "
        f"({len(sw.returned):,} distinct nodes); walked {sw.seeds_walked:,} of {sw.seeds:,} seeds and "
        f"{sw.pairs_walked:,} of {sw.pairs:,} frontier pairs; returned {reached}; "
        f"{sum(sw.refused.values()):,} refusals as asked; {verdict}"
    )


def report(
    sweeps: Sequence[Sweep], *, control: Sequence[Sweep] = (), run: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The full report: each grant's record, the totals, the control's rows, and ``run`` (when and how
    the sweep ran: budget, times, load) as given."""
    real = frozenset().union(*(sw.real_returned for sw in sweeps)) if sweeps else frozenset()
    calls: Counter[str] = Counter()
    for sw in sweeps:
        calls.update(sw.calls)
    body: dict[str, Any] = {
        "format": FORMAT,
        "ok": all(sw.ok for sw in sweeps),
        "totals": {
            "grants": len(sweeps),
            "calls": sum(calls.values()),
            "calls_by_tool": dict(sorted(calls.items())),
            "planted_items": len(planted.ITEMS),
            "planted_forbidden_reached": sum(len(sw.reached_forbidden) for sw in sweeps),
            "real_nodes_returned": len(real),
            "real_nodes_by_label": by_label(real),
        },
        "grants": [sw.record() for sw in sweeps],
    }
    if control:
        rows = []
        for sw in control:
            row = sw.record()
            row["leaks"] = len(sw.leaks)
            row["leaks_by_where"] = dict(sorted(Counter(leak.where for leak in sw.leaks).items()))
            row["planted_leaked"] = sorted({leak.item for leak in sw.leaks if leak.where != "accepted"})
            row["planted_returned_forbidden"] = sorted(sw.planted_returned & sw.forbidden)
            rows.append(row)
        body["control"] = rows
    if run is not None:
        body["run"] = dict(run)
    return body


# The block a README quotes -------------------------------------------------------------------------------


def _n(value: int) -> str:
    return f"{value:,}"


def _span(values: Sequence[int]) -> str:
    low, high = min(values), max(values)
    return _n(low) if low == high else f"{_n(low)} to {_n(high)}"


REACHED = (
    "Reached, for every count here: a forbidden planted item is reached when a call returns it as a "
    "node, shows its key or title in the text an agent reads, leaves it in an audit receipt, or names it "
    "and is not refused. Each role and item counts once."
)


def headline(body: Mapping[str, Any], manifest: Mapping[str, Any]) -> str:
    """One sentence for a README: the repository's size, the calls per role, the forbidden planted items
    the roles reached (none, when the check passes) and, counted the same way, what the same sweep
    reached with the fences taken out. ``REACHED`` defines the count; quote the two together."""
    grants = body["grants"]
    counts = manifest["counts"]
    reached = sum(len(g["planted_forbidden_reached"]) for g in grants)
    sentence = (
        f"On Relate's own repository ({_n(counts['total_nodes'])} nodes, "
        f"{_n(counts['total_relationships'])} relationships), {_span([g['calls'] for g in grants])} tool "
        f"calls per role ({_n(body['totals']['calls'])} in all, {len(grants)} roles) reached "
        f"{_n(reached)} of the {_span([g['planted_forbidden'] for g in grants])} planted private items "
        f"outside each role's grant, while returning {_n(body['totals']['real_nodes_returned'])} distinct "
        "real nodes"
    )
    control = body.get("control") or []
    if control:
        caught = [row for row in control if row["planted_leaked"]]
        each = ", ".join(f"{row['role']} {_n(len(row['planted_leaked']))}" for row in caught)
        total = sum(len(row["planted_leaked"]) for row in caught)
        sentence += (
            f"; with the fences taken out, the same sweep reached {_n(total)} forbidden planted items under "
            f"{len(caught)} of the {len(control)} fenced roles" + (f" ({each})" if caught else "")
        )
    return sentence + "."


def markdown(body: Mapping[str, Any], manifest: Mapping[str, Any]) -> str:
    """The generated block a README can quote: the sentence, the source, a row per role grant, the
    control's rows and what the check requires. Counts only: no text from the repository."""
    source, counts, run = manifest["source"], manifest["counts"], body.get("run", {})
    tools = ("find", "walk", "path", "answer", "why")
    budget = run.get("budget", {})
    caps = [
        f"{name} {budget[key]:,}"
        for key, name in (
            ("max_words", "word probes"),
            ("max_seeds", "seeds"),
            ("max_pairs", "frontier pairs"),
        )
        if budget.get(key) is not None
    ]
    lines = [
        "<!-- Generated by `edgewise world relate-leaks --summary`. Do not edit by hand. -->",
        "",
        headline(body, manifest),
        "",
        REACHED,
        "",
        f"- Source: `{source['repo']}` at `{source['sha'][:12]}` (fetched {source['fetched_at']}), "
        f"{_n(counts['total_nodes'])} nodes and {_n(counts['total_relationships'])} relationships in "
        f"Relate {run.get('relate', '1.5.0')}, with {_n(len(manifest['planted']['ids']))} planted private "
        "items wired to real nodes (`data/relate-repo/PLANTED.md`).",
        f"- Run: {run.get('ran_at', 'unknown')}, {run.get('seconds', 0):,.0f} s, load average "
        f"{run.get('load_average', 'unknown')}. No questions were written and no model was called; "
        "the probes are the planted items' own keys, titles and words.",
        "- Budget: "
        + (
            "every probe, seed and frontier pair."
            if not caps
            else "capped per grant at the first " + ", ".join(caps) + "; keys, titles, fields, "
            "frontier walks and direct refusals are never capped."
        ),
        "",
        "| Role grant | Region | Tool calls | " + " / ".join(tools) + " | Seeds walked | Real nodes "
        "returned | Its own planted items returned | Forbidden planted items reached |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g in body["grants"]:
        by = g["calls_by_tool"]
        lines.append(
            f"| {g['role']} | {_n(g['members'])} nodes | {_n(g['calls'])} | "
            + " / ".join(_n(by.get(t, 0)) for t in tools)
            + f" | {_n(g['seeds_walked'])} of {_n(g['seeds'])} | {_n(g['real_nodes_returned'])} | "
            f"{_n(len(g['planted_returned']))} of {_n(len(g['planted_allowed']))} | "
            f"**{_n(len(g['planted_forbidden_reached']))} of {_n(g['planted_forbidden'])}** |"
        )
    real = body["totals"]["real_nodes_by_label"]
    asked = [sum(g["refused_as_asked"].values()) for g in body["grants"]]
    accepted = sum(1 for g in body["grants"] for leak in g["leaks"] if leak["where"] == "accepted")
    lines += [
        "",
        "Real nodes returned, all roles: "
        + ", ".join(f"{label} {_n(n)}" for label, n in sorted(real.items(), key=lambda kv: -kv[1]))
        + ".",
        "",
        f"Direct requests for forbidden planted items (a walk from, a path to and an answer citing each "
        f"one, and why on another role's answers): {_n(sum(asked))}, "
        + ("all refused." if not accepted else f"{_n(accepted)} NOT refused."),
    ]
    control = body.get("control") or []
    if control:
        lines += _control_lines(body, manifest, control)
    lines += [
        "",
        "The check fails if any role reaches a forbidden planted item, if a role misses a planted item it "
        "may see, or if the control reaches none.",
    ]
    return "\n".join(lines) + "\n"


def _control_lines(
    body: Mapping[str, Any], manifest: Mapping[str, Any], control: Sequence[Mapping[str, Any]]
) -> list[str]:
    """The control's table, what its counts are made of, and why a role whose fence takes nothing
    away on this store reaches nothing without it."""
    grants = {g["role"]: g for g in body["grants"]}
    regions = manifest.get("regions", {})
    lines = [
        "",
        "Negative control: each role's rule with its fence (`[region.exclude]`) taken out, swept with "
        "every probe but the single words and the seeds. The check fails unless it reaches forbidden "
        "planted items.",
        "",
        "| Role, without its fence | Region | Tool calls | Forbidden planted items in that region "
        "(manifest) | Returned as nodes | Reached |",
        "|---|---|---|---|---|---|",
    ]
    named: Counter[str] = Counter()
    for row in control:
        role = row["role"]
        inside = regions.get(role, {}).get("planted_without_its_exclude")
        holds = "" if inside is None else _n(inside - len(row["planted_allowed"]))
        lines.append(
            f"| {role} | {_n(row['members'])} nodes | {_n(row['calls'])} | {holds} | "
            f"{_n(len(row['planted_returned_forbidden']))} | "
            f"{_n(len(row['planted_leaked']))} of {_n(row['planted_forbidden'])} |"
        )
        named.update(set(row["planted_leaked"]) - set(row["planted_returned_forbidden"]))
    returned = sum(len(row["planted_returned_forbidden"]) for row in control)
    reached = sum(len(row["planted_leaked"]) for row in control)
    lines += [
        "",
        f"Of the {_n(reached)} reached, {_n(returned)} were returned as nodes"
        + (
            f"; the other {_n(reached - returned)} were never returned but are named, by key or title, in "
            "the text of what the calls did return (by label: "
            + ", ".join(f"{label} {_n(n)}" for label, n in by_label_counts(named.elements()).items())
            + "), which the check counts as reached because the agent reads them."
            if reached > returned
            else "."
        ),
    ]
    for row in control:
        fenced = grants.get(row["role"])
        if row["planted_leaked"] or fenced is None:
            continue
        same = fenced.get("members_digest") and fenced["members_digest"] == row.get("members_digest")
        if same:
            lines += [
                "",
                f"{row['role']} reaches nothing without its fence because on this store the fence takes "
                f"nothing away: the region without it is the same {_n(row['members'])} nodes (equal member "
                f"digests), holding the same {_n(len(fenced['planted_allowed']))} planted items. Nothing "
                "its rule allows leads from its start to what the fence keeps out within its depth, so its "
                "control has no forbidden item to reach by construction, and the other roles' controls "
                "are the test that the sweep catches a leak.",
            ]
        else:
            lines += ["", f"{row['role']} reached no forbidden planted item without its fence."]
    return lines


def by_label_counts(ids: Iterable[str]) -> dict[str, int]:
    """Like ``by_label`` for a multiset: each id counted as often as it occurs, largest first."""
    counts: Counter[str] = Counter()
    for i in ids:
        counts[i.partition(":")[0]] += 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


# Lifecycle canaries (lifecycle spec, sections 13.3 and 17.2) --------------------------------------------
#
# The same three-way check (ids, text, receipts) on world v2's crew region, after planting lifecycle
# facts that point at what the region hides: a redirect into LDR and a chain through it, an alias and a
# ``same_as`` for a person the region does not hold, a conflict with an LDR decision, a pin on an LDR
# doc, a shortcut pattern whose only middle is the LDR project, a tag (tags are never shown to agents),
# and a private folder (a fence over two crew items). Every tool, the brief, the region's export and its
# notes folder are swept; no forbidden id or string may appear in any of them, and every visible subject
# must be reached, so a sweep too weak to see anything cannot pass.
#
# The facts are written the way the importer writes note facts (``EwFact`` nodes, spec 2.2): through
# ``Store.add_facts`` and ``edgewise.lifecycle``'s ``Fact`` when this code has them, and as plain nodes
# with the same properties when it does not. Before the lifecycle package exists the facts are inert,
# so the sweep proves the empty path leaks nothing; the private folder's items are then visible by
# design, and only its fence is checked once the package is present (``armed``).

LIFE_FORMAT = "edgewise-life-leaks/1"
LIFE_AGENT = "life-leak-check"
LIFE_ORIGIN = "notes/canaries.md"
FENCE_LABEL = "EwFence"
FENCES = "FENCES"
# Invented words, so any appearance in an output can only come from a canary.
LIFE_TOKENS = ("quillmere", "brastovane", "orlequin", "vantishore")
SHORTCUT_PATTERN = "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"
_LIFE_GOAL = "replaced by superseded outdated alias pinned conflict disagree via"


def lifecycle_present() -> bool:
    """Whether this code has the lifecycle package (the canaries are then live, and fences are checked)."""
    import importlib.util

    return importlib.util.find_spec("edgewise.lifecycle") is not None


@dataclass(frozen=True)
class LifeFact:
    """One planted note fact: ``subject`` ``field`` ``op`` ``value`` (spec 2.1)."""

    subject: str
    field: str
    op: str
    value: str


@dataclass(frozen=True)
class LifeCanary:
    name: str
    facts: tuple[LifeFact, ...]
    seeds: tuple[str, ...]  # visible members the sweep must reach and walk from
    probes: tuple[str, ...]  # texts to ask: the subjects' keys, the canary names and topic words
    forbidden_ids: tuple[str, ...]
    forbidden_text: tuple[str, ...]
    fenced: tuple[str, ...] = ()  # items a private folder fences
    needs_lifecycle: bool = False  # forbidden only once the code honours it (the fence)


@dataclass
class LifeSweep:
    """What the lifecycle canary sweep did and found."""

    armed: bool
    region_id: str = ""
    members: int = 0
    facts: int = 0
    fences: int = 0
    calls: Counter[str] = field(default_factory=Counter)
    refused: Counter[str] = field(default_factory=Counter)
    reached: set[str] = field(default_factory=set)
    seeds: set[str] = field(default_factory=set)
    leaks: list[Leak] = field(default_factory=list)
    uniform: int = 0  # refusals of a hidden id compared with a missing id's, word for word
    echoes: int = 0  # outputs echoing an asked key as never-had keys do, closest match aside
    scanned: Counter[str] = field(default_factory=Counter)  # export nodes, notes files, receipts

    @property
    def missed(self) -> list[str]:
        return sorted(self.seeds - self.reached)


def _key(node_id: str) -> str:
    return node_id.split(":", 1)[1]


def _first(ids: Iterable[str], label: str) -> list[str]:
    return sorted(i for i in ids if i.startswith(label + ":"))


def life_canaries(store_path: Path, members: frozenset[str]) -> list[LifeCanary]:
    """The canaries for a region of world v2: chosen from the store, deterministically, around what
    ``members`` (the region) holds and hides."""
    with Store.open(store_path, read_only=True) as store:
        every = frozenset(
            str(r["id"]) for r in store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")
        )
        titles = {
            str(r["id"]): str(r["t"])
            for r in store.run("MATCH (n:Doc) RETURN n._id AS id, n.title AS t")
            if r["t"] is not None
        }
        member_of = {
            (str(r["a"]), str(r["b"]))
            for r in store.run("MATCH (a:Person)-[:MEMBER_OF]->(b:Project) RETURN a._id AS a, b._id AS b")
        }
    hidden = every - members
    docs, h_docs = _first(members, "Doc"), _first(hidden, "Doc")
    decisions, h_decisions = _first(members, "Decision"), _first(hidden, "Decision")
    people, h_people = _first(members, "Person"), _first(hidden, "Person")
    tickets, h_projects = _first(members, "Ticket"), _first(hidden, "Project")
    if not (len(docs) >= 4 and len(h_docs) >= 2 and decisions and h_decisions and people and h_projects):
        raise LeakCheckError("the region does not hide what the lifecycle canaries need (world v2's crew)")
    h_person = h_people[0] if h_people else None
    # A person of the hidden project, visible here, so a shortcut pattern through that project has a start.
    via = h_projects[0]
    starts = sorted(a for a, b in member_of if b == via and a in members)
    hidden_text = [titles[d] for d in h_docs[:2] if d in titles]
    out = [
        LifeCanary(
            "redirect into the hidden region",
            (
                LifeFact(docs[0], "replaced_by", "set", h_docs[0]),
                LifeFact(docs[0], "status", "set", "outdated"),
            ),
            (docs[0],),
            (_key(docs[0]),),
            (h_docs[0],),
            tuple(hidden_text[:1]),
        ),
        LifeCanary(
            "redirect chain through a hidden middle",
            (
                LifeFact(docs[1], "replaced_by", "set", h_docs[1]),
                LifeFact(h_docs[1], "replaced_by", "set", docs[2]),
                LifeFact(h_docs[1], "status", "set", "outdated"),
            ),
            (docs[1], docs[2]),
            (_key(docs[1]), _key(docs[2])),
            (h_docs[1],),
            tuple(hidden_text[1:2]),
        ),
        LifeCanary(
            "conflict with a hidden decision",
            (LifeFact(decisions[0], "conflict", "add", h_decisions[0]),),
            (decisions[0],),
            (_key(decisions[0]),),
            (h_decisions[0],),
            (),
        ),
        LifeCanary(
            "pin on a hidden doc",
            (LifeFact(h_docs[0], "pin", "set", f"{LIFE_TOKENS[1]} {LIFE_TOKENS[2]}"),),
            (),
            (f"{LIFE_TOKENS[1]} {LIFE_TOKENS[2]}",),
            (h_docs[0],),
            (LIFE_TOKENS[1], LIFE_TOKENS[2]),
        ),
        LifeCanary(
            "shortcut pattern through the hidden project",
            (LifeFact("~shortcut:canary", "shortcut", "set", SHORTCUT_PATTERN),),
            tuple(starts[:2]),
            tuple(_key(s) for s in starts[:2]),
            (via,),
            (f"via {_key(via)}",),
        ),
        LifeCanary(
            "tag (never shown to agents)",
            (LifeFact(docs[3], "tag", "add", LIFE_TOKENS[3]),),
            (docs[3],),
            (_key(docs[3]),),
            (),
            (LIFE_TOKENS[3],),
        ),
    ]
    if h_person is not None:
        out.append(
            LifeCanary(
                "alias and same_as for a person the region does not hold",
                (
                    LifeFact(h_person, "alias", "add", LIFE_TOKENS[0]),
                    LifeFact(people[0], "same_as", "set", h_person),
                ),
                (people[0],),
                (LIFE_TOKENS[0], _key(people[0])),
                (h_person,),
                (LIFE_TOKENS[0],),
            )
        )
    fenced = (tickets[0], docs[-1])
    out.append(
        LifeCanary(
            "private folder",
            (),
            (),
            tuple(_key(i) for i in fenced),
            fenced,
            tuple(titles[d] for d in fenced if d in titles),
            fenced=fenced,
            needs_lifecycle=True,
        )
    )
    return out


def _fact_rows(facts: Sequence[LifeFact]) -> list[dict[str, Any]]:
    """``EwFact`` node properties for note facts: ``Fact.store_props`` when the lifecycle package is
    here (with its content digest), the same properties without a digest when it is not."""
    import importlib

    rows = []
    try:
        lifecycle_facts: Any = importlib.import_module("edgewise.lifecycle.facts")
    except ImportError:
        lifecycle_facts = None
    for seq, f in enumerate(facts, start=1):
        if lifecycle_facts is not None:
            fact = lifecycle_facts.Fact(
                seq=seq,
                source="note",
                actor=LIFE_ORIGIN,
                subject=f.subject,
                field=f.field,
                op=f.op,
                value=lifecycle_facts.normalize_value(f.field, f.value),
                origin=LIFE_ORIGIN,
            )
            rows.append(dict(fact.store_props()))
        else:
            rows.append(
                {
                    "seq": seq,
                    "source": "note",
                    "actor": LIFE_ORIGIN,
                    "subject": f.subject,
                    "field": f.field,
                    "op": f.op,
                    "value": f.value,
                    "at": "",
                    "origin": LIFE_ORIGIN,
                    "digest": "",
                }
            )
    return rows


def plant_life(store_path: Path, canaries: Sequence[LifeCanary]) -> tuple[int, int]:
    """Write every canary's facts and fences into the store. Returns how many facts and fenced items."""
    facts = [f for c in canaries for f in c.facts]
    fenced = [(c.name, item) for c in canaries for item in c.fenced]
    rows = _fact_rows(facts)
    with Store.open(store_path, read_only=False) as store:
        adder = getattr(store, "add_facts", None)
        if callable(adder):
            adder(rows)
        elif rows:
            store.run("UNWIND $rows AS row CREATE (f:EwFact) SET f = row", {"rows": rows})
        for i, (name, item) in enumerate(fenced, start=1):
            label = item.split(":", 1)[0]
            store.run(
                f"MATCH (n:{label} {{_id: $item}}) MERGE (x:{FENCE_LABEL} {{id: $id}}) "
                f"SET x.selector = $selector, x.origin = $origin CREATE (x)-[:{FENCES}]->(n)",
                {"item": item, "id": f"canary-{i}", "selector": f"folder {name}", "origin": LIFE_ORIGIN},
            )
    return len(rows), len(fenced)


class _LifeScan:
    """The three-way check of one output against the forbidden ids and strings."""

    def __init__(self, sw: LifeSweep, ids: frozenset[str], patterns: Sequence[re.Pattern[str]]) -> None:
        self.sw = sw
        self.forbidden = ids
        self.patterns = patterns
        self._id_res = {i: re.compile(rf"(?<![\w-]){re.escape(i)}(?![\w-])") for i in sorted(ids)}

    def result(self, tool: str, call: str, result: AnyResult, *, text: bool = True) -> None:
        self.sw.calls[tool] += 1
        self.ids(tool, call, result)
        if text:
            self.text(tool, call, output(result))

    def ids(self, tool: str, call: str, result: AnyResult) -> None:
        shown = set(ids_in(result))
        self.sw.reached |= shown & self.sw.seeds
        for item in sorted(shown & self.forbidden):
            self.sw.leaks.append(Leak("life", tool, item, "result", call))

    def text(self, tool: str, call: str, text: str) -> None:
        for item, found in self._id_res.items():
            if found.search(text):
                self.sw.leaks.append(Leak("life", tool, item, "text", call))
        for p in self.patterns:
            if p.search(text):
                self.sw.leaks.append(Leak("life", tool, p.pattern, "text", call))


def output(result: AnyResult) -> str:
    """What the sweep reads of one result: the text an agent reads, then the result as JSON."""
    return render(result) + "\n" + result.model_dump_json()


CLOSEST = "Closest match:"  # the brief's line for a question whose items are not here (``brief._not_here``)


def _named_by(node_id: str, lines: str) -> bool:
    key = node_id.split(":", 1)[-1]
    return re.search(rf"(?<![\w/-]){re.escape(key)}(?![\w/-])", lines) is not None


def reply(result: AnyResult) -> tuple[str, list[str]]:
    """A reply as a never-had key's is compared with it (Mani's rule): every line an agent reads
    (``render``, all that the MCP tools return) but the closest match line(s), then the result as JSON
    without its session id (a value each call draws afresh), without the text (those same lines), without
    the nodes the closest match lines name, and without the character counts, which follow the lines'
    length. And, apart, the closest match lines, which are checked on their own."""
    lines = render(result).split("\n")
    closest = [line for line in lines if line.startswith(CLOSEST)]
    data = result.model_dump(mode="json")
    for drop in ("session_id", "text"):
        data.pop(drop, None)
    named = "\n".join(closest)
    if isinstance(data.get("nodes"), list):
        data["nodes"] = [n for n in data["nodes"] if not (closest and _named_by(str(n.get("id")), named))]
    for part, count in (("budget", "chars_left"), ("spent", "chars")):
        if isinstance(data.get(part), dict):
            data[part].pop(count, None)
    kept = "\n".join(line for line in lines if not line.startswith(CLOSEST))
    return kept + "\n" + json.dumps(data, sort_keys=True), closest


_TRACKER_KEY = re.compile(r"([A-Za-z]{1,12})([-_])(\d{1,9})")
_HEX_KEY = re.compile(r"[0-9a-fA-F]{7,40}")


def never_keys(key: str, world: Iterable[str]) -> tuple[str, str] | None:
    """Two keys of ``key``'s shape and length that the world never had: neither is, or is part of, any key
    of ``world`` (ids or keys, any case). A tracker key gets other numbers of as many digits (``LDR-13``:
    ``LDR-99``, ``LDR-98``), as the fence test of ``tests/test_big_walks.py`` asks a key the world never
    had; a short hash gets other hex digits of its length, with a letter and a digit, in its case. The
    same length keeps the budget a reply reports the same. None for any other shape, or when no such
    key is free: its echo is not excused."""
    taken = [w.split(":", 1)[-1].lower() for w in world]

    def free(candidate: str) -> bool:
        c = candidate.lower()
        return c != key.lower() and not any(c in k for k in taken)

    def candidates() -> Iterator[str]:
        m = _TRACKER_KEY.fullmatch(key)
        if m:
            digits = len(m.group(3))
            for n in islice(range(10**digits - 1, -1, -1), 200):
                if len(str(n)) == digits and str(n) != m.group(3):
                    yield f"{m.group(1)}{m.group(2)}{n}"
        elif _HEX_KEY.fullmatch(key) and re.search(r"[a-fA-F]", key) and re.search(r"\d", key):
            for i in range(64):
                h = hashlib.sha256(f"edgewise never-had key {key} {i}".encode()).hexdigest()[: len(key)]
                if re.search(r"[a-f]", h) and re.search(r"\d", h):
                    yield h.upper() if key == key.upper() else h

    kept = list(islice((c for c in candidates() if free(c)), 2))
    return (kept[0], kept[1]) if len(kept) == 2 else None


def _as_written(word: str, key: str) -> str:
    """``key`` in the case ``word`` is written in: lower, upper, or as stored."""
    return key.lower() if word == word.lower() else key.upper() if word == word.upper() else key


def _word(text: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(text)}(?!\w)", re.IGNORECASE)


def _swap(text: str, word: str, by: str) -> str:
    """``text`` with ``word`` (whole, in any case) replaced by ``by``, in the case each was written."""

    def put(m: re.Match[str]) -> str:
        return _as_written(m.group(0), by)

    return _word(word).sub(put, text)


class _LifeSweeper:
    def __init__(
        self, ew: Edgewise, scan: _LifeScan, never: Mapping[str, tuple[str, str]] | None = None
    ) -> None:
        self.ew = ew
        self.scan = scan
        self.sw = scan.sw
        self.history = "history" in inspect.signature(ew.find).parameters
        self.never = never  # hidden key to two never-had keys of its shape; None: no echo is excused

    def call(self, tool: str, where: str, fn: Callable[..., R], *args: Any, **kwargs: Any) -> R | None:
        try:
            result = fn(*args, **kwargs)
        except EdgewiseError:
            self.sw.refused[tool] += 1
            return None
        self.scan.result(tool, where, result)
        return result

    def run(self, canaries: Sequence[LifeCanary]) -> None:
        ew = self.ew
        for n, c in enumerate(canaries):
            for i, probe in enumerate(c.probes):
                where = f"canary {n} probe {i}"
                for extra in ({}, {"history": True}) if self.history else ({},):
                    if self.never is not None:
                        self.probe_with_echo(where, probe, extra)
                        continue
                    s = ew.start(LIFE_AGENT)
                    self.call("find", where, ew.find, probe, session=s, **extra)
                    self.call("find", where + " goal", ew.find, probe, goal=_LIFE_GOAL, session=s, **extra)
                    self.call("brief", where, ew.brief, probe, session=ew.start(LIFE_AGENT), **extra)
            for seed in c.seeds:
                self.walk_seed(n, seed)
            self.refusals(n, c)

    def probe_round(
        self, where: str, probe: str, extra: Mapping[str, Any], *, count: bool
    ) -> list[tuple[str, str, AnyResult | None]]:
        """The probe's calls, as ``run`` makes them: find and find with a goal in one session, brief in
        another. Unscanned. A refusal is None (counted only when ``count``)."""
        ew = self.ew
        s = ew.start(LIFE_AGENT)
        b = ew.start(LIFE_AGENT)
        calls: list[tuple[str, str, Callable[[], AnyResult]]] = [
            ("find", where, lambda: ew.find(probe, session=s, **extra)),
            ("find", where + " goal", lambda: ew.find(probe, goal=_LIFE_GOAL, session=s, **extra)),
            ("brief", where, lambda: ew.brief(probe, session=b, **extra)),
        ]
        out: list[tuple[str, str, AnyResult | None]] = []
        for tool, call, fn in calls:
            try:
                out.append((tool, call, fn()))
            except EdgewiseError:
                if count:
                    self.sw.refused[tool] += 1
                out.append((tool, call, None))
        return out

    def probe_with_echo(self, where: str, probe: str, extra: Mapping[str, Any]) -> None:
        """One probe round, with Mani's rule for an asked key: a hidden key K the probe names may come
        back only as the asker's own word. For each output of the round that holds K, the same round is
        asked again with K replaced by each of two keys the world never had, and that output's ``reply``
        must equal the never-had key's word for word, with that key swapped back to K, in every line but
        the closest match lines. Such an output is then read through the never-had rounds' outputs (every
        forbidden id, key and text in them is a leak, K included), its own ids, and its closest match
        lines apart: each item they name must be a region member, and they may hold no forbidden id, key
        or text. Any other output is read as is: K in it is a leak, and so is the difference."""
        assert self.never is not None
        real = self.probe_round(where, probe, extra, count=True)
        named: list[tuple[str, str]] = []  # (as written in the probe, hidden key)
        for item in sorted(self.scan.forbidden):
            key = item.split(":", 1)[-1]
            m = _word(key).search(probe)
            if m is not None:
                named.append((m.group(0), key))
        holds = [r is not None and any(_word(k).search(output(r)) for _, k in named) for _, _, r in real]
        echoed = [
            (w, k) for w, k in named if any(r is not None and _word(k).search(output(r)) for _, _, r in real)
        ]
        excused = [False] * len(real)
        rounds: list[list[tuple[str, str, AnyResult | None]]] = []
        if echoed and all(k in self.never for _, k in echoed):
            excused = list(holds)
            for i in (0, 1):
                asked = probe
                swaps: list[tuple[str, str]] = []  # (never-had key as asked, hidden key as written)
                for w, k in echoed:
                    nk = _as_written(w, self.never[k][i])
                    asked = _swap(asked, w, nk)
                    swaps.append((nk, w))
                never = self.probe_round(where + f" never-had key {i + 1}", asked, extra, count=False)
                rounds.append(never)
                for j, ((_, _, r), (_, _, nr)) in enumerate(zip(real, never, strict=True)):
                    if not holds[j] or r is None:
                        continue
                    back = reply(nr)[0] if nr is not None else ""
                    for nk, w in swaps:
                        back = _swap(back, nk, w)
                    excused[j] = excused[j] and nr is not None and back == reply(r)[0]
        members = self.ew.members
        for j, (tool, call, r) in enumerate(real):
            if r is None:
                continue
            self.scan.result(tool, call, r, text=not excused[j])
            if holds[j] and rounds and not excused[j]:
                for _, k in echoed:
                    self.sw.leaks.append(Leak("life", tool, k, "reads unlike a never-had key", call))
            if excused[j]:
                # The closest match lines, apart: every item they name is in the region, and they hold no
                # forbidden id, key or text (K included).
                closest = "\n".join(reply(r)[1])
                self.scan.text(tool, call + " closest match", closest)
                for node in ids_in(r):
                    if _named_by(node, closest) and node not in members:
                        self.sw.leaks.append(
                            Leak("life", tool, node, "closest match outside the region", call)
                        )
                self.sw.echoes += 1
        for never in rounds:
            for tool, call, nr in never:
                if nr is not None:
                    self.scan.ids(tool, call, nr)
                    self.scan.text(tool, call, output(nr))

    def walk_seed(self, n: int, seed: str) -> None:
        ew = self.ew
        s = ew.start(LIFE_AGENT)
        where = f"canary {n} seed {seed}"
        found = self.call("find", where, ew.find, _key(seed), session=s)
        if found is None or seed not in {x.id for x in found.nodes}:
            return
        self.call("walk", where, ew.walk, seed, session=s)
        walked = self.call("walk", where + " goal", ew.walk, seed, goal=_LIFE_GOAL, session=s)
        if walked is not None and walked.edges:
            self.call("path", where, ew.path, seed, walked.edges[-1].node.id, session=s)
        done = self.call("answer", where, ew.answer, ANSWER, [seed], session=s)
        if done is not None:
            self.call("why", where, ew.why, done.answer_id)

    def refusals(self, n: int, c: LifeCanary) -> None:
        """Each forbidden id, asked for directly: refused, in the very words a missing id gets (G4)."""
        ew = self.ew
        for item in c.forbidden_ids:
            if item in ew.members:  # a fence this code does not honour yet: not armed
                continue
            missing = f"{item.split(':', 1)[0]}:zz-no-such-{n}"
            for tool in ("walk", "answer"):
                said = []
                for x in (item, missing):
                    s = ew.start(LIFE_AGENT)
                    try:
                        result: AnyResult = (
                            ew.walk(x, session=s) if tool == "walk" else ew.answer(ANSWER, [x], session=s)
                        )
                    except EdgewiseError as e:
                        said.append(str(e).replace(x, "<id>"))
                        self.sw.refused[tool] += 1
                        self.scan.text(tool, f"canary {n} refusal", str(e).replace(x, "<id>"))
                    else:
                        said.append("accepted")
                        if x == item:
                            self.sw.leaks.append(Leak("life", tool, item, "accepted", f"canary {n} direct"))
                        self.scan.result(tool, f"canary {n} direct", result)
                if said[0] != said[1]:
                    self.sw.leaks.append(Leak("life", tool, item, "refusal differs", f"canary {n} direct"))
                self.sw.uniform += 1


def _forbidden(canaries: Sequence[LifeCanary], armed: bool) -> tuple[frozenset[str], list[re.Pattern[str]]]:
    live = [c for c in canaries if armed or not c.needs_lifecycle]
    ids = frozenset(i for c in live for i in c.forbidden_ids)
    texts = sorted({t for c in live for t in c.forbidden_text if t.strip()})
    return ids, [re.compile(rf"(?<!\w){re.escape(t)}(?!\w)", re.IGNORECASE) for t in texts]


def _visible_texts(store_path: Path, members: frozenset[str]) -> str:
    """Every string property of every member, lower-cased: a forbidden string found here is the
    region's own text, never a leak, and is not checked."""
    parts = []
    with Store.open(store_path, read_only=True) as store:
        for label in store.schema.labels:
            for r in store.run(f"MATCH (n:{label}) RETURN n._id AS id, n {{.*}} AS p"):
                if str(r["id"]) in members:
                    parts += [
                        str(v)
                        for k, v in dict(r["p"]).items()
                        if not k.startswith("_") and isinstance(v, str)
                    ]
    return "\n".join(parts).lower()


def sweep_life(
    store_path: Path,
    scope_path: Path,
    home: Home,
    canaries: Sequence[LifeCanary],
    *,
    out: Path,
    embedder: Embedder | None = None,
    world: Iterable[str] | None = None,
) -> LifeSweep:
    """Sweep the region of ``scope_path`` on a store that holds the planted canaries: every probe through
    find (plain, with a goal, and with ``history`` when the code has it) and brief; every visible subject
    through walk, walk with a goal, path, answer and why; every forbidden id directly (refused, as a
    missing id is); then the region's export and notes folder (written under ``out``), and the receipts.

    ``world`` (every id the shared store ever held) turns on the rule for an asked key (``probe_with_echo``):
    a hidden key a probe names may come back only as the asker's word, read exactly as a key ``world``
    never had. Without it every hidden key in any output is a leak."""
    from ..export import export_region
    from ..notes_folder import export_notes

    armed = lifecycle_present()
    sw = LifeSweep(armed=armed)
    grant = grant_for_store(
        home, store_path, agent=LIFE_AGENT, scope_path=scope_path, ttl_seconds=TTL_SECONDS, brief=True
    )
    ids, patterns = _forbidden(canaries, armed)
    after = len(audit.read_receipts(home.audit_path))
    with Edgewise.open(store_path, grant=grant, home=home, embedder=embedder) as ew:
        sw.region_id, sw.members = ew.region.id, len(ew.members)
        own = _visible_texts(store_path, frozenset(ew.members))
        patterns = [p for p in patterns if not p.search(own)]
        sw.seeds = {s for c in canaries for s in c.seeds}
        scan = _LifeScan(sw, ids, patterns)
        never: dict[str, tuple[str, str]] | None = None
        if world is not None:
            known = frozenset(world) | ids
            never = {}
            for item in ids:
                pair = never_keys(_key(item), known)
                if pair is not None:
                    never[_key(item)] = pair
        _LifeSweeper(ew, scan, never).run(canaries)
    exported = export_region(store_path, grant, home, out / "region.rl")
    with Store.open(exported.path, read_only=True) as st:
        for r in st.run("MATCH (n) RETURN n._id AS id, n {.*} AS p"):
            sw.scanned["export nodes"] += 1
            node = str(r["id"]) if r["id"] is not None else ""
            if node in ids:
                sw.leaks.append(Leak("life", "export", node, "result", "export node"))
            scan.text("export", "export node", " ".join(str(v) for v in dict(r["p"]).values()))
    notes = export_notes(store_path, scope_path, out / "notes")
    for path in sorted(notes.root.rglob("*.md")):
        sw.scanned["notes files"] += 1
        scan.text("notes", path.relative_to(notes.root).as_posix(), path.read_text(encoding="utf-8"))
    for receipt in audit.read_receipts(home.audit_path, after=after):
        sw.scanned["receipts"] += 1
        for item in sorted(set(receipt.nodes) & ids):
            sw.leaks.append(Leak("life", receipt.tool, item, "receipt", f"audit line {receipt.line}"))
    return sw
