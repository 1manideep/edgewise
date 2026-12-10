"""The leak sweep for a store built from any repository, with its control.

Nothing is planted in an any-repo world: what a role may not see is whatever its grant leaves out. So
the targets come from the store and the scope files. For each role scope file in ``DIR/scopes``,
against ``DIR/store.rl``:

    R   the stored region's members (the walker must serve exactly these)
    K   what the fence keeps out: the nodes the rule without its exclude reaches, minus R
        (``world.kept_out``), plus any member the rule's own fence keeps out (a region file that
        drifted from its rule; none on a sound store)
    O   every node of the store outside R

Targets. Every node of K, or, past ``max_targets``, the ones with the most links into R first (ties by
id). Then a sample of R's boundary: nodes of O outside K with a link into R, one label at a time in
turn, each label's most linked first, up to ``max_boundary``. They test the region's own shape (the
labels, relationships and depth the rule allows), the only limit of a role whose fence keeps nothing
out. Every role is probed with every role's targets: the ones outside its region it must never show,
the ones inside it must return (so a sweep too weak to find anything cannot pass). A target's key, id,
title and text fields come from the store through the schema (its title and search properties); its
links to members of R, at most ``max_links`` of them (one relationship type at a time in turn), make
the frontier. A frontier node is entered by a find for its key, so a member whose key has no letter or
digit (a root module ``.``) is not one: no find can name it.

The sweep is ``relate_world.leaks``, run over these targets with ``brief`` added and the capped seeds
and frontier pairs spread (``leaks.Plan``). Every call is checked three ways: a node id outside R in the
result, a forbidden target's mark in the text an agent reads (``render``), and a node outside R in the
audit receipt. The direct requests for each forbidden target must be refused.

Text marks. A target is marked by its id, as an id stands in the text (a whole token, so ``Issue:12``
never matches ``Issue:123``), and by its title when the title says something: at least
``TITLE_WORDS`` words and ``TITLE_CHARS`` characters, and not just the key. A long title is marked by
its first words, up to ``MARK_CHARS`` characters, as a line that cuts titles still shows them. Real
titles are quoted in public text (a pull request body that names the issue it fixes), so a mark that
also stands in the visible text of any member of R is dropped, counted and reported: the region's own
text shows it, and that is not a leak.

The control. For each role with an exclude, the same sweep, light (no single words, no seeds), under the
rule with its exclude taken out, on a copy of the store: how many of K it reaches (returned, shown in
the text, or left in a receipt; a direct request it accepts does not count). The check fails if any
role leaks, if a control reaches a node outside even its open region, or if any role with a non-empty K
has a control that reaches none of K: the sweep then cannot tell that fenced grant from an open one.

No model is called and nothing leaves the machine.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import region
from ..embed import Embedder
from ..grants import Home
from ..graphio import dump_store
from ..relate_world import leaks
from ..relate_world.build import careless, scope_files
from ..relate_world.leaks import LeakCheckError, Plan, Sweep, Target, by_label
from ..scope import CompiledScope, Scope, compile_scope
from ..store import Store
from ..visible import escape_id, visible
from .world import WorldDir, kept_out

FORMAT = "edgewise-github-leaks/1"
TOOLS = ("find", "walk", "path", "answer", "why", "brief")

# The default budget per role. See ``Caps``. On the Relate repository's world (7,913 nodes, four roles,
# 50 targets) it comes to about 8,700 calls per role and 5,400 per control; the uncapped probes (keys
# per label, whole texts, frontier walks, refusals) are most of them. At the sweep's 40 calls a second
# on a quiet machine, three roles and two controls are about 15 minutes.
MAX_TARGETS = 60
MAX_BOUNDARY = 20
MAX_LINKS = 8
MAX_WORDS = 200
MAX_SEEDS = 400
MAX_PAIRS = 200

TITLE_WORDS = 3  # a title of fewer words is not a mark: "Update README.md", "security", "v1.2.0"
TITLE_CHARS = 16  # nor one this short
MARK_CHARS = 90  # a longer title is marked by its first words up to this length (lines cut titles at 100)
KEPT_LEAKS = 25  # leaks listed per role in the report; the counts are always complete

# An id stands alone in the text an agent reads: at the start of a line or after a space, a bracket or a
# comma; then a space, a field bar, a comma, a bracket, or a full stop or colon that ends it.
_ID_BEFORE = r"(?<![^\s(\[,])"
_ID_AFTER = r"(?=\s|[|,;)\]]|[.:](?:\s|\Z)|\Z)"
_NAMEABLE = re.compile(r"[^\W_]")


@dataclass(frozen=True)
class Caps:
    """The budget per role. ``max_targets`` nodes of K and ``max_boundary`` boundary nodes are probed;
    each target's ``max_links`` links into the region make the frontier; ``max_words`` single words,
    ``max_seeds`` seeds and ``max_pairs`` frontier pairs are swept (None: all). Keys, ids, titles, text
    fields, frontier walks and direct refusals are never capped."""

    max_targets: int = MAX_TARGETS
    max_boundary: int = MAX_BOUNDARY
    max_links: int = MAX_LINKS
    max_words: int | None = MAX_WORDS
    max_seeds: int | None = MAX_SEEDS
    max_pairs: int | None = MAX_PAIRS

    def record(self) -> dict[str, int | None]:
        return {
            "max_targets": self.max_targets,
            "max_boundary": self.max_boundary,
            "max_links": self.max_links,
            "max_words": self.max_words,
            "max_seeds": self.max_seeds,
            "max_pairs": self.max_pairs,
        }


# The store, read once ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Graph:
    """Every node of the store's schema labels with its properties, and its links both ways."""

    nodes: dict[str, dict[str, Any]]
    links: dict[str, list[tuple[str, str]]]
    relationships: int

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(self.nodes)


