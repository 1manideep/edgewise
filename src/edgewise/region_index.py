"""The region index: what ``find`` searches, built from the region's members alone.

A search score depends on more than the node it scores. Relate ranks keyword matches by BM25, whose
statistics cover the whole index: how many documents it holds, how many contain each word, and how long
they run on average. A search on the store, even one joined to the region before its window, so scores
members with counts that include every hidden node of the label, and rewriting only hidden text reorders
what an agent gets back (``tests/test_region_rank.py`` has the run). ``COMBINE`` adds a second channel:
each source takes its top k over the whole label before an outer join can filter (spec section 14).
Neither can be closed by one statement on the store, because the statistics belong to the index.

So the walker never searches the store. The first time it searches a label, it copies that label's
members into an in-memory Relate database, through the region join (``query.region_rows``) and the
second check, keeping only what the scope lets a search read: the visible ``search`` properties and the
vectors ``CompiledScope.vector_sources`` allows. It creates them in id order, so Relate's tie-break
(internal id) is Edgewise's (id), and indexes them with the store's own definitions
(``store.fulltext_index_ddl``, ``store.vector_index_ddl``), so where a region holds a label whole every
score is the store's to the last digit. Every search statement then runs here.

What ``find`` returns is then a function of the region's data and the query alone: which ids, their
order, their scores and where the list is cut. On world v2's crew region (3,708 members, 384
dimensions) all six labels copy in about 0.3 s and 25 MB, once per walker, and a search there is faster
than on the store, which holds every node.

A Relate connection is thread-affine, like the store's: the walker builds and reads the region index on
its own thread.

Lifecycle (spec 7.4, item 2). With no lifecycle the index holds every member, as above. Under a region's
``LifeView`` the walker builds it with a ``Mask``, and then it holds:

* every member the view keeps (live, and in the lens if one is active), as itself;
* every outdated member that has a live successor in the region, as a **pointer**: it is indexed by its own
  text, so a search for the old words still finds it, and the walker swaps each pointer hit for its
  successor (``pointer``), which keeps the better of the two ranks, once;
* nothing else. An outdated member with no successor is not indexed at all, so 10,000 items one rules line
  outdated cost a search nothing, and a member outside the lens is not there to be counted or ranked.

Every row still comes through both checks, so a pointer can only ever be a member, and its successor is a
member by construction (the view resolves chains inside the region only). History mode (``history=True``)
searches a second index whose mask keeps every member in the lens: the outdated half of the mask lifted,
never the region.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import relate

from .query import QueryError
from .schema import IDENT
from .scope import CompiledScope
from .store import BATCH, fulltext_index_ddl, vector_index_ddl

HYBRID_SEARCH = "hybrid-search"  # the preview that admits SEARCH ... COMBINE

Rows = Callable[[str], Iterable[Mapping[str, Any]]]


@dataclass(frozen=True)
class Mask:
    """Which members an index holds under a lifecycle view (see the module).

    ``keep(id)`` is true for a member indexed as itself. ``pointers`` maps an outdated member to the live
    member that replaces it; such a member is indexed too, and a hit on it stands for its successor. A
    member neither kept nor a pointer is left out. The walker builds two: the live mask (``keep`` is the
    view's ``keeps``, ``pointers`` its successors) and the history mask (``keep`` is the view's
    ``in_lens``, no pointers)."""

    keep: Callable[[str], bool]
    pointers: Mapping[str, str] = field(default_factory=dict)

    def admits(self, node_id: str) -> bool:
        return node_id in self.pointers or self.keep(node_id)


class RegionIndex:
    """The search indexes of one region, in memory, each label built on its first search.

    ``rows(label)`` gives what the index may hold of one label: one ``{"id", "props"}`` per member,
    through both checks (the walker passes ``query.region_rows`` and its own ``_admit``). With
    ``preview``, the database admits the hybrid-search preview, for ``COMBINE``. With ``mask`` (a region
    under lifecycle), only what the mask admits is indexed; without one, every row, as before lifecycle.
    """

    def __init__(
        self,
        scope: CompiledScope,
        rows: Rows,
        *,
        analyzer: str,
        dimensions: int,
        preview: bool,
        mask: Mask | None = None,
    ) -> None:
        self._scope = scope
        self._rows = rows
        self._analyzer = analyzer
        self._dimensions = dimensions
        self._preview = preview
        self._mask = mask
        self._db: relate.Connection | None = None
        self._built: list[str] = []

    @property
    def labels(self) -> tuple[str, ...]:
        """The labels built so far, in the order they were built."""
        return tuple(self._built)

    @property
    def masked(self) -> bool:
        """True when this index was built under a lifecycle mask."""
        return self._mask is not None

    def pointer(self, node_id: str) -> str | None:
        """The live successor a hit on ``node_id`` stands for, or None when the hit stands for itself."""
        return None if self._mask is None else self._mask.pointers.get(node_id)

    def run(self, labels: Iterable[str], cypher: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Run one search statement that reads ``labels``, building each one first if it is not yet."""
        db = self._connect()
        for label in sorted(set(labels)):
            if label not in self._built:
                self._build(db, label)
        return [dict(row) for row in db.execute(cypher, dict(params))]

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def _connect(self) -> relate.Connection:
        if self._db is None:
            self._db = relate.connect(":memory:", preview=HYBRID_SEARCH if self._preview else None)
        return self._db

    def _build(self, db: relate.Connection, label: str) -> None:
        if label not in self._scope.labels or not IDENT.fullmatch(label):
            raise QueryError(f"label {label!r} is not allowed here")
        rows = self._rows(label)
        if self._mask is not None:
            mask = self._mask
            rows = [row for row in rows if mask.admits(str(row["id"]))]
        members = sorted(((str(row["id"]), dict(row["props"])) for row in rows), key=_first)
        for start in range(0, len(members), BATCH):
            chunk = members[start : start + BATCH]
            db.execute(
                f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
                {
                    "rows": [
                        {"id": node_id, "props": {k: v for k, v in props.items() if v is not None}}
                        for node_id, props in chunk
                    ]
                },
            )
        for prop in self._scope.search_props(label):
            db.execute(fulltext_index_ddl(label, prop, self._analyzer))
        for source in self._scope.vector_sources(label):
            db.execute(vector_index_ddl(label, source, self._dimensions))
        self._built.append(label)


def _first(pair: tuple[str, dict[str, Any]]) -> str:
    return pair[0]
