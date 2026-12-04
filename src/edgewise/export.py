"""``edgewise export --grant``: one grant's region as its own ``.rl`` file.

A physical least-privilege copy for a sandboxed or offline agent. The export holds the region's members
with their visible properties only, the vectors the scope may rank them by (copied, never recomputed),
the links of allowed types between two members, and the region itself. Nothing else: no hidden label,
no hidden property, no node outside the region, no link with an end outside it. Keyword statistics in the
export count region nodes only, which closes the statistics channel of spec section 9.

Withdrawn notes never travel either. The members are the stored region less every note the sync has
withdrawn and not yet removed (``region.visible_members``, the same reading the walker and the UI make), so
an export made between a note's withdrawal and the sync's next swap does not carry it; a withdrawn list
that does not verify stops the export, and the message names no note.

The export keeps the store's id, so the grant the agent already holds opens it unchanged and every
answer reads as it does on the shared store. It keeps neither the store's name nor its schema text, which
may say what the grant withholds ("eight projects, one of them private"): its schema (``export_schema``)
is what the scope shows of the store's, under a neutral name. The members are the stored region, so the
export is exactly the region the engine computed, whatever rules made it: nothing a rule's exclude
reaches is in it, the exclude's own start nodes included, and the stored rule names those start nodes
only by count and digest (``region.sealed_rule``). ``edgewise region verify`` checks an export by that
digest, on the export's own data.

Fences never travel. The stored region already leaves out every item a fence keeps out of it
(``region.fences_for``; ``region.open_region`` refuses a region written before a fence), the export copies
no ``EwFence`` node and no ``WITHHOLDS`` link, and its region withholds nothing. An item the region's own
``[region.select] private`` line lifts is a member, and travels as one, as the walker serves it. Fences
are walls, so the stored region is already the walk around them, and the export, which lacks the fenced
items, walks it again. When it cannot (a fence or the sync took a start node, every shortest path to some
member ran through a note the sync has withdrawn, or the region is a ``[region.select]``), the rule is
sealed ``as held``: the export is checked as exactly the nodes it holds, and a fenced start is named only
by count and digest.

An export answers as the shared store does with the owner's lifecycle facts too (spec 2.2): when the
store or the home has any, the region's resolved view travels as ``EwFact`` nodes with ``source =
export`` (``lifecycle.resolve.export_facts``): facts about members only, a successor outside the region
as one that is not there, and a shortcut only when every name in its pattern is one the scope shows. The
rules text, the log, proposals and path memory never travel. A store and home with no facts give the
same export, byte for byte, as before.

It is an owner command and never an agent tool. See ``docs/specs/regions-and-protocol-v2.md`` sections 8
and 9.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import region
from .grants import Grant, GrantError, Home, grant_status, verify_grant
from .query import REGION_LABEL, member
from .region import Region, RegionError
from .schema import LabelSpec, Schema, vector_property
from .scope import CompiledScope, Scope, ScopeError, compile_scope
from .store import Store, StoreError
from .sync import SyncError

# The store name an export carries: it says what the file is and nothing of the store it came from.
EXPORT_STORE_NAME = "exported region"
# The label that stands for every label an export leaves out, at the end of a link type the scope names
# whose ends on one side it hides. It holds no node.
STAND_IN = "Elsewhere"


class ExportError(RuntimeError):
    """The region cannot be exported. The message says why and what to do."""


@dataclass(frozen=True)
class Exported:
    """What an export wrote: the file, its region, and how many nodes and links of each kind."""

    path: Path
    region: Region
    nodes: dict[str, int]
    links: dict[str, int]
    hidden: dict[str, tuple[str, ...]]  # per label, the properties left out
    facts: int = 0  # the EwFact nodes (source = export) that carry the region's lifecycle view


@dataclass(frozen=True)
class _CopiedVectors:
    """Stands in for the embedding model: an export copies vectors and never computes one."""

    model_name: str
    dimensions: int

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        raise StoreError("an export copies vectors; it computes none")

    def embed_query(self, text: str) -> list[float]:
        raise StoreError("an export copies vectors; it computes none")


def vector_props(scope: CompiledScope, label: str) -> tuple[str, ...]:
    """The vector properties of ``label`` an export copies from the shared store: those of the indexes
    the scope may rank by. The vector over all embed properties together only when every one of them is
    visible, and then the per-property ones as well; otherwise only the visible properties' own vectors."""
    sources = scope.vector_sources(label)
    if sources == (None,):
        embed = scope.schema.label(label).embed
        return (vector_property(None), *(vector_property(p) for p in embed if len(embed) > 1))
    return tuple(vector_property(p) for p in sources)


