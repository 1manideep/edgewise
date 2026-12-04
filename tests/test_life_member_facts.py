"""The store's facts are read per region (G10): a fact about an item the region cannot see is dropped before
it is checked, so it neither refuses the region nor moves the region's digests.

``resolve.store_facts(store, members)`` drops a stored fact whose subject is an item id outside ``members``
before anything else; ``store_facts(store)`` still checks every node, as every other caller expects. The
world is the test store with the ``atl`` region (Project:ATL, its three tickets and docs/export.md); the
rest of the store (BCN, the people, the commit and the decision) is what that region hides.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import cast
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store
from edgewise.embed import HashEmbedder
from edgewise.export import export_region
from edgewise.grants import Grant
from edgewise.lifecycle.facts import Fact, Op, fact_problem, facts_digest, shortcut_subject
from edgewise.lifecycle.log import LifecycleLogError
from edgewise.lifecycle.resolve import LifeSource, RegionContext, store_facts
from edgewise.lifecycle.view import LifeView
from edgewise.render import render
from edgewise.scope import compile_scope
from edgewise.walker import LIFE_LOG_FAILS
from tests.conftest import DIMS, build_store
from tests.test_walker_life import ATL_SCOPE, MEMBERS

AS_OF = "2026-12-01"
HIDDEN = (
    "Project:BCN",
    "Ticket:BCN-3",
    "Ticket:BCN-4",
    "Person:ana",
    "Person:kofi",
    "Commit:a1b2c3d",
    "Decision:D-1",
    "Ticket:GONE-1",  # an id the store does not hold reads as a hidden one
)
UNNORMALIZED = "Status Page  Runbook"  # a pin topic as a title is written, not as topic words
# The facts about members every world here starts with, so the region's view is not empty.
MEMBER_FACTS = (
    ("Ticket:ATL-5", "replaced_by", "set", "Ticket:ATL-1"),
    ("Ticket:ATL-2", "status", "set", "outdated"),
    ("Ticket:ATL-1", "tier", "set", "truth"),
)
_SEQ = count(1)
SESSION = re.compile(r"\bsession [0-9a-f]{8}\b")  # a session id is random; nothing else may differ


def fact(subject: str, field: str, op: str, value: str) -> dict[str, object]:
    """An ``EwFact`` row as a note import writes it, with a seq no other row in these tests uses."""
    made = Fact(
        seq=next(_SEQ),
        source="note",
        actor="notes",
        subject=subject,
        field=field,
        op=cast(Op, op),
        value=value,
    )
    return made.store_props()


def plant(path: Path, rows: Iterable[dict[str, object]]) -> None:
    with Store.open(path, read_only=False) as st_:
        st_.add_facts(list(rows))


def unplant(path: Path, subjects: Iterable[str]) -> None:
    with Store.open(path, read_only=False) as st_:
        for subject in sorted(set(subjects)):
            st_.run("MATCH (f:EwFact {subject: $s}) DETACH DELETE f", {"s": subject})


@dataclass
class World:
    path: Path
    scope: Path
    home: Home
    grant: Grant

    def open(self) -> Edgewise:
        return Edgewise.open(
            self.path, grant=self.grant, home=self.home, embedder=HashEmbedder(DIMS), as_of=AS_OF
        )

    def digests(self) -> tuple[str, str]:
        """The stored-facts digest a region's ``LifeSource`` keys its view and cache on, and the view's life
        digest, both from the source the walker holds."""
        with Store.open(self.path, read_only=True) as st_:
            ctx = RegionContext.open(st_, compile_scope(self.grant.scope(), st_.schema))
            source = LifeSource(self.home, ctx, as_of=AS_OF, use_cache=False)
            view = source.view()
            stored = source._stored_digest  # the cache key's "facts" part (resolve._cache_key)
            assert stored is not None
            assert stored == facts_digest(store_facts(st_, ctx.members))
        return stored, view.life_digest


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("member-facts") / "w.rl")


def make_world(base: Path, root: Path, *, facts: bool = True) -> World:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "w.rl"
    shutil.copyfile(base, path)
    scope = root / "atl.toml"
    scope.write_text(ATL_SCOPE)
    home = Home(root / "home")
    grant = grant_for_store(home, path, agent="life", scope_path=scope, ttl_seconds=600, brief=True)
    if facts:
        plant(path, [fact(*f) for f in MEMBER_FACTS])
    return World(path, scope, home, grant)


@pytest.fixture
def world(base: Path, tmp_path: Path) -> World:
    return make_world(base, tmp_path / "world")


def test_the_hidden_ids_are_hidden(world: World) -> None:
    with world.open() as ew:
        assert ew.members == MEMBERS
    assert not MEMBERS & set(HIDDEN)


# (a) and (b): a malformed fact refuses only the regions it is about -----------------------------------------


def test_a_malformed_fact_about_a_hidden_item_no_longer_refuses_the_region(world: World) -> None:
    bad = fact("Ticket:BCN-4", "pin", "set", UNNORMALIZED)
    assert fact_problem(Fact.from_store_props(bad)) is not None  # malformed, as the store holds it
    before = world.digests()
    plant(world.path, [bad])
    with Store.open(world.path, read_only=True) as st_:
        with pytest.raises(LifecycleLogError):
            store_facts(st_)  # every node checked: the store as a whole still fails closed
        whole = RegionContext.open(st_, compile_scope(world.grant.scope(), st_.schema))
        assert {f.subject for f in store_facts(st_, whole.members)} == {s for s, *_ in MEMBER_FACTS}
    assert world.digests() == before
    with world.open() as ew:
        assert ew.life_view is not None
        s = ew.start()
        result = ew.find("ATL-5", session=s)
        assert "Ticket:ATL-1" in [n.id for n in result.nodes]  # the member facts still apply
        assert "BCN" not in render(result)


def test_the_same_fact_about_a_member_still_refuses(world: World) -> None:
    plant(world.path, [fact("Ticket:ATL-1", "pin", "set", UNNORMALIZED)])
    with Store.open(world.path, read_only=True) as st_:
        ctx = RegionContext.open(st_, compile_scope(world.grant.scope(), st_.schema))
        with pytest.raises(LifecycleLogError) as refused:
            store_facts(st_, ctx.members)
        assert len(refused.value.problems) == 1
        with pytest.raises(LifecycleLogError):
            LifeSource(world.home, ctx, as_of=AS_OF, use_cache=False).view()
    with pytest.raises(EdgewiseError, match=LIFE_LOG_FAILS):
        world.open()


def test_a_subject_that_is_no_item_id_still_refuses_every_region(world: World) -> None:
    """A node about no item is the same for every region, so failing closed on it tells no region about
    another; only an item id outside the region is dropped unread."""
    with Store.open(world.path, read_only=False) as st_:
        st_.run(
            "CREATE (f:EwFact) SET f = $row",
            {"row": {**fact("Ticket:ATL-1", "status", "set", "outdated"), "subject": "not an id"}},
        )
    with Store.open(world.path, read_only=True) as st_, pytest.raises(LifecycleLogError):
        store_facts(st_, MEMBERS)
    with pytest.raises(EdgewiseError, match=LIFE_LOG_FAILS):
        world.open()


def test_a_malformed_shortcut_still_refuses_the_region(world: World) -> None:
    plant(world.path, [fact(shortcut_subject("people"), "shortcut", "set", "Person <-ASSIGNED_TO- Ticket")])
    with Store.open(world.path, read_only=False) as st_:
        st_.run("MATCH (f:EwFact {field: 'shortcut'}) SET f.op = 'add'")  # damaged after it was written
    with Store.open(world.path, read_only=True) as st_, pytest.raises(LifecycleLogError):
        store_facts(st_, MEMBERS)


# (c): what a region hides moves none of its digests ---------------------------------------------------------

FIELDS = st.sampled_from(
    [
        ("status", "set", st.sampled_from(["outdated", "live"])),
        ("replaced_by", "set", st.sampled_from(sorted(MEMBERS) + list(HIDDEN))),
        ("same_as", "set", st.sampled_from(sorted(MEMBERS))),
        ("conflict", "add", st.sampled_from(sorted(MEMBERS))),
        ("alias", "add", st.sampled_from(["Atlas", "Board plan", "ATL-1"])),
        ("pin", "set", st.sampled_from(["export", UNNORMALIZED, "Status page"])),
        ("tier", "set", st.sampled_from(["truth", "draft"])),
        ("tag", "add", st.sampled_from(["export", "queue"])),
        ("expires", "set", st.sampled_from(["2026-11-01", "2027-01-01", "next week"])),
    ]
)


@st.composite
def hidden_facts(draw: st.DrawFn) -> list[tuple[str, str, str, str]]:
    out = []
    for _ in range(draw(st.integers(1, 6))):
        field, op, values = draw(FIELDS)
        out.append((draw(st.sampled_from(HIDDEN)), field, op, draw(values)))
    return out


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(first=hidden_facts(), then=hidden_facts())
def test_facts_about_hidden_items_never_move_the_regions_digests(
    base: Path,
    tmp_path_factory: pytest.TempPathFactory,
    first: list[tuple[str, ...]],
    then: list[tuple[str, ...]],
) -> None:
    w = make_world(base, tmp_path_factory.mktemp("g10"))
    before = w.digests()
    assert before[1] != LifeView.EMPTY.life_digest  # the member facts give a view to move
    plant(w.path, [fact(*f) for f in first])  # added
    assert w.digests() == before
    unplant(w.path, {f[0] for f in first})
    plant(w.path, [fact(*f) for f in then])  # changed
    assert w.digests() == before
    unplant(w.path, {f[0] for f in then})  # removed
    assert w.digests() == before
    with w.open() as ew:
        assert ew.life_view is not None
        assert ew.life_view.life_digest == before[1]


# (d): a store with no facts is the store it was -----------------------------------------------------------


def test_a_store_without_facts_reads_as_before(base: Path, tmp_path: Path) -> None:
    w = make_world(base, tmp_path / "plain", facts=False)
    with Store.open(w.path, read_only=True) as st_:
        assert store_facts(st_) == store_facts(st_, MEMBERS) == ()
        ctx = RegionContext.open(st_, compile_scope(w.grant.scope(), st_.schema))
        assert LifeSource(w.home, ctx, as_of=AS_OF, use_cache=False).view() is LifeView.EMPTY
    texts = []
    for enabled in ("auto", "off"):
        with mock.patch.dict("os.environ", {"EDGEWISE_LIFECYCLE_ENABLED": enabled}), w.open() as ew:
            assert ew.life_view is None
            s = ew.start()
            texts.append([render(ew.find(t, k=5, session=s)) for t in ("export worker", "ATL-2", "queue")])
    assert [[SESSION.sub("session <id>", x) for x in run] for run in texts[:1]] == [
        [SESSION.sub("session <id>", x) for x in run] for run in texts[1:]
    ]


# (e): without members, every caller reads what it read before ----------------------------------------------


def test_without_members_every_fact_is_read_and_checked(world: World) -> None:
    plant(world.path, [fact("Ticket:BCN-3", "status", "set", "outdated")])
    with Store.open(world.path, read_only=True) as st_:
        every = store_facts(st_)
        mine = store_facts(st_, MEMBERS)
        everything = store_facts(st_, frozenset(HIDDEN) | MEMBERS)
    assert {f.subject for f in every} == {s for s, *_ in MEMBER_FACTS} | {"Ticket:BCN-3"}
    assert mine == tuple(f for f in every if f.subject in MEMBERS)
    assert everything == every


def _export(w: World, out: Path) -> list[dict[str, object]]:
    export_region(w.path, w.grant, w.home, out)
    with Store.open(out, read_only=True) as ex:
        return ex.fact_rows()


def test_an_export_carries_exactly_the_member_facts(base: Path, tmp_path: Path) -> None:
    plain = make_world(base, tmp_path / "plain")
    want = _export(plain, tmp_path / "out" / "plain.rl")
    assert want
    assert {r["subject"] for r in want} <= MEMBERS
    assert {r["source"] for r in want} == {"export"}
    hidden = make_world(base, tmp_path / "hidden")
    plant(
        hidden.path,
        [
            fact("Ticket:BCN-4", "status", "set", "outdated"),
            fact("Ticket:BCN-3", "replaced_by", "set", "Ticket:ATL-1"),
            fact("Project:BCN", "same_as", "set", "Project:ATL"),
            fact("Ticket:BCN-4", "pin", "set", UNNORMALIZED),  # malformed: it once stopped the export
        ],
    )
    assert _export(hidden, tmp_path / "out" / "hidden.rl") == want
