"""The Relate store: one ``.rl`` file holding the graph, its indexes and the schema it was built from.

Importers write through ``add_nodes`` and ``add_edges``. Agents never reach this module directly; the
walker reads through ``run`` with templates from ``query.py``.

Indexes, per label:
  * a uniqueness constraint on ``_id`` (``<Label>:<key>``)
  * one full-text index per ``search`` property (``ft_<Label>_<prop>``)
  * one vector index over all ``embed`` properties together (``vec_<Label>`` on ``_embedding``), and when
    a label embeds more than one property, one per property (``vec_<Label>_<prop>`` on ``_emb_<prop>``)

Indexes are per property so a scope that hides a property also hides it from ranking: keyword scores
and vector scores only ever come from properties the agent may see.

Every store carries a ``relate.yaml`` inside its ``.rl`` file (``STORE_CONFIG``, new in Relate 1.5.0)
that names no preview feature. Relate's main branch has since hidden the ``hybrid-search`` preview
(ADR-0756), and a hidden name in a store's own ``preview:`` list fails closed, so a store that turned
it on would not open in the next release. ``find`` fuses with one plain Cypher statement, which needs no
preview; ``RELATE_PREVIEW=hybrid-search`` at open still admits ``SEARCH ... COMBINE`` for the walker's
``combine`` path. Nodes of a label are created in id order, so Relate's internal node order agrees with
Edgewise's: Relate breaks score ties by internal id, Edgewise by id.

A Relate connection is thread-affine: use a ``Store`` only on the thread that opened it.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any

import relate

from ._version import __version__
from .embed import Embedder
from .schema import (
    META_LABEL,
    LabelSpec,
    Schema,
    SchemaError,
    fulltext_index,
    vector_index,
    vector_property,
)

BATCH = 256
# No preview names: a name Relate later hides fails the open closed (ADR-0756), so a store never opts in.
STORE_CONFIG = "version: 1\n"


def fulltext_index_ddl(label: str, prop: str, analyzer: str) -> str:
    """The statement that makes one full-text index. The store and the region index (``region_index.py``)
    both make theirs with it, so a keyword score means the same in each."""
    return (
        f"CREATE FULLTEXT INDEX {fulltext_index(label, prop)} IF NOT EXISTS "
        f"FOR (n:{label}) ON EACH [n.{prop}] "
        f"OPTIONS {{indexConfig: {{`fulltext.analyzer`: '{analyzer}'}}}}"
    )


def vector_index_ddl(label: str, source: str | None, dimensions: int) -> str:
    """The statement that makes one vector index (cosine), shared with the region index the same way."""
    return (
        f"CREATE VECTOR INDEX {vector_index(label, source)} IF NOT EXISTS "
        f"FOR (n:{label}) ON n.{vector_property(source)} "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {dimensions}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )


class StoreError(RuntimeError):
    """The store cannot be opened, or a write to it was refused."""


@dataclass(frozen=True)
class StoreMeta:
    store_id: str
    schema_name: str
    schema_digest: str
    embedding_model: str
    embedding_dimensions: int
    created_at: str
    edgewise_version: str


def embed_text(spec: LabelSpec, props: Mapping[str, Any], prop: str | None) -> str:
    """The text one vector is computed from: every embed property (prop None), or one of them."""
    names = spec.embed if prop is None else (prop,)
    return "\n\n".join(str(props[n]).strip() for n in names if props.get(n))


def _batches(items: Sequence[Any], size: int = BATCH) -> Iterator[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class Store:
    def __init__(
        self,
        conn: relate.Connection,
        path: Path,
        schema: Schema,
        meta: StoreMeta,
        *,
        read_only: bool,
        embedder: Embedder | None = None,
    ) -> None:
        self._conn = conn
        self._embedder = embedder
        self.path = path
        self.schema = schema
        self.meta = meta
        self.read_only = read_only

    # Opening -------------------------------------------------------------------------------------

    @classmethod
    def create(
        cls, path: str | Path, schema: Schema, embedder: Embedder, *, store_id: str | None = None
    ) -> Store:
        p = Path(path)
        if p.suffix != ".rl":
            raise StoreError(f"{p}: a store is a single .rl file")
        if p.exists():
            raise StoreError(f"{p} already exists; remove it first")
        if embedder.model_name != schema.store.embedding_model:
            raise StoreError(
                f"the schema expects the embedding model {schema.store.embedding_model}, "
                f"not {embedder.model_name}"
            )
        if embedder.dimensions != schema.store.embedding_dimensions:
            raise StoreError(
                f"the schema expects {schema.store.embedding_dimensions} dimensions, "
                f"not {embedder.dimensions}"
            )
        p.parent.mkdir(parents=True, exist_ok=True)
        meta = StoreMeta(
            store_id=store_id or uuid.uuid4().hex,
            schema_name=schema.store.name,
            schema_digest=schema.digest,
            embedding_model=embedder.model_name,
            embedding_dimensions=embedder.dimensions,
            created_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
            edgewise_version=__version__,
        )
        _new_bundle(p, {**meta.__dict__, "schema_toml": schema.source})
        conn = relate.connect(str(p))
        try:
            store = cls(conn, p, schema, meta, read_only=False, embedder=embedder)
            store._create_indexes()
        except Exception:
            conn.close()
            raise
        return store

    @classmethod
    def open(cls, path: str | Path, *, read_only: bool = True) -> Store:
        p = Path(path)
        if not p.is_file():
            raise StoreError(f"{p}: no such store")
        try:
            conn = relate.connect(str(p), read_only=read_only)
        except relate.Error as e:
            raise StoreError(f"{p}: cannot open the store ({e})") from e
        try:
            rows = conn.execute(f"MATCH (m:{META_LABEL}) RETURN m {{.*}} AS m").fetchall()
            if len(rows) != 1:
                raise StoreError(f"{p} is not an Edgewise store")
            raw: dict[str, Any] = dict(rows[0]["m"])
            schema = Schema.from_toml(str(raw.pop("schema_toml", "")))
            meta = StoreMeta(**{k: raw[k] for k in StoreMeta.__dataclass_fields__})
            if schema.digest != meta.schema_digest:
                raise StoreError(f"{p}: the stored schema does not match its digest")
        except (StoreError, SchemaError, KeyError, TypeError):
            conn.close()
            raise
        return cls(conn, p, schema, meta, read_only=read_only)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # Reading -------------------------------------------------------------------------------------

    def run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return [dict(row) for row in self._conn.execute(cypher, params or {})]

    def counts(self) -> dict[str, dict[str, int]]:
        nodes = {
            label: int(self.run(f"MATCH (n:{label}) RETURN count(n) AS c")[0]["c"])
            for label in self.schema.labels
        }
        edges = {
            rel: int(self.run(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c")[0]["c"])
            for rel in self.schema.relationships
        }
        return {"nodes": nodes, "edges": edges}

    def index_names(self) -> set[str]:
        return {str(r["name"]) for r in self.run("SHOW INDEXES YIELD name RETURN name")}

    def preview_features(self) -> frozenset[str]:
        """The Relate preview features this open admits: the store's relate.yaml, ``RELATE_PREVIEW`` and
        the typed opt-in together, as Relate itself reports them."""
        rows = self.run(
            "SHOW SETTINGS YIELD name, value WHERE name STARTS WITH 'relate.preview.' RETURN name, value"
        )
        prefix = len("relate.preview.")
        return frozenset(str(r["name"])[prefix:] for r in rows if str(r["value"]).lower() == "true")

    # Writing (importers only) ---------------------------------------------------------------------

    def _writable(self) -> None:
        if self.read_only:
            raise StoreError("this store is open read-only")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run the statements inside as one transaction: all of them, or none if one fails."""
        self._writable()
        self._conn.autocommit = False
        try:
            yield
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        finally:
            self._conn.autocommit = True

    def _create_indexes(self) -> None:
        analyzers = {
            str(r["name"])
            for r in self.run(
                "CALL db.index.fulltext.listAvailableAnalyzers() YIELD analyzer RETURN analyzer AS name"
            )
        }
        analyzer = self.schema.store.analyzer
        if analyzer not in analyzers:
            raise StoreError(f"Relate has no full-text analyzer named {analyzer!r}")
        dims = int(self.meta.embedding_dimensions)
        for label, spec in self.schema.labels.items():
            self.run(f"CREATE CONSTRAINT {label}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n._id IS UNIQUE")
            for prop in spec.search:
                self.run(fulltext_index_ddl(label, prop, analyzer))
            if spec.embed:
                sources: list[str | None] = [None]
                if len(spec.embed) > 1:
                    sources.extend(spec.embed)
                for source in sources:
                    self.run(vector_index_ddl(label, source, dims))

    def add_nodes(self, label: str, rows: Iterable[Mapping[str, Any]]) -> int:
        """Add nodes of one label. All or nothing: a bad row aborts the whole call."""
        self._writable()
        if self._embedder is None:
            raise StoreError("open the store with Store.create to write nodes")
        spec = self.schema.label(label)
        coerced = [self.schema.coerce_node(label, r) for r in rows]
        ids = [self.schema.node_id(label, r[spec.key]) for r in coerced]
        if len(set(ids)) != len(ids):
            dup = next(i for i in ids if ids.count(i) > 1)
            raise StoreError(f"{dup} appears twice")
        vector_props: list[str | None] = []
        if spec.embed:
            vector_props = [None, *spec.embed] if len(spec.embed) > 1 else [None]
        dims = int(self.meta.embedding_dimensions)
        try:
            with self.transaction():
                self._add_node_rows(label, spec, coerced, ids, vector_props, dims)
        except relate.IntegrityError as e:
            raise StoreError(f"{label}: a node with one of these keys is already in the store ({e})") from e
        return len(coerced)

    def _add_node_rows(
        self,
        label: str,
        spec: LabelSpec,
        coerced: Sequence[dict[str, Any]],
        ids: Sequence[str],
        vector_props: Sequence[str | None],
        dims: int,
    ) -> None:
        assert self._embedder is not None  # add_nodes checks it first
        # Created in id order, so Relate's internal order (its tie-break) agrees with Edgewise's.
        by_id = sorted(zip(ids, coerced, strict=True), key=lambda pair: pair[0])
        for chunk in _batches(by_id):
            self.run(
                f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
                {"rows": [{"id": i, "props": r} for i, r in chunk]},
            )
        # Embedded in the order given, batch by batch as before, so a rebuild keeps every vector: the
        # model's output moves in the fourth decimal place when a batch holds other texts.
        for chunk_rows, chunk_ids in zip(_batches(coerced), _batches(ids), strict=True):
            for prop in vector_props:
                texts = [(i, embed_text(spec, r, prop)) for i, r in zip(chunk_ids, chunk_rows, strict=True)]
                texts = [(i, t) for i, t in texts if t]
                if not texts:
                    continue
                vectors = self._embedder.embed_passages([t for _, t in texts])
                self.run(
                    f"UNWIND $rows AS r MATCH (n:{label} {{_id: r.id}}) "
                    f"SET n.{vector_property(prop)} = vector(r.v, {dims}, FLOAT32)",
                    {"rows": [{"id": i, "v": v} for (i, _), v in zip(texts, vectors, strict=True)]},
                )

    def add_copies(
        self, label: str, rows: Iterable[tuple[Mapping[str, Any], Mapping[str, Sequence[float]]]]
    ) -> int:
        """Add nodes of one label with their vectors copied from another store, so nothing is embedded
        again and every score stays the same: each row is a node's properties and its vectors by
        property name (``_embedding``, ``_emb_<prop>``). Checked like ``add_nodes``, created in id order,
        all or nothing."""
        self._writable()
        spec = self.schema.label(label)
        names = {vector_property(None), *(vector_property(p) for p in spec.embed)} if spec.embed else set()
        dims = int(self.meta.embedding_dimensions)
        made: dict[str, tuple[dict[str, Any], Mapping[str, Sequence[float]]]] = {}
        for props, vectors in rows:
            coerced = self.schema.coerce_node(label, props)
            node_id = self.schema.node_id(label, coerced[spec.key])
            if node_id in made:
                raise StoreError(f"{node_id} appears twice")
            for name, values in vectors.items():
                if name not in names:
                    raise StoreError(f"{label} has no vector {name!r}")
                if len(values) != dims:
                    raise StoreError(f"{node_id}: the vector {name} has {len(values)} dimensions, not {dims}")
            made[node_id] = (coerced, vectors)
        ids = sorted(made)  # Relate's internal order, its tie-break, then agrees with Edgewise's
        try:
            with self.transaction():
                for chunk in _batches(ids):
                    self.run(
                        f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
                        {"rows": [{"id": i, "props": made[i][0]} for i in chunk]},
                    )
                for name in sorted(names):
                    with_vector = [{"id": i, "v": list(made[i][1][name])} for i in ids if name in made[i][1]]
                    for chunk in _batches(with_vector):
                        self.run(
                            f"UNWIND $rows AS r MATCH (n:{label} {{_id: r.id}}) "
                            f"SET n.{name} = vector(r.v, {dims}, FLOAT32)",
                            {"rows": list(chunk)},
                        )
        except relate.IntegrityError as e:
            raise StoreError(f"{label}: a node with one of these keys is already in the store ({e})") from e
        return len(ids)

    def add_edges(self, rel: str, pairs: Iterable[tuple[str, str]]) -> int:
        """Add relationships of one type between existing nodes, by node id. All or nothing."""
        self._writable()
        groups: dict[tuple[str, str], list[dict[str, str]]] = {}
        count = 0
        for a, b in pairs:
            la, lb = self.schema.label_of(a), self.schema.label_of(b)
            if la is None or lb is None:
                raise StoreError(f"{rel}: {a if la is None else b} is not a node id")
            self.schema.check_edge(rel, la, lb)
            if a == b:
                raise StoreError(f"{rel}: {a} cannot point to itself")
            groups.setdefault((la, lb), []).append({"a": a, "b": b})
            count += 1
        with self.transaction():
            for (la, lb), rows in groups.items():
                for chunk in _batches(rows):
                    made = self.run(
                        f"UNWIND $rows AS r MATCH (a:{la} {{_id: r.a}}) MATCH (b:{lb} {{_id: r.b}}) "
                        f"MERGE (a)-[:{rel}]->(b) RETURN count(*) AS c",
                        {"rows": list(chunk)},
                    )
                    if int(made[0]["c"]) != len(chunk):
                        raise StoreError(f"{rel}: an edge names a node that is not in the store")
        return count


def _new_bundle(path: Path, meta: dict[str, Any]) -> None:
    """Create the ``.rl`` file with its meta node and ``STORE_CONFIG`` inside it.

    Relate imports a ``relate.yaml`` that sits beside a bundle at a writable open and renames it to
    ``relate.loaded.yaml``. The bundle is made in a private folder next to ``path``, with the config
    beside it, and then moved into place, so nothing is written next to ``path`` but the store itself.
    """
    staging = Path(tempfile.mkdtemp(prefix=f".{path.name}.", dir=path.parent))
    try:
        (staging / "relate.yaml").write_text(STORE_CONFIG)
        conn = relate.connect(str(staging / path.name))
        try:
            conn.execute(f"CREATE (m:{META_LABEL}) SET m = $meta", {"meta": meta})
        finally:
            conn.close()
        os.replace(staging / path.name, path)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
