"""``edgewise export --grant``: one grant's region as its own ``.rl`` file.

A physical least-privilege copy for a sandboxed or offline agent. The export holds the region's members
with their visible properties only, the vectors the scope may rank them by (copied, never recomputed),
the links of allowed types between two members, and the region itself. Nothing else: no hidden label,
no hidden property, no node outside the region, no link with an end outside it. Keyword statistics in the
export count region nodes only, which closes the statistics channel of spec section 9.

The export keeps the store's id and schema, so the grant the agent already holds opens it unchanged and
every answer reads as it does on the shared store (the schema names labels and properties, never their
values; indexes over hidden properties exist there and are empty). The members are the stored region, so
the export is exactly the region the engine computed, whatever rules made it: nothing a rule's exclude
reaches is in it, the exclude's own start nodes included.

It is an owner command and never an agent tool. See ``docs/specs/regions-and-protocol-v2.md`` section 8.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import region
from .grants import Grant, GrantError, Home, grant_status, verify_grant
from .query import REGION_LABEL, member
from .region import Region
from .schema import vector_property
from .scope import CompiledScope, compile_scope
from .store import Store, StoreError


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
    """The vector properties of ``label`` an export carries: those of the indexes the scope may rank by.
    The vector over all embed properties together only when every one of them is visible, and then the
    per-property ones as well; otherwise only the visible properties' own vectors."""
    sources = scope.vector_sources(label)
    if sources == (None,):
        embed = scope.schema.label(label).embed
        return (vector_property(None), *(vector_property(p) for p in embed if len(embed) > 1))
    return tuple(vector_property(p) for p in sources)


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
            built = _copy(src, scope, staging / target.name)
        _check(built, scope)
        os.replace(staging / target.name, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Exported(target, built.region, built.nodes, built.links, built.hidden)


def _copy(src: Store, scope: CompiledScope, path: Path) -> Exported:
    stored, ids = region.open_region(src, scope)  # refuses a missing, stale or damaged region
    depths = region.members(src, stored.id)
    rid = {"rid": stored.id}
    labels = [label for label in src.schema.labels if label in scope.labels]
    types = [rel for rel in src.schema.relationships if rel in scope.all_types]
    copier = _CopiedVectors(src.meta.embedding_model, int(src.meta.embedding_dimensions))
    nodes: dict[str, int] = {}
    links: dict[str, int] = {}
    with Store.create(path, src.schema, copier, store_id=src.meta.store_id) as dst:
        for label in labels:
            rows = _member_rows(src, scope, label, rid)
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
            ]
            if pairs:
                links[rel] = dst.add_edges(rel, pairs)
        if sum(nodes.values()) != len(ids):
            raise ExportError(f"The region {stored.id} changed while it was exported; run it again.")
        written = region.write(dst, scope, depths)
    hidden = {
        label: tuple(p for p in src.schema.label(label).properties if p not in scope.visible_props(label))
        for label in labels
    }
    return Exported(path, written, nodes, links, {k: v for k, v in hidden.items() if v})


def _member_rows(
    src: Store, scope: CompiledScope, label: str, rid: dict[str, str]
) -> list[tuple[dict[str, Any], dict[str, list[float]]]]:
    """Every member of ``label``: its visible properties, and the vectors the scope may rank it by."""
    props = scope.visible_props(label)
    vectors = vector_props(scope, label)
    rows = src.run(
        f"MATCH {member('n', label)} "
        f"RETURN n {{{', '.join(f'.{p}' for p in props)}}} AS props, "
        f"[{', '.join(f'n.{v}' for v in vectors)}] AS vectors ORDER BY n._id",
        rid,
    )
    out = []
    for row in rows:
        values = {k: v for k, v in dict(row["props"]).items() if v is not None}
        stored = zip(vectors, row["vectors"], strict=True)
        found = {name: list(vector.values) for name, vector in stored if vector is not None}
        out.append((values, found))
    return out


def _check(built: Exported, scope: CompiledScope) -> None:
    """Open the finished export as a walker would: its region must be intact and hold every node."""
    with Store.open(built.path, read_only=True) as st:
        _, ids = region.open_region(st, scope)
        counts = st.counts()
    if sum(counts["nodes"].values()) != len(ids) or counts["edges"] != {
        rel: built.links.get(rel, 0) for rel in st.schema.relationships
    }:
        raise ExportError("The export does not hold exactly its region; nothing was written.")
