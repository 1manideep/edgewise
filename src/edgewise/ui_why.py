"""Why a node is outside a region, worked out on the graph the UI already holds in memory.

The owner's ``edgewise why-not`` (``region.why_not``) asks the store: each of its checks is one shortest
path search of up to ``MAX_DEPTH`` steps, and on a store the size of world v2 a node that no allowed path
reaches takes minutes to explain. The UI explains on every click, so it runs the same checks, in the same
order, with the same sentences, as breadth first searches over the nodes and edges it loaded at start.
``tests/test_ui_why.py`` holds it to ``region.why_not``'s own cases, sentence for sentence.

Each answer also has a short rule name and one plain line for the panel; the full sentence, with the
path it rests on, is there for whoever wants it.

Fences are walls here too (G9): given the items a fence keeps out of the region (``walls``, as
``region.fences_for`` gives them), no search steps on one, so no path and no sentence names one.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from .region import REFRESH, Route
from .scope import MAX_DEPTH, CompiledScope, join_words

# A step from the node you stand on: the link's type, "out" when the link starts there, and the label of
# the node it leads to.
Step = Callable[[str, str, str], bool]


@dataclass(frozen=True)
class WhyNot:
    """``rule`` names the check that decided, ``line`` says it in a few words, ``sentence`` is the owner
    command's own text."""

    rule: str
    line: str
    sentence: str


class Paths:
    """Shortest paths over a fixed set of labelled nodes and typed links."""

    def __init__(self, labels: Mapping[str, str], edges: Iterable[tuple[str, str, str]]) -> None:
        self.labels = labels
        self.out: dict[str, list[tuple[str, str]]] = defaultdict(list)
        self._fenced: dict[str, frozenset[str]] = {}
        self.into: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for a, rel, b in edges:
            if a == b or a not in labels or b not in labels:
                continue
            self.out[a].append((rel, b))
            self.into[b].append((rel, a))

    def excluded(self, scope: CompiledScope) -> frozenset[str]:
        """Every node the scope's exclude reaches, as ``region.excluded`` finds it: breadth first from the
        exclude's start nodes, through its own types and directions, through any label, up to its depth.
        Worked out once per rule."""
        ex = scope.exclude
        if ex is None:
            return frozenset()
        if scope.rule_digest not in self._fenced:
            ok = _exclude_step(scope)
            seen = {s for s in ex.start if s in self.labels}
            frontier = sorted(seen)
            for _ in range(ex.depth):
                nxt = []
                for x in frontier:
                    for rel, y in self.out[x]:
                        if y not in seen and ok(rel, "out", self.labels[y]):
                            seen.add(y)
                            nxt.append(y)
                    for rel, y in self.into[x]:
                        if y not in seen and ok(rel, "in", self.labels[y]):
                            seen.add(y)
                            nxt.append(y)
                frontier = nxt
            self._fenced[scope.rule_digest] = frozenset(seen)
        return self._fenced[scope.rule_digest]

    def shortest(
        self,
        starts: Sequence[str],
        target: str,
        ok: Step,
        bound: int = MAX_DEPTH,
        avoid: frozenset[str] = frozenset(),
    ) -> Route | None:
        """The shortest path from any start to ``target`` whose every step passes ``ok``, at most ``bound``
        steps, never stepping onto a node in ``avoid``; of several, the one whose node ids sort first, as
        ``region.why_not`` picks."""
        if target not in self.labels or target in avoid:
            return None
        # Steps to go, counted back from the target: a step x -> y is allowed when ok(type, direction
        # seen from x, label of y).
        togo = {target: 0}
        queue = deque([target])
        while queue:
            y = queue.popleft()
            d = togo[y]
            if d >= bound or y in avoid:  # a path may start on an avoided node, but never step onto one
                continue
            ylab = self.labels[y]
            for rel, x in self.into[y]:  # x -[rel]-> y, walked forward from x
                if x not in togo and ok(rel, "out", ylab):
                    togo[x] = d + 1
                    queue.append(x)
            for rel, x in self.out[y]:  # y -[rel]-> x, walked backward from x
                if x not in togo and ok(rel, "in", ylab):
                    togo[x] = d + 1
                    queue.append(x)
        reached = [s for s in starts if s in togo and s not in avoid]
        if not reached:
            return None
        length = min(togo[s] for s in reached)
        here = min(s for s in reached if togo[s] == length)
        nodes = [here]
        edges: list[tuple[str, str, str]] = []
        while togo[here] > 0:
            options: list[tuple[str, tuple[str, str, str]]] = []
            for rel, y in self.out[here]:
                if togo.get(y) == togo[here] - 1 and y not in avoid and ok(rel, "out", self.labels[y]):
                    options.append((y, (here, rel, y)))
            for rel, y in self.into[here]:
                if togo.get(y) == togo[here] - 1 and y not in avoid and ok(rel, "in", self.labels[y]):
                    options.append((y, (y, rel, here)))
            here, edge = min(options)
            nodes.append(here)
            edges.append(edge)
        return Route(nodes, edges)


