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

Commits: Relate refuses any single commit whose write-ahead record passes 256 MB, and vectors make a
commit much bigger than their raw bytes (see ``COMMIT_BUDGET``). ``add_nodes``, ``add_copies`` and
``add_edges`` therefore close a transaction before it would pass an estimated budget, so a build of any
size writes through. A write that fits one commit is one transaction, all or nothing, exactly as before.
A write that needs several commits is all or nothing too, by a different road: it marks the store
incomplete first (a marker on the meta node, read by ``Store.open``), undoes what it wrote if
it fails (nodes) or leaves the marker and refuses further writes on this object (links), and clears the
marker when it finishes. ``Store.open`` refuses a store that carries the marker, so a store
half-written by a crash or a failed disk is never opened as if it were whole.

``Store.pieces`` is the same road for a caller that keeps its own all-or-nothing: commits of at most
a given number of changes, the store flushed after each (``Store.flush``), the open piece rolled back
on an error. ``region.write`` uses it for a region too big for one commit, which it writes on a node no
reader matches and makes the region in one last small transaction.

A Relate connection is thread-affine: use a ``Store`` only on the thread that opened it.
"""

from __future__ import annotations

import os
import shlex
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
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
# One commit may not pass 256 MB of write-ahead record (Relate, ADR-0650): the engine refuses it with a
# DataError, nothing is written, and the whole transaction is lost. Chunked writes keep every commit
# under COMMIT_BUDGET by an estimate, because the record is far bigger than the data. Measured on
# relate-db 1.5.0 by bisecting the largest commit that passes, on a fresh store each time:
#   * a vector costs about 38 bytes per dimension, about 9.6 times its 4 raw bytes per dimension, and the
#     cost does not depend on the text next to it (384 dimensions: 1 vector per row fits 17,000 rows,
#     3 vectors fit 5,900; 768 dimensions halve both; 64 dimensions fit more than 77,000);
#   * a node costs about 700 bytes of its own, plus about twice the length of its text (2,200 characters
#     of body cut 5,900 rows to 5,400);
#   * a link costs about 220 bytes, at a hub or not (1,100,000 links in one commit still pass).
# The constants below round those up, and the budget is a quarter of the cap, so an estimate that is
# three times too low still commits. A smaller budget makes the store smaller before compaction (20,000
# tickets with 3 vectors: 656 MB at 16 MB, 1,043 MB at 64 MB) and a little slower (13 s against 10 s);
# 64 and 128 MB measured the same speed. Raise the budget only with a new measurement.
COMMIT_CAP = 256 * 1024 * 1024
COMMIT_BUDGET = 64 * 1024 * 1024
VECTOR_COMMIT_FACTOR = 10  # commit bytes per raw vector byte (measured 9.6)
ROW_COMMIT_BYTES = 1024  # a node's own cost (measured 700)
TEXT_COMMIT_FACTOR = 2  # commit bytes per byte of a node's text (measured about 2)
LINK_COMMIT_BYTES = 256  # a link's cost (measured 220)
# Lifecycle data in the store (spec 2.2). The ``Ew`` prefix is reserved, so no scope can name either label.
# FACT_LABEL is ``lifecycle.facts.STORE_LABEL``, spelled out here so this module never imports the package.
FACT_LABEL = "EwFact"
FENCE_LABEL = "EwFence"
FENCES = "FENCES"
FACT_PROPS = ("seq", "source", "actor", "subject", "field", "op", "value", "at", "origin", "digest")
SHORTCUT_PREFIX = "~shortcut:"
MAX_FENCE_ID = 256
# No preview names: a name Relate later hides fails the open closed (ADR-0756), so a store never opts in.
STORE_CONFIG = "version: 1\n"
INCOMPLETE = "incomplete"  # the meta node's property while a multi-commit write is unfinished
# Relate refuses an open when the file is replaced while it is being opened (a sync swap is an atomic
# os.replace). The new file is whole, so the open is tried again; any other error is raised at once.
SWAPPED_WHILE_OPENING = "storage identity changed while opening"
OPEN_TRIES = 4
OPEN_PAUSE_S = 0.005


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


def _connect(p: Path, *, read_only: bool) -> relate.Connection:
    """Connect to the file at ``p``, trying again only when it was swapped for a new one mid-open."""
    for attempt in range(OPEN_TRIES):
        try:
            return relate.connect(str(p), read_only=read_only)
        except relate.Error as e:
            if SWAPPED_WHILE_OPENING not in str(e) or attempt == OPEN_TRIES - 1:
                raise StoreError(f"{p}: cannot open the store ({e})") from e
        time.sleep(OPEN_PAUSE_S * (attempt + 1))
    raise AssertionError("unreachable")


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


def _text_bytes(value: Any) -> int:
    if isinstance(value, str):
        return len(value) if value.isascii() else len(value.encode())
    return 8


def _row_cost(props: Mapping[str, Any]) -> int:
    """The estimated commit bytes of one node's properties (not its vectors)."""
    return ROW_COMMIT_BYTES + TEXT_COMMIT_FACTOR * sum(_text_bytes(v) for v in props.values())