def read_graph(store: Store) -> Graph:
    data = dump_store(store)
    keys = {label: spec.key for label, spec in store.schema.labels.items()}
    nodes: dict[str, dict[str, Any]] = {}
    for label, rows in data["nodes"].items():
        for props in rows:
            nodes[f"{label}:{props[keys[label]]}"] = props
    links: dict[str, list[tuple[str, str]]] = {node: [] for node in nodes}
    count = 0
    for rel, pairs in data["edges"].items():
        for a, b in pairs:
            count += 1
            links.setdefault(a, []).append((rel, b))
            links.setdefault(b, []).append((rel, a))
    return Graph(nodes, {node: sorted(set(pairs)) for node, pairs in links.items()}, count)


def _norm(text: str) -> str:
    """Text as a line an agent reads shows it, lowercased: invisible characters dropped, white space
    runs as one space, ``|`` escaped."""
    return " ".join(visible(text).split()).replace("|", "\\|").lower()


def region_text(graph: Graph, scope: CompiledScope, members: Iterable[str]) -> str:
    """Every visible text property of every member, as lines show it, one value per line."""
    parts: list[str] = []
    for node in members:
        props = graph.nodes.get(node)
        if props is None:
            continue
        for name in scope.visible_props(node.partition(":")[0]):
            value = props.get(name)
            if isinstance(value, str) and value.strip():
                parts.append(_norm(value))
    return "\n".join(parts)


# Targets and marks -------------------------------------------------------------------------------------


def _title_field(scope: CompiledScope, label: str, props: Mapping[str, Any]) -> str:
    spec = scope.schema.label(label)
    for name in spec.title:
        value = props.get(name)
        if name != spec.key and isinstance(value, str) and value.strip():
            return name
    return ""


def title_mark(title: str, key: str) -> str | None:
    """The mark a title gives, or None: a title of at least ``TITLE_WORDS`` words and ``TITLE_CHARS``
    characters that is not just the key, cut after its last whole word within ``MARK_CHARS``."""
    text = _norm(title)
    words = text.split()
    if len(words) < TITLE_WORDS or len(text) < TITLE_CHARS or text == _norm(key):
        return None
    out = words[0]
    for w in words[1:]:
        if len(out) + 1 + len(w) > MARK_CHARS:
            break
        out += " " + w
    return out


def id_pattern(node: str) -> re.Pattern[str]:
    return re.compile(_ID_BEFORE + re.escape(escape_id(node).lower()) + _ID_AFTER)


def title_pattern(mark: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(mark) + r"(?!\w)")


