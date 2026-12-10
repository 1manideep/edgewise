"""The crew statements that take ``IN $list`` send long lists in pieces (src/edgewise/idlist.py).

Relate falls off a cliff when an ``IN`` list passes 65,536 values, so every crew statement whose list grows
with the data (crew names, region ids) runs once per piece of at most ``MAX_IN_LIST``. These tests hold
each of them to the answer of the one-statement query, in the same order, on lists longer than
``MAX_IN_LIST`` (a synthetic ledger with more crews and regions than one piece holds) and, through
``who_can_read``, on the real world with pieces of one.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import pytest

from edgewise import crew, idlist, ledger
from edgewise.idlist import MAX_IN_LIST
from edgewise.ledger import Ledger
from edgewise.store import Store
from tests.test_crew import Crewed, crewed  # noqa: F401  (the fixture)

T = TypeVar("T")
CREWS = MAX_IN_LIST + 305  # more than one piece holds, fewer than three
STORE_ID = "synthetic-store"
PIECE = re.compile(r"^// piece \d+ of \d+$", re.MULTILINE)


def crew_name(i: int) -> str:
    """Names that sort differently as numbers, as text and by case, so the row order is a real test."""
    return f"{'Crew' if i % 3 == 0 else 'crew'}-{i}"


def region_id(i: int) -> str:
    return f"region-{i}"


def build_chart(path: Path, crews: int) -> None:
    """A ledger holding ``crews`` crews of two roles each (a lead and a contractor who reports to it), every
    role reading its crew's own region, drawn as the org chart draws it, and a store's worth of regions
    that see tickets of two projects."""
    with Ledger.open(path, read_only=False) as db:
        rows = [{"crew": crew_name(i), "region": region_id(i), "n": i} for i in range(crews)]
        for at in range(0, len(rows), 500):
            db.run(
                "UNWIND $rows AS row "
                "CREATE (c:Crew {name: row.crew}) "
                "CREATE (lead:Role {crew: row.crew, name: 'lead', agent: row.crew + '-lead', "
                "status: 'active', tokens: ['t' + toString(row.n)]}) "
                "CREATE (contractor:Role {crew: row.crew, name: 'Contractor agent', agent: "
                "row.crew + '-contractor', status: 'active', tokens: []}) "
                "CREATE (lead)-[:IN_CREW]->(c), (contractor)-[:IN_CREW]->(c), "
                "(contractor)-[:REPORTS_TO]->(lead), (lead)-[:SUPERVISES]->(contractor) "
                "CREATE (d:Data {store: $store, region: row.region, members: row.n, labels: ['Ticket'], "
                "links: ['FIXES>']}) "
                "CREATE (lead)-[:MAY_READ_DATA {max_items_per_session: 5, expires: $expires}]->(d) "
                "CREATE (contractor)-[:MAY_READ_DATA {max_items_per_session: 5, expires: $expires}]->(d) "
                "MERGE (tool:Tool {name: 'walk'}) "
                "CREATE (lead)-[:MAY_USE_TOOL]->(tool) "
                "CREATE (g:EwRegion {id: row.region}) "
                "MERGE (p:Project {store: $store, key: 'P' + toString(row.n % 2)}) "
                "SET p._id = 'Project:P' + toString(row.n % 2) "
                "CREATE (t:Ticket {_id: 'Ticket:T' + toString(row.n)}) "
                "CREATE (t)-[:IN_PROJECT]->(p) "
                "CREATE (g)-[:SEES {depth: row.n % 4}]->(t)",
                {"rows": rows[at : at + 500], "store": STORE_ID, "expires": "2027-01-01T00:00:00Z"},
            )


@pytest.fixture(scope="module")
def big_chart(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("bigchart") / "ledger.rl"
    build_chart(path, CREWS)
    return path


class Standin:
    """The ledger file read as a store: every statement here is plain Cypher, which Relate runs the same on
    either, so a long list of regions can be tried without building a store of that many regions."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def run(self, text: str) -> list[dict[str, Any]]:
        return ledger.query(self.path, text)


