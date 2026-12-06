"""An export with lifecycle facts and fences (spec 2.2, the export facts row; spec 3.3 to 3.6).

An exported store carries its region's resolved view as ``EwFact`` nodes with ``source = export``, so it
resolves byte for byte as the shared store does under the owner's home, while the agent's own home holds
no log. Facts about items outside the region, a shortcut through a label the scope hides, the rules text
and the log never travel. Nor does any fenced item: no node, no fence, no withheld link, no id in the
file's bytes. When the walk cannot be redone on the export's data (a fence took a start node, or the
region is a ``[region.select]``), the export is sealed ``as held`` and checked as exactly the nodes it
holds. A fence that cuts a path does not seal it: fences are walls, so the stored region is already the
walk around them, and the export, which lacks the fenced items, walks it again.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from edgewise import Home, RegionError, Store, grant_for_store, region
from edgewise.export import ExportError, export_region
from edgewise.grants import Grant
from edgewise.lifecycle import log as L
from edgewise.lifecycle.facts import OUTSIDE, shortcut_subject
from edgewise.lifecycle.resolve import RegionContext, resolve
from edgewise.query import REGION_LABEL
from edgewise.scope import compile_scope
from edgewise.store import FENCE_LABEL
from tests.conftest import SCOPES, build_store
from tests.test_export import _answers_match
from tests.test_fences import TWO_TICKETS, fence, scope_file
from tests.test_region_select import SELECT

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
SHOWN = shortcut_subject("blockers")
HIDDEN = shortcut_subject("people")
# Tickets by their blocking and duplicate links only, from two starts: ATL-2 blocks ATL-1, which ATL-5
# duplicates.
CHAIN = """id = "chain"
labels = ["Ticket"]

[region]
start = ["Ticket:ATL-2", "Ticket:ATL-5"]
depth = 2

[relationships]
BLOCKS = "both"
DUPLICATES = "both"
"""
QUESTIONS = ["export times out", "queue worker", "Atlas project", "password reset"]


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("export-life") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "home")


def granted(store: Path, home: Home, text: str, name: str = "scope.toml") -> Grant:
    return grant_for_store(
        home, store, agent="sandbox", scope_path=scope_file(store.parent, text, name), ttl_seconds=600
    )


def view_bytes(path: Path, grant: Grant, home: Home) -> bytes:
    """The region's resolved view at ``NOW``, as the canonical JSON its digest is taken over."""
    with Store.open(path) as st:
        scope = compile_scope(grant.scope(), st.schema)
        view = resolve(st, RegionContext.open(st, scope), home, NOW, use_cache=False)
    return json.dumps(view.content(), sort_keys=True, separators=(",", ":")).encode()


def mark(home: Home, store: Path) -> None:
    with Store.open(store) as st:
        sid = st.meta.store_id
    L.mark_many(
        home,
        sid,
        [
            L.Mark("Ticket:ATL-5", "status", "outdated"),
            L.Mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1"),
            L.Mark("Project:ATL", "same_as", "Project:BCN"),  # BCN is outside the region
            L.Mark("Ticket:BCN-4", "status", "outdated"),  # outside the region: never travels
            L.Mark(SHOWN, "shortcut", "Ticket -BLOCKS-> Ticket"),
            L.Mark(HIDDEN, "shortcut", "Person <-ASSIGNED_TO- Ticket"),  # Person is hidden
        ],
    )


def raw(path: Path) -> bytes:
    return path.read_bytes()


# The view travels -------------------------------------------------------------------------------------------


def test_an_export_resolves_byte_for_byte_as_the_shared_store(
    store: Path, home: Home, tmp_path: Path
) -> None:
    grant = granted(store, home, TWO_TICKETS)
    mark(home, store)
    shared = view_bytes(store, grant, home)
    out = tmp_path / "out" / "two.rl"
    done = export_region(store, grant, home, out)
    assert done.facts > 0
    with Store.open(out) as ex:
        facts = ex.fact_rows()
    assert {f["source"] for f in facts} == {"export"}
    subjects = {f["subject"] for f in facts}
    assert "Ticket:BCN-4" not in subjects
    assert HIDDEN not in subjects
    assert SHOWN in subjects
    assert {f["value"] for f in facts if f["field"] == "same_as"} == {OUTSIDE}
    agent = Home(tmp_path / "agent")  # the sandbox: no owner log, no rules
    own = view_bytes(out, grant, agent)
    # The one thing the export says less: the shortcut through a hidden label.
    expected = json.loads(shared)
    expected["shortcuts"] = [s for s in expected["shortcuts"] if s[0] != "people"]
    assert json.loads(own) == expected
    assert own == json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
    assert b"Ticket:BCN-4" not in raw(out)
    assert b"ASSIGNED_TO" not in raw(out)