def _embed(scope: CompiledScope, label: str) -> tuple[str, ...]:
    """The embed list of ``label`` in the export's schema. The visible embed properties, so the export
    ranks by the vectors it copies (``vector_copies``). One exception: when two or more are visible and
    one or more are hidden, the scope ranks by each visible one's own vector, and only a list that is
    longer than the visible ones says so; there the hidden ones keep their names, with no value and no
    vector. No schema Edgewise ships has a label with more than two embed properties."""
    embed = scope.schema.label(label).embed
    visible = tuple(p for p in embed if p in scope.visible_props(label))
    return embed if 1 < len(visible) < len(embed) else visible


def vector_copies(scope: CompiledScope, label: str) -> tuple[tuple[str, str], ...]:
    """Each vector of ``label`` the export carries, as (its name in the export, its name in the shared
    store). A label that shows one of several embed properties ranks by that property's own vector; in
    the export it is the label's only embed property, so the same vector is stored as the label's."""
    copied = vector_props(scope, label)
    if len(copied) == 1 and len(_embed(scope, label)) == 1:
        return ((vector_property(None), copied[0]),)
    return tuple((name, name) for name in copied)


def export_schema(scope: CompiledScope) -> Schema:
    """The schema an export carries: what ``scope`` shows of the shared store's schema, and the names the
    scope itself needs to compile on the export, so the grant the agent holds opens it.

    * The scope's labels in schema order, each with its visible properties only, and only those in its
      embed (see ``_embed``), search and title lists.
    * A label an excluded start node has that the scope hides, by its name and key alone: the start's
      id names it.
    * Every link type the scope names, its exclude's too, with the ends among those labels. A side with
      none gets ``STAND_IN``, a label that holds no node.
    * A neutral store name; the embedding model, dimensions and analyzer as they are.
    """
    schema = scope.schema
    shown = [label for label in schema.labels if label in scope.labels]
    starts = scope.exclude.start if scope.exclude is not None else ()
    keyed = {schema.label_of(s) for s in starts} - set(shown) - {None}
    labels: dict[str, LabelSpec] = {}
    for label in schema.labels:
        spec = schema.label(label)
        if label in keyed:
            labels[label] = LabelSpec(key=spec.key, properties={spec.key: spec.properties[spec.key]})
            continue
        if label not in shown:
            continue
        visible = set(scope.visible_props(label))
        embed = _embed(scope, label)
        labels[label] = LabelSpec(
            key=spec.key,
            properties={p: t for p, t in spec.properties.items() if p in visible or p in embed},
            embed=embed,
            search=tuple(p for p in spec.search if p in visible),
            title=tuple(p for p in spec.title if p in visible),
        )
    named = scope.all_types | {t for t, _ in (scope.exclude.edges if scope.exclude is not None else ())}
    stand_in = STAND_IN
    while stand_in in schema.labels:  # never a label of the store's own
        stand_in += "_"

    def side(ends: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(e for e in ends if e in labels) or (stand_in,)

    ends = {
        rel: (side(rspec.from_), side(rspec.to))
        for rel, rspec in schema.relationships.items()
        if rel in named
    }
    return Schema.from_toml(_schema_toml(schema, labels, ends, stand_in))


def _schema_toml(
    schema: Schema,
    labels: dict[str, LabelSpec],
    ends: dict[str, tuple[tuple[str, ...], tuple[str, ...]]],
    stand_in: str,
) -> str:
    """The export's schema as the TOML file it is stored as, so it reads like any other schema."""

    def q(text: str) -> str:
        return json.dumps(text, ensure_ascii=False)  # a TOML basic string

    def names(items: Sequence[str]) -> str:
        return "[" + ", ".join(q(n) for n in items) + "]"

    store = schema.store
    lines = [
        "# The schema of an exported region (edgewise export): the labels, properties and link types its",
        "# scope shows.",
        "",
        "[store]",
        f"name = {q(EXPORT_STORE_NAME)}",
        f"embedding_model = {q(store.embedding_model)}",
        f"embedding_dimensions = {store.embedding_dimensions}",
        f"analyzer = {q(store.analyzer)}",
    ]
    used = any(stand_in in side for pair in ends.values() for side in pair)
    if used:
        labels = {**labels, stand_in: LabelSpec(key="key", properties={"key": "string"})}
    for label, spec in labels.items():
        lines += ["", f"[labels.{label}]"]
        if label == stand_in and used:
            lines.append("# Holds no node: it stands for the labels left out, at the ends of a link type.")
        props = ", ".join(f"{p} = {q(t)}" for p, t in spec.properties.items())
        lines += [f"key = {q(spec.key)}", f"properties = {{ {props} }}"]
        for group in ("embed", "search", "title"):
            if getattr(spec, group):
                lines.append(f"{group} = {names(getattr(spec, group))}")
    lines += ["", "[relationships]"]
    lines += [f"{rel} = {{ from = {names(a)}, to = {names(b)} }}" for rel, (a, b) in ends.items()]
    return "\n".join(lines) + "\n"


def export_region(store_path: str | Path, grant: Grant, home: Home, out: str | Path) -> Exported:
    """Write the region of ``grant`` on the store at ``store_path`` to the new store ``out``.

    The grant must verify (verify_grant: a forged or altered file is refused before any field of it is
    read), be active and for this store, and its region must be in the store and intact. The
    export is built next to ``out`` and moved into place when it is complete and checked, so a failure
    leaves nothing behind.
    """
    target = Path(out)
    if target.suffix != ".rl":
        raise ExportError(f"{target}: an export is a single .rl file")
    if target.exists():
        raise ExportError(f"{target} already exists; remove it first")
    try:
        verify_grant(home, grant)
    except GrantError as e:
        raise ExportError(str(e)) from e
    status = grant_status(home, grant)
    if status != "active":
        raise ExportError(f"The grant for {grant.agent} is {status}; issue a new one to export its region.")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
    try:
        with Store.open(store_path, read_only=True) as src:
            if grant.store_id != src.meta.store_id:
                raise ExportError("This grant is for a different store.")
            scope = compile_scope(grant.scope(), src.schema)
            if grant.region_id != scope.region_id:
                raise ExportError("The region in this grant file does not match its scope.")
            built = _copy(src, scope, grant.scope(), staging / target.name, home)
        _check(built, grant.scope())
        os.replace(staging / target.name, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Exported(target, built.region, built.nodes, built.links, built.hidden, built.facts)


def _copy(src: Store, scope: CompiledScope, rule: Scope, path: Path, home: Home) -> Exported:
    stored, _ = region.open_region(src, scope)  # refuses a missing, stale, damaged or fenced region
    try:
        depths = region.visible_members(src, home, stored)  # less the notes the sync withdrew
    except SyncError as e:
        raise ExportError(
            "The sync's list of withdrawn notes does not verify, so nothing can be exported until the sync "
            "writes it again."
        ) from e
    ids = frozenset(depths)
    carried = _life_facts(src, scope, stored, ids, home)
    rid = {"rid": stored.id}
    labels = [label for label in src.schema.labels if label in scope.labels]
    types = [rel for rel in src.schema.relationships if rel in scope.all_types]
    copier = _CopiedVectors(src.meta.embedding_model, int(src.meta.embedding_dimensions))
    nodes: dict[str, int] = {}
    links: dict[str, int] = {}
    with Store.create(path, export_schema(scope), copier, store_id=src.meta.store_id) as dst:
        for label in labels:
            rows = _member_rows(src, scope, label, rid, ids)
            if rows:
                nodes[label] = dst.add_copies(label, rows)
        for rel in types:
            pairs = [
                (str(r["a"]), str(r["b"]))
                for r in src.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}})-[:SEES]->(a)-[:{rel}]->(b) "
                    "WHERE (g)-[:SEES]->(b) RETURN a._id AS a, b._id AS b ORDER BY a, b",
                    rid,
                )
                if str(r["a"]) in ids and str(r["b"]) in ids  # both ends shown (a withdrawn note is not)
            ]
            if pairs:
                links[rel] = dst.add_edges(rel, pairs)
        if sum(nodes.values()) != len(ids):
            raise ExportError(f"The region {stored.id} changed while it was exported; run it again.")
        # Decided before the one write: a region node written and replaced would leave its old bytes in
        # the file's free pages.
        held = not _walks_again(dst, rule, depths)
        written = region.write(dst, scope, depths, sealed=True, held=held)
        facts = dst.add_facts(carried)
    hidden = {
        label: tuple(p for p in src.schema.label(label).properties if p not in scope.visible_props(label))
        for label in labels
    }
    return Exported(path, written, nodes, links, {k: v for k, v in hidden.items() if v}, facts)


