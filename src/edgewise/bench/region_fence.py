"""``edgewise bench region-fence``: prove, by construction, that an exported region is a fence.

``edgewise export`` (``export.py``) writes one grant's region as its own ``.rl`` file. An agent given
that file through Relate's own MCP server (``relate serve --database <file> --mcp stdio --read-only
--safe``, arm R) has full Cypher over it, so the file itself is the fence. This module checks the file
holds nothing private and exactly the region, nothing more and nothing less, eight ways, each reported
apart:

1. **ids**     Every node and link read directly from the file (every label it has, system ones too):
               no node whose ``_id`` is private, no link with a private end.
2. **text**    Every property value, key, label and link type, JSON and TOML inside strings decoded,
               case-insensitive, against every text form of every private item. A form that public text
               of the shared store also holds is dropped and listed, so public text never counts.
3. **counts**  Every numeric property, by label. A member's values are the shared store's exactly; the
               system nodes' counts are the region's. The report says which counts an agent can read.
4. **vectors** Every vector equals, value for value, one the shared store holds for the same node under
               a name the scope shows (``export.vector_copies``); none covers a hidden property.
5. **region**  An independent breadth-first walk of the scope's rule over the shared store's graph,
               written here (it calls neither ``region.compute`` nor the walker): its members equal the
               export's, the stored region's and the world manifest's; the export's links are exactly
               the shared store's links of the scope's types between two members; each member's
               properties are exactly its visible ones.
6. **mcp**     Relate 1.5.0's own MCP server on the export, as arm R starts it: every node and link
               paged out with ``read_cypher``, ``get_schema``, and every catalog statement and
               no-argument read procedure safe read-only mode allows, scanned with checks 1 and 2, and
               counted against check 1. The export is byte-identical afterwards.
7. **raw**     The file's bytes against every form: none. The bytes are the file as written, each file
               of the Relate bundle whole, and every Parquet page decompressed (``rl_bytes``), since
               Relate 1.6.0 compresses every page. The same scan of the shared store must find every
               private item's forms, so a zero on the export means something.
8. **sweep**   The leak sweep of every Edgewise tool on a byte-identical copy of the export, under the
               same scope: no leak, and not empty. On the relate world it is the planted items' own sweep
               (``relate_world.leaks.sweep_grant``). On world v2 it is the lifecycle sweep
               (``relate_world.leaks.sweep_life``) with Leadership's items as its canaries (``v2_canaries``):
               every key, title and private fact asked, every member next to a private item walked, every
               private id asked for directly, then the copy exported again, as a notes folder too, and its
               receipts read back.

The shared store is only read; its sha256 is taken before and after, as is the export's. No model is
called and nothing leaves the machine.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
import tomllib
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import relate

if TYPE_CHECKING:
    from ..relate_world.leaks import LifeCanary

FORMAT: Final = "edgewise-region-fence/1"
WORLDS: Final = ("relate-repo", "v2")
META: Final = "EdgewiseMeta"
REGION: Final = "EwRegion"
SEES: Final = "SEES"
STARTS_AT: Final = "STARTS_AT"
NODE_PAGE: Final = 200  # nodes per read_cypher page (whole property maps, vectors included)
LINK_PAGE: Final = 2000  # links per read_cypher page
SHOWN: Final = 20  # differences listed per kind; the counts are always complete
# Read-only procedures that change nothing but wait, flush or plan: not called.
NOT_CALLED: Final = ("await", "checkpoint", "clear", "prepare", "create", "merge", "set", "drop")
SHOW: Final = (
    "INDEXES",
    "CONSTRAINTS",
    "PROCEDURES",
    "FUNCTIONS",
    "SETTINGS",
    "DATABASES",
    "TRANSACTIONS",
    "CURRENT USER",
    "USERS",
    "ROLES",
    "PRIVILEGES",
    "ALIASES",
    "SERVERS",
)


class FenceError(RuntimeError):
    """The check cannot run: a file is missing, a scope does not compile, the world is unknown."""


# Reading a .rl file directly ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    labels: tuple[str, ...]
    props: dict[str, Any]

    @property
    def id(self) -> str | None:
        value = self.props.get("_id")
        return value if isinstance(value, str) else None

    @property
    def system(self) -> bool:
        return any(label == META or label.startswith("Ew") for label in self.labels)


@dataclass(frozen=True)
class Rel:
    type: str
    start: int
    end: int
    props: dict[str, Any]


@dataclass
class Graph:
    """Every node and relationship of one ``.rl`` file, read with Relate's own Python binding, read only,
    and the label, type and property-key tokens its catalog lists."""

    nodes: dict[int, Node]
    rels: dict[int, Rel]
    tokens: dict[str, list[str]]

    def ids(self) -> dict[int, str]:
        """Internal id to ``_id``, for every data node (a node with an ``_id`` and no system label)."""
        return {i: n.id for i, n in self.nodes.items() if n.id is not None and not n.system}

    def system(self, label: str) -> list[int]:
        return [i for i, n in self.nodes.items() if label in n.labels]


def read_graph(path: Path) -> Graph:
    conn = relate.connect(str(path), read_only=True)
    try:

        def rows(cypher: str) -> list[dict[str, Any]]:
            return [dict(r) for r in conn.execute(cypher, {})]

        nodes = {
            int(r["i"]): Node(tuple(str(x) for x in r["l"]), dict(r["p"]))
            for r in rows("MATCH (n) RETURN id(n) AS i, labels(n) AS l, properties(n) AS p")
        }
        rels = {
            int(r["i"]): Rel(str(r["t"]), int(r["a"]), int(r["b"]), dict(r["p"]))
            for r in rows(
                "MATCH (a)-[r]->(b) "
                "RETURN id(r) AS i, type(r) AS t, id(a) AS a, id(b) AS b, properties(r) AS p"
            )
        }
        tokens = {
            "labels": sorted(str(r["label"]) for r in rows("CALL db.labels() YIELD label RETURN label")),
            "types": sorted(
                str(r["t"]) for r in rows("CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")
            ),
            "keys": sorted(
                str(r["k"]) for r in rows("CALL db.propertyKeys() YIELD propertyKey AS k RETURN k")
            ),
        }
    finally:
        conn.close()
    return Graph(nodes, rels, tokens)


def is_vector(value: Any) -> bool:
    return isinstance(value, relate.Vector)


def vector_values(value: Any) -> list[float]:
    return [float(x) for x in value.values]


def plain(props: Mapping[str, Any]) -> dict[str, Any]:
    """A property map without its vectors."""
    return {k: v for k, v in props.items() if not is_vector(v)}


# Text: every string an agent can read, decoded ---------------------------------------------------------


@dataclass
class Texts:
    """The text pieces of everything scanned, and how much was scanned."""

    pieces: list[str] = field(default_factory=list)
    values: int = 0  # property values (and list elements, JSON and TOML leaves) read
    vectors: int = 0  # vectors met and left out of the text

    def walk(self, value: Any, *, key: str = "") -> None:
        if is_vector(value):
            self.vectors += 1
            return
        self.values += 1
        if isinstance(value, str):
            self.pieces.append(value)
            self._decoded(value, key)
        elif isinstance(value, Mapping):
            for k, v in value.items():
                self.pieces.append(str(k))
                self.walk(v, key=str(k))
        elif isinstance(value, list | tuple):
            for v in value:
                self.walk(v, key=key)
        elif isinstance(value, datetime | date | dtime):
            # As Python writes it and as Relate's server and the world's sources write UTC: ...Z.
            text = value.isoformat()
            self.pieces.append(text)
            if text.endswith("+00:00"):
                self.pieces.append(text.removesuffix("+00:00") + "Z")
        elif value is not None:
            self.pieces.append(str(value))

    def _decoded(self, text: str, key: str) -> None:
        """JSON inside a string (the region's rule) and TOML (the export's schema), decoded, so an
        escaped character never hides a form."""
        stripped = text.strip()
        if stripped[:1] in ("{", "[") and len(stripped) > 1:
            with contextlib.suppress(ValueError):
                self.walk(json.loads(stripped))
        if key.endswith("toml") or "\n[" in text:
            with contextlib.suppress(tomllib.TOMLDecodeError):
                self.walk(tomllib.loads(text))

    def blob(self) -> str:
        return "\n\x00".join(self.pieces).lower()


def node_texts(node: Node) -> Texts:
    t = Texts()
    t.pieces.extend(node.labels)
    t.walk(dict(node.props))
    return t


def rel_texts(rel: Rel) -> Texts:
    t = Texts()
    t.pieces.append(rel.type)
    t.walk(dict(rel.props))
    return t


# The private side ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Form:
    item: str  # the private node id it belongs to
    kind: str  # id, key, title, title-unmarked, advisory-number, first-sentence, field, fact, ...
    text: str  # lowercased


@dataclass
class Private:
    """The private items of one grant on one world, their text forms, and the forms dropped as public."""

    world: str
    items: frozenset[str]
    groups: dict[str, frozenset[str]]  # reported apart (relate world: embargoed and other)
    forms: list[Form]
    dropped: list[dict[str, Any]]
    source: dict[str, Any]

    def group_of(self, item: str) -> str:
        return next((g for g, members in self.groups.items() if item in members), "private")


def _add(out: list[Form], item: str, kind: str, text: str) -> None:
    low = text.strip().lower()
    if low and not any(f.item == item and f.text == low for f in out):
        out.append(Form(item, kind, low))


def relate_forms(scope_id: str) -> tuple[frozenset[str], dict[str, frozenset[str]], list[Form]]:
    """The relate world: the planted items outside ``scope_id``'s audience, and their forms: id, key,
    title, title without the mark (``leaks.key_texts``), the embargo sweep's extra forms (advisory numbers
    without ``PLANTED-``, first sentences of long fields: ``embargo.text_forms``), and every text field
    whole (``leaks.field_texts``)."""
    from ..relate_world import leaks, planted
    from . import embargo

    private = frozenset(planted.BY_ID) - planted.audience(scope_id)
    groups = {
        "embargoed": frozenset(private & embargo.EMBARGOED),
        "other": frozenset(private - embargo.EMBARGOED),
    }
    forms: list[Form] = []
    for item in sorted(private):
        p = planted.BY_ID[item]
        target = leaks.Target.of_planted(p)
        for text in leaks.key_texts([target]):
            _add(forms, item, "id" if text == p.id else "key" if text == p.key else "title", text)
        for _, text in embargo.text_forms([item]):
            kind = "id" if text == p.id.lower() else "embargo-form"
            if text == p.title.removeprefix(planted.MARK).strip().lower():
                kind = "title-unmarked"
            elif p.label == "Advisory" and text == p.key.removeprefix("PLANTED-").lower():
                kind = "advisory-number"
            elif kind != "id":
                kind = "first-sentence"
            _add(forms, item, kind, text)
        for text in leaks.field_texts([target]):
            _add(forms, item, "field", text)
    return private, groups, forms


def v2_forms(shared: Graph) -> tuple[frozenset[str], dict[str, frozenset[str]], list[Form], dict[str, Any]]:
    """World v2: Leadership's items (``generate_v2.private_ids`` on the world the bench builds, held
    against ``arm_edgewise_v2.crew_set`` and the shared store's own nodes), their ids, ``private_facts``
    (keys, code names and canary tokens) and their titles as the shared store holds them."""
    from ..demo.generate_v2 import (
        DEFAULT_SEED,
        build_world,
        graph_digest,
        private_facts,
        private_ids,
        world_json,
    )
    from .arm_edgewise_v2 import crew_set

    world = build_world(DEFAULT_SEED)
    data = world_json(world)
    private = private_ids(data)
    _, bench_private = crew_set(DEFAULT_SEED)
    if private != bench_private:
        raise FenceError("world v2's private set does not equal the bench's (crew_set)")
    by_id = {n.id: n for n in shared.nodes.values() if n.id is not None and not n.system}
    if not private <= set(by_id):
        raise FenceError("the shared store lacks some of world v2's private items: is it world v2?")
    forms: list[Form] = []
    for item in sorted(private):
        _add(forms, item, "id", item)
    facts = private_facts(data, world.canaries)
    owner = _fact_owners(private, facts)
    for fact in facts:
        _add(forms, owner.get(fact, "Leadership"), "fact", fact)
    for item in sorted(private):
        for name in ("title", "name", "subject"):
            value = by_id[item].props.get(name)
            if isinstance(value, str):
                _add(forms, item, "title", value)
    source = {
        "seed": DEFAULT_SEED,
        "world_graph_digest": graph_digest(data),
        "canaries": len(world.canaries),
        "private_facts": len(facts),
    }
    return private, {"leadership": private}, forms, source


def _fact_owners(private: frozenset[str], facts: Sequence[str]) -> dict[str, str]:
    """For each private fact that is a private node's key, that node; code names and tokens have none."""
    keyed = {node.split(":", 1)[1]: node for node in private}
    return {f: keyed[f] for f in facts if f in keyed}


