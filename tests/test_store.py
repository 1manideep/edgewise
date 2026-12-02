from __future__ import annotations

from pathlib import Path

import pytest
import relate

from edgewise import HashEmbedder, Schema, Store, StoreError
from edgewise.schema import SchemaError
from tests.conftest import DIMS, EDGES, NODES, SCHEMA_PATH, test_schema


def _new(tmp_path: Path, name: str = "s.rl") -> Store:
    return Store.create(tmp_path / name, test_schema(), HashEmbedder(DIMS))


def test_store_round_trip(store_path: Path) -> None:
    with Store.open(store_path) as store:
        assert store.read_only
        assert store.meta.store_id == "test-store"
        assert store.meta.embedding_model == f"edgewise/hash-v1-{DIMS}"
        assert store.schema.digest == test_schema().digest
        counts = store.counts()
        assert counts["nodes"] == {label: len(rows) for label, rows in NODES.items()}
        assert counts["edges"] == {rel: len(EDGES.get(rel, [])) for rel in store.schema.relationships}
        names = store.index_names()
        for label in store.schema.labels:
            assert f"{label}_id" in names
            assert set(store.schema.index_names(label)) <= names


def test_system_properties_and_vectors(store_path: Path) -> None:
    with Store.open(store_path) as store:
        row = store.run(
            "MATCH (n:Ticket {_id: 'Ticket:ATL-1'}) RETURN n._id AS id, n._embedding AS e, "
            "n._emb_title AS t, n._emb_body AS b"
        )[0]
        assert row["id"] == "Ticket:ATL-1"
        assert row["e"] is not None
        assert row["t"] is not None
        assert row["b"] is not None
        # Decision embeds one property: one vector, no per-property copies.
        d = store.run("MATCH (n:Decision) RETURN n._embedding AS e, n._emb_text AS t")[0]
        assert d["e"] is not None
        assert d["t"] is None
        # Person embeds nothing.
        p = store.run("MATCH (n:Person {_id: 'Person:ana'}) RETURN n._embedding AS e")[0]
        assert p["e"] is None


def test_read_only_store_refuses_writes(store_path: Path) -> None:
    with Store.open(store_path) as store:
        with pytest.raises(StoreError, match="read-only"):
            store.add_nodes("Person", [{"handle": "zed"}])
        with pytest.raises(StoreError, match="read-only"):
            store.add_edges("BLOCKS", [])
        with pytest.raises(relate.Error):
            store.run("CREATE (:Person {handle: 'zed'})")


def test_create_refusals(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match=r"single \.rl file"):
        Store.create(tmp_path / "s.db", test_schema(), HashEmbedder(DIMS))
    (tmp_path / "taken.rl").write_text("x")
    with pytest.raises(StoreError, match="already exists"):
        Store.create(tmp_path / "taken.rl", test_schema(), HashEmbedder(DIMS))
    with pytest.raises(StoreError, match="embedding model"):
        Store.create(tmp_path / "a.rl", Schema.load(SCHEMA_PATH), HashEmbedder(DIMS))
    with pytest.raises(StoreError, match="dimensions"):
        Store.create(tmp_path / "b.rl", test_schema(), _Wrong())


class _Wrong(HashEmbedder):
    def __init__(self) -> None:
        super().__init__(DIMS)

    @property
    def dimensions(self) -> int:
        return DIMS + 1


def test_open_refusals(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match="no such store"):
        Store.open(tmp_path / "missing.rl")
    plain = relate.connect(str(tmp_path / "plain.rl"))
    plain.execute("CREATE (:Thing {x: 1})")
    plain.close()
    with pytest.raises(StoreError, match="not an Edgewise store"):
        Store.open(tmp_path / "plain.rl")


def test_node_writes_are_all_or_nothing(tmp_path: Path) -> None:
    with _new(tmp_path) as store:
        store.add_nodes("Person", [{"handle": "ana", "name": "Ana"}])
        with pytest.raises(StoreError, match="already in the store"):
            store.add_nodes("Person", [{"handle": "bo"}, {"handle": "ana"}])
        with pytest.raises(StoreError, match="appears twice"):
            store.add_nodes("Person", [{"handle": "cy"}, {"handle": "cy"}])
        with pytest.raises(SchemaError):
            store.add_nodes("Person", [{"handle": "dee", "salary": 1}])
        assert store.counts()["nodes"]["Person"] == 1  # "bo" was rolled back with "ana"


def test_edge_writes_are_checked(tmp_path: Path) -> None:
    with _new(tmp_path) as store:
        store.add_nodes("Ticket", [{"key": "T-1", "title": "a"}, {"key": "T-2", "title": "b"}])
        store.add_nodes("Person", [{"handle": "ana"}])
        assert store.add_edges("BLOCKS", [("Ticket:T-1", "Ticket:T-2"), ("Ticket:T-1", "Ticket:T-2")]) == 2
        assert store.counts()["edges"]["BLOCKS"] == 1  # MERGE: the same edge once
        with pytest.raises(SchemaError, match="cannot go from Person to Ticket"):
            store.add_edges("BLOCKS", [("Person:ana", "Ticket:T-1")])
        with pytest.raises(StoreError, match="itself"):
            store.add_edges("BLOCKS", [("Ticket:T-1", "Ticket:T-1")])
        with pytest.raises(StoreError, match="not a node id"):
            store.add_edges("BLOCKS", [("T-1", "Ticket:T-2")])
        with pytest.raises(StoreError, match="not in the store"):
            store.add_edges("RELATES_TO", [("Ticket:T-2", "Ticket:T-1"), ("Ticket:T-1", "Ticket:T-404")])
        assert store.counts()["edges"]["RELATES_TO"] == 0  # the good edge was rolled back too


def test_store_survives_reopen_for_writing(tmp_path: Path) -> None:
    path = tmp_path / "s.rl"
    with Store.create(path, test_schema(), HashEmbedder(DIMS)) as store:
        store.add_nodes("Person", [{"handle": "ana"}])
    with Store.open(path, read_only=False) as store:
        assert not store.read_only
        with pytest.raises(StoreError, match=r"Store\.create"):
            store.add_nodes("Person", [{"handle": "bo"}])
        assert store.counts()["nodes"]["Person"] == 1


def test_a_transaction_is_all_or_nothing(tmp_path: Path) -> None:
    with _new(tmp_path) as store:
        store.add_nodes("Project", [{"key": "ATL", "name": "Atlas"}])

        def rename_then_fail() -> None:
            with store.transaction():
                store.run("MATCH (p:Project {_id: 'Project:ATL'}) SET p.name = 'Renamed'")
                store.run("RETURN 1 +")  # a syntax error after a write

        with pytest.raises(relate.Error):
            rename_then_fail()
        with store.transaction():
            store.run("MATCH (p:Project {_id: 'Project:ATL'}) SET p.summary = 'kept'")
        rows = store.run("MATCH (p:Project) RETURN p.name AS name, p.summary AS summary")
        assert rows == [{"name": "Atlas", "summary": "kept"}]
        assert store._conn.autocommit
    with Store.open(tmp_path / "s.rl") as reader, pytest.raises(StoreError, match="read-only"):
        reader.transaction().__enter__()
