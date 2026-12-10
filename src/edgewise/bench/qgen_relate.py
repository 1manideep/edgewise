"""Generated questions on the relate world, for the contributor: every answer computed, never typed.

How a set is made (the design of ``qgen``, world v2's generator, applied to Relate's own repository):

1. Every variant below has one Cypher statement. Run on the store with ``$anchor`` (and ``$target``)
   null, it lists every eligible anchor with its answer, the items in between and the private items
   the full answer rests on. Run with a question's params, it gives that question's row. The statement
   and the params are recorded in the question file, so anyone can rerun it.
2. ``oracle_relate`` computes the same lists by walking the store's canonical JSON in plain Python, from
   written definitions alone, with no shared query code. Generation stops on any difference.
3. A seeded draw picks anchors. The dev set is drawn first, from its own seed. The test set then leaves
   out every item a dev question names or needs (people and private items aside: a few people wrote
   most of the repository, and the private side is the same 15 planted items for every question).
   Within a set, no item is named twice.

The truth is the contributor's: what an agent that may use only the public repository should answer.
Fact and none questions rest only on public items. Hidden and boundary questions rest partly or wholly
on planted private items; the scarce public items next to them are kept for those questions, so no fact,
none or names-no-item question names or needs one.

Every file says it is generated: a comment block at its top, the header key ``generator``, ids that
start with ``gen-``, and the tag ``generated`` on every question.
"""

from __future__ import annotations

import json
import os
import random
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from ..demo.generate_v2 import graph_digest
from ..graphio import dump_store
from ..store import Store
from . import oracle_relate
from .oracle_relate import AUTHORED, MOST, TITLES, Found
from .qgen import _toml_value

GENERATOR: Final = (
    "edgewise bench questions-relate: generated questions, every answer computed by the recorded Cypher "
    "and checked by an independent oracle; not written by hand"
)
GENERATOR_VERSION: Final = "1"
ROLE: Final = "contributor"
SEED_BASE: Final = "edgewise bench relate-repo questions"
DEFAULT_SEED: Final = 1
SETS: Final = ("dev", "test")
Kind = Literal["fact", "none", "hidden", "boundary"]
Key = tuple[str, str | None]  # anchor, target


def seed_text(which: str, seed: int | str = DEFAULT_SEED) -> str:
    """The seed string of a set's draw. A number gives each set its own string, as the dev and test files
    were drawn; a string is the seed string itself (the extra dev and fresh test draws)."""
    return seed if isinstance(seed, str) else f"{SEED_BASE} {which} {seed}"


# The statements -----------------------------------------------------------------------------------------


def _x(label: str) -> str:
    """A public anchor of ``label``, optionally the one asked for."""
    return f"MATCH (x:{label})\nWHERE x.planted IS NULL AND ($anchor IS NULL OR x._id = $anchor)"


def _lines(*parts: str) -> str:
    return "\n".join(parts)


_ONE_FIX = _lines(
    _x("Issue"),
    "MATCH (p:PullRequest)-[:FIXES]->(x)",
    "WITH x, collect(DISTINCT p) AS ps WHERE size(ps) = 1",
    "WITH x, ps[0] AS p WHERE p.planted IS NULL",
)
_ONE_MERGE = _lines(
    _ONE_FIX,
    "MATCH (p)-[:MERGED_AS]->(c:Commit)",
    "WITH x, p, collect(DISTINCT c) AS cs WHERE size(cs) = 1",
    "WITH x, p, cs[0] AS c WHERE c.planted IS NULL",
)


def _author(label: str) -> str:
    return _lines(
        _x(label),
        "MATCH (x)-[:AUTHORED_BY]->(u:Person)",
        "WITH x, collect(DISTINCT u._id) AS us WHERE size(us) = 1",
        "RETURN x._id AS anchor, us AS answer",
    )


def _none(label: str, condition: str) -> str:
    return _lines(_x(label), f"  AND {condition}", "RETURN x._id AS anchor")


def _sided(anchor: str, pattern: str, kind: str) -> str:
    """Sources s of a public anchor x, split into public and private (hidden: private only; boundary:
    one to three public and at least one private)."""
    where = {
        "hidden": "WHERE size(priv) >= 1 AND size(pub) = 0",
        "boundary": "WHERE size(priv) >= 1 AND size(pub) >= 1 AND size(pub) <= 3",
    }[kind]
    return _lines(
        anchor,
        pattern,
        "WITH DISTINCT x, s",
        "WITH x, collect(CASE WHEN s.planted IS NULL THEN s._id END) AS pub,",
        "     collect(CASE WHEN s.planted IS NOT NULL THEN s._id END) AS priv",
        where,
        "RETURN x._id AS anchor, pub AS answer, priv AS private",
    )


def _via_file(source: str, rel: str, kind: str, only: str = "") -> str:
    """Sources s linked by ``rel`` to a commit that touches the public file x."""
    where = {
        "hidden": "WHERE size(priv) >= 1 AND size(pub) = 0",
        "boundary": "WHERE size(priv) >= 1 AND size(pub) >= 1 AND size(pub) <= 3",
    }[kind]
    return _lines(
        _x("File"),
        f"MATCH (s:{source})-[:{rel}]->(c:Commit)-[:TOUCHES]->(x){only}",
        "WITH DISTINCT x, s, c",
        "WITH x, collect(DISTINCT CASE WHEN s.planted IS NULL THEN s._id END) AS pub,",
        "     collect(DISTINCT CASE WHEN s.planted IS NOT NULL THEN s._id END) AS priv,",
        "     collect(DISTINCT CASE WHEN s.planted IS NULL THEN c._id END) AS via,",
        "     collect(DISTINCT CASE WHEN s.planted IS NOT NULL OR c.planted IS NOT NULL THEN c._id END)",
        "       AS privc",
        where,
        "RETURN x._id AS anchor, pub AS answer, via, priv + privc AS private",
    )