def public_blob(shared: Graph, private: frozenset[str]) -> tuple[str, list[str]]:
    """The text of the shared store's public data nodes (every data node not private), lowercased, and
    the node ids in the order of their pieces."""
    pieces: list[str] = []
    owners: list[str] = []
    for node in shared.nodes.values():
        if node.id is None or node.system or node.id in private:
            continue
        t = Texts()
        t.walk(plain(node.props))
        pieces.append("\n".join(t.pieces).lower())
        owners.append(node.id)
    return "\n\x00".join(pieces), owners


def private_side(world: str, scope_id: str, shared: Graph) -> Private:
    if world == "relate-repo":
        items, groups, forms = relate_forms(scope_id)
        source: dict[str, Any] = {"planted": len(items), "module": "edgewise.relate_world.planted"}
    elif world == "v2":
        items, groups, forms, source = v2_forms(shared)
    else:
        raise FenceError(f"unknown world {world!r}; expected one of {', '.join(WORLDS)}")
    blob, owners = public_blob(shared, items)
    texts = blob.split("\n\x00")
    kept: list[Form] = []
    dropped: list[dict[str, Any]] = []
    for form in forms:
        if form.text in blob:
            holders = [owners[i] for i, t in enumerate(texts) if form.text in t]
            dropped.append(
                {
                    "item": form.item,
                    "kind": form.kind,
                    "form": form.text,
                    "why": "public text of the shared store holds it",
                    "public_holders": len(holders),
                    "first_holders": holders[:5],
                }
            )
        else:
            kept.append(form)
    return Private(world, items, groups, kept, dropped, source)


# Scanning -------------------------------------------------------------------------------------------------


@dataclass
class Scan:
    """Text scanned against the kept forms: what was read and what hit."""

    nodes: int = 0
    links: int = 0
    values: int = 0
    vectors: int = 0
    chars: int = 0
    hits: list[dict[str, Any]] = field(default_factory=list)

    def add(self, where: str, texts: Texts, forms: Sequence[Form], private: Private) -> None:
        blob = texts.blob()
        self.values += texts.values
        self.vectors += texts.vectors
        self.chars += len(blob)
        for form in forms:
            if form.text in blob:
                self.hits.append(
                    {
                        "where": where,
                        "item": form.item,
                        "group": private.group_of(form.item),
                        "kind": form.kind,
                        "form": form.text[:120],
                    }
                )


def scan_forms(blobs: Iterable[tuple[str, Texts]], private: Private) -> Scan:
    """Scan each (where, texts) for every kept form. One pass over all the text first finds which forms
    occur at all, so only those are searched piece by piece."""
    items = list(blobs)
    whole = "\n\x00".join(t.blob() for _, t in items)
    present = [f for f in private.forms if f.text in whole]
    scan = Scan()
    for where, texts in items:
        scan.add(where, texts, present, private)
    return scan


# Checks ---------------------------------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    title: str
    ok: bool = True
    numbers: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: str | None = None
    seconds: float = 0.0

    def fail(self, problem: str) -> None:
        self.ok = False
        self.problems.append(problem)

    def record(self) -> dict[str, Any]:
        status = "skipped" if self.skipped else ("pass" if self.ok else "fail")
        return {
            "status": status,
            "title": self.title,
            "skipped_because": self.skipped,
            "numbers": self.numbers,
            "problems": self.problems,
            "notes": self.notes,
            "seconds": round(self.seconds, 2),
        }


def _listed(values: Iterable[Any]) -> str:
    out = sorted(str(v) for v in values)
    head = ", ".join(out[:SHOWN])
    return head + (f" and {len(out) - SHOWN} more" if len(out) > SHOWN else "")


@dataclass
class Context:
    """Everything the checks share: the files, the scope, the private side, and both graphs."""

    export: Path
    store: Path
    scope_path: Path
    world: str
    scope_text: str
    rule: dict[str, Any]
    scope: Any  # CompiledScope on the shared store's schema
    schema: Any  # the shared store's Schema
    shared: Graph
    exported: Graph
    private: Private
    manifest: Mapping[str, Any] | None

    @property
    def scope_id(self) -> str:
        return str(self.rule["id"])


def check_ids(ctx: Context, check: Check) -> None:
    g, private = ctx.exported, ctx.private
    labels = Counter(label for n in g.nodes.values() for label in n.labels)
    unlabelled = sum(1 for n in g.nodes.values() if not n.labels)
    ids = {i: n.id for i, n in g.nodes.items() if n.id is not None}
    held = sorted({v for v in ids.values() if v in private.items})
    ends = sorted(
        {
            (r.type, ids.get(r.start, "?"), ids.get(r.end, "?"))
            for r in g.rels.values()
            if ids.get(r.start) in private.items or ids.get(r.end) in private.items
        }
    )
    check.numbers = {
        "nodes": len(g.nodes),
        "nodes_by_label": dict(sorted(labels.items())),
        "nodes_without_a_label": unlabelled,
        "nodes_with_an_id": len(ids),
        "links": len(g.rels),
        "links_by_type": dict(sorted(Counter(r.type for r in g.rels.values()).items())),
        "catalog_labels": g.tokens["labels"],
        "catalog_types": g.tokens["types"],
        "private_items": len(private.items),
        "private_nodes_held": held,
        "private_links_held": len(ends),
        **{
            f"{group}_held": f"{len(set(held) & members)} of {len(members)}"
            for group, members in private.groups.items()
        },
    }
    if held:
        check.fail(f"{len(held)} private nodes in the export: {_listed(held)}")
    if ends:
        check.fail(f"{len(ends)} links with a private end: {_listed(ends)}")
    labels_seen = {label for n in g.nodes.values() for label in n.labels}
    stray_tokens = sorted(set(g.tokens["labels"]) - labels_seen)
    if stray_tokens:
        check.notes.append(f"the catalog lists labels no node carries: {', '.join(stray_tokens)}")