def unchunked(monkeypatch: pytest.MonkeyPatch, fn: Callable[[], T]) -> T:
    """``fn`` with the limit lifted: every list goes to Relate as one statement, as before the pieces."""
    with monkeypatch.context() as m:
        m.setattr(idlist, "MAX_IN_LIST", 10**9)
        return fn()


def pieces_of(text: str) -> list[str]:
    return [p.strip() for p in PIECE.split(text) if p.strip()]


def test_the_synthetic_lists_are_longer_than_one_piece() -> None:
    assert MAX_IN_LIST < CREWS < 2 * MAX_IN_LIST


# Crew names ------------------------------------------------------------------------------------------


def test_show_in_pieces_equals_the_one_statement_answer(
    big_chart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [crew_name(i) for i in range(CREWS)]
    rows, statement = crew.show(big_chart, names)
    whole, one = unchunked(monkeypatch, lambda: crew.show(big_chart, names))
    assert len(rows) == 2 * CREWS
    assert rows == whole  # the same rows in the same order, mixed case and number order included
    assert PIECE.search(one.text) is None
    pieces = pieces_of(statement.text)
    assert len(pieces) == 2
    assert statement.text.startswith("// piece 1 of 2\n")
    for piece in pieces:  # every piece still pastes into `edgewise ledger query` as it is
        assert "$" not in piece
        assert ledger.query(big_chart, piece)


def test_a_list_that_fits_is_one_statement_exactly_as_before(big_chart: Path) -> None:
    names = [crew_name(i) for i in range(MAX_IN_LIST)]  # at the limit
    rows, statement = crew.show(big_chart, names)
    assert statement.text == crew.inline(crew.SHOW, {"crews": names})
    assert PIECE.search(statement.text) is None
    assert len(rows) == 2 * MAX_IN_LIST
    few, st = crew.show(big_chart, names[:3])
    assert st.text == crew.inline(crew.SHOW, {"crews": names[:3]})
    assert len(few) == 6
    none, st0 = crew.show(big_chart, [])  # an empty list still runs once
    assert none == []
    assert st0.text == crew.inline(crew.SHOW, {"crews": []})


def test_a_name_given_twice_is_not_returned_twice(big_chart: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = [crew_name(i) for i in range(CREWS)]
    doubled = [*names, *names[:5], *names[-5:], names[MAX_IN_LIST - 1], names[MAX_IN_LIST]]
    rows, _ = crew.show(big_chart, doubled)
    whole, _ = unchunked(monkeypatch, lambda: crew.show(big_chart, doubled))
    assert rows == whole
    assert len(rows) == 2 * CREWS


def test_drift_in_pieces_equals_the_one_statement_answer(
    big_chart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [crew_name(i) for i in range(CREWS)]
    rows, statement = crew.drift_rows(big_chart, names, "30d")
    whole, one = unchunked(monkeypatch, lambda: crew.drift_rows(big_chart, names, "30d"))
    assert len(rows) == 2 * CREWS
    assert rows == whole
    assert len(pieces_of(statement.text)) == 2
    assert PIECE.search(one.text) is None


def test_drift_from_a_ledger_alone_reads_every_crew(big_chart: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = crew.drift_from_ledger(big_chart, None, "30d")
    whole = unchunked(monkeypatch, lambda: crew.drift_from_ledger(big_chart, None, "30d"))
    assert len(found.roles) == 2 * CREWS
    assert [(r.crew, r.role, dict(r.row)) for r in found.roles] == [
        (r.crew, r.role, dict(r.row)) for r in whole.roles
    ]


# Region ids ------------------------------------------------------------------------------------------


def test_roles_of_regions_in_pieces_equal_the_one_statement_answer(
    big_chart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Crews and regions both pass one piece: four pieces, every row from exactly one of them."""
    names = [crew_name(i) for i in range(CREWS)]
    regions = sorted(region_id(i) for i in range(CREWS))
    params = {"store": STORE_ID, "crews": names, "regions": regions}

    def run(template: str, p: Any) -> Any:
        return crew.run_ledger(big_chart, template, p)

    def go() -> tuple[list[dict[str, Any]], list[crew.Statement]]:
        return crew._in_pieces(
            run, crew.ROLES_FOR, params, ("crews", "regions"), lambda r: (r["crew"], r["role"])
        )

    rows, statements = go()
    whole, one = unchunked(monkeypatch, go)
    assert len(statements) == 4
    assert len(one) == 1
    assert len(rows) == 2 * CREWS
    assert rows == whole
    assert len({(r["crew"], r["role"]) for r in rows}) == len(rows)  # no row twice


def test_sightings_and_members_of_regions_in_pieces_equal_the_one_statement_answer(
    big_chart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Standin(big_chart)
    regions = sorted(region_id(i) for i in range(CREWS))
    stand = crew.run_store
    cases = [
        (crew._label_template(crew.SIGHTINGS, "Ticket"), {"id": "Ticket:T7", "regions": regions}),
        (crew._label_template(crew.LABEL_MEMBERS, "Ticket"), {"regions": regions}),
        (crew.PROJECT_MEMBERS, {"regions": regions, "project": "Project:P1"}),
    ]
    for template, params in cases:

        def go(template: str = template, params: dict[str, Any] = params) -> Any:
            return crew._in_pieces(
                lambda t, p: stand(store, t, p),  # type: ignore[arg-type]
                template,
                params,
                ("regions",),
                lambda r: r["region"],
            )

        rows, statements = go()
        whole, one = unchunked(monkeypatch, go)
        assert rows == whole, template
        assert len(statements) == 2, template
        assert len(one) == 1, template
        assert rows, template


def test_the_pieces_hold_whatever_the_limit(big_chart: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rows are the same at a limit of 1, 7 and 2,000: the pieces never change an answer."""
    names = [crew_name(i) for i in range(60)]
    whole = unchunked(monkeypatch, lambda: crew.show(big_chart, names))[0]
    for limit in (1, 7, 59, 60, 61):
        with monkeypatch.context() as m:
            m.setattr(idlist, "MAX_IN_LIST", limit)
            rows, st = crew.show(big_chart, names)
        assert rows == whole, limit
        expect = -(-60 // limit)  # pieces of 60 names
        assert len(pieces_of(st.text)) == expect, limit  # one piece: the statement itself, no marker


# The real world, through who_can_read -----------------------------------------------------------------


@pytest.mark.parametrize("target", ["Ticket:QRY-12", "Ticket", "QRY"])
def test_who_can_read_with_pieces_of_one_equals_the_one_statement_answer(
    crewed: Crewed,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    with Store.open(crewed.store) as st:
        recs = crewed.recs(st)
        whole = unchunked(monkeypatch, lambda: crew.who_can_read(crewed.home, st, recs, target))
        with monkeypatch.context() as m:
            m.setattr(idlist, "MAX_IN_LIST", 1)
            cut = crew.who_can_read(crewed.home, st, recs, target)
    assert cut.readers, target
    assert dataclasses.replace(cut, statements=()) == dataclasses.replace(whole, statements=())
    assert len(cut.statements) > len(whole.statements)
    for statement in cut.statements:
        assert "$" not in statement.text


def test_show_and_drift_with_pieces_of_one_equal_the_one_statement_answer(
    crewed: Crewed,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [str(r["name"]) for r in crew.records(crewed.home)]
    assert names
    whole = unchunked(monkeypatch, lambda: crew.show(crewed.chart, names))
    drift = unchunked(monkeypatch, lambda: crew.drift_rows(crewed.chart, names, "30d"))
    with monkeypatch.context() as m:
        m.setattr(idlist, "MAX_IN_LIST", 1)
        assert crew.show(crewed.chart, names)[0] == whole[0]
        assert crew.drift_rows(crewed.chart, names, "30d")[0] == drift[0]