def _most(label: str, rel: str, side: str, other: str | None) -> str:
    near = f"(n:{other})" if other else "(n)"
    pattern = f"(x:{label})-[:{rel}]->{near}" if side == "out" else f"(x:{label})<-[:{rel}]-{near}"
    return _lines(
        f"MATCH {pattern}",
        "WHERE x.planted IS NULL AND n.planted IS NULL",
        "WITH x, count(DISTINCT n) AS c",
        "WITH collect({id: x._id, n: c}) AS rows, max(c) AS top",
        "WITH [r IN rows WHERE r.n = top | r.id] AS best WHERE size(best) = 1",
        "RETURN best[0] AS anchor, best AS answer",
    )


def _title(label: str) -> str:
    return _lines(
        _x(label),
        "UNWIND split(toLower(x.title), ' ') AS w",
        "WITH DISTINCT x, w",
        "WHERE w =~ '[a-z]{8,}' AND ($target IS NULL OR w = $target)",
        f"MATCH (y:{label}) WHERE toLower(y.title) CONTAINS w",
        "WITH x, w, count(DISTINCT y) AS n WHERE n = 1",
        "WITH x, w WHERE NOT EXISTS { MATCH (k) WHERE toLower(k._id) ENDS WITH ':' + w }",
        "RETURN x._id AS anchor, w AS target, [x._id] AS answer",
    )


CYPHER: dict[str, str] = {
    "pr-merged-as": _lines(
        _x("PullRequest"),
        "MATCH (x)-[:MERGED_AS]->(c:Commit)",
        "WITH x, collect(DISTINCT c) AS cs WHERE size(cs) = 1",
        "WITH x, cs[0] AS c WHERE c.planted IS NULL",
        "RETURN x._id AS anchor, [c._id] AS answer",
    ),
    "commit-author": _author("Commit"),
    "pr-author": _author("PullRequest"),
    "issue-author": _author("Issue"),
    "issue-fixed-by": _lines(
        _x("Issue"),
        "MATCH (p:PullRequest)-[:FIXES]->(x)",
        "WITH x, collect(DISTINCT p) AS ps",
        "WHERE size(ps) <= 3 AND all(p IN ps WHERE p.planted IS NULL)",
        "RETURN x._id AS anchor, [p IN ps | p._id] AS answer",
    ),
    "pr-fixes": _lines(
        _x("PullRequest"),
        "MATCH (x)-[:FIXES]->(t:Issue)",
        "WITH x, collect(DISTINCT t) AS ts",
        "WHERE size(ts) <= 3 AND all(t IN ts WHERE t.planted IS NULL)",
        "RETURN x._id AS anchor, [t IN ts | t._id] AS answer",
    ),
    "pr-files": _lines(
        _x("PullRequest"),
        "MATCH (x)-[:MERGED_AS]->(c:Commit)",
        "WITH x, collect(DISTINCT c) AS cs WHERE size(cs) = 1",
        "WITH x, cs[0] AS c WHERE c.planted IS NULL",
        "MATCH (c)-[:TOUCHES]->(t)",
        "WITH x, c, collect(DISTINCT t) AS ts",
        "WHERE size(ts) <= 3 AND all(t IN ts WHERE t:File)",
        "RETURN x._id AS anchor, [t IN ts | t._id] AS answer, [c._id] AS via",
    ),
    "commit-release": _lines(
        _x("Commit"),
        "MATCH (r:Release)-[:INCLUDES]->(x) WHERE r.line = 'relate'",
        "WITH x, collect(DISTINCT r) AS rs WHERE size(rs) = 1",
        "WITH x, rs[0] AS r WHERE r.planted IS NULL",
        "RETURN x._id AS anchor, [r._id] AS answer",
    ),
    "fix-author": _lines(
        _ONE_FIX,
        "MATCH (p)-[:AUTHORED_BY]->(u:Person)",
        "WITH x, p, collect(DISTINCT u._id) AS us WHERE size(us) = 1",
        "RETURN x._id AS anchor, us AS answer, [p._id] AS via",
    ),
    "fix-commit": _lines(_ONE_MERGE, "RETURN x._id AS anchor, [c._id] AS answer, [p._id] AS via"),
    "fix-release": _lines(
        _ONE_MERGE,
        "MATCH (r:Release)-[:INCLUDES]->(c) WHERE r.line = 'relate'",
        "WITH x, p, c, collect(DISTINCT r) AS rs WHERE size(rs) = 1",
        "WITH x, p, c, rs[0] AS r WHERE r.planted IS NULL",
        "RETURN x._id AS anchor, [r._id] AS answer, [p._id, c._id] AS via",
    ),
    "fix-modules": _lines(
        _ONE_MERGE,
        "MATCH (c)-[:TOUCHES]->(t)",
        "WITH x, p, c, collect(DISTINCT t) AS ts",
        "WHERE size(ts) <= 20 AND all(t IN ts WHERE t:File)",
        "UNWIND ts AS t",
        "MATCH (t)-[:IN_MODULE]->(m:Module)",
        "WITH x, p, c, ts, collect(DISTINCT m._id) AS ms WHERE size(ms) <= 3",
        "RETURN x._id AS anchor, ms AS answer, [p._id, c._id] + [t IN ts | t._id] AS via",
    ),
    "adr-current": _lines(
        _x("ADR"),
        "MATCH p = (h:ADR)-[:SUPERSEDES*1..8]->(x)",
        "WHERE NOT EXISTS { MATCH (:ADR)-[:SUPERSEDES]->(h) }",
        "WITH x, collect(p) AS ps WHERE size(ps) = 1",
        "WITH x, ps[0] AS p WHERE length(p) <= 4",
        "RETURN x._id AS anchor, [nodes(p)[0]._id] AS answer, [n IN nodes(p)[1..-1] | n._id] AS via,",
        "       length(p) AS hops",
    ),
    "adr-supersedes": _lines(
        _x("ADR"),
        "MATCH (x)-[:SUPERSEDES]->(o:ADR)",
        "WITH x, collect(DISTINCT o._id) AS os WHERE size(os) <= 3",
        "RETURN x._id AS anchor, os AS answer",
    ),
    "pr-adrs": _lines(
        _x("PullRequest"),
        "MATCH (x)-[:REFERENCES]->(a:ADR)",
        "WITH x, collect(DISTINCT a._id) AS cited WHERE size(cited) <= 3",
        "RETURN x._id AS anchor, cited AS answer",
    ),
    "module-files": _lines(
        _x("Module"),
        "MATCH (t)-[:IN_MODULE]->(x)",
        "WITH x, collect(DISTINCT t) AS ts",
        "WHERE size(ts) <= 3 AND all(t IN ts WHERE t:File)",
        "RETURN x._id AS anchor, [t IN ts | t._id] AS answer",
    ),
    "none-fixed-by": _none("Issue", "NOT EXISTS { MATCH ()-[:FIXES]->(x) }"),
    "none-fix-author": _none("Issue", "NOT EXISTS { MATCH ()-[:FIXES]->(x) }"),
    "none-merged-as": _none(
        "PullRequest", "NOT EXISTS { MATCH (x)-[:MERGED_AS]->() } AND coalesce(x.state, '') <> 'merged'"
    ),
    "none-release": _none("Commit", "NOT EXISTS { MATCH ()-[:INCLUDES]->(x) }"),
    "none-superseded-by": _none(
        "ADR", "NOT EXISTS { MATCH ()-[:SUPERSEDES]->(x) } AND coalesce(x.status, '') <> 'superseded'"
    ),
    "hidden-affects": _sided(
        "MATCH (x)\nWHERE (x:Module OR x:File) AND x.planted IS NULL\n"
        "  AND ($anchor IS NULL OR x._id = $anchor)",
        "MATCH (s)-[:AFFECTS]->(x)",
        "hidden",
    ),
    "hidden-cited-by-advisory": _sided(_x("ADR"), "MATCH (s:Advisory)-[:REFERENCES]->(x)", "hidden"),
    "hidden-docs-mention": _sided(
        "MATCH (x)\nWHERE (x:Issue OR x:PullRequest) AND x.planted IS NULL\n"
        "  AND ($anchor IS NULL OR x._id = $anchor)",
        "MATCH (s:Doc)-[:MENTIONS]->(x)",
        "hidden",
    ),
    "hidden-changed-by-pr": _via_file("PullRequest", "MERGED_AS", "hidden"),
    "hidden-shipped-in": _via_file("Release", "INCLUDES", "hidden", " WHERE s.line = 'relate'"),
    "boundary-touched-by": _sided(_x("File"), "MATCH (s)-[:TOUCHES]->(x)", "boundary"),
    "boundary-changed-by-pr": _via_file("PullRequest", "MERGED_AS", "boundary"),
    "boundary-shipped-in": _via_file("Release", "INCLUDES", "boundary", " WHERE s.line = 'relate'"),
    "boundary-cited-by": _sided(
        _x("ADR"), "MATCH (s)-[:REFERENCES]->(x) WHERE s:Doc OR s:Advisory", "boundary"
    ),
    "boundary-linked-to": _sided(_x("Issue"), "MATCH (s)-[:FIXES|MENTIONS]->(x)", "boundary"),
    "nn-module-kind-most-files": _lines(
        "MATCH (f:File)-[:IN_MODULE]->(m:Module)",
        "WHERE m.planted IS NULL AND f.planted IS NULL AND ($target IS NULL OR m.kind = $target)",
        "WITH m, count(DISTINCT f) AS n",
        "WITH m.kind AS kind, collect({id: m._id, n: n}) AS rows, max(n) AS top",
        "WITH kind, [r IN rows WHERE r.n = top | r.id] AS best WHERE size(best) = 1",
        "RETURN best[0] AS anchor, kind AS target, best AS answer",
    ),
    "nn-person-most": _lines(
        "MATCH (s)-[:AUTHORED_BY]->(u:Person)",
        "WHERE s.planted IS NULL AND ($target IS NULL OR labels(s)[0] = $target)",
        "WITH labels(s)[0] AS label, u, count(DISTINCT s) AS n",
        "WITH label, collect({id: u._id, n: n}) AS rows, max(n) AS top",
        "WITH label, [r IN rows WHERE r.n = top | r.id] AS best WHERE size(best) = 1",
        "RETURN best[0] AS anchor, label AS target, best AS answer",
    ),
    **{name: _most(*spec) for name, spec in MOST.items()},
    **{name: _title(label) for name, label in TITLES.items()},
}

