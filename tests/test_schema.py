from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from edgewise.schema import Schema, SchemaError
from tests.conftest import SCHEMA_PATH

BASE = """
[store]
name = "t"
embedding_model = "m"
embedding_dimensions = 8

[labels.A]
key = "k"
properties = { k = "string", t = "text", n = "int" }
embed = ["t"]
search = ["k", "t"]
title = ["k"]

[labels.B]
key = "k"
properties = { k = "string" }

[relationships]
R = { from = ["A"], to = ["B"] }
"""


def test_default_schema_loads() -> None:
    schema = Schema.load(SCHEMA_PATH)
    assert set(schema.labels) == {"Project", "Ticket", "Decision", "Person", "Doc", "Commit"}
    assert len(schema.relationships) == 10
    assert schema.store.embedding_dimensions == 384
    assert schema.relationships["IN_PROJECT"].from_ == ("Ticket", "Doc")


def test_digest_ignores_formatting_but_not_meaning() -> None:
    a = Schema.from_toml(BASE)
    b = Schema.from_toml(BASE.replace("[labels.B]", "# a comment\n[labels.B]"))
    c = Schema.from_toml(BASE.replace('title = ["k"]', 'title = ["k", "t"]'))
    assert a.digest == b.digest
    assert a.digest != c.digest


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('key = "k"\nproperties = { k = "string", t', 'key = "x"\nproperties = { k = "string", t', "key 'x'"),
        ('k = "string", t = "text"', 'k = "int", t = "text"', "must be a string property"),
        ('embed = ["t"]', 'embed = ["n"]', "not a string or text property"),
        ('search = ["k", "t"]', 'search = ["k", "zz"]', "not one of the properties"),
        ('search = ["k", "t"]', 'search = ["k", "k"]', "lists a property twice"),
        ('t = "text", n = "int"', 't = "text", n = "blob"', "Input should be"),
        ("[labels.B]", "[labels.EdgewiseMeta]", "reserved"),
        ("[labels.B]", "[labels.EwRegion]", "labels starting with Ew"),
        ('R = { from = ["A"]', 'SEES = { from = ["A"]', "reserved for Edgewise regions"),
        ('R = { from = ["A"]', 'STARTS_AT = { from = ["A"]', "reserved for Edgewise regions"),
        ("[labels.B]", "[labels.9B]", "not a valid name"),
        ('R = { from = ["A"], to = ["B"] }', 'R = { from = ["A"], to = ["C"] }', "not in the schema"),
        ('R = { from = ["A"]', 'bad-type = { from = ["A"]', "not a valid name"),
        ('t = "text", n', '_t = "text", n', "not a valid name"),
    ],
)
def test_invalid_schemas_are_rejected(old: str, new: str, message: str) -> None:
    assert old in BASE
    with pytest.raises(SchemaError, match=message):
        Schema.from_toml(BASE.replace(old, new, 1))


def test_invalid_toml() -> None:
    with pytest.raises(SchemaError, match="not valid TOML"):
        Schema.from_toml("[store")


def test_index_name_collisions_are_rejected() -> None:
    # Label A, property t_k and label A_t, property k both make the index name ft_A_t_k.
    text = """
[store]
name = "t"
embedding_model = "m"
embedding_dimensions = 8

[labels.A]
key = "t_k"
properties = { t_k = "string" }
search = ["t_k"]

[labels.A_t]
key = "k"
properties = { k = "string" }
search = ["k"]

[relationships]
"""
    with pytest.raises(SchemaError, match="same index name"):
        Schema.from_toml(text)


def test_coerce_node() -> None:
    schema = Schema.load(SCHEMA_PATH)
    row = schema.coerce_node(
        "Ticket", {"key": "T-1", "title": "x", "created": "2026-11-02T09:00:00Z", "updated": None}
    )
    assert row == {"key": "T-1", "title": "x", "created": datetime(2026, 11, 2, 9, tzinfo=UTC)}
    naive = schema.coerce_node("Ticket", {"key": "T-1", "created": datetime(2026, 1, 1, 12)})
    assert naive["created"].tzinfo == UTC
    plus2 = timezone(timedelta(hours=2))
    shifted = schema.coerce_node("Ticket", {"key": "T-1", "created": datetime(2026, 1, 1, 12, tzinfo=plus2)})
    assert shifted["created"] == datetime(2026, 1, 1, 10, tzinfo=UTC)


@pytest.mark.parametrize(
    ("label", "row", "message"),
    [
        ("Ticket", {"key": "T-1", "secret": "x"}, "no property 'secret'"),
        ("Ticket", {"title": "no key"}, "has no 'key'"),
        ("Ticket", {"key": "  "}, "has no 'key'"),
        ("Ticket", {"key": " T-1"}, "surrounding spaces"),
        ("Ticket", {"key": "T-1", "title": 7}, "must be text"),
        ("Ticket", {"key": "T-1", "created": "yesterday"}, "not an ISO date"),
        ("Ticket", {"key": "T-1", "created": 5}, "must be a date and time"),
        ("Nope", {"key": "T-1"}, "Unknown label"),
    ],
)
def test_coerce_node_rejects(label: str, row: dict[str, object], message: str) -> None:
    schema = Schema.load(SCHEMA_PATH)
    with pytest.raises(SchemaError, match=message):
        schema.coerce_node(label, row)


def test_coerce_numbers_and_bools() -> None:
    text = BASE.replace('n = "int" }', 'n = "int", f = "float", b = "bool" }')
    schema = Schema.from_toml(text)
    assert schema.coerce_node("A", {"k": "a", "n": 3, "f": 2, "b": True}) == {
        "k": "a",
        "n": 3,
        "f": 2.0,
        "b": True,
    }
    for bad in ({"n": True}, {"n": 1.5}, {"f": "1"}, {"f": False}, {"b": 1}):
        with pytest.raises(SchemaError):
            schema.coerce_node("A", {"k": "a", **bad})


def test_edges_and_ids() -> None:
    schema = Schema.load(SCHEMA_PATH)
    schema.check_edge("BLOCKS", "Ticket", "Ticket")
    with pytest.raises(SchemaError, match="cannot go from Person to Ticket"):
        schema.check_edge("BLOCKS", "Person", "Ticket")
    with pytest.raises(SchemaError, match="Unknown relationship type"):
        schema.check_edge("OWNS", "Ticket", "Ticket")
    assert schema.node_id("Doc", "docs/a.md") == "Doc:docs/a.md"
    assert schema.label_of("Doc:docs/a.md") == "Doc"
    assert schema.label_of("Doc:") is None
    assert schema.label_of("Nope:x") is None
    assert schema.label_of("no-colon") is None
    assert schema.multi_embed("Ticket")
    assert not schema.multi_embed("Decision")