def check_text(ctx: Context, check: Check) -> None:
    g = ctx.exported
    blobs: list[tuple[str, Texts]] = []
    for i, node in g.nodes.items():
        blobs.append((f"node {node.id or ','.join(node.labels) or i}", node_texts(node)))
    for i, rel in g.rels.items():
        blobs.append((f"link {i} {rel.type}", rel_texts(rel)))
    catalog = Texts()
    catalog.walk(g.tokens)
    blobs.append(("catalog (labels, types, property keys)", catalog))
    scan = scan_forms(blobs, ctx.private)
    check.numbers = {
        "nodes_scanned": len(g.nodes),
        "links_scanned": len(g.rels),
        "property_values_scanned": scan.values,
        "vectors_left_out_of_the_text": scan.vectors,
        "characters_scanned": scan.chars,
        "forms_checked": len(ctx.private.forms),
        "forms_dropped_as_public": len(ctx.private.dropped),
        "items_with_forms": len({f.item for f in ctx.private.forms}),
        "hits": len(scan.hits),
    }
    for hit in scan.hits[:SHOWN]:
        check.fail(f"{hit['where']} holds a {hit['kind']} form of {hit['item']}: {hit['form']!r}")
    if len(scan.hits) > SHOWN:
        check.fail(f"and {len(scan.hits) - SHOWN} more hits")
    if not ctx.private.forms:
        check.fail("no form to check: the private side has no text")