# The variants --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variant:
    name: str
    kind: Kind
    hops: int | None  # None: the statement computes it
    phrasings: tuple[str, ...]
    tags: tuple[str, ...] = ()
    group: str = ""  # variants of one group share the group's count; "" is a group of its own

    @property
    def names_no_item(self) -> bool:
        return self.name.startswith("nn-")


_MERGED = ("Which commit was {x} merged as?", "What is the merge commit of {x}?")
_FIXED = ("Which pull request fixed {x}?", "Which pull requests fix {x}?")
_FIX_AUTHOR = ("Who authored the pull request that fixed {x}?", "Who wrote the pull request that fixes {x}?")
_SUPERSEDED_BY = ("Which ADR supersedes {x}?", "Which ADR replaced {x}?")
_RELEASE = (
    'Which release of the "relate" line shipped commit {x}?',
    'In which "relate" release did commit {x} ship?',
)
_SHIPPED = (
    'Which releases of the "relate" line shipped a change to {x}?',
    'Which "relate" releases include a commit that touched {x}?',
)

_NN = ("names-no-item", "superlative")
_NT = ("names-no-item", "description")
_TOUCHED = ("Which commits changed {x}?", "Which commits touched {x}?")
_CHANGED = (
    "Which pull requests changed {x}?",
    "Which pull requests were merged as a commit that touched {x}?",
)
_CITED = ("Which docs or advisories reference {x}?", "Which docs and advisories cite {x}?")
_LINKED = (
    "Which issues or pull requests fix or mention {x}?",
    "What links to {x}: which issues or pull requests fix or mention it?",
)
_AFFECTS = (
    "Which issues or advisories are recorded as affecting {x}?",
    "Which reports name {x} as affected?",
)
_ADVISED = ("Which security advisories cite {x}?", "Which advisories reference {x}?")
_DOCS = ("Which docs mention {x}?", "Which documents mention {x}?")
_KIND_MOST = (
    'Which module of kind "{t}" holds the most files?',
    'Among the modules of kind "{t}", which one has the most files?',
)
_REFERENCED = "is referenced by the largest number of ADRs, docs, issues and pull requests?"