def _walks_again(dst: Store, rule: Scope, depths: dict[str, int | None]) -> bool:
    """Whether the region's rule, walked on the export's own data, gives exactly its members at their
    depths, as ``region.drift`` will check it. A fence that cut a path does not stop it: the region was
    walked around every fenced item, and the export lacks them all. Not when the walk needs what the
    export leaves out (a start node a fence or the sync took, or a withdrawn note that every shortest path
    to some member ran through), nor for a ``[region.select]`` (whose lines read the home): those exports
    are sealed ``as held``. The exclude is dropped, as ``drift`` drops a sealed one: none of what it
    reaches is in the export."""
    try:
        scope = compile_scope(rule, dst.schema)
        if scope.select is not None:
            return False
        return region.compute(dst, replace(scope, exclude=None)) == depths
    except (RegionError, ScopeError):
        return False


def _life_facts(
    src: Store, scope: CompiledScope, stored: Region, ids: frozenset[str], home: Home
) -> list[dict[str, Any]]:
    """The ``EwFact`` rows the export carries: the region's resolved view (``export_facts``), or none
    when neither the store nor the home holds a lifecycle fact. A log or stored fact that does not verify
    stops the export: it fails closed, and the message names no item."""
    from .lifecycle.facts import SHORTCUT_PREFIX
    from .lifecycle.log import LifecycleError
    from .lifecycle.resolve import RegionContext, export_facts, home_has_facts, store_has_facts

    if not store_has_facts(src) and not home_has_facts(home, src.meta.store_id):
        return []
    context = RegionContext(src, scope, stored, ids)
    try:
        facts = export_facts(context, home, keep_shortcut=_shows_pattern(scope))
    except LifecycleError as e:
        raise ExportError(
            "The lifecycle facts for this store do not verify, so the region's view cannot travel. "
            "Run: edgewise lifecycle verify"
        ) from e
    stray = sum(1 for f in facts if f.subject not in ids and not f.subject.startswith(SHORTCUT_PREFIX))
    if stray:
        raise ExportError(f"{stray} lifecycle facts are about items outside the region; nothing was written.")
    return [f.store_props() for f in facts]