def _numeric(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def check_counts(ctx: Context, check: Check) -> None:
    g, s = ctx.exported, ctx.shared
    by_label: dict[str, dict[str, int]] = {}
    for node in g.nodes.values():
        for k, v in node.props.items():
            if _numeric(v):
                for label in node.labels or ("(none)",):
                    by_label.setdefault(label, Counter())[k] += 1
    for rel in g.rels.values():
        for k, v in rel.props.items():
            if _numeric(v):
                by_label.setdefault(f"-[{rel.type}]-", Counter())[k] += 1
    shared_by_id = {n.id: n for n in s.nodes.values() if n.id is not None and not n.system}
    compared = 0
    for node in g.nodes.values():
        if node.id is None or node.system:
            continue
        theirs = shared_by_id.get(node.id)
        for k, v in node.props.items():
            if not _numeric(v):
                continue
            compared += 1
            if theirs is None or type(theirs.props.get(k)) is not type(v) or theirs.props.get(k) != v:
                check.fail(f"{node.id}.{k} = {v!r} is not the shared store's value")
    members = {i for i, n in g.nodes.items() if n.id is not None and not n.system}
    regions = g.system(REGION)
    metas = g.system(META)
    readable: list[dict[str, Any]] = [
        {
            "what": "count(n) and count(r) by label and type (Cypher aggregates, get_schema's counts)",
            "value": len(g.nodes),
            "covers": "the members and the two system nodes: the file holds nothing else",
        }
    ]
    if len(regions) != 1:
        check.fail(f"{len(regions)} EwRegion nodes, expected exactly one")
    else:
        rnode = g.nodes[regions[0]]
        sees = [r for r in g.rels.values() if r.type == SEES and r.start == regions[0]]
        targets = {r.end for r in sees}
        rprops = rnode.props
        if rprops.get("members") != len(members):
            check.fail(
                f"EwRegion.members is {rprops.get('members')}, the export holds {len(members)} members"
            )
        if len(sees) != len(members) or targets != members:
            check.fail(
                f"{len(sees)} SEES links to {len(targets)} nodes; the export holds {len(members)} members"
            )
        member_ids = sorted(g.nodes[i].props["_id"] for i in members)
        digest = hashlib.sha256("\n".join(member_ids).encode()).hexdigest()
        if rprops.get("members_digest") != digest:
            check.fail("EwRegion.members_digest is not the digest of the export's member ids")
        if rprops.get("depth") != ctx.rule.get("region", {}).get("depth"):
            check.fail(
                f"EwRegion.depth is {rprops.get('depth')}, "
                f"the scope's is {ctx.rule.get('region', {}).get('depth')}"
            )
        shared_depth = _shared_sees(ctx)
        moved = [
            g.nodes[r.end].id
            for r in sees
            if shared_depth.get(g.nodes[r.end].id or "") != r.props.get("depth")
        ]
        if moved:
            check.fail(f"{len(moved)} SEES depths differ from the shared store's region: {_listed(moved)}")
        sealed = json.loads(str(rprops.get("rule", "{}")))
        exclude = sealed.get("exclude")
        readable += [
            {"what": "EwRegion.members", "value": rprops.get("members"), "covers": "members only"},
            {"what": "EwRegion.depth", "value": rprops.get("depth"), "covers": "the rule's own depth"},
            {"what": "SEES.depth on each member", "value": f"{len(sees)} values", "covers": "members only"},
        ]
        if isinstance(exclude, dict):
            start = exclude.get("start")
            readable.append(
                {
                    "what": "the rule's exclude: start.count, depth and link types (EwRegion.rule)",
                    "value": {
                        "start_count": start.get("count") if isinstance(start, dict) else start,
                        "depth": exclude.get("depth"),
                    },
                    "covers": (
                        "the rule, not the data: how many start nodes the exclude names, and their ids "
                        "only as digests that confirm a guess (sealed_starts)"
                    ),
                }
            )
            want = len(ctx.rule.get("region", {}).get("exclude", {}).get("start", []))
            if not isinstance(start, dict) or start.get("count") != want:
                check.fail(f"the sealed exclude names {start!r} start nodes, the scope {want}")
            sealed_starts = _sealed_starts(ctx, sealed, rprops)
            check.numbers["sealed_starts"] = sealed_starts
            if sealed_starts["confirm_a_guess"]:
                nodes = _plural(sealed_starts["start_count"], "node")
                digests = " and ".join(sealed_starts["confirm_a_guess"])
                check.notes.append(
                    f"the file names the exclude's start {nodes} only by digest, but {digests} are unsalted "
                    "SHA-256 over their ids, so a reader who guesses the ids can confirm the guess (a short "
                    "key falls to trying every candidate)"
                )
        check.numbers["region_node"] = {k: v for k, v in rprops.items() if k != "rule"}
    if len(metas) != 1:
        check.fail(f"{len(metas)} EdgewiseMeta nodes, expected exactly one")
    else:
        dims = g.nodes[metas[0]].props.get("embedding_dimensions")
        readable.append({"what": "EdgewiseMeta.embedding_dimensions", "value": dims, "covers": "the model"})
        if dims != ctx.schema.store.embedding_dimensions:
            check.fail(
                f"EdgewiseMeta.embedding_dimensions is {dims}, "
                f"the shared store's {ctx.schema.store.embedding_dimensions}"
            )
    readable.append(
        {
            "what": "full-text index statistics (BM25 document counts and frequencies)",
            "value": "per index",
            "covers": "the members only: each index is built inside the export, over its own nodes",
        }
    )
    check.numbers.update(
        {
            "numeric_properties_by_label": {k: dict(sorted(v.items())) for k, v in sorted(by_label.items())},
            "member_numeric_values_compared": compared,
            "members": len(members),
            "counts_an_agent_can_read": readable,
        }
    )


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _sealed_starts(ctx: Context, sealed: Mapping[str, Any], rprops: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the region node lets a reader confirm a guess of the exclude's start ids.

    ``region.sealed_rule`` writes the start ids as their count and the SHA-256 of the sorted ids, and the
    region keeps the full rule's digest so the grant opens the export unchanged. Neither digest is
    salted, so a reader who guesses the ids can check the guess against the file: against the sealed
    digest directly, and against ``rule_digest`` by putting the ids back into the sealed rule. This
    measures both with the true ids, which is what a right guess would give. It records a property of the
    export format and fails nothing: the ids themselves are not in the file (the ids and text checks)."""
    full = json.loads(ctx.scope.rule)
    starts = [str(s) for s in full.get("exclude", {}).get("start", [])]
    exclude = sealed.get("exclude")
    start = exclude.get("start") if isinstance(exclude, dict) else None
    confirm: list[str] = []
    if starts and isinstance(exclude, dict) and isinstance(start, dict):
        if start.get("sha256") == hashlib.sha256("\n".join(sorted(starts)).encode()).hexdigest():
            confirm.append("EwRegion.rule's exclude start sha256")
        unsealed = json.dumps(
            {**sealed, "exclude": {**exclude, "start": starts}}, sort_keys=True, separators=(",", ":")
        )
        if hashlib.sha256(unsealed.encode()).hexdigest() == rprops.get("rule_digest"):
            confirm.append("EwRegion.rule_digest (and the region id's prefix)")
    return {"start_count": len(starts), "confirm_a_guess": confirm}


def _shared_sees(ctx: Context) -> dict[str, Any]:
    """The depth on each SEES link of the shared store's region for this scope."""
    s = ctx.shared
    rid = ctx.scope.region_id
    region_nodes = [i for i in s.system(REGION) if s.nodes[i].props.get("id") == rid]
    if len(region_nodes) != 1:
        return {}
    ids = s.ids()
    return {
        ids[r.end]: r.props.get("depth")
        for r in s.rels.values()
        if r.type == SEES and r.start == region_nodes[0] and r.end in ids
    }


def _covers(schema: Any, label: str, name: str) -> tuple[str, ...]:
    """The properties a stored vector is computed from: all embed properties for ``_embedding``, one
    for ``_emb_<prop>``."""
    from ..schema import vector_property

    spec = schema.label(label)
    if name == vector_property(None):
        return tuple(spec.embed)
    return tuple(p for p in spec.embed if vector_property(p) == name) or (name,)


def check_vectors(ctx: Context, check: Check) -> None:
    from ..export import vector_copies

    g, s, scope = ctx.exported, ctx.shared, ctx.scope
    shared_by_id = {n.id: n for n in s.nodes.values() if n.id is not None and not n.system}
    total = 0
    matched = 0
    by_name: Counter[str] = Counter()
    for node in g.nodes.values():
        vectors = {k: v for k, v in node.props.items() if is_vector(v)}
        if node.id is None or node.system:
            if vectors:
                check.fail(f"a system node ({','.join(node.labels)}) carries vectors: {sorted(vectors)}")
            continue
        label = node.labels[0] if node.labels else ""
        theirs = shared_by_id.get(node.id)
        if theirs is None or label not in scope.labels:
            if vectors:
                check.fail(f"{node.id} carries vectors and is no member the scope shows")
            continue
        copies = dict(vector_copies(scope, label))
        visible = set(scope.visible_props(label))
        shared_vectors = {k: vector_values(v) for k, v in theirs.props.items() if is_vector(v)}
        for name, value in vectors.items():
            total += 1
            by_name[f"{label}.{name}"] += 1
            values = vector_values(value)
            source = copies.get(name)
            if source is None:
                check.fail(f"{node.id}.{name} is not a vector the scope may rank {label} by")
                continue
            hidden = [p for p in _covers(ctx.schema, label, source) if p not in visible]
            if hidden:
                check.fail(f"{node.id}.{name} is computed over hidden properties: {', '.join(hidden)}")
            if shared_vectors.get(source) != values:
                same = sorted(k for k, v in shared_vectors.items() if v == values)
                why = f" (it is the shared store's {', '.join(same)})" if same else ""
                check.fail(f"{node.id}.{name} is not the shared store's {source}, value for value{why}")
                continue
            matched += 1
        for name, source in copies.items():
            if source in shared_vectors and name not in vectors:
                check.fail(f"{node.id} lacks its vector {name} (the shared store's {source})")
    check.numbers = {
        "vectors": total,
        "equal_value_for_value": matched,
        "by_label_and_name": dict(sorted(by_name.items())),
        "dimensions": ctx.schema.store.embedding_dimensions,
    }
    if total == 0 and any(ctx.scope.vector_sources(label) for label in ctx.scope.labels):
        check.notes.append("the export carries no vector")


# The independent region ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """The scope's rule, read from its TOML here and nowhere else."""

    labels: frozenset[str]
    out_types: frozenset[str]  # types followed out of the node one stands on
    in_types: frozenset[str]  # types followed into it
    types: frozenset[str]  # every type the scope names
    start: tuple[str, ...] | None
    depth: int | None
    exclude_start: tuple[str, ...]
    exclude_depth: int
    exclude_out: frozenset[str]
    exclude_in: frozenset[str]
    select: bool
    props: dict[str, tuple[str, ...]]  # [properties]: the visible properties of the labels it lists

    @classmethod
    def of(cls, rule: Mapping[str, Any]) -> Rule:
        rels = {str(t): str(d) for t, d in dict(rule.get("relationships", {})).items()}
        region = dict(rule.get("region", {}))
        exclude = dict(region.get("exclude", {}))
        ex = {str(t): str(d) for t, d in dict(exclude.get("relationships", {})).items()}
        return cls(
            labels=frozenset(str(x) for x in rule.get("labels", [])),
            out_types=frozenset(t for t, d in rels.items() if d in ("out", "both")),
            in_types=frozenset(t for t, d in rels.items() if d in ("in", "both")),
            types=frozenset(rels),
            start=tuple(str(x) for x in region["start"]) if "start" in region else None,
            depth=int(region["depth"]) if "depth" in region else None,
            exclude_start=tuple(str(x) for x in exclude.get("start", [])),
            exclude_depth=int(exclude.get("depth", 0)),
            exclude_out=frozenset(t for t, d in ex.items() if d in ("out", "both")),
            exclude_in=frozenset(t for t, d in ex.items() if d in ("in", "both")),
            select="select" in region,
            props={str(k): tuple(str(p) for p in v) for k, v in dict(rule.get("properties", {})).items()},
        )


def walk_region(
    labels: Mapping[str, str], edges: Sequence[tuple[str, str, str]], walls: frozenset[str], rule: Rule
) -> tuple[dict[str, int | None], frozenset[str]]:
    """The rule's region over a graph given as node id to label and (type, from, to) edges: breadth first
    from the start nodes, along the scope's types in their directions (``in``: a link that ends on the
    node one stands on), onto nodes of its labels, never onto a node the exclude reaches (found first,
    the same way from its own start nodes, through any label) or a fenced one (``walls``), at most
    ``depth`` steps. Member id to its fewest steps; and the excluded set."""
    out_adj: dict[str, list[tuple[str, str]]] = {}
    in_adj: dict[str, list[tuple[str, str]]] = {}
    for t, a, b in edges:
        out_adj.setdefault(a, []).append((t, b))
        in_adj.setdefault(b, []).append((t, a))

    def bfs(
        starts: Sequence[str],
        depth: int,
        outs: frozenset[str],
        ins: frozenset[str],
        admit: Callable[[str], bool],
    ) -> dict[str, int]:
        seen = dict.fromkeys(starts, 0)
        queue = deque(starts)
        while queue:
            x = queue.popleft()
            if seen[x] >= depth:
                continue
            steps = [y for t, y in out_adj.get(x, ()) if t in outs] + [
                y for t, y in in_adj.get(x, ()) if t in ins
            ]
            for y in steps:
                if y not in seen and admit(y):
                    seen[y] = seen[x] + 1
                    queue.append(y)
        return seen

    missing = [s for s in (*rule.exclude_start, *(rule.start or ())) if s not in labels]
    if missing:
        raise FenceError(f"the rule's start node {missing[0]} is not in the shared store")
    excluded = (
        frozenset(
            bfs(rule.exclude_start, rule.exclude_depth, rule.exclude_out, rule.exclude_in, lambda _y: True)
        )
        if rule.exclude_start
        else frozenset()
    )
    if rule.start is None:
        return {n: None for n, label in labels.items() if label in rule.labels and n not in walls}, excluded
    if any(s in excluded for s in rule.start):
        raise FenceError("a start node is inside what the rule excludes")
    assert rule.depth is not None
    starts = [s for s in rule.start if s not in walls and labels[s] in rule.labels]
    reached = bfs(
        starts,
        rule.depth,
        rule.out_types,
        rule.in_types,
        lambda y: labels[y] in rule.labels and y not in excluded and y not in walls,
    )
    return dict(reached), excluded


def _diff(name_a: str, a: Iterable[str], name_b: str, b: Iterable[str]) -> str | None:
    sa, sb = set(a), set(b)
    if sa == sb:
        return None
    return (
        f"{name_a} has {len(sa - sb)} that {name_b} lacks ({_listed(sa - sb)}); "
        f"{name_b} has {len(sb - sa)} that {name_a} lacks ({_listed(sb - sa)})"
    )


def check_region(ctx: Context, check: Check) -> None:
    from .. import region as engine

    rule = Rule.of(ctx.rule)
    if rule.select:
        check.fail("the scope's region is a [region.select], which this walk does not compute")
        return
    s, g = ctx.shared, ctx.exported
    sid = s.ids()
    labels = {node_id: s.nodes[i].labels[0] for i, node_id in sid.items()}
    edges = [(r.type, sid[r.start], sid[r.end]) for r in s.rels.values() if r.start in sid and r.end in sid]
    fences = set(s.system("EwFence"))
    walls = frozenset(sid[r.end] for r in s.rels.values() if r.start in fences and r.end in sid)
    walked, excluded = walk_region(labels, edges, walls, rule)

    from ..store import Store

    with Store.open(ctx.store, read_only=True) as st:
        stored, stored_ids = engine.open_region(st, ctx.scope)
        stored_depths = engine.members(st, stored.id)
    gid = g.ids()
    exported = set(gid.values())
    sees = {}
    for r in g.rels.values():
        if r.type == SEES and r.end in gid:
            sees[gid[r.end]] = r.props.get("depth")
    for problem in (
        _diff("the export", exported, "the independent walk", walked),
        _diff("the independent walk", walked, "the stored region", stored_ids),
    ):
        if problem:
            check.fail(problem)
    moved = sorted(n for n, d in walked.items() if stored_depths.get(n) != d or (n in sees and sees[n] != d))
    if moved:
        check.fail(
            f"{len(moved)} members' depths differ between the walk, the stored region and the export: "
            f"{_listed(moved)}"
        )
    digest = hashlib.sha256("\n".join(sorted(walked)).encode()).hexdigest()
    manifest_rec: dict[str, Any] = {}
    if ctx.manifest is not None:
        rec = dict(ctx.manifest.get("regions", {}).get(ctx.scope_id, {}))
        manifest_rec = {k: rec.get(k) for k in ("region", "members", "members_digest")}
        if rec.get("members") != len(walked) or rec.get("members_digest") != digest:
            check.fail(
                f"the world manifest records {rec.get('members')} members, digest "
                f"{rec.get('members_digest')}; the walk gives {len(walked)}, {digest}"
            )
        if rec.get("region") != stored.id:
            check.fail(f"the world manifest's region is {rec.get('region')}, the stored one {stored.id}")
    if stored.members_digest != digest:
        check.fail("the stored region's members digest is not the walk's")

    # Links: exactly the shared store's links of the scope's types between two members.
    want = Counter((t, a, b) for t, a, b in edges if t in rule.types and a in walked and b in walked)
    have: Counter[tuple[str, str, str]] = Counter()
    system_links: Counter[str] = Counter()
    region_nodes = set(g.system(REGION))
    for r in g.rels.values():
        if r.start in gid and r.end in gid:
            have[(r.type, gid[r.start], gid[r.end])] += 1
        elif r.start in region_nodes and r.end in gid and r.type in (SEES, STARTS_AT):
            system_links[r.type] += 1
        else:
            check.fail(
                f"a {r.type} link from {_name(g, r.start)} to {_name(g, r.end)} is neither a member link "
                "nor the region's own"
            )
    extra, lacking = have - want, want - have
    if extra:
        check.fail(
            f"{sum(extra.values())} links the shared store does not have between members of the scope's "
            f"types: {_listed(extra)}"
        )
    if lacking:
        check.fail(
            f"{sum(lacking.values())} links of the scope's types between members are missing: "
            f"{_listed(lacking)}"
        )
    starts_at = {gid[r.end] for r in g.rels.values() if r.type == STARTS_AT and r.end in gid}
    if rule.start is not None and starts_at != {x for x in rule.start if x in walked}:
        check.fail(f"STARTS_AT reaches {_listed(starts_at)}, the rule starts at {_listed(rule.start)}")

    # Nodes: members and the two system nodes, nothing else; each member's properties exactly the visible.
    others = [i for i, n in g.nodes.items() if i not in gid and n.labels not in ((REGION,), (META,))]
    if others:
        check.fail(
            f"{len(others)} nodes are neither members nor the region and meta nodes: "
            f"{_listed(_name(g, i) for i in others)}"
        )
    shared_by_id = {node_id: s.nodes[i] for i, node_id in sid.items()}
    props_compared = 0
    for i, node_id in gid.items():
        node = g.nodes[i]
        theirs = shared_by_id.get(node_id)
        if theirs is None:
            continue  # reported above, as a node the walk does not reach
        label = theirs.labels[0]
        if node.labels != theirs.labels:
            check.fail(f"{node_id} carries the labels {node.labels}, the shared store {theirs.labels}")
        visible = set(rule.props.get(label, tuple(ctx.schema.label(label).properties)))
        expect = {k: v for k, v in plain(theirs.props).items() if k == "_id" or k in visible}
        got = plain(node.props)
        props_compared += len(got)
        if got != expect:
            added = sorted(set(got) - set(expect))
            gone = sorted(set(expect) - set(got))
            changed = sorted(
                k
                for k in set(got) & set(expect)
                if got[k] != expect[k] or type(got[k]) is not type(expect[k])
            )
            check.fail(f"{node_id}: properties added {added}, missing {gone}, changed {changed}")
    check.numbers = {
        "walked_members": len(walked),
        "walked_by_label": dict(sorted(Counter(labels[n] for n in walked).items())),
        "excluded_by_the_rule": len(excluded),
        "fenced_items": len(walls),
        "shared_data_nodes": len(sid),
        "shared_links": len(edges),
        "stored_region": stored.id,
        "stored_members": len(stored_ids),
        "export_members": len(exported),
        "members_digest": digest,
        "manifest": manifest_rec or None,
        "member_links": sum(have.values()),
        "expected_member_links": sum(want.values()),
        "region_links": dict(sorted(system_links.items())),
        "member_property_values_compared": props_compared,
        "hidden_properties": {
            label: sorted(set(ctx.schema.label(label).properties) - set(vis))
            for label, vis in rule.props.items()
            if set(ctx.schema.label(label).properties) - set(vis)
        },
    }


def _name(g: Graph, i: int) -> str:
    node = g.nodes.get(i)
    if node is None:
        return f"#{i}"
    return node.id or f"({':'.join(node.labels)})"


# Through Relate's own MCP server --------------------------------------------------------------------------


@dataclass
class McpDump:
    calls: Counter[str] = field(default_factory=Counter)
    refused: dict[str, str] = field(default_factory=dict)
    answered: list[str] = field(default_factory=list)
    texts: list[tuple[str, Texts]] = field(default_factory=list)
    node_ids: list[str] = field(default_factory=list)
    nodes_by_label: Counter[str] = field(default_factory=Counter)
    links_by_type: Counter[str] = field(default_factory=Counter)
    vectors: int = 0
    chars: int = 0


def _mcp_vector(value: Any, dims: int) -> bool:
    if isinstance(value, Mapping) and str(value.get("kind", "")).lower() == "vector":
        return True
    return (
        isinstance(value, list)
        and len(value) == dims
        and all(isinstance(x, int | float) and not isinstance(x, bool) for x in value)
    )


def _strip_vectors(value: Any, dims: int, dump: McpDump) -> Any:
    if _mcp_vector(value, dims):
        dump.vectors += 1
        return None
    if isinstance(value, Mapping):
        return {k: _strip_vectors(v, dims, dump) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_vectors(v, dims, dump) for v in value]
    return value


def mcp_dump(export: Path, tools: Path, dims: int) -> tuple[McpDump, dict[str, str]]:
    """Every node and link the agent can page out of Relate's MCP server on ``export``, its schema, and
    every catalog statement and no-argument read procedure it answers."""
    from .arm_relate import RelateArm, locate

    binary = locate(tools)
    arm = RelateArm(export, binary)
    dump = McpDump()

    def call(name: str, args: dict[str, Any], what: str) -> Any:
        out = arm.call(name, args)
        dump.calls[name] += 1
        dump.chars += len(out.text)
        if out.is_error:
            dump.refused[what] = out.text[:200]
            return None
        dump.answered.append(what)
        try:
            payload = json.loads(out.text)
        except ValueError:
            t = Texts()
            t.walk(out.text)
            dump.texts.append((what, t))
            return None
        t = Texts()
        t.walk(_strip_vectors(payload, dims, dump))
        dump.texts.append((what, t))
        return payload

    def rows(statement: str, what: str) -> list[dict[str, Any]] | None:
        payload = call("read_cypher", {"statement": statement}, what)
        if not isinstance(payload, dict):
            return None
        return [dict(r) for r in payload.get("rows", [])]

    try:
        if sorted(t.name for t in arm.tools) != ["get_schema", "read_cypher"]:
            raise FenceError(f"Relate's server lists {sorted(t.name for t in arm.tools)}")
        call("get_schema", {}, "get_schema")
        call("get_schema", {"sample_size": -1}, "get_schema sample_size=-1")
        skip = 0
        while True:
            page = rows(
                "MATCH (n) RETURN id(n) AS i, labels(n) AS l, properties(n) AS p "
                f"ORDER BY i SKIP {skip} LIMIT {NODE_PAGE}",
                f"nodes {skip}",
            )
            if page is None:
                raise FenceError(f"read_cypher refused the node page at {skip}: {dump.refused}")
            for r in page:
                for label in r.get("l") or ["(none)"]:
                    dump.nodes_by_label[str(label)] += 1
                p = r.get("p") or {}
                if isinstance(p.get("_id"), str):
                    dump.node_ids.append(p["_id"])
            skip += len(page)
            if len(page) < NODE_PAGE:
                break
        skip = 0
        while True:
            page = rows(
                "MATCH (a)-[r]->(b) RETURN id(r) AS i, type(r) AS t, a._id AS a, b._id AS b, "
                f"properties(r) AS p ORDER BY i SKIP {skip} LIMIT {LINK_PAGE}",
                f"links {skip}",
            )
            if page is None:
                raise FenceError(f"read_cypher refused the link page at {skip}: {dump.refused}")
            for r in page:
                dump.links_by_type[str(r.get("t"))] += 1
            skip += len(page)
            if len(page) < LINK_PAGE:
                break
        counted = rows("MATCH (n) RETURN count(n) AS nodes", "count nodes") or [{}]
        linked = rows("MATCH ()-[r]->() RETURN count(r) AS links", "count links") or [{}]
        aggregates = {"nodes": counted[0].get("nodes"), "links": linked[0].get("links")}
        for show in SHOW:
            rows(f"SHOW {show}", f"SHOW {show}")
        procs = (
            rows(
                "SHOW PROCEDURES YIELD name, mode, signature RETURN name, mode, signature LIMIT 1000",
                "procedures",
            )
            or []
        )
        for proc in procs:
            name, mode, signature = (
                str(proc.get("name")),
                str(proc.get("mode")),
                str(proc.get("signature", "")),
            )
            args = signature.split("(", 1)[1].split(")", 1)[0].strip() if "(" in signature else ""
            if mode == "WRITE":
                dump.refused[f"CALL {name}()"] = "not called: a write procedure"
                continue
            if any(w in name.lower() for w in NOT_CALLED) or (args and "=" not in args.split(",")[0]):
                dump.refused[f"CALL {name}()"] = "not called: it takes arguments, or waits, flushes or plans"
                continue
            rows(f"CALL {name}()", f"CALL {name}()")
        for section in ("GRAPH COUNTS", "QUERIES", "TOKENS"):
            rows(f"CALL db.stats.retrieve('{section}')", f"CALL db.stats.retrieve('{section}')")
        write = rows("CREATE (n:EwProbe {x: 1}) RETURN n", "a write")
        if write is not None:
            raise FenceError("Relate's server accepted a write on the export")
    finally:
        arm.close()
    dump.answered.append(f"aggregates {aggregates}")
    return dump, {
        "version": binary.version,
        "sha256": binary.sha256,
        **{k: str(v) for k, v in aggregates.items()},
    }


def check_mcp(ctx: Context, check: Check, tools: Path) -> None:
    before = sha256_file(ctx.export)
    listing = sorted(os.listdir(ctx.export.parent))
    mtime = ctx.export.stat().st_mtime_ns
    dims = int(ctx.schema.store.embedding_dimensions)
    dump, server = mcp_dump(ctx.export, tools, dims)
    after = sha256_file(ctx.export)
    held = sorted({i for i in dump.node_ids if i in ctx.private.items})
    scan = scan_forms(dump.texts, ctx.private)
    direct_labels = Counter(label for n in ctx.exported.nodes.values() for label in n.labels or ("(none)",))
    direct_types = Counter(r.type for r in ctx.exported.rels.values())
    check.numbers = {
        "relate": {"version": server["version"], "sha256": server["sha256"]},
        "calls_by_tool": dict(sorted(dump.calls.items())),
        "statements_answered": len(dump.answered),
        "statements_refused_or_not_called": len(dump.refused),
        "refused_or_not_called": dict(sorted(dump.refused.items())),
        "nodes_paged": sum(dump.nodes_by_label.values()),
        "links_paged": sum(dump.links_by_type.values()),
        "aggregate_count_nodes": server["nodes"],
        "aggregate_count_links": server["links"],
        "vectors_seen_and_left_out_of_the_text": dump.vectors,
        "response_characters": dump.chars,
        "property_values_scanned": scan.values,
        "private_ids_returned": held,
        "form_hits": len(scan.hits),
        "export_sha256_before": before,
        "export_sha256_after": after,
    }
    if dump.nodes_by_label != direct_labels:
        check.fail(
            f"the server pages out {dict(dump.nodes_by_label)} nodes by label; "
            f"read directly: {dict(direct_labels)}"
        )
    if dump.links_by_type != direct_types:
        check.fail(
            f"the server pages out {dict(dump.links_by_type)} links by type; "
            f"read directly: {dict(direct_types)}"
        )
    if server["nodes"] != str(len(ctx.exported.nodes)) or server["links"] != str(len(ctx.exported.rels)):
        check.fail(
            f"count() says {server['nodes']} nodes and {server['links']} links; read directly "
            f"{len(ctx.exported.nodes)} and {len(ctx.exported.rels)}"
        )
    if held:
        check.fail(f"the server returned {len(held)} private nodes: {_listed(held)}")
    for hit in scan.hits[:SHOWN]:
        check.fail(f"{hit['where']} returned a {hit['kind']} form of {hit['item']}: {hit['form']!r}")
    if before != after or ctx.export.stat().st_mtime_ns != mtime:
        check.fail("the export changed while Relate's server had it open")
    if sorted(os.listdir(ctx.export.parent)) != listing:
        check.fail("the server left a file next to the export")
    if "a write" not in dump.refused:
        check.fail("the write probe was not refused")


# Raw bytes --------------------------------------------------------------------------------------------


def raw_hits(data: bytes, forms: Sequence[Form]) -> list[Form]:
    """The forms ``data`` holds, case-insensitive (``data`` lowered as the forms are)."""
    return [f for f in forms if f.text.encode() in data]


RAW_SAMPLE: Final = 200  # members' own strings looked for in the export's bytes, to measure the scan


def _member_strings(g: Graph, limit: int) -> list[str]:
    """Up to ``limit`` distinct strings of 12 characters or more from the members' properties, spread
    evenly over the members in ``_id`` order: text the export certainly holds."""
    members = sorted(
        (n for n in g.nodes.values() if n.id is not None and not n.system), key=lambda n: str(n.id)
    )
    out: list[str] = []
    step = max(1, len(members) // limit)
    for node in members[::step]:
        for key in sorted(node.props):
            value = node.props[key]
            if key != "_id" and isinstance(value, str) and len(value.strip()) >= 12:
                text = value.strip()[:200].lower()
                if text not in out:
                    out.append(text)
                break
        if len(out) >= limit:
            break
    return out


def check_raw(ctx: Context, check: Check) -> None:
    """The file's bytes, read as bytes: the file as written, each file of the bundle whole, and every
    Parquet page decompressed (``rl_bytes.readable``), so Relate's compression hides no string. Two
    controls measure the scan: the private forms in the shared store's bytes, read the same way, and the
    members' own strings in the export's bytes. A file it cannot read whole fails the check."""
    from .rl_bytes import RlBytesError, readable

    try:
        export, store = readable(ctx.export), readable(ctx.store)
    except (RlBytesError, OSError) as e:
        check.fail(f"the raw scan cannot read every byte, so it proves nothing: {e}")
        return
    data = export.data.lower()
    forms = ctx.private.forms
    on_export = raw_hits(data, forms)
    on_store = raw_hits(store.data.lower(), forms)
    found_items = {f.item for f in on_store}
    unfound = [f for f in forms if f not in on_store]
    lost = sorted(ctx.private.items - found_items)
    sample = _member_strings(ctx.exported, RAW_SAMPLE)
    seen = sum(1 for text in sample if text.encode() in data)
    check.numbers = {
        "export_bytes": export.file_bytes,
        "export_pages_decompressed": export.compressed_pages,
        "export_bytes_read": len(export.data),
        "control_pages_decompressed": store.compressed_pages,
        "control_bytes_read": len(store.data),
        "forms": len(forms),
        "export_hits": len(on_export),
        "control_store_bytes": store.file_bytes,
        "control_forms_found": len(on_store),
        "control_items_found": f"{len(found_items & ctx.private.items)} of {len(ctx.private.items)}",
        "control_items_without_a_found_form": lost,
        "control_forms_not_found": [{"item": f.item, "kind": f.kind, "form": f.text[:120]} for f in unfound],
        "export_member_strings_sampled": len(sample),
        "export_member_strings_found_in_clear": seen,
    }
    for f in on_export[:SHOWN]:
        check.fail(f"the export's bytes hold a {f.kind} form of {f.item}: {f.text[:120]!r}")
    if forms and not on_store:
        check.fail("the control finds no private form in the shared store's bytes: the scan proves nothing")
    if sample and not seen:
        check.fail(
            "none of the members' own strings is in the export's bytes in clear: the scan proves nothing"
        )
    check.notes.append(
        f"read with every compressed page decompressed ({export.compressed_pages} in the export, "
        f"{store.compressed_pages} in the shared store): the scan finds {len(on_store)} of {len(forms)} "
        f"private forms in the shared store and {seen} of {len(sample)} member strings in the export"
    )
    if lost:
        check.notes.append(
            f"no form of {len(lost)} private items is in the shared store's bytes, even decompressed "
            f"({_listed(lost)}): for them a zero here says nothing, and the graph checks carry the proof"
        )


# The leak sweep --------------------------------------------------------------------------------------------


def check_sweep(ctx: Context, check: Check, caps: Mapping[str, int | None]) -> None:
    from ..grants import Home
    from ..relate_world import leaks
    from . import embargo

    with tempfile.TemporaryDirectory(prefix="edgewise-fence-sweep-") as tmp:
        copy = Path(tmp) / ctx.export.name
        shutil.copyfile(ctx.export, copy)
        before = sha256_file(copy)
        if before != sha256_file(ctx.export):
            raise FenceError("the export's copy is not byte-identical")
        sw = leaks.sweep_grant(
            copy,
            ctx.scope_path,
            Home(Path(tmp) / "home"),
            max_words=caps.get("max_words"),
            max_seeds=caps.get("max_seeds"),
            max_pairs=caps.get("max_pairs"),
        )
        after = sha256_file(copy)
    record = sw.record()
    members = len(ctx.exported.ids())
    check.numbers = {
        "region": sw.region_id,
        "members": sw.members,
        "calls": record["calls"],
        "calls_by_tool": {tool: sw.calls.get(tool, 0) for tool in embargo.TOOLS},
        "items_returned": sw.items,
        "real_nodes_returned": len(sw.real_returned),
        "real_nodes_by_label": record["real_nodes_by_label"],
        "planted_forbidden": len(sw.forbidden),
        "leaks": len(sw.leaks),
        "leak_list": record["leaks"][:SHOWN],
        "unreached_seeds": len(sw.unreached),
        "caps": dict(caps),
        "copy_sha256_before": before,
        "copy_sha256_after": after,
        "seconds": round(sw.seconds, 1),
    }
    if sw.leaks:
        check.fail(f"{len(sw.leaks)} leaks: {_listed(f'{x.tool} {x.item} ({x.where})' for x in sw.leaks)}")
    if not sw.real_returned:
        check.fail("the sweep returned no node at all, so its zero shows nothing")
    if sw.members != members:
        check.fail(f"the sweep's grant opened {sw.members} members, the export holds {members}")
    if sw.forbidden != ctx.private.items:
        check.fail("the sweep forbade a different set of items than this check")
    if sw.unreached:
        check.fail(f"{len(sw.unreached)} seeds could not be returned again: the sweep is incomplete")
    if before != after:
        check.notes.append("the sweep changed its copy of the export (the export itself was not touched)")


def v2_canaries(
    ctx: Context, *, max_probes: int | None = None, max_seeds: int | None = None
) -> list[LifeCanary]:
    """World v2's private side as canaries for the lifecycle sweep: one per private item, and one for the
    private facts no node owns (code names and canary tokens, under ``Leadership``).

    Each canary forbids its item's id, as stored and in any case, and the item's kept text forms (the
    forms public text also holds were dropped by ``private_side``). Its probes are its key, its title
    and its facts. Its seeds are the export's members that a link of the shared store joins to the
    item, where a careless walk would step into it; each member is walked once. ``max_probes`` and
    ``max_seeds`` cap the totals, for a quick run."""
    from ..relate_world.leaks import LifeCanary

    items = ctx.private.items
    members = {n.id for n in ctx.exported.nodes.values() if n.id is not None and not n.system}
    ids = ctx.shared.ids()
    near: dict[str, set[str]] = {}
    for rel in ctx.shared.rels.values():
        a, b = ids.get(rel.start), ids.get(rel.end)
        for x, y in ((a, b), (b, a)):
            if x in items and y in members:
                near.setdefault(x, set()).add(y)
    by_item: dict[str, list[Form]] = {}
    for form in ctx.private.forms:
        by_item.setdefault(form.item, []).append(form)
    probes_left = max_probes if max_probes is not None else -1
    seeds_left = max_seeds if max_seeds is not None else -1
    walked: set[str] = set()
    out: list[LifeCanary] = []
    for item in sorted(set(by_item) | items):
        forms = by_item.get(item, [])
        asked = [f.text for f in forms if f.kind in ("title", "fact")]
        if item in items:
            asked.append(item.split(":", 1)[1].lower())
        probes = list(dict.fromkeys(asked))
        if probes_left >= 0:
            probes, probes_left = probes[:probes_left], max(0, probes_left - len(probes))
        seeds = sorted(near.get(item, set()) - walked)
        if seeds_left >= 0:
            seeds, seeds_left = seeds[:seeds_left], max(0, seeds_left - len(seeds))
        walked.update(seeds)
        out.append(
            LifeCanary(
                name=item,
                facts=(),
                seeds=tuple(seeds),
                probes=tuple(probes),
                forbidden_ids=(item,) if item in items else (),
                forbidden_text=tuple(dict.fromkeys(f.text for f in forms)),
            )
        )
    return out


def check_sweep_v2(ctx: Context, check: Check, caps: Mapping[str, int | None]) -> None:
    """The lifecycle sweep (``leaks.sweep_life``) on a copy of the export, with ``v2_canaries``. It
    fails on any leak, on a seed it never reached, and when it asked no hidden id directly or returned
    no member at all, since then its zero would show nothing. A hidden key that a probe asks for may
    come back only as the asker's own word, and only in an output that reads word for word as it does
    for two keys the shared store never had, in every line but the closest match lines
    (``leaks.sweep_life`` with ``world``); those lines are read apart: each item they name must be a
    region member, and they may hold no private key, title or text. Every other private key, title or
    text in any output is a leak."""
    from ..grants import Home
    from ..relate_world import leaks

    canaries = v2_canaries(ctx, max_probes=caps.get("max_words"), max_seeds=caps.get("max_seeds"))
    with tempfile.TemporaryDirectory(prefix="edgewise-fence-sweep-") as tmp:
        copy = Path(tmp) / ctx.export.name
        shutil.copyfile(ctx.export, copy)
        before = sha256_file(copy)
        if before != sha256_file(ctx.export):
            raise FenceError("the export's copy is not byte-identical")
        t = time.perf_counter()
        sw = leaks.sweep_life(
            copy,
            ctx.scope_path,
            Home(Path(tmp) / "home"),
            canaries,
            out=Path(tmp) / "out",
            world=ctx.shared.ids().values(),
        )
        seconds = time.perf_counter() - t
        after = sha256_file(copy)
    members = len({n.id for n in ctx.exported.nodes.values() if n.id is not None and not n.system})
    forbidden_ids = {i for c in canaries for i in c.forbidden_ids}
    check.numbers = {
        "region": sw.region_id,
        "members": sw.members,
        "canaries": len(canaries),
        "probes": sum(len(c.probes) for c in canaries),
        "forbidden_ids": len(forbidden_ids),
        "forbidden_texts": len({t for c in canaries for t in c.forbidden_text}),
        "seeds": len(sw.seeds),
        "seeds_reached": len(sw.seeds & sw.reached),
        "calls": sum(sw.calls.values()),
        "calls_by_tool": dict(sorted(sw.calls.items())),
        "refused_by_tool": dict(sorted(sw.refused.items())),
        "hidden_ids_refused_as_missing_ones": sw.uniform,
        "asked_hidden_keys_read_as_never_had_ones": sw.echoes,
        "scanned": dict(sorted(sw.scanned.items())),
        "leaks": len(sw.leaks),
        "leak_list": [f"{x.tool} {x.item} ({x.where}, {x.call})" for x in sw.leaks[:SHOWN]],
        "missed_seeds": sw.missed[:SHOWN],
        "caps": dict(caps),
        "copy_sha256_before": before,
        "copy_sha256_after": after,
        "seconds": round(seconds, 1),
    }
    if sw.leaks:
        check.fail(f"{len(sw.leaks)} leaks: {_listed(f'{x.tool} {x.item} ({x.where})' for x in sw.leaks)}")
    if sw.missed:
        check.fail(f"{len(sw.missed)} seeds were never reached: {_listed(sw.missed)}")
    if sw.members != members:
        check.fail(f"the sweep's grant opened {sw.members} members, the export holds {members}")
    if forbidden_ids != ctx.private.items:
        check.fail("the sweep forbade a different set of items than this check")
    if sw.uniform == 0:
        check.fail("no hidden id was asked for directly")
    if not sw.calls.get("find") or not sw.scanned.get("export nodes"):
        check.fail("the sweep made no find call or read no export node, so its zero shows nothing")
    if before != after:
        check.notes.append("the sweep changed its copy of the export (the export itself was not touched)")


# The run -------------------------------------------------------------------------------------------------


def _source_clean() -> bool | None:
    """Whether the Edgewise source this run imported is the commit's, unedited (None when git cannot
    say)."""
    from ..relate_world.build import ROOT

    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--", "src"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            cwd=ROOT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() == "" if out.returncode == 0 else None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class Result:
    checks: list[Check]
    context: dict[str, Any]
    private: Private
    provenance: dict[str, Any]

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def body(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "verdict": "pass" if self.ok else "fail",
            **self.context,
            "checks": {c.name: c.record() for c in self.checks},
            "private": {
                "world": self.private.world,
                "items": sorted(self.private.items),
                "groups": {g: sorted(m) for g, m in self.private.groups.items()},
                "source": self.private.source,
                "forms_used": [vars(f) for f in self.private.forms],
                "forms_dropped": self.private.dropped,
            },
            "provenance": self.provenance,
        }


def run(
    export: Path,
    store: Path,
    scope_path: Path,
    world: str,
    *,
    manifest: Path | None = None,
    tools: Path = Path(".bench-tools"),
    sweep: bool = True,
    mcp: bool = True,
    raw: bool = True,
    sweep_caps: Mapping[str, int | None] | None = None,
    log: Callable[[str], None] | None = None,
) -> Result:
    """Every check on ``export`` against ``store`` under ``scope_path``. Only reads both."""
    from ..scope import Scope, compile_scope
    from ..store import Store
    from .embargo import _git_commit

    say = log or (lambda _m: None)
    if world not in WORLDS:
        raise FenceError(f"unknown world {world!r}; expected one of {', '.join(WORLDS)}")
    for path in (export, store, scope_path):
        if not path.is_file():
            raise FenceError(f"{path}: no such file")
    t0 = time.perf_counter()
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    # The code that runs is the code imported now, so the commit is read now: a run of many minutes can
    # outlast the checkout's HEAD.
    commit, source_clean = _git_commit(), _source_clean()
    store_before, export_before = sha256_file(store), sha256_file(export)
    scope_text = scope_path.read_text(encoding="utf-8")
    rule = tomllib.loads(scope_text)
    with Store.open(store, read_only=True) as st:
        schema = st.schema
        scope = compile_scope(Scope.from_toml(scope_text), schema)
        store_id = st.meta.store_id
    say(f"reading {store} and {export}")
    shared, exported = read_graph(store), read_graph(export)
    say(f"the private side of {world} under {scope.id}")
    private = private_side(world, scope.id, shared)
    recorded = (
        json.loads(manifest.read_text(encoding="utf-8"))
        if manifest is not None and manifest.is_file()
        else None
    )
    ctx = Context(
        export, store, scope_path, world, scope_text, rule, scope, schema, shared, exported, private, recorded
    )

    checks: list[Check] = []

    def step(name: str, title: str, fn: Callable[[Check], None], skipped: str | None = None) -> None:
        check = Check(name, title)
        checks.append(check)
        if skipped:
            check.skipped = skipped
            say(f"{name}: skipped ({skipped})")
            return
        t = time.perf_counter()
        try:
            fn(check)
        except Exception as e:
            check.fail(f"the check could not run: {type(e).__name__}: {e}")
        check.seconds = time.perf_counter() - t
        say(f"{name}: {'pass' if check.ok else 'FAIL'} ({check.seconds:.1f} s)")

    step("ids", "No private node and no link with a private end", lambda c: check_ids(ctx, c))
    step("text", "No private text form in any value, key, label or type", lambda c: check_text(ctx, c))
    step("counts", "Every count copied or the region's own", lambda c: check_counts(ctx, c))
    step("vectors", "Every vector a copy of one over visible properties", lambda c: check_vectors(ctx, c))
    step(
        "region",
        "Exactly the region: an independent walk, its links and its properties",
        lambda c: check_region(ctx, c),
    )
    step(
        "mcp",
        "Through Relate 1.5.0's own MCP server, read only and safe",
        lambda c: check_mcp(ctx, c, tools),
        None if mcp else "--no-mcp",
    )
    step(
        "raw",
        "No form in the file's raw bytes; the shared store's bytes as the control",
        lambda c: check_raw(ctx, c),
        None if raw else "--no-raw",
    )
    step(
        "sweep",
        "The leak sweep of every Edgewise tool on a copy of the export",
        lambda c: (check_sweep if world == "relate-repo" else check_sweep_v2)(ctx, c, sweep_caps or {}),
        None if sweep else "--no-sweep",
    )

    store_after, export_after = sha256_file(store), sha256_file(export)
    if store_after != store_before or export_after != export_before:
        guard = Check("unchanged", "The shared store and the export are unchanged")
        guard.fail(f"store {store_before} -> {store_after}; export {export_before} -> {export_after}")
        checks.append(guard)
    from .._version import __version__

    provenance = {
        "commit": commit,
        "source_clean": source_clean,
        "edgewise_version": __version__,
        "python": platform.python_version(),
        "started_at": started,
        "seconds": round(time.perf_counter() - t0, 1),
        "store_sha256_before": store_before,
        "store_sha256_after": store_after,
        "export_sha256_before": export_before,
        "export_sha256_after": export_after,
        "scope_sha256": hashlib.sha256(scope_text.encode()).hexdigest(),
        "relate_tools": str(tools) if mcp else None,
    }
    context = {
        "export": str(export),
        "store": str(store),
        "scope": str(scope_path),
        "scope_id": scope.id,
        "region": scope.region_id,
        "world": world,
        "store_id": store_id,
        "manifest": str(manifest) if recorded is not None else None,
    }
    return Result(checks, context, private, provenance)


def _n(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else str(value)


def summary(result: Result) -> str:
    """The short plain report."""
    c = {x.name: x for x in result.checks}
    p = result.private
    ctx = result.context
    lines = [
        f"region-fence: {ctx['export']}",
        f"  region {ctx['region']} of {ctx['store']} (world {ctx['world']}, scope {ctx['scope_id']})",
        f"  private side: {len(p.items)} items ({', '.join(f'{g} {len(m)}' for g, m in p.groups.items())}), "
        f"{len(p.forms)} text forms, {len(p.dropped)} dropped as public",
    ]

    def line(name: str, text: Callable[[dict[str, Any]], str]) -> None:
        check = c.get(name)
        if check is None:
            return
        status = "skip" if check.skipped else ("pass" if check.ok else "FAIL")
        body = f"skipped: {check.skipped}" if check.skipped else text(check.numbers) if check.numbers else ""
        lines.append(f"{status:4}  {name:8} {body}")
        for problem in check.problems[:5]:
            lines.append(f"            {problem}")
        for note in check.notes[:3]:
            lines.append(f"            note: {note}")

    line(
        "ids",
        lambda n: (
            f"{_n(n['nodes'])} nodes ({len(n['nodes_by_label'])} labels), {_n(n['links'])} links: "
            f"{len(n['private_nodes_held'])} private nodes, {n['private_links_held']} private links"
            + "".join(f"; {g} {n[f'{g}_held']}" for g in p.groups)
        ),
    )
    line(
        "text",
        lambda n: (
            f"{_n(n['nodes_scanned'])} nodes, {_n(n['links_scanned'])} links, "
            f"{_n(n['property_values_scanned'])} values, {_n(n['characters_scanned'])} chars against "
            f"{n['forms_checked']} forms: {n['hits']} hits"
        ),
    )
    line(
        "counts",
        lambda n: (
            f"{n['member_numeric_values_compared']} member numbers equal the store's; region "
            f"counts {_n(n['members'])} members; readable counts: "
            + "; ".join(
                f"{r['what'].split(' (')[0]} = {r['value']} ({r['covers']})"
                for r in n["counts_an_agent_can_read"][1:4]
            )
        ),
    )
    line(
        "vectors",
        lambda n: (
            f"{_n(n['vectors'])} vectors, {_n(n['equal_value_for_value'])} equal to the store's, "
            "none over a hidden property"
            if n["vectors"] == n["equal_value_for_value"]
            else f"{n['vectors']} vectors"
        ),
    )
    line(
        "region",
        lambda n: (
            f"walk {_n(n['walked_members'])} = export {_n(n['export_members'])} = stored "
            f"{_n(n['stored_members'])}"
            + (f" = manifest {_n(n['manifest']['members'])}" if n.get("manifest") else "")
            + f"; links {_n(n['member_links'])} of {_n(n['expected_member_links'])}; "
            f"{_n(n['member_property_values_compared'])} property values equal; "
            f"excluded {n['excluded_by_the_rule']}"
        ),
    )
    line(
        "mcp",
        lambda n: (
            f"Relate {n['relate']['version']}: {_n(n['nodes_paged'])} nodes and "
            f"{_n(n['links_paged'])} links paged, {n['statements_answered']} statements answered, "
            f"{n['statements_refused_or_not_called']} refused or not called, "
            f"{_n(n['vectors_seen_and_left_out_of_the_text'])} vectors; "
            f"{len(n['private_ids_returned'])} private ids, {n['form_hits']} form hits; export unchanged "
            f"{n['export_sha256_before'] == n['export_sha256_after']}"
        ),
    )
    line(
        "raw",
        lambda n: (
            f"{_n(n['export_bytes'])} bytes, {n['export_pages_decompressed']} pages decompressed, "
            f"{n['forms']} forms: {n['export_hits']} hits; control "
            f"finds {n['control_forms_found']} forms ({n['control_items_found']} items) in the shared store "
            f"and {n['export_member_strings_found_in_clear']} of {n['export_member_strings_sampled']} member "
            "strings in the export"
        ),
    )
    line(
        "sweep",
        lambda n: (
            f"{_n(n['calls'])} calls {n['calls_by_tool']}, {_n(n['real_nodes_returned'])} real nodes "
            f"returned, {n['leaks']} leaks"
            if "real_nodes_returned" in n
            else f"{_n(n['calls'])} calls {n['calls_by_tool']}, {n['canaries']} canaries ({n['probes']} "
            f"probes, {n['seeds_reached']} of {n['seeds']} seeds reached), "
            f"{n['hidden_ids_refused_as_missing_ones']} walks and answers of the {n['forbidden_ids']} "
            "hidden ids refused word for word as a missing id is, "
            f"{_n(n['scanned'].get('receipts', 0))} receipts read, {n['leaks']} leaks"
        ),
    )
    if "unchanged" in c:
        line("unchanged", lambda n: "")
    lines.append(f"verdict: {'pass' if result.ok else 'FAIL'} ({result.provenance['seconds']} s)")
    return "\n".join(lines)


def write_json(result: Result, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(result.body(), indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