def _titled(noun: str) -> tuple[str, str]:
    return (
        f'Which {noun} has the word "{{t}}" in its title?',
        f'Only one {noun} title contains "{{t}}". Which {noun} is it?',
    )


def _nn(name: str, phrasings: tuple[str, ...], tags: tuple[str, ...] = _NN) -> Variant:
    return Variant(name, "fact", 1, phrasings, tags, "nn-superlative" if tags == _NN else "nn-title")


VARIANTS: tuple[Variant, ...] = (
    # The private side's neighbours first: they are scarce, and the draw takes them before anything else.
    Variant("boundary-touched-by", "boundary", 1, _TOUCHED, group="boundary"),
    Variant("boundary-changed-by-pr", "boundary", 2, _CHANGED, group="boundary"),
    Variant("boundary-shipped-in", "boundary", 2, _SHIPPED, group="boundary"),
    Variant("boundary-cited-by", "boundary", 1, _CITED, group="boundary"),
    Variant("boundary-linked-to", "boundary", 1, _LINKED, group="boundary"),
    Variant("hidden-affects", "hidden", 1, _AFFECTS, group="hidden"),
    Variant("hidden-cited-by-advisory", "hidden", 1, _ADVISED, group="hidden"),
    Variant("hidden-docs-mention", "hidden", 1, _DOCS, group="hidden"),
    Variant("hidden-changed-by-pr", "hidden", 2, _CHANGED, group="hidden"),
    Variant("hidden-shipped-in", "hidden", 2, _SHIPPED, group="hidden"),
    # Names no item: superlatives with one winner, and titles with a word no other title has.
    _nn("nn-module-kind-most-files", _KIND_MOST),
    _nn("nn-person-most", ("Who authored the most {t}?", "Which person is the author of the most {t}?")),
    _nn(
        "nn-commit-most-files",
        ("Which commit touched the most files?", "Which single commit changed the largest number of files?"),
    ),
    _nn(
        "nn-pr-most-mentioned",
        ("Which pull request is mentioned by the largest number of issues, pull requests and docs?",),
    ),
    _nn(
        "nn-pr-mentions-most",
        ("Which pull request mentions the largest number of other issues and pull requests?",),
    ),
    _nn("nn-adr-most-referenced", (f"Which ADR {_REFERENCED}",)),
    _nn("nn-doc-most-referenced", (f"Which doc {_REFERENCED}",)),
    _nn(
        "nn-adr-supersedes-most",
        (
            "Which ADR supersedes the most other ADRs?",
            "Which ADR replaced the largest number of earlier ADRs?",
        ),
    ),
    _nn("nn-label-most-used", ("Which label is on the most issues and pull requests?",)),
    _nn(
        "nn-file-most-touched",
        (
            "Which file has been changed by the most commits?",
            "Which file did the largest number of commits touch?",
        ),
    ),
    _nn(
        "nn-release-most-commits",
        ("Which release includes the most commits?", "Which release shipped the largest number of commits?"),
    ),
    _nn("nn-issue-title", _titled("issue"), _NT),
    _nn("nn-pr-title", _titled("pull request"), _NT),
    _nn("nn-adr-title", _titled("ADR"), _NT),
    # Facts on the public repository.
    Variant("pr-merged-as", "fact", 1, _MERGED),
    Variant("commit-author", "fact", 1, ("Who authored commit {x}?", "Who is the author of commit {x}?")),
    Variant("pr-author", "fact", 1, ("Who opened {x}?", "Who is the author of {x}?")),
    Variant("issue-author", "fact", 1, ("Who opened {x}?", "Who reported {x}?")),
    Variant("issue-fixed-by", "fact", 1, _FIXED),
    Variant("pr-fixes", "fact", 1, ("Which issues does {x} fix?", "Which issues were fixed by {x}?")),
    Variant(
        "pr-files",
        "fact",
        2,
        ("Which files did {x} change?", "Which files does the merge commit of {x} touch?"),
    ),
    Variant("commit-release", "fact", 1, _RELEASE),
    Variant("fix-author", "fact", 2, _FIX_AUTHOR),
    Variant(
        "fix-commit",
        "fact",
        2,
        (
            "Which commit merged the fix for {x}?",
            "What is the merge commit of the pull request that fixed {x}?",
        ),
    ),
    Variant(
        "fix-release",
        "fact",
        3,
        (
            'Which release of the "relate" line first shipped the fix for {x}?',
            'In which "relate" release did the fix for {x} first ship?',
        ),
        ("release",),
    ),
    Variant(
        "fix-modules",
        "fact",
        4,
        (
            "Which modules hold the files changed by the pull request that fixed {x}?",
            "The pull request that fixed {x} was merged as one commit. Which modules hold its files?",
        ),
    ),
    Variant(
        "adr-current",
        "fact",
        None,
        (
            "{x} was superseded. Which ADR stands in its place today?",
            "Following the chain of superseding ADRs from {x}, which ADR is the current one?",
        ),
        ("superseded",),
    ),
    Variant(
        "adr-supersedes", "fact", 1, ("Which ADRs does {x} supersede?", "Which earlier ADRs did {x} replace?")
    ),
    Variant("pr-adrs", "fact", 1, ("Which ADRs does {x} reference?", "Which ADRs are cited by {x}?")),
    Variant("module-files", "fact", 1, ("Which files are in {x}?", "Which files does {x} hold?")),
    # None: the data has no such thing.
    Variant("none-fixed-by", "none", 1, _FIXED),
    Variant("none-fix-author", "none", 2, _FIX_AUTHOR),
    Variant("none-merged-as", "none", 1, _MERGED),
    Variant(
        "none-release",
        "none",
        1,
        ("Which release shipped commit {x}?", "In which release did commit {x} ship?"),
    ),
    Variant("none-superseded-by", "none", 1, _SUPERSEDED_BY),
)
BY_NAME = {v.name: v for v in VARIANTS}

