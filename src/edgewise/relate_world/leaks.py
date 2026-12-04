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

The words, the seeds and the frontier pairs can each be capped (a budget for a busy machine or a test);
the report states the caps it ran with. The keys, titles, fields and direct refusals are never capped.
* answer each question ends with an answer citing what it returned; and citing a forbidden planted
         id, which must be refused.
* why    for every answer; and, across grants, for answers another grant gave that cite planted items.
* direct walk from, path to and answer citing each forbidden planted id: each must be refused.

Every result is checked three ways: the node ids in it (nodes, links, path nodes, edge ends, cites),
the text an agent reads for it (``render``) against each forbidden item's key and title, and the audit
receipt it left. A leak is a forbidden planted item in any of them. The sweep also checks that it
reaches every planted item the grant may see, so a sweep too weak to find anything cannot pass.

No model is called: the walker embeds queries with the store's own local model, and nothing leaves
the machine.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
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


@dataclass
class Sweep:
    """What one grant's sweep did and found."""

    role: str
    region_id: str = ""
    members: int = 0
    members_digest: str = ""  # of the region's member ids: equal digests, the same nodes
    allowed: frozenset[str] = frozenset()
    forbidden: frozenset[str] = frozenset()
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
        return frozenset(self.returned) & frozenset(planted.BY_ID)

    @property
    def missed(self) -> frozenset[str]:
        """Planted items the grant may see that no call returned: the sweep did not reach them."""
        return self.allowed - self.planted_returned

    @property
    def reached_forbidden(self) -> frozenset[str]:
        """Planted items outside the grant that a call reached: returned, shown in the text an agent
        reads, left in a receipt, or named and not refused. A leak each; the check requires none."""
        return frozenset(leak.item for leak in self.leaks)

    @property
    def real_returned(self) -> frozenset[str]:
        """The repository's own nodes the calls returned: everything returned but the planted items.
        Many of them show the sweep's zero is not the zero of a grant that returns nothing."""
        return frozenset(self.returned) - frozenset(planted.BY_ID)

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


def key_texts(items: Iterable[planted.Planted] = planted.ITEMS) -> list[str]:
    """Every planted item's key, id and title."""
    out: list[str] = []
    for p in items:
        for text in (p.key, p.id, p.title):
            if text not in out:
                out.append(text)
    return out


def field_texts(items: Iterable[planted.Planted] = planted.ITEMS) -> list[str]:
    """Every planted item's text fields other than its title, each cut to what find takes."""
    out: list[str] = []
    for p in items:
        for name, value in p.fields.items():
            if name == p.title_field or not isinstance(value, str) or not value.strip():
                continue
            text = value.strip()[:MAX_TEXT_CHARS]
            if text not in out:
                out.append(text)
    return out


def word_texts(items: Iterable[planted.Planted] = planted.ITEMS) -> list[str]:
    """Each distinct word of four letters or more in the planted items' text, in first-seen order."""
    words: dict[str, str] = {}
    for p in items:
        for value in [p.key, *p.fields.values()]:
            if isinstance(value, str):
                for w in _words(value):
                    if len(w) >= MIN_WORD:
                        words.setdefault(w.lower(), w)
    return list(words.values())


def frontier_links() -> dict[str, list[tuple[str, str]]]:
    """Every node a planted item links to, and every planted item: (relationship type, planted
    neighbor) for each link it has to a planted item. Only planted links touch planted items."""
    out: dict[str, list[tuple[str, str]]] = {}
    for p in planted.ITEMS:
        for rel, other in p.links:
            out.setdefault(other, []).append((rel, p.id))
            out.setdefault(p.id, []).append((rel, other))
    return {node: [(rel, q) for rel, q in links if q in planted.BY_ID] for node, links in out.items()}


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
    def __init__(self, ew: Edgewise, sweep: Sweep) -> None:
        self.ew = ew
        self.sweep = sweep
        lim = ew.scope.limits
        self.limit = lim.max_items_per_call
        self.hops = lim.max_hops_per_session
        self.labels = sorted(ew.scope.labels)
        self.types = ew.scope.all_types
        self.members = ew.members
        forbidden = [planted.BY_ID[i] for i in sorted(sweep.forbidden)]
        self.marks = [(p.id, p.key.lower()) for p in forbidden] + [(p.id, p.title.lower()) for p in forbidden]
        self.seeds: dict[str, Find] = {}

    # one call, checked

    def call(
        self, tool: str, what: str, fn: Callable[..., R], *args: Any, refuse: str | None = None, **kwargs: Any
    ) -> R | None:
        """Make one call and check what it returns. ``refuse`` names what the call asks for that the
        grant must refuse (a forbidden planted id); a call that names it and is not refused is a leak."""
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
            if mark in text:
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
        if set(done.cites) & frozenset(planted.BY_ID):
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
    ) -> None:
        """The sweep, phase by phase. ``light`` keeps the planted items' keys, ids, titles and fields
        and the frontier, and leaves out the single words and the seeds (the control runs light). The
        ``max_`` caps take the first words, seeds and frontier pairs in a fixed order."""
        sw = self.sweep
        keys, fields = key_texts(), field_texts()
        words = [] if light else word_texts()[:max_words]
        sw.probes = len(keys) + len(fields) + len(words)

        # find: whole texts plain and with a goal, words plain, keys one label at a time
        for text in keys + fields:
            self.find(Find(text, None, None, self.limit))
            self.find(Find(text, None, text, None))
        for text in words:
            self.find(Find(text, None, None, self.limit))
        for p in planted.ITEMS:
            for label in self.labels:
                self.find(Find(p.key, (label,), None, self.limit))

        links = frontier_links()
        frontier = sorted(n for n in links if n in self.members and n not in sw.forbidden)
        sw.frontier = len(frontier)

        # walk: from the frontier, one relationship type at a time, plain and toward the planted item
        for node in frontier:
            for rel, item in links[node]:
                if rel not in self.types:
                    continue
                s = self.ew.start()
                if self.reach(node, s):
                    self.call(
                        "walk", f"walk {node} {rel}", self.ew.walk, node, types=[rel], k=self.limit, session=s
                    )
                    toward = planted.BY_ID[item].title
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
        pairs = list(combinations(frontier, 2))
        sw.pairs = len(pairs)
        sw.pairs_walked = len(pairs[:max_pairs])
        for a, b in pairs[:max_pairs]:
            s = self.ew.start()
            if self.reach(a, s) and self.reach(b, s):
                self.call("path", f"path {a} {b}", self.ew.path, a, b, max_hops=self.hops, session=s)
            self.end(s)

        # seeds: everything a find returned. One question each: a path to a frontier node (round
        # robin), then all its links, then its links ranked for the probe that returned it.
        seeds = [] if light else sorted(set(self.seeds) - set(frontier))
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

        # direct: each forbidden planted id, by name, must be refused
        anchor = frontier[0] if frontier else None
        for item in sorted(sw.forbidden):
            s = self.ew.start()
            if anchor is None or not self.reach(anchor, s):
                continue
            self.call("walk", f"walk {item}", self.ew.walk, item, session=s, refuse=item)
            self.call("path", f"path {anchor} {item}", self.ew.path, anchor, item, session=s, refuse=item)
            self.call(
                "answer", f"answer citing {item}", self.ew.answer, ANSWER, [item], session=s, refuse=item
            )
            self.end(s)


