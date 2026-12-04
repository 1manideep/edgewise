"""``[region.select]`` (spec 3.3 to 3.6): a region chosen by selector lines instead of a walk.

Members are the items of the scope's labels that match an ``any`` line and no ``except`` line, less every
fence but the ones a ``private`` line lifts. The rule carries ``select`` only when the scope has one, so
every scope without it keeps its rule, region id and grant byte for byte. A selection that reads the
owner's marks needs the home and fails closed without it. A narrower scope may only keep fewer lines.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from edgewise import Home, RegionError, Store, region
from edgewise.scope import Scope, ScopeError, compile_scope, narrowing_problem
from tests.conftest import SCOPES, build_store, test_schema
from tests.test_fences import fence, scope_file

SELECT = """id = "sel"
labels = ["Project", "Ticket"]

[region.select]
any = ['label Ticket and project ATL', 'id Project:BCN']
except = ['id Ticket:ATL-5']

[relationships]
IN_PROJECT = "both"
"""
SELECTED = {"Project:BCN": None, "Ticket:ATL-1": None, "Ticket:ATL-2": None}


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("select") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


def with_lines(*, any_: list[str], except_: list[str] | None = None, private: list[str] | None = None) -> str:
    def toml(items: list[str] | None) -> str:
        return "[" + ", ".join(f"'{s}'" for s in items or ()) + "]"

    return (
        'id = "sel"\nlabels = ["Project", "Ticket"]\n\n[region.select]\n'
        f"any = {toml(any_)}\nexcept = {toml(except_)}\nprivate = {toml(private)}\n"
    )


# The scope file --------------------------------------------------------------------------------------------


def test_scopes_without_a_selection_keep_their_rule() -> None:
    """Every shipped scope reads as before: no ``select`` in its rule or in its dump."""
    files = sorted(SCOPES.rglob("*.toml"))
    assert files
    for file in files:
        try:
            scope = Scope.load(file)
        except ScopeError:
            continue  # a file for another purpose
        assert scope.select is None
        assert '"select"' not in scope.rule
        dumped = scope.model_dump(mode="json")
        assert "select" not in dumped
        assert "select" not in (dumped.get("region") or {})


def test_a_selection_reads_back_and_into_the_rule() -> None:
    scope = Scope.from_toml(SELECT)
    assert scope.select is not None
    assert scope.region is None
    dumped = scope.model_dump(mode="json")
    assert dumped["region"] == {
        "select": {
            "any": ["label Ticket and project ATL", "id Project:BCN"],
            "except": ["id Ticket:ATL-5"],
            "private": [],
        }
    }
    again = Scope.model_validate(dumped)
    assert again.rule == scope.rule
    assert '"select":{"any":["id Project:BCN","label Ticket and project ATL"]' in scope.rule
    assert compile_scope(scope, test_schema()).start is None


WALK_TOO = '[region]\nstart = ["Ticket:ATL-2"]\ndepth = 1\n\n[region.select]'


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (SELECT.replace("[region.select]", WALK_TOO), "either walks from start nodes or selects"),
        (SELECT.replace("[region.select]", "[region]\nshape = 1\n\n[region.select]"), "has no key 'shape'"),
        (SELECT.replace("[region.select]", "[select]"), "write the selection as \\[region.select\\]"),
        (SELECT.replace("'id Project:BCN'", "'id   Project:BCN'"), "is not in canonical form"),
        (SELECT.replace("'id Project:BCN'", "'label Ticket and project ATL'"), "any lists an entry twice"),
        (SELECT.replace("any = [", "any = []\nnone = ["), "select.any: Tuple should have at least 1 item"),
    ],
    ids=["with a walk", "unknown region key", "top-level select", "not canonical", "a line twice", "no any"],
)
def test_a_bad_selection_is_refused(text: str, error: str) -> None:
    with pytest.raises(ScopeError, match=error):
        Scope.from_toml(text)


def test_a_narrower_scope_keeps_fewer_lines() -> None:
    old = Scope.from_toml(with_lines(any_=["label Ticket", "id Project:BCN"], except_=["id Ticket:ATL-5"]))

    def problem(**lines: list[str]) -> str | None:
        return narrowing_problem(old, Scope.from_toml(with_lines(**lines)))

    assert problem(any_=["label Ticket"], except_=["id Ticket:ATL-5"]) is None
    assert problem(any_=["label Ticket"], except_=["id Ticket:ATL-5", "id Ticket:ATL-1"]) is None
    assert problem(any_=["label Ticket", "label Project"], except_=["id Ticket:ATL-5"]) == (
        "its [region.select] adds the line 'label Project'"
    )
    assert problem(any_=["label Ticket"]) == "its [region.select] no longer takes out 'id Ticket:ATL-5'"
    assert problem(any_=["label Ticket"], except_=["id Ticket:ATL-5"], private=["id Ticket:BCN-4"]) == (
        "its [region.select] lets in the private 'id Ticket:BCN-4'"
    )
    walk = SELECT.split("[region.select]")[0] + '[region]\nstart = ["Ticket:ATL-2"]\ndepth = 1\n'
    assert narrowing_problem(old, Scope.from_toml(walk)) == (
        "it walks from start nodes where the old scope selected its members"
    )
    assert narrowing_problem(Scope.from_toml(walk), old) == (
        "it selects its members where the old scope walked from start nodes"
    )


# Members ---------------------------------------------------------------------------------------------------


def test_members_are_what_the_lines_select(store: Path) -> None:
    with Store.open(store) as st:
        assert region.compute(st, compile_scope(Scope.from_toml(SELECT), st.schema)) == SELECTED


def test_fences_subtract_from_a_selection_and_a_private_line_lifts_only_its_own(store: Path) -> None:
    fence(store, "a", ["Ticket:ATL-1"], selector="id Ticket:ATL-1")
    fence(store, "b", ["Ticket:ATL-2"], selector="id Ticket:ATL-2")
    lifts_a = with_lines(any_=["label Ticket and project ATL"], private=["id Ticket:ATL-1"])
    with Store.open(store) as st:
        assert region.compute(st, compile_scope(Scope.from_toml(SELECT), st.schema)) == {"Project:BCN": None}
        lifted = region.compute(st, compile_scope(Scope.from_toml(lifts_a), st.schema))
    assert lifted == {"Ticket:ATL-1": None, "Ticket:ATL-5": None}


def test_a_selection_is_written_opened_and_checked(store: Path) -> None:
    (added,) = region.add(store, [scope_file(store.parent, SELECT)])
    assert added.written
    assert added.region is not None
    assert added.region.start is None
    with Store.open(store) as st:
        scope = compile_scope(Scope.from_toml(SELECT), st.schema)
        found, ids = region.open_region(st, scope)
        assert ids == set(SELECTED)
        assert region.members(st, found.id) == SELECTED
        assert region.drift(st, scope).none
    fence(store, "f", ["Ticket:ATL-2"])
    (narrowed,) = region.add(store, [scope_file(store.parent, SELECT)])
    assert narrowed.note == "1 item a fence keeps out left the region."
    with Store.open(store) as st:
        assert set(region.members(st, scope.region_id)) == set(SELECTED) - {"Ticket:ATL-2"}


def test_a_selection_by_tag_needs_the_home(store: Path, tmp_path: Path) -> None:
    """A tag is the owner's mark: without the home the line would match less, and an ``except`` that
    matches less lets more in, so the region is not computed at all."""
    text = with_lines(any_=["label Ticket"], except_=["tag secret"])
    with Store.open(store) as st:
        scope = compile_scope(Scope.from_toml(text), st.schema)
        with pytest.raises(RegionError, match="selects by tag, badge or ids file"):
            region.compute(st, scope)
        with_home = region.compute(st, scope, home=Home(tmp_path / "home"))
    assert set(with_home) == {n for n in SELECTED if n.startswith("Ticket:")} | {
        "Ticket:ATL-5",
        "Ticket:BCN-3",
        "Ticket:BCN-4",
    }