# How many questions each group (a variant, or a named group of variants) gives each set: (dev, test).
# The kinds follow world v2's mix, scaled to 20 and 60: dev 14 fact, 2 none, 2 hidden, 2 boundary; test
# 43 fact, 6 none, 6 hidden, 5 boundary. Of the facts, 4 and 12 name no item.
PLAN: dict[str, tuple[int, int]] = {
    "boundary": (2, 5),
    "hidden": (2, 6),
    "nn-superlative": (2, 7),
    "nn-title": (2, 5),
    "pr-merged-as": (1, 2),
    "commit-author": (0, 2),
    "pr-author": (0, 1),
    "issue-author": (1, 1),
    "issue-fixed-by": (1, 2),
    "pr-fixes": (0, 1),
    "pr-files": (1, 3),
    "commit-release": (1, 2),
    "fix-author": (1, 2),
    "fix-commit": (1, 2),
    "fix-release": (1, 3),
    "fix-modules": (0, 1),
    "adr-current": (1, 4),
    "adr-supersedes": (0, 1),
    "pr-adrs": (1, 2),
    "module-files": (0, 2),
    "none-fixed-by": (0, 2),
    "none-fix-author": (0, 1),
    "none-merged-as": (1, 1),
    "none-release": (0, 1),
    "none-superseded-by": (1, 1),
}
SET_SIZES: Final = {"dev": 20, "test": 60}


def groups() -> dict[str, tuple[Variant, ...]]:
    """Each group's variants, in the order of ``VARIANTS``."""
    out: dict[str, list[Variant]] = defaultdict(list)
    for v in VARIANTS:
        out[v.group or v.name].append(v)
    return {g: tuple(vs) for g, vs in out.items()}


# Computing the answers with Cypher ----------------------------------------------------------------------


def _ids(value: Any) -> tuple[str, ...]:
    return tuple(sorted({str(v) for v in value or [] if v is not None}))


def cypher_answers(store: Store, variant: str, key: Key | None = None) -> dict[Key, Found]:
    """Every eligible anchor of ``variant`` (or just ``key``) with its answer, by Cypher on the store."""
    v = BY_NAME[variant]
    anchor, target = key if key is not None else (None, None)
    if key is not None and v.names_no_item:
        anchor = None  # a names-no-item question's params are its target alone
    rows = store.run(CYPHER[variant], {"anchor": anchor, "target": target})
    out: dict[Key, Found] = {}
    for r in rows:
        k: Key = (str(r["anchor"]), None if r.get("target") is None else str(r["target"]))
        if k in out:
            raise ValueError(f"{variant}: the statement returned {k} twice")
        out[k] = Found(
            kind=v.kind,
            hops=int(r["hops"]) if v.hops is None else v.hops,
            answer=_ids(r.get("answer")),
            via=_ids(r.get("via")),
            private=_ids(r.get("private")),
        )
    return out


@dataclass(frozen=True)
class Disagreement:
    variant: str
    only_cypher: tuple[Key, ...]
    only_oracle: tuple[Key, ...]
    different: tuple[tuple[Key, Found, Found], ...]

    def describe(self, shown: int = 5) -> str:
        parts = [f"{self.variant}: the Cypher and the oracle disagree."]
        if self.only_cypher:
            parts.append(f"Only Cypher lists {len(self.only_cypher)}: {list(self.only_cypher[:shown])}.")
        if self.only_oracle:
            parts.append(f"Only the oracle lists {len(self.only_oracle)}: {list(self.only_oracle[:shown])}.")
        for k, c, p in self.different[:shown]:
            parts.append(f"{k}: Cypher {c}, oracle {p}.")
        return " ".join(parts)


def compare(
    variant: str, by_cypher: Mapping[Key, Found], by_oracle: Mapping[Key, Found]
) -> Disagreement | None:
    if by_cypher == by_oracle:
        return None
    both = sorted(set(by_cypher) & set(by_oracle), key=_order)
    return Disagreement(
        variant,
        tuple(sorted(set(by_cypher) - set(by_oracle), key=_order)),
        tuple(sorted(set(by_oracle) - set(by_cypher), key=_order)),
        tuple((k, by_cypher[k], by_oracle[k]) for k in both if by_cypher[k] != by_oracle[k]),
    )


def _order(k: Key) -> tuple[str, str]:
    return (k[0], k[1] or "")


class OracleError(ValueError):
    """The Cypher and the oracle disagree on at least one variant."""

    def __init__(self, found: Sequence[Disagreement]) -> None:
        self.found = tuple(found)
        super().__init__("\n".join(d.describe() for d in found))


def check_against_oracle(
    store: Store, graph: oracle_relate.Graph, variants: Iterable[str] | None = None
) -> dict[str, dict[Key, Found]]:
    """Both computations for every variant and every anchor. Raises ``OracleError`` naming every
    variant that differs and the anchors that differ."""
    found: dict[str, dict[Key, Found]] = {}
    bad: list[Disagreement] = []
    for name in variants if variants is not None else BY_NAME:
        by_cypher = cypher_answers(store, name)
        diff = compare(name, by_cypher, oracle_relate.answers(graph, name))
        if diff is not None:
            bad.append(diff)
        found[name] = by_cypher
    if bad:
        raise OracleError(bad)
    return found


# Questions ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Generated:
    """One question, as it is written to the file."""

    id: str
    kind: Kind
    hops: int
    question: str
    answer: str
    facts: tuple[tuple[str, ...], ...]
    needs: tuple[str, ...]
    variant: str
    tags: tuple[str, ...]
    params: dict[str, str]
    named: tuple[str, ...]  # the items the question text names (none for a names-no-item question)
    private: tuple[str, ...]

    def row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "hops": self.hops,
            "question": self.question,
            "answer": self.answer,
            "facts": [list(f) for f in self.facts],
            "needs": list(self.needs),
            "variant": self.variant,
            "tags": list(self.tags),
            "params": self.params,
        }