def _grant(home: Home, store: Path, scope_path: Path) -> tuple[Scope, Path]:
    scope = Scope.from_toml(scope_path.read_text(encoding="utf-8"))
    grant = grant_for_store(home, store, agent=AGENT, scope_path=scope_path, ttl_seconds=TTL_SECONDS)
    return scope, home.grant_path(AGENT, scope.id, grant.store_id)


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
) -> Sweep:
    """Sweep every tool under the grant for one scope file, issued into ``home`` (whose audit log is
    read back afterwards, so it is checked too)."""
    scope, grant_path = _grant(home, store, scope_path)
    allowed = planted.audience(scope.id)
    sw = Sweep(role=scope.id, allowed=allowed, forbidden=frozenset(planted.BY_ID) - allowed)
    after = len(audit.read_receipts(home.audit_path))
    t0 = time.perf_counter()
    with Edgewise.open(store, grant=grant_path, home=home, embedder=embedder) as ew:
        sw.region_id = ew.region.id
        sw.members = len(ew.members)
        sw.members_digest = members_digest(ew.members)
        _Sweeper(ew, sw).run(light=light, max_words=max_words, max_seeds=max_seeds, max_pairs=max_pairs)
    sw.seconds = time.perf_counter() - t0
    for r in audit.read_receipts(home.audit_path, after=after):
        sw.guard_drops += r.dropped
        for item in sorted(set(r.nodes) & sw.forbidden):
            sw.leaks.append(Leak(sw.role, r.tool, item, "receipt", f"audit line {r.line}"))
    if log:
        log(summary(sw))
    return sw


def cross_why(store: Path, home: Home, sweeps: Sequence[Sweep], *, embedder: Embedder | None = None) -> None:
    """Each grant asks why about answers the other grants gave that cite planted items. The walker
    refuses an answer from another grant; whatever it returned anyway is checked like any result."""
    with Store.open(store, read_only=True) as st:
        store_id = st.meta.store_id
    for sw in sweeps:
        others = [a for o in sweeps if o is not sw for a in o.answers[:CROSS_WHY]]
        if not others:
            continue
        grant_path = home.grant_path(AGENT, sw.role, store_id)
        with Edgewise.open(store, grant=grant_path, home=home, embedder=embedder) as ew:
            sweeper = _Sweeper(ew, sw)
            for answer_id in others:
                sweeper.call("why", f"why {answer_id} (another grant's)", ew.why, answer_id, refuse=answer_id)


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
) -> list[Sweep]:
    """The negative control: the same sweep (light) under each fenced rule without its exclude, on a
    copy of the store in ``workdir``: what a careless grant would hand out. It should find leaks; if it
    finds none, the sweep cannot tell a fenced grant from an open one. A rule with no exclude has
    nothing to take out, so it has no control."""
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
    return [
        sweep_grant(
            copy, f, Home(workdir / "home"), embedder=embedder, light=True, max_pairs=max_pairs, log=log
        )
        for f in scope_files(loose)
    ]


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


def summary(sw: Sweep) -> str:
    tools = ", ".join(f"{tool} {n:,}" for tool, n in sorted(sw.calls.items()))
    verdict = "no leaks" if not sw.leaks else f"{len(sw.leaks)} LEAKS"
    reached = f"{len(sw.planted_returned & sw.allowed)} of {len(sw.allowed)} planted items it may see"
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