# A name in a shortcut pattern: a label (``Person``) or a link type (``MEMBER_OF``).
_PATTERN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _shows_pattern(scope: CompiledScope) -> Callable[[str], bool]:
    """Whether a shortcut pattern may travel: every label and link type it names is one the scope
    shows. A pattern through a label or link the scope hides never reaches the export."""
    shown = frozenset(scope.labels) | frozenset(scope.all_types)

    def keep(pattern: str) -> bool:
        names = _PATTERN_NAME.findall(pattern)
        return bool(names) and all(n in shown for n in names)

    return keep


def _member_rows(
    src: Store, scope: CompiledScope, label: str, rid: dict[str, str], shown: frozenset[str]
) -> list[tuple[dict[str, Any], dict[str, list[float]]]]:
    """Every member of ``label`` among ``shown`` (the region's ``region.visible_members``): its visible
    properties, and the vectors the scope may rank it by, under their names in the export."""
    props = scope.visible_props(label)
    copies = vector_copies(scope, label)
    rows = src.run(
        f"MATCH {member('n', label)} "
        f"RETURN n._id AS id, n {{{', '.join(f'.{p}' for p in props)}}} AS props, "
        f"[{', '.join(f'n.{source}' for _, source in copies)}] AS vectors ORDER BY n._id",
        rid,
    )
    out = []
    for row in rows:
        if str(row["id"]) not in shown:
            continue
        values = {k: v for k, v in dict(row["props"]).items() if v is not None}
        stored = zip(copies, row["vectors"], strict=True)
        found = {name: list(vector.values) for (name, _), vector in stored if vector is not None}
        out.append((values, found))
    return out


def _check(built: Exported, rule: Scope) -> None:
    """Open the finished export as a walker would, with the grant's own scope compiled on the export's
    schema: its region must be intact, hold every node, and be what the rule gives on the export's data
    (``region.drift``, which reads the sealed rule by its digest), and carry exactly the facts written."""
    try:
        with Store.open(built.path, read_only=True) as st:
            scope = compile_scope(rule, st.schema)
            _, ids = region.open_region(st, scope)
            drifted = not region.drift(st, scope).none
            counts = st.counts()
            facts = len(st.fact_rows()) if st.has_facts() else 0
    except (ScopeError, RegionError) as e:
        raise ExportError(f"The export does not open under its own grant ({e}); nothing was written.") from e
    if (
        drifted
        or facts != built.facts
        or sum(counts["nodes"].values()) != len(ids)
        or counts["edges"] != {rel: built.links.get(rel, 0) for rel in st.schema.relationships}
    ):
        raise ExportError("The export does not hold exactly its region; nothing was written.")