def why_not(
    paths: Paths,
    scope: CompiledScope,
    stored: Mapping[str, int | None],
    node_id: str,
    *,
    walls: Collection[str] = frozenset(),
) -> WhyNot:
    """The first rule of ``scope`` that keeps ``node_id`` out of its stored region ``stored``: the checks
    and sentences of ``region.why_not``, in its order. ``walls`` is every item a fence keeps out of the
    region (``region.fences_for``): one of them is kept from every reader, and no search steps on one,
    whichever rule it relaxes, so every answer reads as it would on the graph without them."""
    walls = frozenset(walls)
    label = paths.labels.get(node_id)
    if label is None:
        return WhyNot("missing", "Not in this store.", f"There is no node {node_id} in this store.")
    if label not in scope.labels:
        return WhyNot(
            "label",
            f"The rule leaves out every {label}.",
            f"The rule does not allow the label {label}.",
        )
    if node_id in walls:
        return WhyNot(
            "withheld",
            "Kept from every reader.",
            f"{node_id} is kept from every reader: a fence keeps it out of every region, or the sync "
            "withdrew it.",
        )
    fenced = paths.excluded(scope)
    if scope.exclude is not None and node_id in fenced:
        never = "and a region never enters what its exclude reaches."
        if node_id in scope.exclude.start:
            return WhyNot(
                "excluded",
                "The rule's exclude starts here; a region never enters it.",
                f"The rule excludes {node_id}: it is a start node of the exclude, {never}",
            )
        starts = [s for s in scope.exclude.start if s in paths.labels]
        route = paths.shortest(starts, node_id, _exclude_step(scope), scope.exclude.depth, avoid=walls)
        if route is None:  # the exclude reaches it only through a fenced item, which no text names
            return WhyNot(
                "excluded",
                "The rule's exclude reaches it; a region never enters there.",
                f"The rule excludes {node_id}: its exclude reaches it, {never}",
            )
        return WhyNot(
            "excluded",
            "The rule's exclude reaches it; a region never enters there.",
            f"The rule excludes {node_id}: its exclude reaches it ({route.text()}), {never}",
        )
    if scope.start is None:
        if node_id in stored:
            return WhyNot("member", "Inside.", f"{node_id} is in the region: the rule reaches every {label}.")
        return WhyNot(
            "stale",
            "Newer than the stored region.",
            f"{node_id} is allowed by the rule but missing from the stored region. {REFRESH}",
        )
    if node_id in scope.start:
        return WhyNot(
            "member", "Inside.", f"{node_id} is a start node of the rule, so it is in the region at depth 0."
        )
    starts = [s for s in scope.start if s in paths.labels]
    types = scope.all_types
    if not types:
        return WhyNot(
            "no-links",
            "The rule follows no links.",
            "The rule allows no link types, so only its start nodes are in the region.",
        )
    any_way = paths.shortest(starts, node_id, lambda rel, _d, _l: rel in types, avoid=walls)
    if any_way is None:
        everything = paths.shortest(starts, node_id, lambda _r, _d, _l: True, avoid=walls)
        if everything is None:
            return WhyNot(
                "unlinked",
                f"Nothing links it to the rule's start within {MAX_DEPTH} steps.",
                f"No start node is linked to {node_id} within {MAX_DEPTH} steps, by any link.",
            )
        needed = sorted({rel for _, rel, _ in everything.edges} - types)
        return WhyNot(
            "links",
            f"Every way in needs {join_words(needed)}, which the rule does not follow.",
            f"No start node reaches {node_id} through the link types the rule allows, even ignoring their "
            f"directions. The shortest path through any link needs {join_words(needed)}, which the rule "
            f"does not allow: {everything.text()}.",
        )
    out_types = set(scope.types("out"))
    in_types = set(scope.types("in"))

    def directed(rel: str, way: str, _label: str) -> bool:
        return rel in (out_types if way == "out" else in_types)

    walked = paths.shortest(starts, node_id, directed, avoid=walls)
    if walked is None:
        wrong = _wrong_way(any_way, scope)
        return WhyNot(
            "direction",
            f"Every way in follows {wrong.split(' ')[0]} against the direction the rule allows.",
            f"Every path within {MAX_DEPTH} steps follows a link in a direction the rule does not allow. "
            f"The shortest: {any_way.text()}; {wrong} goes the wrong way.",
        )

    def step(rel: str, way: str, lab: str) -> bool:
        return directed(rel, way, lab) and lab in scope.labels

    allowed = paths.shortest(starts, node_id, step, avoid=walls)
    if allowed is not None and fenced:
        avoiding = paths.shortest(starts, node_id, step, avoid=fenced | walls)
        if avoiding is None:
            first = next(n for n in allowed.nodes if n in fenced)
            return WhyNot(
                "fenced",
                "Every way in passes through what the rule excludes.",
                f"Every path within {MAX_DEPTH} steps passes through a node the rule excludes ({first}). "
                f"The shortest: {allowed.text()}.",
            )
        allowed = avoiding
    if allowed is None:
        hidden = sorted({lab for n in walked.nodes if (lab := paths.labels.get(n))} - scope.labels)
        return WhyNot(
            "hidden",
            f"Every way in passes through {join_words(hidden)}, which the rule leaves out.",
            f"Every path within {MAX_DEPTH} steps passes through a label the rule does not allow "
            f"({', '.join(hidden)}). The shortest: {walked.text()}.",
        )
    assert scope.depth is not None  # a scope with start nodes always has a depth
    if len(allowed) > scope.depth:
        return WhyNot(
            "depth",
            f"{len(allowed)} steps from {allowed.nodes[0]}; the rule stops at {scope.depth}.",
            f"{node_id} is {len(allowed)} steps away and the depth is {scope.depth}: {allowed.text()}.",
        )
    if node_id in stored:
        return WhyNot(
            "member", "Inside.", f"{node_id} is in the region at depth {stored[node_id]}: {allowed.text()}."
        )
    return WhyNot(
        "stale",
        "Newer than the stored region.",
        f"{node_id} is within the rule ({allowed.text()}) but missing from the stored region. {REFRESH}",
    )


def _exclude_step(scope: CompiledScope) -> Step:
    """A step the scope's exclude follows: its types in their directions, onto any label."""
    assert scope.exclude is not None
    out_types, in_types = set(scope.exclude.types("out")), set(scope.exclude.types("in"))
    return lambda rel, way, _label: rel in (out_types if way == "out" else in_types)


def _wrong_way(path: Route, scope: CompiledScope) -> str:
    """The first link of ``path`` walked in a direction the rule does not allow, as ``TYPE (in)``."""
    for here, (start, rel, _) in zip(path.nodes, path.edges, strict=False):
        direction = "out" if start == here else "in"
        if (rel, direction) not in scope.edges:
            return f"{rel} ({direction})"
    raise AssertionError("a path with no link walked the wrong way is a directed path")