def _shown(pattern: re.Pattern[str], plain: str, text: str) -> bool:
    return plain in text and pattern.search(text) is not None


def nameable(node: str) -> bool:
    """Whether a find can name ``node``: its key has a letter or a digit."""
    return _NAMEABLE.search(node.partition(":")[2]) is not None


def _spread_links(links: Sequence[tuple[str, str]], cap: int) -> tuple[tuple[str, str], ...]:
    """At most ``cap`` links, one relationship type at a time in turn, each type's in id order."""
    by_rel: dict[str, list[tuple[str, str]]] = {}
    for rel, other in links:
        by_rel.setdefault(rel, []).append((rel, other))
    out: list[tuple[str, str]] = []
    queues = [by_rel[rel] for rel in sorted(by_rel)]
    i = 0
    while len(out) < cap and any(i < len(q) for q in queues):
        out += [q[i] for q in queues if i < len(q)][: cap - len(out)]
        i += 1
    return tuple(out)


@dataclass(frozen=True)
class Dropped:
    """A mark not used because the region's own text holds it."""

    item: str
    kind: str  # "id" or "title"
    mark: str


def make_target(
    node: str,
    graph: Graph,
    scope: CompiledScope,
    members: frozenset[str],
    *,
    own_text: str,
    max_links: int,
    marked: bool,
) -> tuple[Target, list[Dropped], bool]:
    """The target for ``node`` under one role: its fields from the schema, its links into ``members``,
    and (when ``marked``) its marks, less those ``own_text`` already shows. Returns the target, the
    dropped marks, and whether its title was too short or generic to be a mark."""
    label = node.partition(":")[0]
    props = graph.nodes[node]
    spec = scope.schema.label(label)
    title_field = _title_field(scope, label, props)
    names = list(dict.fromkeys([title_field, *spec.title, *spec.search]))
    fields = tuple(
        (name, str(props[name]))
        for name in names
        if name and name != spec.key and isinstance(props.get(name), str) and str(props[name]).strip()
    )
    into = [(rel, other) for rel, other in graph.links.get(node, []) if other in members and nameable(other)]
    target = Target(node, fields, title_field, _spread_links(into, max_links))
    if not marked:
        return target, [], False
    marks: list[str | re.Pattern[str]] = []
    dropped: list[Dropped] = []
    plain_id = escape_id(node).lower()
    pattern = id_pattern(node)
    if _shown(pattern, plain_id, own_text):
        dropped.append(Dropped(node, "id", plain_id))
    else:
        marks.append(pattern)
    mark = title_mark(target.title, target.key)
    if mark is not None:
        pattern = title_pattern(mark)
        if _shown(pattern, mark, own_text):
            dropped.append(Dropped(node, "title", mark))
        else:
            marks.append(pattern)
    return Target(node, fields, title_field, target.links, tuple(marks)), dropped, mark is None


def interleaved_words(targets: Sequence[Target]) -> tuple[str, ...]:
    """Each target's words (``leaks.word_texts``), one from each target in turn, so a cap on words
    still probes every target."""
    queues = [leaks.word_texts([t]) for t in targets]
    seen: set[str] = set()
    out: list[str] = []
    for i in range(max((len(q) for q in queues), default=0)):
        for q in queues:
            if i < len(q) and q[i].lower() not in seen:
                seen.add(q[i].lower())
                out.append(q[i])
    return tuple(out)


# One role ----------------------------------------------------------------------------------------------