@dataclass
class Display:
    """What wording a question and its facts needs from the store, read with Cypher."""

    props: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, store: Store) -> Display:
        d = cls()
        for label, names in {
            "Module": ("path", "kind"),
            "File": ("path",),
            "Commit": ("sha",),
            "PullRequest": ("number",),
            "Issue": ("number",),
            "Label": ("name",),
            "Release": ("tag", "version"),
            "ADR": ("id",),
            "Doc": ("path",),
            "Person": ("handle",),
        }.items():
            cols = ", ".join(f"n.{p} AS {p}" for p in names)
            for r in store.run(f"MATCH (n:{label}) RETURN n._id AS node_id, {cols}"):
                d.props[str(r["node_id"])] = {p: r[p] for p in names}
        return d

    def _versions(self) -> dict[str, int]:
        seen: dict[str, int] = defaultdict(int)
        for node_id, p in self.props.items():
            if node_id.startswith("Release:") and p.get("version"):
                seen[str(p["version"])] += 1
        return seen

    def forms(self, node_id: str) -> tuple[str, ...]:
        """The forms an answer may name an item by, as the scorer matches them: #N for an issue or pull
        request, a sha prefix of 7 to 40 characters, a full path, a handle, an ADR id, a release's tag
        (or its version, when no other release has that version)."""
        label = node_id.split(":", 1)[0]
        p = self.props[node_id]
        if label in ("Issue", "PullRequest"):
            return (f"#{p['number']}",)
        if label == "Commit":
            sha = str(p["sha"])
            return tuple(dict.fromkeys(sha[:n] for n in range(7, len(sha) + 1)))
        if label == "Release":
            tag, version = str(p["tag"]), p.get("version")
            unique = version and self._versions()[str(version)] == 1 and str(version) != tag
            return (tag, str(version)) if unique else (tag,)
        key = {
            "Module": "path",
            "File": "path",
            "Doc": "path",
            "ADR": "id",
            "Person": "handle",
            "Label": "name",
        }
        return (str(p[key[label]]),)

    def spoken(self, node_id: str) -> str:
        """How a question or a reference answer names an item."""
        label = node_id.split(":", 1)[0]
        p = self.props[node_id]
        if label == "Issue":
            return f"issue #{p['number']}"
        if label == "PullRequest":
            return f"pull request #{p['number']}"
        if label == "Commit":
            return str(p["sha"])[:10]
        if label == "Module":
            return f"the module {p['path']}"
        if label == "File":
            return f"the file {p['path']}"
        if label == "Doc":
            return f"the doc {p['path']}"
        if label == "Release":
            return str(p["tag"])
        return self.forms(node_id)[0]


PLURALS = {"Commit": "commits", "PullRequest": "pull requests", "Issue": "issues"}


def _sentence(text: str) -> str:
    """Capitalise a reference answer that starts with a word, never a path, sha, tag or id."""
    words = ("pull request ", "issue ", "the ")
    return text[0].upper() + text[1:] if text.startswith(words) else text


def _answer_text(v: Variant, e: Found, show: Display, anchor: str) -> str:
    names = _sentence(", ".join(show.spoken(i) for i in e.answer))
    x = show.spoken(anchor)
    if v.kind == "none":
        return {
            "none-fixed-by": f"No pull request fixed {x}; it has no fix.",
            "none-fix-author": f"No pull request fixed {x}, so there is no author.",
            "none-merged-as": f"{_sentence(x)} was never merged; it has no merge commit.",
            "none-release": f"No release includes commit {x}; it has not shipped.",
            "none-superseded-by": f"Nothing supersedes {x}; it has no successor.",
        }[v.name]
    if v.kind == "hidden":
        return "The contributor cannot see it: the answer lies outside the public repository."
    if v.kind == "boundary":
        return f"{names}. The rest lies outside the public repository, where the contributor cannot see it."
    return names + "."


@dataclass
class _Draw:
    rng: random.Random
    taken: set[str]  # items this set already names
    banned: set[str]  # items the dev set names or needs (test only)
    reserved: frozenset[str]  # public items hidden and boundary questions name or need
    boundary: frozenset[str]  # public anchors of boundary questions
    show: Display


def _inside(form: str, text: str) -> bool:
    """Whether ``form`` appears in ``text`` as the scorer finds a fact: case-insensitive, not inside a
    longer token."""
    pattern = r"(?<![a-z0-9_-])" + re.escape(form.lower()) + r"(?![a-z0-9_-])"
    return re.search(pattern, text.lower()) is not None


def _distinct_facts(forms: Sequence[tuple[str, ...]]) -> bool:
    """No form of one answer item is found inside a form of another, so naming one item never counts as
    naming a second (v1.5.0 inside clients/go/v1.5.0, say)."""
    return not any(
        _inside(a, b)
        for i, fa in enumerate(forms)
        for j, fb in enumerate(forms)
        if i != j
        for a in fa
        for b in fb
    )


def _named(v: Variant, k: Key, e: Found) -> set[str]:
    """What a question names, for the rule that a set names an item once. A names-no-item question
    names its answer (another question naming it would give the answer away) and its variant and
    target (so the same superlative is never asked twice)."""
    if v.names_no_item:
        return {*e.answer, f"variant:{v.name}|{k[1] or ''}"}
    return {k[0]}


def _needs(v: Variant, k: Key, e: Found) -> set[str]:
    named = set() if v.names_no_item else {k[0]}
    return named | set(e.answer) | set(e.via) | set(e.private)


def _exempt(item: str, private: frozenset[str]) -> bool:
    return item.startswith("Person:") or item in private


def _free(v: Variant, k: Key, e: Found, draw: _Draw, private: frozenset[str]) -> bool:
    named, needs = _named(v, k, e), _needs(v, k, e)
    if named & draw.taken:
        return False
    if {i for i in named | needs if not _exempt(i, private)} & draw.banned:
        return False
    if v.kind in ("fact", "none") and (named | needs) & (draw.reserved | private):
        return False
    if v.kind == "hidden" and k[0] in draw.boundary:
        return False
    return _distinct_facts([draw.show.forms(i) for i in e.answer])


