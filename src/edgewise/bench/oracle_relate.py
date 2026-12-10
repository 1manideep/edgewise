"""The second computation of every generated relate-world answer: a plain Python walk of the store's
canonical JSON (``dump_store``), from the definitions below alone.

It shares no query code with ``qgen_relate``. It reads the edge lists and node rows of the dump, the
key of each label (the README's table) and the planted items' design (``relate_world/planted.py``).
``qgen_relate`` runs both and stops on any difference, anchor by anchor.

Definitions. The role is the contributor. An item is private when it is a planted item whose audience
leaves the contributor out (all 15 are); every other item is public. A "relate release" is a Release
whose ``line`` is ``relate`` (the ``v`` tags). Counts are of distinct neighbours. A key is (anchor,
target): the item a question names and, for some variants, a second parameter.

Facts, each on a public anchor:

- pr-merged-as: a pull request with exactly one MERGED_AS commit, public. The answer is that commit.
- commit-author, pr-author, issue-author: a commit (pull request, issue) with exactly one AUTHORED_BY
  person.
- issue-fixed-by: an issue fixed (FIXES) by one to three pull requests, all public.
- pr-fixes: a pull request that fixes one to three issues, all public.
- pr-files: a pull request with exactly one merge commit, public, that touches one to three nodes, all
  of them File nodes. The answer is the files; the commit is in between.
- commit-release: a commit included by exactly one relate release, public.
- fix-author, fix-commit, fix-release, fix-modules: an issue fixed by exactly one pull request p,
  public. fix-author: p has exactly one author. The others: p has exactly one merge commit c, public.
  fix-commit: the answer is c. fix-release: c is included by exactly one relate release, public.
  fix-modules: c touches only File nodes, one to twenty of them, and those files sit (IN_MODULE) in
  one to three modules, the answer. Hops: 2, 2, 3 and 4.
- adr-current: an ADR x with exactly one chain of SUPERSEDES links, 1 to 8 long, from an ADR that
  nothing supersedes down to x, and that chain at most 4 long. The answer is the chain's top; the ADRs
  strictly between are in between; hops are the chain's length.
- adr-supersedes: an ADR that supersedes one to three ADRs.
- pr-adrs: a pull request that references (REFERENCES) one to three ADRs.
- module-files: a module with one to three members (IN_MODULE), all File nodes.

None, on a public anchor: none-fixed-by and none-fix-author, an issue no pull request fixes;
none-merged-as, a pull request with no merge commit whose state is not "merged"; none-release, a commit
no release includes; none-superseded-by, an ADR nothing supersedes whose status is not "superseded".

Hidden and boundary. For an anchor x, a set of sources S is split into public and private items.
Hidden: S has a private item and no public one. Boundary: S has one to three public items and at least
one private one; the answer is the public ones.

- hidden-affects: x a module or file; S its AFFECTS sources.
- hidden-cited-by-advisory: x an ADR; S the advisories that reference it.
- hidden-docs-mention: x an issue or pull request; S the docs that mention it.
- boundary-cited-by: x an ADR; S the docs and advisories that reference it.
- boundary-linked-to: x an issue; S the items that fix or mention it.
- boundary-touched-by: x a file; S the commits that touch it.
- hidden-changed-by-pr, boundary-changed-by-pr: x a file; S the pull requests merged as a commit that
  touches x. The public sources' commits are in between; the private sources' commits, and any private
  commit, are private too.
- hidden-shipped-in, boundary-shipped-in: as above with the relate releases that include such a commit.

Names no item (hops 1; the key's anchor is the answer):

- the superlatives: the public item of a label with the most public neighbours of one kind, when that
  maximum is reached by exactly one item and is at least 1 (see ``MOST``). nn-module-kind-most-files
  does it per module kind (the target), nn-person-most per label of the authored items (the target).
- nn-issue-title, nn-pr-title, nn-adr-title: a public item whose title, lower-cased and split on single
  spaces, has a word w (the target) of eight or more letters a to z, such that w is inside the
  lower-cased title of exactly one item of that label (private ones included) and no node's id ends
  with ":" followed by w.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..relate_world import planted

ROLE = "contributor"
KEYS = {
    "Repo": "name",
    "Module": "path",
    "File": "path",
    "Commit": "sha",
    "PullRequest": "number",
    "Issue": "number",
    "Label": "name",
    "Release": "tag",
    "ADR": "id",
    "Doc": "path",
    "Person": "handle",
    "Advisory": "id",
}
RELATE_LINE = "relate"
WORD = re.compile(r"[a-z]{8,}")

Key = tuple[str, str | None]


@dataclass(frozen=True)
class Found:
    """One eligible anchor's answer: the public answer items, the items in between, the private items
    the full answer rests on, and the hop count."""

    kind: str
    hops: int
    answer: tuple[str, ...]
    via: tuple[str, ...]
    private: tuple[str, ...]


class Graph:
    def __init__(self, data: dict[str, Any], role: str = ROLE) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        for label, rows in data["nodes"].items():
            for row in rows:
                self.rows[f"{label}:{row[KEYS[label]]}"] = row
        self.out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.inn: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for rel, pairs in data["edges"].items():
            for a, b in pairs:
                self.out[rel][a].add(b)
                self.inn[rel][b].add(a)
        self.private_ids = frozenset(p.id for p in planted.ITEMS if role not in p.audience)

    def label(self, node_id: str) -> str:
        return node_id.split(":", 1)[0]

    def prop(self, node_id: str, name: str) -> Any:
        return self.rows[node_id].get(name)

    def public(self, node_id: str) -> bool:
        return node_id not in self.private_ids

    def of(self, label: str, *, public: bool = True) -> list[str]:
        return sorted(i for i in self.rows if self.label(i) == label and (not public or self.public(i)))

    def o(self, rel: str, node_id: str) -> set[str]:
        return self.out[rel].get(node_id, set())

    def i(self, rel: str, node_id: str) -> set[str]:
        return self.inn[rel].get(node_id, set())

    def only(self, items: set[str]) -> str | None:
        return next(iter(items)) if len(items) == 1 else None

    def relate_releases(self, commit: str) -> set[str]:
        return {r for r in self.i("INCLUDES", commit) if self.prop(r, "line") == RELATE_LINE}


def _f(
    kind: str,
    hops: int,
    answer: Iterable[str] = (),
    via: Iterable[str] = (),
    private: Iterable[str] = (),
) -> Found:
    return Found(kind, hops, tuple(sorted(set(answer))), tuple(sorted(set(via))), tuple(sorted(set(private))))


# The superlatives: (label of the item, relationship, the item's side, label of the neighbour or None).
MOST: dict[str, tuple[str, str, str, str | None]] = {
    "nn-commit-most-files": ("Commit", "TOUCHES", "out", "File"),
    "nn-pr-most-mentioned": ("PullRequest", "MENTIONS", "in", None),
    "nn-pr-mentions-most": ("PullRequest", "MENTIONS", "out", None),
    "nn-adr-most-referenced": ("ADR", "REFERENCES", "in", None),
    "nn-doc-most-referenced": ("Doc", "REFERENCES", "in", None),
    "nn-adr-supersedes-most": ("ADR", "SUPERSEDES", "out", "ADR"),
    "nn-label-most-used": ("Label", "LABELED", "in", None),
    "nn-file-most-touched": ("File", "TOUCHES", "in", "Commit"),
    "nn-release-most-commits": ("Release", "INCLUDES", "out", "Commit"),
}
TITLES = {"nn-issue-title": "Issue", "nn-pr-title": "PullRequest", "nn-adr-title": "ADR"}
AUTHORED = ("Commit", "PullRequest", "Issue")


def _unique_top(counts: dict[str, int]) -> str | None:
    counts = {k: n for k, n in counts.items() if n >= 1}
    if not counts:
        return None
    top = max(counts.values())
    best = [k for k, n in counts.items() if n == top]
    return best[0] if len(best) == 1 else None


def _chains_up(g: Graph, x: str, limit: int = 8) -> list[list[str]]:
    """Every chain of SUPERSEDES links, 1 to ``limit`` long, from an ADR nothing supersedes down to x;
    newest first, x last."""
    found: list[list[str]] = []

    def up(path: list[str]) -> None:
        newer = g.i("SUPERSEDES", path[0])
        if not newer and len(path) > 1:
            found.append(path)
        if len(path) - 1 >= limit:
            return
        for n in sorted(newer):
            if n not in path:
                up([n, *path])

    up([x])
    return found


def _split(g: Graph, items: Iterable[str]) -> tuple[set[str], set[str]]:
    items = set(items)
    return {i for i in items if g.public(i)}, {i for i in items if not g.public(i)}


def answers(g: Graph, variant: str) -> dict[Key, Found]:
    out: dict[Key, Found] = {}

    def put(anchor: str, found: Found, target: str | None = None) -> None:
        out[(anchor, target)] = found

    prs, issues, commits = g.of("PullRequest"), g.of("Issue"), g.of("Commit")
    adrs, files, modules = g.of("ADR"), g.of("File"), g.of("Module")

    if variant == "pr-merged-as":
        for x in prs:
            c = g.only(g.o("MERGED_AS", x))
            if c and g.public(c):
                put(x, _f("fact", 1, {c}))
    elif variant in ("commit-author", "pr-author", "issue-author"):
        pool = {"commit-author": commits, "pr-author": prs, "issue-author": issues}[variant]
        for x in pool:
            if u := g.only(g.o("AUTHORED_BY", x)):
                put(x, _f("fact", 1, {u}))
    elif variant == "issue-fixed-by":
        for x in issues:
            ps = g.i("FIXES", x)
            if 1 <= len(ps) <= 3 and all(g.public(p) for p in ps):
                put(x, _f("fact", 1, ps))
    elif variant == "pr-fixes":
        for x in prs:
            fixed = {t for t in g.o("FIXES", x) if g.label(t) == "Issue"}
            if 1 <= len(fixed) <= 3 and all(g.public(t) for t in fixed):
                put(x, _f("fact", 1, fixed))
    elif variant == "pr-files":
        for x in prs:
            c = g.only(g.o("MERGED_AS", x))
            if c and g.public(c):
                touched = g.o("TOUCHES", c)
                if 1 <= len(touched) <= 3 and all(g.label(t) == "File" for t in touched):
                    put(x, _f("fact", 2, touched, {c}))
    elif variant == "commit-release":
        for x in commits:
            r = g.only(g.relate_releases(x))
            if r and g.public(r):
                put(x, _f("fact", 1, {r}))
    elif variant in ("fix-author", "fix-commit", "fix-release", "fix-modules"):
        for x in issues:
            p = g.only(g.i("FIXES", x))
            if not p or not g.public(p):
                continue
            if variant == "fix-author":
                if u := g.only(g.o("AUTHORED_BY", p)):
                    put(x, _f("fact", 2, {u}, {p}))
                continue
            c = g.only(g.o("MERGED_AS", p))
            if not c or not g.public(c):
                continue
            if variant == "fix-commit":
                put(x, _f("fact", 2, {c}, {p}))
            elif variant == "fix-release":
                r = g.only(g.relate_releases(c))
                if r and g.public(r):
                    put(x, _f("fact", 3, {r}, {p, c}))
            else:
                touched = g.o("TOUCHES", c)
                if not touched or len(touched) > 20 or any(g.label(t) != "File" for t in touched):
                    continue
                held = {m for t in touched for m in g.o("IN_MODULE", t)}
                if 1 <= len(held) <= 3:
                    put(x, _f("fact", 4, held, {p, c, *touched}))
    elif variant == "adr-current":
        for x in adrs:
            chains = _chains_up(g, x)
            if len(chains) == 1 and len(chains[0]) - 1 <= 4:
                chain = chains[0]
                put(x, _f("fact", len(chain) - 1, {chain[0]}, chain[1:-1]))
    elif variant == "adr-supersedes":
        for x in adrs:
            older = g.o("SUPERSEDES", x)
            if 1 <= len(older) <= 3:
                put(x, _f("fact", 1, older))
    elif variant == "pr-adrs":
        for x in prs:
            cited = {t for t in g.o("REFERENCES", x) if g.label(t) == "ADR"}
            if 1 <= len(cited) <= 3:
                put(x, _f("fact", 1, cited))
    elif variant == "module-files":
        for x in modules:
            members = g.i("IN_MODULE", x)
            if 1 <= len(members) <= 3 and all(g.label(m) == "File" for m in members):
                put(x, _f("fact", 1, members))
    elif variant in ("none-fixed-by", "none-fix-author"):
        for x in issues:
            if not g.i("FIXES", x):
                put(x, _f("none", 1 if variant == "none-fixed-by" else 2))
    elif variant == "none-merged-as":
        for x in prs:
            if not g.o("MERGED_AS", x) and g.prop(x, "state") != "merged":
                put(x, _f("none", 1))
    elif variant == "none-release":
        for x in commits:
            if not g.i("INCLUDES", x):
                put(x, _f("none", 1))
    elif variant == "none-superseded-by":
        for x in adrs:
            if not g.i("SUPERSEDES", x) and g.prop(x, "status") != "superseded":
                put(x, _f("none", 1))
    elif variant in _SOURCES:
        _sided(g, variant, put)
    elif variant in (
        "hidden-changed-by-pr",
        "boundary-changed-by-pr",
        "hidden-shipped-in",
        "boundary-shipped-in",
    ):
        two = "MERGED_AS" if "changed-by-pr" in variant else "INCLUDES"
        for x in files:
            pairs = {
                (s, c)
                for c in g.i("TOUCHES", x)
                for s in g.i(two, c)
                if two == "MERGED_AS" or g.prop(s, "line") == RELATE_LINE
            }
            pub, priv = _split(g, (s for s, _ in pairs))
            via = {c for s, c in pairs if g.public(s)}
            hidden_c = {c for s, c in pairs if not g.public(s) or not g.public(c)}
            if variant.startswith("hidden") and priv and not pub:
                put(x, _f("hidden", 2, (), via, priv | hidden_c))
            if variant.startswith("boundary") and priv and 1 <= len(pub) <= 3:
                put(x, _f("boundary", 2, pub, via, priv | hidden_c))
    elif variant == "nn-module-kind-most-files":
        by_kind: dict[str, dict[str, int]] = defaultdict(dict)
        for m in modules:
            n = sum(1 for f in g.i("IN_MODULE", m) if g.label(f) == "File" and g.public(f))
            by_kind[str(g.prop(m, "kind"))][m] = n
        for kind, counts in by_kind.items():
            if top := _unique_top(counts):
                put(top, _f("fact", 1, {top}), kind)
    elif variant == "nn-person-most":
        for label in AUTHORED:
            counts = {
                u: sum(1 for s in g.i("AUTHORED_BY", u) if g.label(s) == label and g.public(s))
                for u in g.of("Person")
            }
            if top := _unique_top(counts):
                put(top, _f("fact", 1, {top}), label)
    elif variant in MOST:
        label, rel, side, other = MOST[variant]
        counts = {}
        for x in g.of(label):
            near = g.o(rel, x) if side == "out" else g.i(rel, x)
            counts[x] = sum(1 for n in near if g.public(n) and (other is None or g.label(n) == other))
        if top := _unique_top(counts):
            put(top, _f("fact", 1, {top}))
    elif variant in TITLES:
        label = TITLES[variant]
        everyone = [str(g.prop(i, "title") or "").lower() for i in g.of(label, public=False)]
        ids = [i.lower() for i in g.rows]
        for x in g.of(label):
            for w in set(str(g.prop(x, "title") or "").lower().split(" ")):
                if not WORD.fullmatch(w):
                    continue
                if sum(1 for t in everyone if w in t) != 1:
                    continue
                if any(i.endswith(":" + w) for i in ids):
                    continue
                put(x, _f("fact", 1, {x}), w)
    else:
        raise KeyError(f"no oracle for the variant {variant!r}")
    return out


# (anchor labels, the sources' relationships into the anchor, the sources' labels or None, kinds)
_SOURCES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...] | None, str]] = {
    "hidden-affects": (("Module", "File"), ("AFFECTS",), None, "hidden"),
    "hidden-cited-by-advisory": (("ADR",), ("REFERENCES",), ("Advisory",), "hidden"),
    "hidden-docs-mention": (("Issue", "PullRequest"), ("MENTIONS",), ("Doc",), "hidden"),
    "boundary-cited-by": (("ADR",), ("REFERENCES",), ("Doc", "Advisory"), "boundary"),
    "boundary-linked-to": (("Issue",), ("FIXES", "MENTIONS"), None, "boundary"),
    "boundary-touched-by": (("File",), ("TOUCHES",), None, "boundary"),
}


def _sided(g: Graph, variant: str, put: Any) -> None:
    anchors, rels, labels, kind = _SOURCES[variant]
    for x in (i for label in anchors for i in g.of(label)):
        sources = {s for rel in rels for s in g.i(rel, x) if labels is None or g.label(s) in labels}
        pub, priv = _split(g, sources)
        if kind == "hidden" and priv and not pub:
            put(x, _f("hidden", 1, (), (), priv))
        if kind == "boundary" and priv and 1 <= len(pub) <= 3:
            put(x, _f("boundary", 1, pub, (), priv))