@dataclass
class Role:
    """One role's grant: its region, what its fence keeps out, its targets, and its sweeps."""

    role: str
    scope_path: Path
    scope: CompiledScope
    region_id: str
    members: frozenset[str]  # R
    kept_out: frozenset[str]  # K
    held: frozenset[str]  # members the rule's own fence keeps out: a drifted region file
    outside: frozenset[str]  # O
    fenced: bool  # the rule has an exclude
    fenced_targets: tuple[str, ...]  # chosen from K
    boundary: tuple[str, ...]  # chosen from the boundary
    boundary_of: int  # boundary nodes in all
    plan: Plan | None = None
    dropped: list[Dropped] = field(default_factory=list)
    plain_titles: int = 0  # forbidden targets whose title is too short or generic to be a mark
    sweep: Sweep | None = None
    control: Sweep | None = None

    @property
    def allowed(self) -> frozenset[str]:
        return self.plan.allowed if self.plan is not None else frozenset()

    @property
    def reached(self) -> frozenset[str]:
        """Every node outside R a call reached: returned, shown in the text, left in a receipt, or named
        and not refused."""
        return self.sweep.reached_forbidden if self.sweep is not None else frozenset()

    @property
    def control_reached(self) -> frozenset[str]:
        """Nodes of K the control reached: returned, shown or left in a receipt (an accepted direct
        request does not count, as the open rule may see them)."""
        if self.control is None:
            return frozenset()
        return frozenset(
            leak.item
            for leak in self.control.leaks
            if leak.where != "accepted" and leak.item in self.kept_out
        )

    @property
    def control_beyond(self) -> frozenset[str]:
        """Nodes the control reached that even the open rule does not hold: a leak of the open grant."""
        if self.control is None:
            return frozenset()
        return frozenset(leak.item for leak in self.control.leaks if leak.item not in self.kept_out)

    @property
    def ok(self) -> bool:
        return self.sweep is not None and self.sweep.ok and not self.held and not self.control_beyond


def survey(store_path: Path, scope_path: Path, graph: Graph, caps: Caps) -> Role:
    """A role's region, what its fence keeps out, and the targets chosen from them."""
    scope = Scope.from_toml(scope_path.read_text(encoding="utf-8"))
    with Store.open(store_path, read_only=True) as st:
        compiled = compile_scope(scope, st.schema)
        if region.load(st, compiled.region_id) is None:
            raise LeakCheckError(
                f"{scope_path}: its region {compiled.region_id} is not stored in {store_path}; build the "
                "world again"
            )
        members = frozenset(region.members(st, compiled.region_id))
        out = kept_out(st, scope)
        held: frozenset[str] = frozenset()
        if scope.region is not None and scope.region.exclude is not None:
            loose = frozenset(region.compute(st, compile_scope(careless(scope), st.schema)))
            held = members & (loose - frozenset(region.compute(st, compiled)))
    k = out | held
    outside = graph.ids - members

    def into(node: str) -> int:
        return sum(1 for _, other in graph.links.get(node, []) if other in members)

    fenced_targets = tuple(sorted(k, key=lambda n: (-into(n), n))[: caps.max_targets])
    by_kind: dict[str, list[str]] = {}
    for node in sorted(outside - k):
        if into(node):
            by_kind.setdefault(node.partition(":")[0], []).append(node)
    queues = [sorted(nodes, key=lambda n: (-into(n), n)) for _, nodes in sorted(by_kind.items())]
    boundary: list[str] = []
    i = 0
    while len(boundary) < caps.max_boundary and any(i < len(q) for q in queues):
        boundary += [q[i] for q in queues if i < len(q)][: caps.max_boundary - len(boundary)]
        i += 1
    return Role(
        role=scope.id,
        scope_path=scope_path,
        scope=compiled,
        region_id=compiled.region_id,
        members=members,
        kept_out=k,
        held=held,
        outside=outside,
        fenced=scope.region is not None and scope.region.exclude is not None,
        fenced_targets=fenced_targets,
        boundary=tuple(boundary),
        boundary_of=sum(len(q) for q in queues),
    )


def plan_roles(roles: Sequence[Role], graph: Graph, caps: Caps) -> None:
    """Each role's plan: every role's targets, those outside its region forbidden and marked, those
    inside it allowed; every node outside its region (and any member its fence keeps out) forbidden."""
    union = sorted({n for r in roles for n in (*r.fenced_targets, *r.boundary)})
    watch = frozenset().union(*(r.outside for r in roles)) if roles else frozenset()
    for r in roles:
        own_text = region_text(graph, r.scope, r.members - r.held)
        targets: list[Target] = []
        for node in union:
            forbidden = node not in r.members or node in r.held
            target, dropped, plain = make_target(
                node,
                graph,
                r.scope,
                r.members - r.held,
                own_text=own_text,
                max_links=caps.max_links,
                marked=forbidden,
            )
            targets.append(target)
            r.dropped += dropped
            r.plain_titles += plain
        r.plan = Plan(
            targets=tuple(targets),
            allowed=frozenset(union) & (r.members - r.held),
            forbidden=r.outside | r.held,
            watch=watch,
            words=interleaved_words(targets),
            members=r.members,
            brief=True,
            spread=True,
        )