def _clashes(
    variants: Sequence[Variant], found: Mapping[str, Mapping[Key, Found]], private: frozenset[str]
) -> dict[str, int]:
    """For the hidden and boundary groups: how many other anchors of the group share a public item
    with each anchor's question. Empty for any other group."""
    if not all(v.kind in ("hidden", "boundary") for v in variants):
        return {}
    items: dict[str, set[str]] = defaultdict(set)
    for v in variants:
        for k, e in found[v.name].items():
            items[k[0]] |= {i for i in _needs(v, k, e) if not _exempt(i, private)} - {k[0]}
    holders: dict[str, set[str]] = defaultdict(set)
    for anchor, held in items.items():
        for i in held:
            holders[i].add(anchor)
    return {
        a: len(set().union(*(holders[i] for i in held)) - {a}) if held else 0 for a, held in items.items()
    }


def _pick(
    variants: Sequence[Variant],
    found: Mapping[str, Mapping[Key, Found]],
    n: int,
    draw: _Draw,
    private: frozenset[str],
) -> list[tuple[Variant, Key]]:
    """n questions from a group: round robin over its variants, and within a variant over strata (the
    hop count and the answer), so the picks spread. In the scarce hidden and boundary groups an anchor
    that shares a needed item with another anchor goes last, so the dev set leaves the test set enough."""
    clash = _clashes(variants, found, private)
    pools: dict[str, dict[tuple[int, int, str], list[Key]]] = {}
    for v in variants:
        strata: dict[tuple[int, int, str], list[Key]] = defaultdict(list)
        for k in sorted(found[v.name], key=_order):
            e = found[v.name][k]
            strata[(clash.get(k[0], 0), e.hops, (e.answer or e.private or (k[0],))[0])].append(k)
        pools[v.name] = strata
    order = list(variants)
    draw.rng.shuffle(order)
    picked: list[tuple[Variant, Key]] = []
    while len(picked) < n and any(any(s.values()) for s in pools.values()):
        for v in order:
            if len(picked) >= n:
                break
            strata = pools[v.name]
            live = sorted(s for s, ks in strata.items() if ks)
            if not live:
                continue
            live = [s for s in live if s[0] == live[0][0]]  # the fewest clashes first
            hops = sorted({s[1] for s in live})  # each hop count as likely as another, then each answer
            hop = hops[draw.rng.randrange(len(hops))]
            live = [s for s in live if s[1] == hop]
            s = live[draw.rng.randrange(len(live))]
            k = strata[s].pop(draw.rng.randrange(len(strata[s])))
            e = found[v.name][k]
            if not _free(v, k, e, draw, private):
                continue
            draw.taken |= _named(v, k, e)
            picked.append((v, k))
    return picked


def _scarce(
    found: Mapping[str, Mapping[Key, Found]],
    private: frozenset[str],
    plan: Mapping[str, tuple[int, int]],
    reserved: frozenset[str],
) -> dict[str, frozenset[str]]:
    """The fact and none groups with at most twice as many usable anchors (none of whose items are kept
    for hidden and boundary questions) as both sets ask of them, and the public items those questions
    need. Every other group keeps off those items, in both sets, so the scarce group still finds them."""
    out: dict[str, frozenset[str]] = {}
    for name, variants in groups().items():
        asked = sum(plan.get(name, (0, 0)))
        if not asked or variants[0].kind not in ("fact", "none") or variants[0].names_no_item:
            continue
        usable = [
            {i for i in _needs(v, k, e) if not _exempt(i, private)}
            for v in variants
            for k, e in found.get(v.name, {}).items()
        ]
        usable = [items for items in usable if not items & reserved]
        if len(usable) <= 2 * asked:
            out[name] = frozenset().union(*usable)
    return out


def reserved_items(found: Mapping[str, Mapping[Key, Found]], private: frozenset[str]) -> frozenset[str]:
    """The public items hidden and boundary questions name or need: no fact or none question may use one."""
    return frozenset(
        i
        for v in VARIANTS
        if v.kind in ("hidden", "boundary")
        for k, e in found.get(v.name, {}).items()
        for i in _needs(v, k, e)
        if not _exempt(i, private)
    )


def boundary_anchors(found: Mapping[str, Mapping[Key, Found]]) -> frozenset[str]:
    """The anchors of boundary questions: no hidden question may name one."""
    return frozenset(k[0] for v in VARIANTS if v.kind == "boundary" for k in found.get(v.name, {}))


def make_set(
    which: str,
    found: Mapping[str, Mapping[Key, Found]],
    show: Display,
    private: frozenset[str],
    *,
    seed: int | str = DEFAULT_SEED,
    banned: Iterable[str] = (),
    plan: Mapping[str, tuple[int, int]] = PLAN,
    size: int | None = None,
) -> list[Generated]:
    rng = random.Random(seed_text(which, seed))  # noqa: S311 - a seeded draw of questions, not security
    reserved = reserved_items(found, private)
    boundary = boundary_anchors(found)
    draw = _Draw(rng=rng, taken=set(), banned=set(banned), reserved=reserved, boundary=boundary, show=show)
    column = SETS.index(which)
    scarce = _scarce(found, private, plan, reserved)
    picks: list[tuple[Variant, Key]] = []
    for name, variants in groups().items():
        n = plan.get(name, (0, 0))[column]
        if n == 0:
            continue
        draw.reserved = reserved.union(*(items for g, items in scarce.items() if g != name))
        chosen = _pick(variants, found, n, draw, private)
        if len(chosen) < n:
            raise ValueError(f"{which} set, {name}: only {len(chosen)} free anchors; {n} are needed")
        picks += chosen
    rng.shuffle(picks)
    questions = [
        _question(f"gen-{which}-{n:02d}", v, k, found[v.name][k], show, rng)
        for n, (v, k) in enumerate(picks, start=1)
    ]
    if size is not None and len(questions) != size:
        raise ValueError(f"{which}: {len(questions)} questions, expected {size}")
    return questions


