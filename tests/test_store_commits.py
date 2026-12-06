"""Chunked commits: a write bigger than Relate's 256 MB commit cap goes through in several commits, and a
write that fits one commit is still one transaction. A tiny ``COMMIT_BUDGET`` makes small data take many."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
import relate

import edgewise.store as store_mod
from edgewise import HashEmbedder, Store, StoreError
from edgewise.graphio import dump_store
from edgewise.schema import META_LABEL
from edgewise.store import Pieces
from tests.conftest import DIMS, test_schema

TINY = 1  # a budget under one row's cost: every statement is its own commit


def _new(tmp_path: Path, name: str = "s.rl", embedder: Any = None) -> Store:
    return Store.create(tmp_path / name, test_schema(), embedder or HashEmbedder(DIMS))


def _tickets(n: int) -> list[dict[str, Any]]:
    return [
        {
            "key": f"T-{i:04d}",
            "title": f"Export number {i} times out",
            "body": f"Body {i} of the ticket. " * 3,
        }
        for i in range(n)
    ]


def _people(n: int) -> list[dict[str, Any]]:
    return [{"handle": f"p{i:03d}", "name": f"Person {i:03d}", "role": "human"} for i in range(n)]


def _decisions(n: int) -> list[dict[str, Any]]:
    return [{"id": f"D-{i:04d}", "text": f"Decision {i} about the thing"} for i in range(n)]


def _links(n: int) -> list[tuple[str, str]]:
    return [(f"Ticket:T-{i:04d}", f"Ticket:T-{(i + 1) % n:04d}") for i in range(n)]


def _vectors(store: Store, label: str, names: Sequence[str]) -> dict[str, dict[str, list[float] | None]]:
    out: dict[str, dict[str, list[float] | None]] = {}
    for row in store.run(
        f"MATCH (n:{label}) RETURN n._id AS id, [{', '.join(f'n.{n}' for n in names)}] AS v"
    ):
        out[str(row["id"])] = {
            n: (None if v is None else list(v.values)) for n, v in zip(names, row["v"], strict=True)
        }
    return out


def _snapshot(store: Store) -> dict[str, Any]:
    """Everything the store holds: properties, links, vectors (bit for bit), ids in storage order."""
    snap: dict[str, Any] = {"graph": dump_store(store)}
    for label in ("Ticket", "Decision"):
        snap[f"{label}-order"] = [r["id"] for r in store.run(f"MATCH (n:{label}) RETURN n._id AS id")]
    snap["Ticket-vectors"] = _vectors(store, "Ticket", ["_embedding", "_emb_title", "_emb_body"])
    snap["Decision-vectors"] = _vectors(store, "Decision", ["_embedding"])
    snap["links"] = [
        (r["a"], r["b"]) for r in store.run("MATCH (a)-[:BLOCKS]->(b) RETURN a._id AS a, b._id AS b")
    ]
    return snap


class _Recording:
    """The hashing embedder that remembers each call's texts, and can fail on a chosen call."""

    def __init__(self, fail_on: int | None = None) -> None:
        self._inner = HashEmbedder(DIMS)
        self.model_name = self._inner.model_name
        self.dimensions = self._inner.dimensions
        self.calls: list[list[str]] = []
        self._fail_on = fail_on

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self._fail_on is not None and len(self.calls) == self._fail_on:
            raise RuntimeError("the embedder broke")
        return self._inner.embed_passages(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._inner.embed_query(text)


# The boundary ----------------------------------------------------------------------------------------------


def test_the_estimate_is_the_documented_one() -> None:
    assert store_mod._row_cost({"a": "x" * 100, "n": 3}) == 1024 + 2 * (100 + 8)
    assert store_mod._vector_cost(384) == 384 * 4 * 10
    assert store_mod.COMMIT_BUDGET * 4 <= store_mod.COMMIT_CAP  # a quarter of the cap, at most


def test_a_write_under_the_budget_is_one_transaction(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", _tickets(30))
        s.add_edges("BLOCKS", _links(30))
        assert s.commit_count == 2  # one commit per call, as before
        assert s.incomplete is None


@pytest.mark.parametrize("per_commit", [1, 3, 4, 10])
def test_nodes_split_exactly_at_the_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, per_commit: int
) -> None:
    rows = _people(10)
    with _new(tmp_path) as s:
        cost = store_mod._row_cost(s.schema.coerce_node("Person", rows[0]))  # the rows all cost the same
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", per_commit * cost)  # exactly fits per_commit rows
        s.add_nodes("Person", rows)
        assert s.commit_count == -(-10 // per_commit)
        assert s.counts()["nodes"]["Person"] == 10
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", per_commit * cost - 1)  # one byte short: one fewer
        before = s.commit_count
        s.add_nodes("Person", [{**r, "handle": r["handle"] + "x"} for r in rows])
        fits = max(per_commit - 1, 1)
        assert s.commit_count - before == -(-10 // fits)
        assert s.counts()["nodes"]["Person"] == 20


def test_vectors_split_at_the_budget_and_one_vector_is_never_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _new(tmp_path) as s:
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", TINY)
        s.add_nodes("Decision", _decisions(5))  # 5 node statements (<= 256 rows) and 5 vector statements
        # Nodes: one piece per row (a row alone passes the budget); vectors: one piece per row as well.
        assert s.commit_count == 10
        assert all(v["_embedding"] is not None for v in _vectors(s, "Decision", ["_embedding"]).values())


def test_links_split_at_the_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", _tickets(20))
        base = s.commit_count
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", 5 * store_mod.LINK_COMMIT_BYTES)
        assert s.add_edges("BLOCKS", _links(20)) == 20
        assert s.commit_count - base == 4
        assert s.counts()["edges"]["BLOCKS"] == 20


# The same data ---------------------------------------------------------------------------------------------


def _build(
    tmp_path: Path, name: str, budget: int | None, mp: pytest.MonkeyPatch
) -> tuple[dict[str, Any], int]:
    if budget is not None:
        mp.setattr(store_mod, "COMMIT_BUDGET", budget)
    with _new(tmp_path, name) as s:
        s.add_nodes("Person", _people(12))
        s.add_nodes("Ticket", _tickets(40))
        s.add_nodes("Decision", _decisions(9))
        s.add_edges("BLOCKS", _links(40))
        s.add_edges("ASSIGNED_TO", [(f"Ticket:T-{i:04d}", f"Person:p{i % 12:03d}") for i in range(40)])
        commits = s.commit_count
    mp.undo()
    with Store.open(tmp_path / name) as s:
        return _snapshot(s), commits


def test_chunked_and_unchunked_stores_hold_the_same_data(tmp_path: Path) -> None:
    mp = pytest.MonkeyPatch()
    whole, whole_commits = _build(tmp_path, "whole.rl", None, mp)
    chunked, chunked_commits = _build(tmp_path, "chunked.rl", 40_000, mp)
    tiny, tiny_commits = _build(tmp_path, "tiny.rl", TINY, mp)
    assert whole_commits == 5
    assert chunked_commits > whole_commits
    assert tiny_commits > chunked_commits
    assert whole["Ticket-order"] == sorted(whole["Ticket-order"])  # created in id order
    for other in (chunked, tiny):
        assert other == whole  # properties, ids and storage order, links, every vector bit for bit
    assert all(v["_embedding"] is not None for v in whole["Ticket-vectors"].values())


def test_chunked_copies_hold_the_same_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _new(tmp_path, "src.rl") as src:
        src.add_nodes("Ticket", _tickets(25))
        names = ["_embedding", "_emb_title", "_emb_body"]
        copied = [
            (
                {k: v for k, v in dict(r["p"]).items() if not k.startswith("_")},
                {n: v for n, v in _vectors(src, "Ticket", names)[r["id"]].items() if v is not None},
            )
            for r in src.run("MATCH (n:Ticket) RETURN n._id AS id, n {.*} AS p ORDER BY n._id")
        ]
    snaps = []
    for name, budget in (("whole.rl", store_mod.COMMIT_BUDGET), ("chunked.rl", 30_000)):
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", budget)
        with _new(tmp_path, name) as dst:
            assert dst.add_copies("Ticket", copied) == 25
            snaps.append((_vectors(dst, "Ticket", names), dst.commit_count, dump_store(dst)))
    assert snaps[0][1] == 1
    assert snaps[1][1] > 1
    assert snaps[0][0] == snaps[1][0]
    assert snaps[0][2] == snaps[1][2]
    with Store.open(tmp_path / "src.rl") as src:
        assert snaps[0][0] == _vectors(src, "Ticket", names)  # copied, not recomputed


def test_embedding_batches_do_not_depend_on_the_chunking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model's output depends on what else is in the batch, so the batches stay 256 in given order."""
    sizes = []
    for name, budget in (("a.rl", store_mod.COMMIT_BUDGET), ("b.rl", TINY)):
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", budget)
        emb = _Recording()
        with _new(tmp_path, name, emb) as s:
            rows = _decisions(600)
            rows.reverse()  # given order is not id order
            s.add_nodes("Decision", rows)
        sizes.append(list(emb.calls))
    assert [len(c) for c in sizes[0]] == [256, 256, 88]
    assert sizes[0] == sizes[1]


def test_order_survives_chunking_when_callers_depend_on_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nodes are created in id order whatever order they come in (Relate breaks score ties by it)."""
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", 30_000)
    rows = _tickets(50)
    rows.reverse()
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", rows)
        assert s.commit_count > 3
        order = [r["id"] for r in s.run("MATCH (n:Ticket) RETURN n._id AS id")]
    assert order == sorted(order)


# Failure ---------------------------------------------------------------------------------------------------


def test_a_failed_chunked_label_is_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", TINY)
    emb = _Recording()  # fails on the third embedding batch of 600 rows: commits are already made
    with _new(tmp_path, embedder=emb) as s:
        s.add_nodes("Decision", _decisions(2))
        emb._fail_on = len(emb.calls) + 3
        with pytest.raises(RuntimeError, match="embedder broke"):
            s.add_nodes("Decision", [{"id": f"E-{i:04d}", "text": f"Entry {i}"} for i in range(600)])
        assert s.commit_count > 4  # it did commit part of the label before it failed
        assert s.counts()["nodes"]["Decision"] == 2  # and took all of it back
        assert s.incomplete is None
        assert s.run(f"MATCH (m:{META_LABEL}) RETURN m.incomplete AS i") == [{"i": None}]
        monkeypatch.setattr(store_mod, "COMMIT_BUDGET", 64 * 1024 * 1024)
        assert s.add_nodes("Decision", [{"id": "E-0001", "text": "again"}]) == 1  # the store takes writes
    with Store.open(tmp_path / "s.rl") as s:  # and opens
        assert s.counts()["nodes"]["Decision"] == 3


def test_a_clash_in_a_later_chunk_takes_the_whole_label_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", TINY)
    with _new(tmp_path) as s:
        s.add_nodes("Person", [{"handle": "p050"}])
        with pytest.raises(StoreError, match="already in the store"):
            s.add_nodes("Person", _people(100))  # p050 is the 51st: fifty commits are behind it
        assert s.counts()["nodes"]["Person"] == 1
        assert s.run("MATCH (n:Person) RETURN n.handle AS h") == [{"h": "p050"}]
        assert s.incomplete is None


def test_a_failure_that_cannot_be_undone_leaves_a_store_nobody_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", TINY)

    def no_undo(self: Store, label: str, estimate: int, count: int) -> Callable[[Sequence[str]], None]:
        def undo(ids: Sequence[str]) -> None:
            raise OSError("the disk went away")

        return undo

    monkeypatch.setattr(Store, "_undo_nodes", no_undo)
    path = tmp_path / "s.rl"
    with Store.create(path, test_schema(), _Recording(fail_on=1)) as s:
        with pytest.raises(StoreError, match=r"add_nodes Decision wrote \d+ of 5 rows in \d+ commits"):
            s.add_nodes("Decision", _decisions(5))
        with pytest.raises(StoreError, match="incomplete and takes no more writes"):
            s.add_nodes("Person", _people(1))
        with pytest.raises(StoreError, match="incomplete and takes no more writes"):
            s.add_edges("BLOCKS", [])
    with pytest.raises(StoreError, match=r"is incomplete: add_nodes Decision did not finish"):
        Store.open(path)
    with Store.open(path, allow_incomplete=True) as looked:
        assert looked.incomplete == "add_nodes Decision"
        assert looked.read_only


def test_a_bad_end_in_a_chunked_edge_write_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", 5 * store_mod.LINK_COMMIT_BYTES)
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", _tickets(20))
        pairs = _links(20)
        pairs[17] = ("Ticket:T-0017", "Ticket:T-9999")  # in the last statement
        with pytest.raises(StoreError, match="not in the store"):
            s.add_edges("BLOCKS", pairs)
        assert s.counts()["edges"]["BLOCKS"] == 0
        assert s.incomplete is None
        assert s.add_edges("BLOCKS", _links(20)) == 20  # still a good store


def test_an_edge_write_that_dies_part_way_marks_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "COMMIT_BUDGET", 5 * store_mod.LINK_COMMIT_BYTES)
    path = tmp_path / "s.rl"
    with Store.create(path, test_schema(), HashEmbedder(DIMS)) as s:
        s.add_nodes("Ticket", _tickets(20))
        real = Store.run
        merges = []

        def flaky(self: Store, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            if "MERGE" in cypher:
                merges.append(1)
                if len(merges) == 3:
                    raise relate.OperationalError("the disk is full")
            return real(self, cypher, params)

        monkeypatch.setattr(Store, "run", flaky)
        with pytest.raises(StoreError, match=r"add_edges BLOCKS wrote 10 of 20 rows in 2 commits"):
            s.add_edges("BLOCKS", _links(20))
        monkeypatch.setattr(Store, "run", real)
        assert s.counts()["edges"]["BLOCKS"] == 10  # said plainly: half the links are there
    with pytest.raises(StoreError, match="is incomplete"):
        Store.open(path)


def test_a_failed_write_that_fits_one_commit_is_untouched(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", _tickets(3))
        with pytest.raises(StoreError, match="not in the store"):
            s.add_edges("BLOCKS", [("Ticket:T-0000", "Ticket:T-0001"), ("Ticket:T-0001", "Ticket:T-0099")])
        assert s.counts()["edges"]["BLOCKS"] == 0
        assert s.incomplete is None
        assert s.run(f"MATCH (m:{META_LABEL}) RETURN m.incomplete AS i") == [{"i": None}]


# Writers that stay all or nothing in one commit -------------------------------------------------------------


def test_facts_over_the_cap_are_refused_with_a_clear_error_and_nothing_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_import_life import fact_row

    with _new(tmp_path) as s:
        s.add_nodes("Doc", [{"path": "a.md", "title": "A", "body": "text"}])
        real = Store.run

        def over(self: Store, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            if "CREATE (f:EwFact)" in cypher:
                raise relate.DataError(
                    "This statement tried to commit a single WAL record of at least 256 MB; "
                    "the per-commit WAL payload cap is 256 MB"
                )
            return real(self, cypher, params)

        monkeypatch.setattr(Store, "run", over)
        with pytest.raises(StoreError, match=r"1 facts do not fit in one Relate commit .* all or nothing"):
            s.add_facts([fact_row(1)])
        monkeypatch.setattr(Store, "run", real)
        assert s.fact_rows() == []
        assert s.add_facts([fact_row(1)]) == 1  # the store is fine


# Facts and fences that name what the store no longer holds -------------------------------------------------


def test_a_fact_naming_a_missing_subject_and_value_is_stored_and_round_trips(tmp_path: Path) -> None:
    from edgewise.graphio import Workspace, write_store
    from edgewise.lifecycle.facts import Fact
    from tests.test_import_life import fact_row

    with _new(tmp_path) as s:
        s.add_nodes("Doc", [{"path": "a.md", "title": "A", "body": "text"}])
        rows = [
            fact_row(1, "Doc:gone.md", field="replaced_by", value="Doc:also-gone.md"),  # both ends missing
            fact_row(2, "Doc:a.md", field="replaced_by", value="Doc:deleted.md"),  # a stale link
        ]
        assert s.add_facts(rows) == 2
        stored = s.fact_rows()
        assert [(r["subject"], r["value"]) for r in stored] == [
            ("Doc:gone.md", "Doc:also-gone.md"),
            ("Doc:a.md", "Doc:deleted.md"),
        ]
        assert stored == sorted(rows, key=lambda r: (r["source"], r["seq"]))  # as given
        dumped = dump_store(s)
        assert [f["subject"] for f in dumped["facts"]] == ["Doc:gone.md", "Doc:a.md"]
        again = Workspace.from_json(Workspace(facts=dumped["facts"]).to_json(s.schema))
        assert again.facts == dumped["facts"]
        copy = tmp_path / "copy.rl"  # and through a store built from the dump
        write_store(
            Workspace.from_json({"nodes": dumped["nodes"], "edges": {}, "facts": dumped["facts"]}),
            copy,
            s.schema,
            HashEmbedder(DIMS),
        )
        with Store.open(copy) as c:
            assert dump_store(c) == dumped
        # the other checks stand: a digest that does not match, a repeat seq, a subject that is no id
        with pytest.raises(StoreError, match="digest"):
            s.add_facts([{**fact_row(3, "Doc:gone.md"), "value": "tampered"}])
        with pytest.raises(StoreError, match="appears twice"):
            s.add_facts([fact_row(5), fact_row(5, value="other")])
        no_id = Fact(seq=9, source="note", actor="a.md", subject="gone", field="tag", op="add", value="t")
        with pytest.raises(StoreError, match="not a node id"):
            s.add_facts([no_id.store_props()])
        assert len(s.fact_rows()) == 2


def test_a_fence_naming_a_missing_id_is_kept_and_links_nothing(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Doc", [{"path": "a.md", "title": "A", "body": "text"}])
        items = ["Doc:gone.md", "Doc:a.md", "Doc:gone.md"]
        fence = {"id": "f1", "selector": "s", "origin": "home", "items": items}
        assert s.add_fences([fence]) == 1
        assert s.fence_rows() == [{**fence, "items": ["Doc:a.md", "Doc:gone.md"]}]  # as written, sorted
        assert s.fenced_ids() == frozenset({"Doc:a.md", "Doc:gone.md"})  # the missing one is named too
        only_gone = {"id": "f2", "selector": "t", "origin": "home", "items": ["Doc:gone.md"]}
        assert s.add_fences([only_gone]) == 1
        assert s.fenced_ids() == frozenset({"Doc:a.md", "Doc:gone.md"})
        assert s.add_fences([{**fence, "items": ["Doc:a.md"]}], replace=True) == 1  # replacing drops it
        assert [r["items"] for r in s.fence_rows()] == [["Doc:a.md"], ["Doc:gone.md"]]
        with pytest.raises(StoreError, match="not a node id"):
            s.add_fences([{**fence, "id": "f3", "items": ["gone"]}])


def test_a_store_without_missing_ids_is_the_store_it_was(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Doc", [{"path": "a.md", "title": "A", "body": "text"}])
        s.add_fences([{"id": "f1", "selector": "s", "origin": "home", "items": ["Doc:a.md"]}])
        assert s.run("MATCH (g:EwFence) RETURN g.absent AS a") == [{"a": None}]  # no extra property
        assert s.fence_rows() == [{"id": "f1", "selector": "s", "origin": "home", "items": ["Doc:a.md"]}]
        assert not s.has_facts()
        assert "ewfact_subject" not in s.index_names()


def test_a_fence_covers_a_node_imported_after_it_was_written(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Doc", [{"path": "a.md", "title": "A", "body": "text"}])
        fence = {"id": "f1", "selector": "s", "origin": "home", "items": ["Doc:late.md"]}
        s.add_fences([fence])
        assert s.fenced_ids() == frozenset({"Doc:late.md"})  # named before it exists: already fenced
        s.add_nodes("Doc", [{"path": "late.md", "title": "Late", "body": "text"}])
        assert s.fenced_ids() == frozenset({"Doc:late.md"})  # and still, now that it is a node
        assert s.fence_rows() == [{**fence, "items": ["Doc:late.md"]}]


# Commits in pieces (``Store.pieces``) and ``Store.flush`` ---------------------------------------------------


class _Watched:
    """The store's connection, recording in order every commit, rollback, flush and autocommit switch,
    and failing a chosen commit (counted from 1) before it runs."""

    def __init__(self, conn: Any, fail_commit: int | None = None) -> None:
        self.__dict__.update(conn=conn, fail_commit=fail_commit, log=[])

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "autocommit":
            self.log.append(f"autocommit={value}")
        setattr(self.conn, name, value)

    def commit(self) -> Any:
        self.log.append("commit")
        if self.log.count("commit") == self.fail_commit:
            raise relate.OperationalError("the disk went away")
        return self.conn.commit()

    def rollback(self) -> None:
        self.log.append("rollback")
        self.conn.rollback()

    def flush(self) -> None:
        self.log.append("flush")
        self.conn.flush()


def _watch(s: Store, fail_commit: int | None = None) -> _Watched:
    watched = _Watched(s._conn, fail_commit)
    s._conn = watched  # type: ignore[assignment]
    return watched


def _marks(s: Store) -> list[str]:
    return [str(r["id"]) for r in s.run("MATCH (m:EwMark) RETURN m.id AS id ORDER BY id")]


def _mark(s: Store, ids: Sequence[str]) -> None:
    s.run("UNWIND $ids AS id CREATE (:EwMark {id: id})", {"ids": list(ids)})


def test_pieces_commit_before_a_statement_would_pass_the_limit_and_flush_after_each(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        base = s.commit_count
        watched = _watch(s)
        with s.pieces(3) as p:
            assert p.limit == 3
            for ids in (["a", "b"], ["c"], ["d", "e"], ["f", "g", "h", "i"], ["j"]):
                p.reserve(len(ids))
                _mark(s, ids)
        # a+b+c fit 3; d+e; f..i alone (a statement is never split); j last, committed on leaving.
        assert p.commits == 4
        assert s.commit_count - base == 4
        assert watched.log == ["autocommit=False", *["commit", "flush"] * 4, "autocommit=True"]
        assert _marks(s) == list("abcdefghij")
        assert s._conn.autocommit is True


def test_pieces_without_a_reservation_commit_nothing(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        base = s.commit_count
        watched = _watch(s)
        with s.pieces(5) as p:
            pass
        assert p.commits == 0
        assert s.commit_count == base
        assert watched.log == ["autocommit=False", "autocommit=True"]


def test_an_error_rolls_back_the_open_piece_before_autocommit_returns(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        watched = _watch(s)

        def write() -> None:
            with s.pieces(2) as p:
                for ids in (["a", "b"], ["c"]):
                    p.reserve(len(ids))
                    _mark(s, ids)
                raise RuntimeError("power cut")

        with pytest.raises(RuntimeError, match="power cut"):
            write()
        # The first piece was committed and stays; the open one (c) is rolled back, and only then
        # does autocommit return (switching it on would have committed c).
        assert watched.log == ["autocommit=False", "commit", "flush", "rollback", "autocommit=True"]
        assert _marks(s) == ["a", "b"]


@pytest.mark.parametrize("fail_commit", [1, 2, 3])
def test_a_commit_that_fails_rolls_its_piece_back_before_autocommit_returns(
    tmp_path: Path, fail_commit: int
) -> None:
    with _new(tmp_path, f"s{fail_commit}.rl") as s:
        watched = _watch(s, fail_commit)
        made: list[Pieces] = []

        def write() -> None:
            with s.pieces(1) as p:
                made.append(p)
                for mark in "abc":
                    p.reserve(1)
                    _mark(s, [mark])

        with pytest.raises(relate.OperationalError, match="the disk went away"):
            write()
        p = made[0]
        # Pieces before the failed commit stay; the failed piece and nothing after it is written.
        assert _marks(s) == list("abc"[: fail_commit - 1])
        assert watched.log[-2:] == ["rollback", "autocommit=True"]
        assert watched.log.count("flush") == fail_commit - 1
        assert p.commits == fail_commit - 1


def test_pieces_on_a_read_only_store_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "s.rl"
    _new(tmp_path).close()
    with Store.open(path) as s:
        with pytest.raises(StoreError, match="read-only"), s.pieces(10):
            raise AssertionError("never entered")
        assert s._conn.autocommit is True
    with Store.open(path, read_only=False) as s:
        s._broken = "a test"
        with pytest.raises(StoreError, match="takes no more writes: a test"), s.pieces(10):
            raise AssertionError("never entered")


def test_pieces_hold_at_least_one_change(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        with pytest.raises(ValueError, match="at least one change, not 0"), s.pieces(0):
            raise AssertionError("never entered")
        assert s._conn.autocommit is True


def test_flush_changes_no_data(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        s.add_nodes("Ticket", _tickets(5))
        s.add_edges("BLOCKS", _links(5))
        before = _snapshot(s)
        s.flush()
        assert _snapshot(s) == before
    with Store.open(tmp_path / "s.rl") as s:
        s.flush()  # a read-only store flushes too: there is nothing to fold in
        assert _snapshot(s) == before


def test_transaction_and_the_chunked_imports_are_unchanged_beside_pieces(tmp_path: Path) -> None:
    with _new(tmp_path) as s:
        watched = _watch(s)
        with s.transaction():
            _mark(s, ["a"])

        def fail() -> None:
            with s.transaction():
                _mark(s, ["b"])
                raise RuntimeError("no")

        with pytest.raises(RuntimeError, match="no"):
            fail()
        # One commit, no flush, the commit count of chunked writes untouched: as before pieces existed.
        assert watched.log == [
            "autocommit=False",
            "commit",
            "autocommit=True",
            "autocommit=False",
            "rollback",
            "autocommit=True",
        ]
        assert s.commit_count == 0
        assert _marks(s) == ["a"]
        s._conn = watched.conn
        with s.pieces(1) as p:
            p.reserve(1)
            _mark(s, ["c"])
        s.add_nodes("Ticket", _tickets(3))
        s.add_edges("BLOCKS", _links(3))
        assert s.commit_count == 3  # the piece, then one commit per import call, as before
        assert _marks(s) == ["a", "c"]
        assert len(s.run("MATCH (:Ticket)-[r:BLOCKS]->(:Ticket) RETURN r")) == 3