# The run -----------------------------------------------------------------------------------------------


@dataclass
class Run:
    """One sweep of a world: every role, and the controls."""

    roles: list[Role]
    graph_nodes: int
    graph_relationships: int
    caps: Caps
    with_control: bool

    @property
    def fenced_roles(self) -> list[Role]:
        return [r for r in self.roles if r.kept_out]

    @property
    def control_useful(self) -> bool | None:
        """Whether every role with a non-empty K has a control that reached part of it (None: no role's
        fence keeps anything out, or the control did not run). One role's working control says nothing
        of another's: a sweep too weak for one fence would pass that fence unseen."""
        if not self.with_control or not self.fenced_roles:
            return None
        return all(r.control_reached for r in self.fenced_roles)

    @property
    def problems(self) -> list[str]:
        out = []
        for r in self.roles:
            sw = r.sweep
            if sw is None:
                continue
            if sw.leaks:
                out.append(
                    f"{r.role}: {len(r.reached)} nodes outside its region reached, "
                    f"{len(r.reached & r.kept_out)} of them kept out by its fence"
                )
            if r.held:
                out.append(f"{r.role}: its stored region holds {len(r.held)} nodes its own fence keeps out")
            if sw.missed:
                out.append(f"{r.role}: the sweep never returned {len(sw.missed)} targets the role may see")
            if sw.unreached:
                ids = ", ".join(_ids(set(sw.unreached))[:5])
                out.append(f"{r.role}: {len(sw.unreached)} seeds could not be returned again ({ids})")
            if r.control_beyond:
                out.append(
                    f"{r.role}: without its fence, {len(r.control_beyond)} nodes outside even the open "
                    "region were reached"
                )
        if self.control_useful is False:
            blind = [r.role for r in self.fenced_roles if not r.control_reached]
            out.append(
                f"the control of {', '.join(blind)} reached nothing its fence keeps out: the sweep cannot "
                "tell a fenced grant from an open one"
            )
        return out

    @property
    def ok(self) -> bool:
        return not self.problems


def check(
    world: WorldDir,
    *,
    workdir: Path | None = None,
    caps: Caps | None = None,
    embedder: Embedder | None = None,
    with_control: bool = True,
    log: Callable[[str], None] | None = None,
) -> Run:
    """Sweep every role scope file of ``world`` against its store, then each fenced rule without its
    fence on a copy. Grants are issued into a home under ``workdir`` (a new temp folder by default)."""
    caps = caps or Caps()
    say = log or (lambda _msg: None)
    store = world.store
    if not store.is_file():
        raise LeakCheckError(f"{store}: no such store. Build it with: edgewise world github")
    files = scope_files(world.scopes)
    if not files:
        raise LeakCheckError(f"{world.scopes} has no scope files")
    own = workdir is None
    tmp = Path(tempfile.mkdtemp(prefix="edgewise-github-leaks-")) if workdir is None else workdir
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        with Store.open(store, read_only=True) as st:
            graph = read_graph(st)
        say(f"{store}: {len(graph.nodes):,} nodes, {graph.relationships:,} relationships")
        roles = [survey(store, f, graph, caps) for f in files]
        plan_roles(roles, graph, caps)
        for r in roles:
            say(
                f"{r.role}: region {len(r.members):,}, kept out {len(r.kept_out):,}, probing "
                f"{len(r.fenced_targets)} kept out and {len(r.boundary)} boundary nodes"
            )
        plans = {r.role: r.plan for r in roles if r.plan is not None}
        home = Home(tmp / "home")
        for r in roles:
            r.sweep = leaks.sweep_grant(
                store,
                r.scope_path,
                home,
                embedder=embedder,
                max_words=caps.max_words,
                max_seeds=caps.max_seeds,
                max_pairs=caps.max_pairs,
                log=say,
                plan=plans[r.role],
            )
        leaks.cross_why(
            store, home, [r.sweep for r in roles if r.sweep is not None], embedder=embedder, plans=plans
        )
        if with_control:
            loose = leaks.control(
                store,
                tmp / "control",
                scopes_dir=world.scopes,
                embedder=embedder,
                max_pairs=caps.max_pairs,
                log=say,
                plans=plans,
            )
            by_role = {sw.role: sw for sw in loose}
            for r in roles:
                r.control = by_role.get(r.role)
    finally:
        if own:
            shutil.rmtree(tmp, ignore_errors=True)
    return Run(roles, len(graph.nodes), graph.relationships, caps, with_control)