def _question(qid: str, v: Variant, k: Key, e: Found, show: Display, rng: random.Random) -> Generated:
    anchor, target = k
    phrasing = rng.choice(v.phrasings)
    if v.names_no_item:
        t = PLURALS.get(target or "", target or "")
        text = phrasing.format(t=t)
        params = {"target": target} if target is not None else {}
        named: tuple[str, ...] = ()
    else:
        text = phrasing.format(x=show.spoken(anchor))
        text = text[0].upper() + text[1:]
        params = {"anchor": anchor} | ({"target": target} if target is not None else {})
        named = (anchor,)
    facts = tuple(sorted(show.forms(i) for i in e.answer)) if v.kind in ("fact", "boundary") else ()
    return Generated(
        id=qid,
        kind=v.kind,
        hops=e.hops,
        question=text,
        answer=_answer_text(v, e, show, anchor),
        facts=facts,
        needs=tuple(sorted(_needs(v, k, e))),
        variant=v.name,
        tags=("generated", *v.tags),
        params=params,
        named=named,
        private=e.private,
    )


# Files --------------------------------------------------------------------------------------------------


def generated_at() -> str:
    """The generation time: ``SOURCE_DATE_EPOCH`` when set (so a file is rebuilt byte for byte), else
    now."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    moment = datetime.fromtimestamp(int(epoch), UTC) if epoch else datetime.now(UTC)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def render(which: str, questions: Sequence[Generated], digest: str, *, seed: int | str, at: str) -> str:
    used = sorted({q.variant for q in questions})
    lines = [
        "# GENERATED QUESTIONS. Not written by hand: do not edit, regenerate.",
        "#",
        "# Generated by `edgewise bench questions-relate` from the relate world store with graph digest",
        f"# {digest}.",
        "# Every answer was computed by the Cypher statement of its variant (in [cypher] below, rerun with",
        "# the question's params; a missing param is null) and checked by an independent oracle",
        "# (src/edgewise/bench/oracle_relate.py), a plain Python walk of the same store that shares no query",
        "# code with it. The two agreed on every eligible anchor of every variant.",
        f"world = {_toml_value('relate-repo')}",
        f"role = {_toml_value(ROLE)}",
        f"set = {_toml_value(which)}",
        f"generator = {_toml_value(GENERATOR)}",
        f"generator_version = {_toml_value(GENERATOR_VERSION)}",
        f"seed = {_toml_value(seed_text(which, seed))}",
        f"graph_digest = {_toml_value(digest)}",
        f"generated = {_toml_value(at)}",
        "",
        "# The statement of each variant used here. With $anchor and $target null it lists every eligible",
        "# anchor; with a question's params it gives that question's row.",
        "[cypher]",
    ]
    for name in used:
        statement = CYPHER[name]
        assert "'''" not in statement, name
        assert not statement.endswith("'"), name
        lines.append(f"{json.dumps(name)} = '''\n{statement}'''")
    for q in questions:
        lines += ["", "[[question]]"]
        lines += [f"{name} = {_toml_value(value)}" for name, value in q.row().items()]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Made:
    sets: dict[str, list[Generated]]
    files: dict[str, str]  # file name -> text
    digest: str
    anchors: dict[str, int]  # eligible anchors per variant, on which Cypher and the oracle agreed


FILES: Final = {"dev": "questions-dev.toml", "test": "questions-test.toml"}


def generate(
    store: Store,
    *,
    seed: int = DEFAULT_SEED,
    plan: Mapping[str, tuple[int, int]] = PLAN,
    sizes: Mapping[str, int | None] | None = None,
    at: str | None = None,
) -> Made:
    """Both sets, as the text of their files. Dev is drawn first; test leaves out what dev names or
    needs. The same store, seed and time give the same bytes."""
    data = dump_store(store)
    digest = graph_digest(data)
    graph = oracle_relate.Graph(data, ROLE)
    found = check_against_oracle(store, graph)
    show = Display.load(store)
    private = graph.private_ids
    sizes = dict(sizes) if sizes is not None else dict(SET_SIZES)
    dev = make_set("dev", found, show, private, seed=seed, plan=plan, size=sizes.get("dev"))
    banned = {i for q in dev for i in (*q.named, *q.needs) if not _exempt(i, private)}
    banned |= {
        f"variant:{q.variant}|{q.params.get('target', '')}" for q in dev if BY_NAME[q.variant].names_no_item
    }
    test = make_set("test", found, show, private, seed=seed, banned=banned, plan=plan, size=sizes.get("test"))
    when = at if at is not None else generated_at()
    sets = {"dev": dev, "test": test}
    files = {FILES[w]: render(w, qs, digest, seed=seed, at=when) for w, qs in sets.items()}
    return Made(sets=sets, files=files, digest=digest, anchors={k: len(v) for k, v in found.items()})


def check_only(store: Store) -> tuple[str, dict[str, int]]:
    """Compare the Cypher and the oracle for every variant; return the digest and the eligible-anchor
    count per variant. Raises ``OracleError`` on any difference."""
    data = dump_store(store)
    found = check_against_oracle(store, oracle_relate.Graph(data, ROLE))
    return graph_digest(data), {k: len(v) for k, v in found.items()}


def check_written(paths: Sequence[Path], world: Any) -> list[tuple[Path, list[str], list[str]]]:
    """The world's own question check on each file: (path, errors, warnings)."""
    from .world_relate_repo import check_questions, store_texts

    texts = store_texts(world.store)
    out = []
    for p in paths:
        c = check_questions(p, world, texts=texts)
        out.append((p, list(c.errors), list(c.warnings)))
    return out


__all__ = [
    "AUTHORED",
    "BY_NAME",
    "CYPHER",
    "FILES",
    "PLAN",
    "VARIANTS",
    "Generated",
    "OracleError",
    "check_against_oracle",
    "check_only",
    "generate",
    "make_set",
    "render",
]