def test_an_export_without_hidden_shortcuts_is_byte_identical(
    store: Path, home: Home, tmp_path: Path
) -> None:
    grant = granted(store, home, TWO_TICKETS)
    with Store.open(store) as st:
        sid = st.meta.store_id
    L.mark_many(
        home,
        sid,
        [
            L.Mark("Ticket:ATL-5", "status", "outdated"),
            L.Mark("Ticket:ATL-1", "pin", "csv export"),
            L.Mark(SHOWN, "shortcut", "Ticket -BLOCKS-> Ticket"),
        ],
    )
    out = tmp_path / "two.rl"
    export_region(store, grant, home, out)
    assert view_bytes(out, grant, Home(tmp_path / "agent")) == view_bytes(store, grant, home)
    assert _answers_match(store, out, grant, home, QUESTIONS) > 0


def test_no_facts_no_trace(store: Path, home: Home, tmp_path: Path) -> None:
    """A store and home with no lifecycle fact give the export they always gave: no fact node, no fact
    index, and the same file for the same region."""
    grant = grant_for_store(home, store, agent="plain", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    one, two = tmp_path / "one.rl", tmp_path / "two.rl"
    assert export_region(store, grant, home, one).facts == 0
    export_region(store, grant, home, two)
    with Store.open(one) as ex:
        assert not ex.has_facts()
        assert not any("ewfact" in name for name in ex.index_names())
        found = region.load(ex, grant.region_id)
        assert found is not None
        assert found.rule == compile_scope(grant.scope(), ex.schema).rule  # nothing sealed
    assert raw(one).count(b"as held") == 0


def test_a_log_that_does_not_verify_stops_the_export(store: Path, home: Home, tmp_path: Path) -> None:
    grant = granted(store, home, TWO_TICKETS)
    mark(home, store)
    log = L.log_path(home, grant.store_id)
    log.write_bytes(log.read_bytes().replace(b"outdated", b"verified", 1))
    out = tmp_path / "two.rl"
    with pytest.raises(ExportError, match="do not verify") as refused:
        export_region(store, grant, home, out)
    assert "ATL" not in str(refused.value)
    assert not out.exists()
    assert not any(p.name.startswith(".two.rl.") for p in tmp_path.iterdir())


# Fences never travel ----------------------------------------------------------------------------------------


def assert_nothing_fenced(out: Path, fenced: list[str]) -> None:
    data = raw(out)
    for item in fenced:
        assert item.encode() not in data, item
    with Store.open(out) as ex:
        assert not ex.run(f"MATCH (g:{FENCE_LABEL}) RETURN g LIMIT 1")
        assert not ex.run(f"MATCH (:{REGION_LABEL})-[w:WITHHOLDS]->() RETURN w LIMIT 1")


def test_a_fenced_leaf_leaves_and_the_walk_still_verifies(store: Path, home: Home, tmp_path: Path) -> None:
    """A fence on an item no other member is reached through: the export walks again, unsealed."""
    fence(store, "f", ["Ticket:ATL-5"])
    grant = granted(store, home, TWO_TICKETS)
    out = tmp_path / "two.rl"
    done = export_region(store, grant, home, out)
    assert "as held" not in done.region.rule
    assert_nothing_fenced(out, ["Ticket:ATL-5"])
    assert _answers_match(store, out, grant, home, QUESTIONS) > 0


def test_a_fenced_item_of_a_selection_stays_out_of_its_held_export(
    store: Path, home: Home, tmp_path: Path
) -> None:
    """Fencing ATL-1, one of SELECT's items, leaves it out of the region and the file. A selection's export
    is always sealed as held (its lines read the home, and the export holds none of them), so it is checked
    as the nodes it holds, and it still answers the same."""
    fence(store, "f", ["Ticket:ATL-1"])
    grant = granted(store, home, SELECT, "sel.toml")
    out = tmp_path / "sel.rl"
    done = export_region(store, grant, home, out)
    assert '"members":"as held"' in done.region.rule
    assert_nothing_fenced(out, ["Ticket:ATL-1"])
    with Store.open(out) as ex:
        scope = compile_scope(grant.scope(), ex.schema)
        found, _ids = region.open_region(ex, scope)
        assert region.members(ex, found.id) == {"Project:BCN": None, "Ticket:ATL-2": None}
        assert region.drift(ex, scope).none
    assert _answers_match(store, out, grant, home, QUESTIONS) > 0


def test_a_fenced_second_start_seals_a_walk_export_as_held(store: Path, home: Home, tmp_path: Path) -> None:
    """CHAIN walks from ATL-2 and ATL-5. With ATL-5 fenced it starts no walk and is in neither the region
    nor the file, so the rule, walked on the export's own data, names a start the export lacks: the fence
    itself seals the export as held. The same rule with no fence exports unsealed."""
    plain = export_region(store, granted(store, home, CHAIN, "chain.toml"), home, tmp_path / "plain.rl")
    assert "as held" not in plain.region.rule
    fence(store, "f", ["Ticket:ATL-5"])
    grant = granted(store, home, CHAIN, "chain.toml")
    out = tmp_path / "chain.rl"
    done = export_region(store, grant, home, out)
    assert '"members":"as held"' in done.region.rule
    assert_nothing_fenced(out, ["Ticket:ATL-5"])
    with Store.open(out) as ex:
        scope = compile_scope(grant.scope(), ex.schema)
        found, _ids = region.open_region(ex, scope)
        assert region.members(ex, found.id) == {"Ticket:ATL-2": 0, "Ticket:ATL-1": 1}
        assert region.drift(ex, scope).none
    assert _answers_match(store, out, grant, home, QUESTIONS) > 0


def test_a_fence_the_walk_goes_around_keeps_the_export_unsealed(
    store: Path, home: Home, tmp_path: Path
) -> None:
    """With the project's links ATL-5 is still two steps from ATL-2 without ATL-1: the export walks."""
    fence(store, "f", ["Ticket:ATL-1"])
    grant = granted(store, home, TWO_TICKETS)
    done = export_region(store, grant, home, tmp_path / "two.rl")
    assert "as held" not in done.region.rule
    assert_nothing_fenced(tmp_path / "two.rl", ["Ticket:ATL-1"])


def test_a_fenced_start_is_sealed_and_never_named(store: Path, home: Home, tmp_path: Path) -> None:
    fence(store, "f", ["Ticket:ATL-2"])
    grant = granted(store, home, TWO_TICKETS)
    out = tmp_path / "two.rl"
    done = export_region(store, grant, home, out)
    assert done.region.start == ()
    assert '"start":{"count":1,"sha256":' in done.region.rule
    assert_nothing_fenced(out, ["Ticket:ATL-2"])


def test_a_held_export_refuses_a_node_planted_in_it(store: Path, home: Home, tmp_path: Path) -> None:
    fence(store, "f", ["Ticket:ATL-1"])
    grant = granted(store, home, SELECT, "sel.toml")
    out = tmp_path / "sel.rl"
    done = export_region(store, grant, home, out)
    assert '"members":"as held"' in done.region.rule
    with Store.open(out, read_only=False) as ex:
        ex.run("CREATE (n:Ticket {_id: 'Ticket:ZZZ-1', key: 'ZZZ-1', title: 'planted'})")
        moved = region.drift(ex, compile_scope(grant.scope(), ex.schema))
    assert moved.joined == ["Ticket:ZZZ-1"]


def test_a_selection_exports_held_and_its_lines_stay_home(store: Path, home: Home, tmp_path: Path) -> None:
    grant = granted(store, home, SELECT, "sel.toml")
    out = tmp_path / "sel.rl"
    done = export_region(store, grant, home, out)
    assert '"members":"as held"' in done.region.rule
    assert '"select":{"sha256":' in done.region.rule
    data = raw(out)
    assert b"project ATL" not in data
    assert b"Ticket:ATL-5" not in data  # the except line's id, and not a member
    with Store.open(out) as ex:
        scope = compile_scope(grant.scope(), ex.schema)
        assert region.drift(ex, scope).none
    assert _answers_match(store, out, grant, home, QUESTIONS) > 0


def test_an_export_of_a_region_written_before_a_fence_is_refused(
    store: Path, home: Home, tmp_path: Path
) -> None:
    """The region must be narrowed first (issuing a grant or ``region add`` does it)."""
    grant = granted(store, home, TWO_TICKETS)
    fence(store, "f", ["Ticket:ATL-5"])
    with pytest.raises(RegionError) as refused:
        export_region(store, grant, home, tmp_path / "two.rl")
    assert "keeps 1 of its items out of every region" in str(refused.value)
    assert "ATL-5" not in str(refused.value)
    assert not (tmp_path / "two.rl").exists()