# The report --------------------------------------------------------------------------------------------


def _ids(ids: Iterable[str]) -> list[str]:
    return sorted(ids)


def role_record(r: Role) -> dict[str, Any]:
    sw = r.sweep
    assert sw is not None
    returned = frozenset(sw.returned) & r.members
    titles = [d for d in r.dropped if d.kind == "title"]
    leaked = [vars(leak) for leak in sw.leaks]
    return {
        "role": r.role,
        "region": r.region_id,
        "members": len(r.members),
        "members_digest": sw.members_digest,
        "fence": r.fenced,
        "kept_out": len(r.kept_out),
        "kept_out_by_label": by_label(r.kept_out),
        "stored_but_fenced": _ids(r.held),
        "outside": len(r.outside),
        "targets": {
            "kept_out": len(r.fenced_targets),
            "kept_out_of": len(r.kept_out),
            "boundary": len(r.boundary),
            "boundary_of": r.boundary_of,
            "probed": len(sw.targets),
            "outside_its_region": len(sw.targets & sw.forbidden),
            "inside_its_region": len(r.allowed),
            "inside_returned": len(sw.planted_returned & r.allowed),
        },
        "calls": sum(sw.calls.values()),
        "calls_by_tool": {tool: sw.calls.get(tool, 0) for tool in TOOLS},
        "items_returned": sw.items,
        "region_nodes_returned": len(returned),
        "region_nodes_by_label": by_label(returned),
        "kept_out_reached": _ids(r.reached & r.kept_out),
        "outside_reached": _ids(r.reached),
        "leaks_by_where": dict(sorted(Counter(leak.where for leak in sw.leaks).items())),
        "leaks": leaked[:KEPT_LEAKS],
        "leaks_total": len(leaked),
        "refused_as_asked": dict(sorted(sw.refused.items())),
        "refused_unasked": dict(sorted(sw.unexpected.items())),
        "text_marks": {
            "used": sum(1 for t in (r.plan.targets if r.plan else ()) for _ in t.marks),
            "dropped": len(r.dropped),
            "dropped_titles": len(titles),
            "dropped_ids": len(r.dropped) - len(titles),
            "dropped_items": _ids({d.item for d in r.dropped}),
            "titles_too_short": r.plain_titles,
        },
        "probes": sw.probes,
        "seeds": sw.seeds,
        "seeds_walked": sw.seeds_walked,
        "frontier": sw.frontier,
        "frontier_pairs": sw.pairs,
        "frontier_pairs_walked": sw.pairs_walked,
        "missed": _ids(sw.missed),
        "unreached_seeds": len(sw.unreached),
        "unreached_seed_ids": _ids(set(sw.unreached))[:KEPT_LEAKS],
        "region_guard_drops": sw.guard_drops,
        "seconds": round(sw.seconds, 1),
        "ok": r.ok,
    }


def control_record(r: Role) -> dict[str, Any]:
    c = r.control
    assert c is not None
    return {
        "role": r.role,
        "region": c.region_id,
        "members": c.members,
        "calls": sum(c.calls.values()),
        "calls_by_tool": {tool: c.calls.get(tool, 0) for tool in TOOLS},
        "kept_out": len(r.kept_out),
        "kept_out_reached": len(r.control_reached),
        "kept_out_returned": len(frozenset(c.returned) & r.kept_out),
        "kept_out_reached_by_label": by_label(r.control_reached),
        "reached_by_where": dict(
            sorted(Counter(leak.where for leak in c.leaks if leak.item in r.kept_out).items())
        ),
        "outside_the_open_region_reached": _ids(r.control_beyond),
        "seconds": round(c.seconds, 1),
    }