def _vector_cost(dims: int) -> int:
    """The estimated commit bytes of one vector."""
    return 4 * dims * VECTOR_COMMIT_FACTOR


def _pieces(
    items: Iterable[Any], cost_of: Callable[[Any], int], rows: int = BATCH
) -> Iterator[tuple[list[Any], int]]:
    """Cut ``items`` in order into statements of at most ``rows`` items whose estimate stays under
    ``COMMIT_BUDGET`` (one item alone may pass it), each with its estimated cost."""
    piece: list[Any] = []
    total = 0
    for item in items:
        cost = cost_of(item)
        if piece and (len(piece) >= rows or total + cost > COMMIT_BUDGET):
            yield piece, total
            piece, total = [], 0
        piece.append(item)
        total += cost
    if piece:
        yield piece, total


class _Commits:
    """One write that may take several commits: ``reserve`` the estimated cost of each statement before
    running it, and the transaction closes first when the statement would pass ``COMMIT_BUDGET``.

    Inside ``with``, an error rolls back the open transaction; what earlier commits wrote stays, and
    ``rows`` and ``ids`` say how much (what was in the rolled-back transaction is not counted)."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._used = 0
        self._open_rows = 0
        self._open_ids: list[str] = []
        self.commits = 0
        self.rows = 0
        self.ids: list[str] = []

    def __enter__(self) -> _Commits:
        self._store._writable()
        self._store._conn.autocommit = False
        return self

    def reserve(self, cost: int, rows: int = 0, ids: Sequence[str] = ()) -> None:
        if self._used and self._used + cost > COMMIT_BUDGET:
            self.commit()
        self._used += cost
        self._open_rows += rows
        self._open_ids.extend(ids)

    def commit(self) -> None:
        if not self._used:
            return
        self._store._conn.commit()
        self._store.commit_count += 1
        self.commits += 1
        self.rows += self._open_rows
        self.ids.extend(self._open_ids)
        self._used, self._open_rows, self._open_ids = 0, 0, []

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        conn = self._store._conn
        try:
            if exc_type is None:
                self.commit()
            else:
                conn.rollback()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True


class Pieces:
    """The write ``Store.pieces`` opens: ``reserve`` the changes of each statement before running it, and
    the open commit closes first (``commit``, then ``Store.flush``) when the statement would pass
    ``limit``. A statement is never split, so one of more than ``limit`` changes is a commit of its own.
    ``commits`` counts the commits made; the store's ``commit_count`` counts them too."""

    def __init__(self, store: Store, limit: int) -> None:
        if limit < 1:
            raise ValueError(f"a commit in pieces holds at least one change, not {limit}")
        self.limit = limit
        self.commits = 0
        self._store = store
        self._open = False
        self._used = 0

    def reserve(self, changes: int) -> None:
        if self._open and self._used + changes > self.limit:
            self.commit()
        self._open = True
        self._used += changes

    def commit(self) -> None:
        """Commit the open piece, if there is one, and flush the store."""
        if not self._open:
            return
        self._store._conn.commit()
        self._store.commit_count += 1
        self.commits += 1
        self._open, self._used = False, 0
        self._store.flush()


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
        incomplete: str | None = None,
    ) -> None:
        self._conn = conn
        self._embedder = embedder
        # What an unfinished multi-commit write was doing, when the store was opened with
        # allow_incomplete; None for a whole store.
        self.incomplete = incomplete
        self.commit_count = 0  # commits made by this object's chunked writes
        self._broken: str | None = None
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
    def open(cls, path: str | Path, *, read_only: bool = True, allow_incomplete: bool = False) -> Store:
        """Open a store. One that an interrupted multi-commit write left incomplete is refused, unless
        ``allow_incomplete`` (to look at it: ``incomplete`` says what was being written)."""
        p = Path(path)
        if not p.is_file():
            raise StoreError(f"{p}: no such store")
        conn = _connect(p, read_only=read_only)
        try:
            rows = conn.execute(f"MATCH (m:{META_LABEL}) RETURN m {{.*}} AS m").fetchall()
            if len(rows) != 1:
                raise StoreError(
                    f"{p} is not an Edgewise store (it has no {META_LABEL} node). To use its graph, run: "
                    f"edgewise adopt {shlex.quote(str(p))} (add --dry-run to see what it writes first)"
                )
            raw: dict[str, Any] = dict(rows[0]["m"])
            incomplete = raw.pop(INCOMPLETE, None)
            if incomplete is not None and not allow_incomplete:
                raise StoreError(
                    f"{p} is incomplete: {incomplete} did not finish. Delete it and build it again"
                )
            schema = Schema.from_toml(str(raw.pop("schema_toml", "")))
            meta = StoreMeta(**{k: raw[k] for k in StoreMeta.__dataclass_fields__})
            if schema.digest != meta.schema_digest:
                raise StoreError(f"{p}: the stored schema does not match its digest")
        except (StoreError, SchemaError, KeyError, TypeError):
            conn.close()
            raise
        return cls(conn, p, schema, meta, read_only=read_only, incomplete=incomplete)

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

    def runs_on(self, conn: object) -> bool:
        """Whether ``conn`` is this store's own Relate connection, and not another database's (a region
        index is an in-memory Relate database of its own)."""
        return conn is self._conn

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
        if self._broken:
            raise StoreError(f"this store is incomplete and takes no more writes: {self._broken}")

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

    @contextmanager
    def pieces(self, limit: int) -> Iterator[Pieces]:
        """Run the statements inside in commits of at most ``limit`` changes each (``Pieces.reserve``
        before each statement), the store flushed after each. Leaving the block commits the last piece.
        An error rolls back the open piece before autocommit returns, as ``transaction`` does; what earlier
        pieces committed stays, so the caller writes where a reader cannot see a write that stops part
        way (``region.write`` writes a hidden draft)."""
        self._writable()
        pieces = Pieces(self, limit)
        self._conn.autocommit = False
        try:
            yield pieces
            pieces.commit()
        except BaseException:
            self._conn.rollback()
            raise
        finally:
            self._conn.autocommit = True

    def flush(self) -> None:
        """Fold what this connection committed into the store. It changes no data. Relate keeps each
        commit's link changes in an overlay that every later change at the same node reads, so links of
        one node cost more the more were made since the last flush: 1.19M links of one region node took
        61 s flushed after each 50,000-link commit, against about 270 s estimated without (measured to
        400k), and deleting them is worse."""
        self._conn.flush()

    def ensure_indexes(self) -> None:
        """Make each label's ``_id`` constraint and the schema's keyword and vector indexes, where missing
        (``edgewise adopt`` makes them on a store Edgewise did not create)."""
        self._writable()
        self._create_indexes()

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
        """Add nodes of one label. All or nothing: a bad row aborts the whole call.

        A label that fits one commit is one transaction. A bigger one is written in several commits, each
        under ``COMMIT_BUDGET``: nodes first (in id order), then their vectors. If it fails part way, what
        it wrote is deleted again and the store is as it was; if that cannot be done either, the store is
        marked incomplete and takes no more writes (see the module docstring)."""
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
        # Created in id order, so Relate's internal order (its tie-break) agrees with Edgewise's.
        by_id = sorted(zip(ids, coerced, strict=True), key=lambda pair: pair[0])
        vectors = sum(1 for r in coerced for p in vector_props if embed_text(spec, r, p))
        estimate = sum(_row_cost(r) for r in coerced) + vectors * _vector_cost(dims)

        def write(w: _Commits) -> None:
            self._create_node_rows(w, label, by_id)
            self._embed_node_rows(w, label, spec, coerced, ids, vector_props, dims)

        self._write_in_commits(
            f"add_nodes {label}",
            len(coerced),
            estimate,
            write,
            undo=self._undo_nodes(label, estimate, len(coerced)),
        )
        return len(coerced)

    def _create_node_rows(self, w: _Commits, label: str, by_id: Sequence[tuple[str, dict[str, Any]]]) -> None:
        for piece, cost in _pieces(by_id, lambda pair: _row_cost(pair[1])):
            w.reserve(cost, len(piece), [i for i, _ in piece])
            self.run(
                f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
                {"rows": [{"id": i, "props": r} for i, r in piece]},
            )

    def _embed_node_rows(
        self,
        w: _Commits,
        label: str,
        spec: LabelSpec,
        coerced: Sequence[dict[str, Any]],
        ids: Sequence[str],
        vector_props: Sequence[str | None],
        dims: int,
    ) -> None:
        assert self._embedder is not None  # add_nodes checks it first
        # Embedded in the order given, batch by batch as before, so a rebuild keeps every vector: the
        # model's output moves in the fourth decimal place when a batch holds other texts.
        for chunk_rows, chunk_ids in zip(_batches(coerced), _batches(ids), strict=True):
            for prop in vector_props:
                texts = [(i, embed_text(spec, r, prop)) for i, r in zip(chunk_ids, chunk_rows, strict=True)]
                texts = [(i, t) for i, t in texts if t]
                if not texts:
                    continue
                vectors = self._embedder.embed_passages([t for _, t in texts])
                rows = [{"id": i, "v": v} for (i, _), v in zip(texts, vectors, strict=True)]
                self._set_vectors(w, label, vector_property(prop), rows, dims)

    def _set_vectors(
        self, w: _Commits, label: str, name: str, rows: Sequence[dict[str, Any]], dims: int
    ) -> None:
        for piece, cost in _pieces(rows, lambda _r: _vector_cost(dims)):
            w.reserve(cost)
            self.run(
                f"UNWIND $rows AS r MATCH (n:{label} {{_id: r.id}}) "
                f"SET n.{name} = vector(r.v, {dims}, FLOAT32)",
                {"rows": piece},
            )

    def _undo_nodes(self, label: str, estimate: int, count: int) -> Callable[[Sequence[str]], None]:
        """A function that deletes the given nodes of ``label`` again, in commits of their own."""
        per_row = 2 * (estimate // max(count, 1) + 1)  # twice the average, since a delete is not measured

        def undo(ids: Sequence[str]) -> None:
            with _Commits(self) as w:
                for piece, cost in _pieces(ids, lambda _i: per_row):
                    w.reserve(cost)
                    self.run(f"MATCH (n:{label}) WHERE n._id IN $ids DETACH DELETE n", {"ids": list(piece)})

        return undo

    def _write_in_commits(
        self,
        what: str,
        total_rows: int,
        estimate: int,
        write: Callable[[_Commits], None],
        undo: Callable[[Sequence[str]], None] | None = None,
    ) -> None:
        """Run ``write`` with a ``_Commits`` window. One that fits ``COMMIT_BUDGET`` is a single
        transaction. A bigger one is marked in the store first and settled after a failure: ``undo`` gets
        the ids committed so far and, if it works, the store is as it was; if there is no ``undo`` or it
        fails too, the store stays marked incomplete and refuses further writes. The error is re-raised."""
        several = estimate > COMMIT_BUDGET
        if several:
            self._set_incomplete(what)
        w = _Commits(self)
        try:
            with w:
                write(w)
        except BaseException as err:
            if several:
                self._settle(what, total_rows, w, undo, err)
            if isinstance(err, relate.IntegrityError) and undo is not None:
                raise StoreError(
                    f"{what.split()[-1]}: a node with one of these keys is already in the store ({err})"
                ) from err
            raise
        if several:
            self._set_incomplete(None)

    def _settle(
        self,
        what: str,
        total_rows: int,
        w: _Commits,
        undo: Callable[[Sequence[str]], None] | None,
        err: BaseException,
    ) -> None:
        if not w.commits:  # nothing reached the store
            self._set_incomplete(None)
            return
        if undo is not None:
            try:
                undo(w.ids)
            except BaseException as undo_err:
                err = undo_err
            else:
                self._set_incomplete(None)
                return
        self._broken = (
            f"{what} wrote {w.rows} of {total_rows} rows in {w.commits} commits before it failed "
            f"({type(err).__name__}: {err}); delete the store and build it again"
        )
        raise StoreError(self._broken) from err

    def _set_incomplete(self, what: str | None) -> None:
        if what is None:
            self.run(f"MATCH (m:{META_LABEL}) REMOVE m.{INCOMPLETE}")
        else:
            self.run(f"MATCH (m:{META_LABEL}) SET m.{INCOMPLETE} = $what", {"what": what})

    def add_copies(
        self, label: str, rows: Iterable[tuple[Mapping[str, Any], Mapping[str, Sequence[float]]]]
    ) -> int:
        """Add nodes of one label with their vectors copied from another store, so nothing is embedded
        again and every score stays the same: each row is a node's properties and its vectors by
        property name (``_embedding``, ``_emb_<prop>``). Checked like ``add_nodes``, created in id order,
        all or nothing (in commits under ``COMMIT_BUDGET``, undone on failure, like ``add_nodes``)."""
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
        estimate = sum(_row_cost(made[i][0]) + len(made[i][1]) * _vector_cost(dims) for i in ids)

        def write(w: _Commits) -> None:
            self._create_node_rows(w, label, [(i, made[i][0]) for i in ids])
            for name in sorted(names):
                with_vector = [{"id": i, "v": list(made[i][1][name])} for i in ids if name in made[i][1]]
                self._set_vectors(w, label, name, with_vector, dims)

        self._write_in_commits(
            f"add_copies {label}", len(ids), estimate, write, undo=self._undo_nodes(label, estimate, len(ids))
        )
        return len(ids)

    def add_edges(self, rel: str, pairs: Iterable[tuple[str, str]]) -> int:
        """Add relationships of one type between existing nodes, by node id. All or nothing.

        One that fits one commit is a single transaction. A bigger one is checked first (every end must be
        in the store, so nothing is written for a bad pair) and then written in commits under
        ``COMMIT_BUDGET``. Links cannot be told apart from ones that were already there, so a failure that
        is not a bad pair (a full disk, a crash) cannot be undone: the store is left marked incomplete."""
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
        estimate = count * LINK_COMMIT_BYTES
        if estimate > COMMIT_BUDGET:
            ends = sorted({r[k] for rows in groups.values() for r in rows for k in "ab"})
            if self._first_missing(ends, BATCH * 16) is not None:
                raise StoreError(f"{rel}: an edge names a node that is not in the store")

        def write(w: _Commits) -> None:
            for (la, lb), rows in groups.items():
                for chunk, cost in _pieces(rows, lambda _r: LINK_COMMIT_BYTES):
                    w.reserve(cost, len(chunk))
                    made = self.run(
                        f"UNWIND $rows AS r MATCH (a:{la} {{_id: r.a}}) MATCH (b:{lb} {{_id: r.b}}) "
                        f"MERGE (a)-[:{rel}]->(b) RETURN count(*) AS c",
                        {"rows": list(chunk)},
                    )
                    if int(made[0]["c"]) != len(chunk):
                        raise StoreError(f"{rel}: an edge names a node that is not in the store")

        self._write_in_commits(f"add_edges {rel}", count, estimate, write)
        return count

    # Lifecycle facts and fences ---------------------------------------------------------------------

    def add_facts(self, rows: Iterable[Mapping[str, Any]]) -> int:
        """Add ``EwFact`` nodes, one per row (``Fact.store_props()``: seq, source, actor, subject, field, op,
        value, at, origin, digest). All or nothing, in (source, seq) order, chunked like ``add_nodes``.

        A row is refused when it is not a note or export fact whose digest matches what it says, when its
        subject is not shaped like a node id (a shortcut pattern's ``~shortcut:<name>`` apart), or when its
        (source, seq) is already in the store or appears twice. A subject or value that names a node the
        store does not hold is kept as written: a note may point at a document that was deleted, and one
        stale link must not fail the import. The index on ``subject`` is made the first time facts are
        written, so a store without facts is exactly the store it always was."""
        self._writable()
        from .lifecycle.facts import Fact, FactError  # only a store that carries facts needs the package

        made: list[dict[str, Any]] = []
        for row in rows:
            extra = set(row) - set(FACT_PROPS)
            if extra:
                raise StoreError(f"a fact has a property no fact has: {sorted(extra)[0]}")
            try:
                fact = Fact.from_store_props(row)
            except FactError as e:
                raise StoreError(str(e)) from e
            made.append(fact.store_props())
        if not made:
            return 0
        made.sort(key=lambda r: (r["source"], r["seq"]))
        keys = [(r["source"], r["seq"]) for r in made]
        if len(set(keys)) != len(keys):
            dup = next(k for k in keys if keys.count(k) > 1)
            raise StoreError(f"a {dup[0]} fact with seq {dup[1]} appears twice")
        self._check_ids(sorted({r["subject"] for r in made}), "a fact")
        self.run(f"CREATE INDEX ewfact_subject IF NOT EXISTS FOR (f:{FACT_LABEL}) ON (f.subject)")
        for source in sorted({k[0] for k in keys}):
            seqs = [seq for src, seq in keys if src == source]
            for chunk in _batches(seqs, BATCH * 4):
                clash = self.run(
                    f"MATCH (f:{FACT_LABEL}) WHERE f.source = $source AND f.seq IN $seqs "
                    "RETURN f.seq AS seq LIMIT 1",
                    {"source": source, "seqs": list(chunk)},
                )
                if clash:
                    raise StoreError(f"the store already holds a {source} fact with seq {clash[0]['seq']}")
        try:
            with self.transaction():
                for chunk in _batches(made):
                    self.run(f"UNWIND $rows AS r CREATE (f:{FACT_LABEL}) SET f = r", {"rows": list(chunk)})
        except relate.DataError as e:
            raise _over_the_cap(e, f"{len(made)} facts", "add_facts") from e
        return len(made)

    def add_fences(self, rows: Iterable[Mapping[str, Any]], *, replace: bool = False) -> int:
        """Add ``EwFence`` nodes: each row is ``{"id", "selector", "origin", "items"}``, one fence per private
        selector, with a ``FENCES`` link to each item it fences (node ids). An item the store does not hold is
        kept on the fence as written (``absent``) and fences nothing, since a note may name a deleted one.
        All or nothing. A fence whose id is in the store is an error, unless ``replace`` says the row
        stands in for it (``edgewise rules apply`` rewrites a fence when its selector's matches change)."""
        self._writable()
        made: dict[str, dict[str, Any]] = {}
        for row in rows:
            if set(row) != {"id", "selector", "origin", "items"}:
                raise StoreError("a fence has exactly an id, a selector, an origin and its items")
            fence_id = _plain_text(row["id"], "a fence's id", MAX_FENCE_ID)
            if fence_id in made:
                raise StoreError(f"the fence {fence_id!r} appears twice")
            items = row["items"]
            if isinstance(items, str) or not isinstance(items, Iterable):
                raise StoreError(f"the fence {fence_id!r} lists its items as a list of node ids")
            made[fence_id] = {
                "id": fence_id,
                "selector": _plain_text(row["selector"], "a fence's selector", 1024),
                "origin": _plain_text(row["origin"], "a fence's origin", 1024),
                "items": sorted({str(i) for i in items}),
            }
        if not made:
            return 0
        every = sorted({i for f in made.values() for i in f["items"]})
        self._check_ids(every, "a fence")
        held = self._present(every)
        self.run(
            f"CREATE CONSTRAINT {FENCE_LABEL}_id IF NOT EXISTS FOR (g:{FENCE_LABEL}) REQUIRE g.id IS UNIQUE"
        )
        present = {
            str(r["id"])
            for r in self.run(
                f"MATCH (g:{FENCE_LABEL}) WHERE g.id IN $ids RETURN g.id AS id", {"ids": sorted(made)}
            )
        }
        if present and not replace:
            raise StoreError(f"the fence {sorted(present)[0]!r} is already in the store")
        try:
            with self.transaction():
                if present:
                    self.run(
                        f"MATCH (g:{FENCE_LABEL}) WHERE g.id IN $ids DETACH DELETE g",
                        {"ids": sorted(present)},
                    )
                for fence in (made[i] for i in sorted(made)):
                    props: dict[str, Any] = {k: fence[k] for k in ("id", "selector", "origin")}
                    gone = [i for i in fence["items"] if i not in held]
                    if gone:  # named but not in the store: kept as written, fences nothing
                        props["absent"] = gone
                    self.run(f"CREATE (g:{FENCE_LABEL}) SET g = $props", {"props": props})
                    by_label: dict[str, list[str]] = {}
                    for item in (i for i in fence["items"] if i in held):
                        by_label.setdefault(str(self.schema.label_of(item)), []).append(item)
                    for label, ids in sorted(by_label.items()):
                        for chunk in _batches(ids):
                            self.run(
                                f"MATCH (g:{FENCE_LABEL} {{id: $fid}}) UNWIND $ids AS i "
                                f"MATCH (n:{label} {{_id: i}}) CREATE (g)-[:{FENCES}]->(n)",
                                {"fid": fence["id"], "ids": list(chunk)},
                            )
        except relate.DataError as e:
            links = sum(len(f["items"]) for f in made.values())
            raise _over_the_cap(e, f"{len(made)} fences with {links} links", "add_fences") from e
        return len(made)

    def remove_fence(self, fence_id: str) -> bool:
        """Remove one fence and its links; True when it was there."""
        self._writable()
        with self.transaction():
            gone = self.run(
                f"MATCH (g:{FENCE_LABEL} {{id: $id}}) DETACH DELETE g RETURN count(*) AS n", {"id": fence_id}
            )
        return bool(gone and int(gone[0]["n"]))

    def _check_ids(self, ids: Sequence[str], what: str) -> None:
        """Every id in ``ids`` is shaped like a node id of a label in the schema (a shortcut pattern's
        subject apart). Whether the store holds the node is not asked: a note may name one that is gone."""
        for node_id in ids:
            if node_id.startswith(SHORTCUT_PREFIX):
                continue
            if not isinstance(node_id, str) or self.schema.label_of(node_id) is None:
                raise StoreError(f"{what} names {node_id!r}, which is not a node id")

    def _present(self, ids: Sequence[str]) -> set[str]:
        """The ids of ``ids`` (node ids) that are nodes in the store."""
        by_label: dict[str, list[str]] = {}
        for node_id in ids:
            label = self.schema.label_of(node_id)
            if label is not None:
                by_label.setdefault(label, []).append(node_id)
        found: set[str] = set()
        for label, group in sorted(by_label.items()):
            for chunk in _batches(group, BATCH * 4):
                rows = self.run(
                    f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id", {"ids": list(chunk)}
                )
                found.update(str(r["id"]) for r in rows)
        return found

    def _first_missing(self, ids: Sequence[str], size: int = BATCH * 4) -> str | None:
        """The first of ``ids`` (node ids) that is not a node in the store, or None."""
        by_label: dict[str, list[str]] = {}
        for node_id in ids:
            label = self.schema.label_of(node_id)
            if label is None:
                return node_id
            by_label.setdefault(label, []).append(node_id)
        for label, group in sorted(by_label.items()):
            for chunk in _batches(group, size):
                have = {
                    str(r["id"])
                    for r in self.run(
                        f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id", {"ids": list(chunk)}
                    )
                }
                if len(have) != len(chunk):
                    return str(next(i for i in chunk if i not in have))
        return None

    def fact_rows(self) -> list[dict[str, Any]]:
        """Every ``EwFact`` node's properties, in (source, seq) order; none for a store with no facts."""
        rows = self.run(f"MATCH (f:{FACT_LABEL}) RETURN f {{.*}} AS p")
        out = [dict(r["p"]) for r in rows]
        out.sort(key=lambda r: (str(r["source"]), int(r["seq"])))
        return out

    def fence_rows(self) -> list[dict[str, Any]]:
        """Every ``EwFence`` as ``{"id", "selector", "origin", "items"}`` (items sorted, those the store did
        not hold at the time included), by id."""
        rows = self.run(
            f"MATCH (g:{FENCE_LABEL}) OPTIONAL MATCH (g)-[:{FENCES}]->(n) "
            "RETURN g.id AS id, g.selector AS selector, g.origin AS origin, g.absent AS absent, "
            "collect(n._id) AS items ORDER BY g.id"
        )
        return [
            {
                "id": r["id"],
                "selector": r["selector"],
                "origin": r["origin"],
                "items": sorted([*r["items"], *(r["absent"] or [])]),
            }
            for r in rows
        ]

    def has_facts(self) -> bool:
        return int(self.run(f"MATCH (f:{FACT_LABEL}) RETURN count(f) AS c")[0]["c"]) > 0

    def fenced_ids(self) -> frozenset[str]:
        """Every item some fence leaves out of every region: the nodes it links to, and the ids it names
        that the store did not hold when it was written (so a node imported later is fenced from the
        start; an id that is in no region subtracts nothing)."""
        rows = self.run(f"MATCH (:{FENCE_LABEL})-[:{FENCES}]->(n) RETURN DISTINCT n._id AS id")
        named = self.run(f"MATCH (g:{FENCE_LABEL}) WHERE g.absent IS NOT NULL RETURN g.absent AS ids")
        return frozenset(str(r["id"]) for r in rows) | frozenset(str(i) for r in named for i in r["ids"])


def _over_the_cap(err: relate.DataError, what: str, call: str) -> BaseException:
    """The error for a commit Relate refused for size, or ``err`` itself when it was something else."""
    if "per-commit WAL payload cap" not in str(err):
        return err
    return StoreError(
        f"{what} do not fit in one Relate commit (the cap is 256 MB), and {call} is all or nothing in one "
        f"transaction, so none were written: call it with fewer rows ({err})"
    )


def _plain_text(text: Any, what: str, limit: int) -> str:
    if not isinstance(text, str) or not text or len(text) > limit:
        raise StoreError(f"{what} is text of 1 to {limit} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise StoreError(f"{what} holds a control character")
    return text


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