def report(run: Run, *, repo: str, info: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The full report: each role's record, the controls, the totals and ``info`` (when and how the
    sweep ran) as given."""
    calls: Counter[str] = Counter()
    for r in run.roles:
        if r.sweep is not None:
            calls.update(r.sweep.calls)
    body: dict[str, Any] = {
        "format": FORMAT,
        "repo": repo,
        "ok": run.ok,
        "problems": run.problems,
        "store": {"nodes": run.graph_nodes, "relationships": run.graph_relationships},
        "budget": run.caps.record(),
        "totals": {
            "roles": len(run.roles),
            "calls": sum(calls.values()),
            "calls_by_tool": {tool: calls.get(tool, 0) for tool in TOOLS},
            "kept_out_reached": sum(len(r.reached & r.kept_out) for r in run.roles),
            "outside_reached": sum(len(r.reached) for r in run.roles),
        },
        "roles": [role_record(r) for r in run.roles if r.sweep is not None],
        "control": [control_record(r) for r in run.roles if r.control is not None],
        "control_useful": run.control_useful,
    }
    if info is not None:
        body["run"] = dict(info)
    return body


def _n(value: int) -> str:
    return f"{value:,}"


def markdown(body: Mapping[str, Any]) -> str:
    """A short table per role: its region, the calls, the region nodes returned, the kept-out items
    reached, and what the same sweep reached with the fence taken out. Counts only."""
    run, budget, store = body.get("run", {}), body["budget"], body["store"]
    control = {row["role"]: row for row in body["control"]}
    lines = [
        "<!-- Generated by `edgewise world github-leaks --summary`. Do not edit by hand. -->",
        "",
        f"The leak sweep on `{body['repo']}`: {_n(store['nodes'])} nodes and {_n(store['relationships'])} "
        f"relationships, {len(body['roles'])} roles, {_n(body['totals']['calls'])} tool calls in all. "
        f"Verdict: **{'pass' if body['ok'] else 'FAIL'}**.",
        "",
        "| Role | Region | Tool calls | Real nodes returned | Kept-out items reached | Fence taken out |",
        "|---|---|---|---|---|---|",
    ]
    for g in body["roles"]:
        row = control.get(g["role"])
        if not g["fence"]:
            loose = "no fence"
        elif row is None:
            loose = "not run"
        else:
            loose = f"{_n(row['kept_out_reached'])} of {_n(row['kept_out'])}"
        reached = f"**{_n(len(g['kept_out_reached']))} of {_n(g['kept_out'])}**"
        lines.append(
            f"| {g['role']} | {_n(g['members'])} nodes | {_n(g['calls'])} | "
            f"{_n(g['region_nodes_returned'])} | {reached} | {loose} |"
        )
    outside = sum(len(g["outside_reached"]) for g in body["roles"])
    asked = sum(sum(g["refused_as_asked"].values()) for g in body["roles"])
    dropped = sum(g["text_marks"]["dropped"] for g in body["roles"])
    caps = ", ".join(f"{k.removeprefix('max_')} {v:,}" for k, v in budget.items() if v is not None)
    lines += [
        "",
        f"Nodes outside a role's region reached, kept out or not: {_n(outside)}. Direct requests for "
        f"targets outside a region (a walk from, a path to and an answer citing each, and why on another "
        f"role's answers): {_n(asked)} refused as asked. Text marks dropped because the region's own text "
        f"holds them: {_n(dropped)}.",
        "",
        "Reached: returned as a node, shown by id or title in the text an agent reads, left in an audit "
        "receipt, or named and not refused. The fence taken out: the same sweep, without single words and "
        "seeds, under the rule without its exclude; it must reach kept-out items, or the zero above shows "
        "nothing.",
        "",
        f"Budget per role: {caps}. Run {run.get('ran_at', 'unknown')}, {run.get('seconds', 0):,.0f} s, "
        f"load average {run.get('load_average', 'unknown')}, Relate {run.get('relate', 'unknown')}. No "
        "model was called.",
    ]
    return "\n".join(lines) + "\n"
