"""Fewer store opens on a demo start, with the same grants (measured in
bench/results/install-timing-2026-12-05/README.md).

Opening world v2's store costs Relate about 0.6 s. Before, each grant opened the store twice (once to
check its scope and read the store's id, once in ``region.ensure`` to find its region stored), the demo
read the store's id in a session of its own first, and found the regions of ``scopes/v2`` still to
store in a third. Now:

1. ``grants_for_store`` checks every scope, reads the id and finds which regions are stored in one
   read-only session; only a region that is missing, stale or shows a fenced item goes on to
   ``region.ensure``. ``grant_for_store`` is the same for one request. What a grant binds and what any
   check refuses does not move.
2. The demo issues its two grants together; on a first run (no grant file for either agent) it does not
   read the store's id on its own first, and keeps the id the grants carry for ``store_id_of``, keyed by
   the file's path, size and modification time, so a replaced store is read again.
3. ``regions_due`` finds the regions still to store and keeps the store's id from the same session.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from ratchet_core.caveats import CaveatKind

from edgewise import Edgewise, EdgewiseError, Grant, GrantError, Home, Store, grant_for_store
from edgewise.demo import seed as demo_seed
from edgewise.demo.seed import ensure_grants, regions_due, store_id_of, store_regions
from edgewise.demo.worlds import V2
from edgewise.embed import HashEmbedder
from edgewise.grants import GrantRequest, grant_status, grants_for_store, verify_grant
from edgewise.graphio import Workspace, write_store
from edgewise.region import add, load
from edgewise.resources import shipped
from edgewise.scope import Scope, ScopeError
from tests.conftest import DIMS, ROOT, SCOPES, build_store, v2_schema

V2_SCOPES = ROOT / "scopes" / "v2"
DEMO = {agent: shipped(f) for agent, f in V2.agents.items()}


def counting_opens(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Every ``Store.open`` from here on, as its ``read_only``."""
    opened: list[bool] = []
    real = Store.open.__func__  # type: ignore[attr-defined]

    def counted(cls: type[Store], path: Any, *, read_only: bool = True, **kw: Any) -> Store:
        opened.append(read_only)
        return real(cls, path, read_only=read_only, **kw)  # type: ignore[no-any-return]

    monkeypatch.setattr(Store, "open", classmethod(counted))
    return opened


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """The test world, with the regions of scopes/no-people, open and project-only stored."""
    return build_store(tmp_path / "work.rl")


@pytest.fixture(autouse=True)
def no_kept_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts as a new process does: no store id kept."""
    monkeypatch.setattr(demo_seed, "_STORE_IDS", {})


def action_caveats(grant: Grant) -> list[tuple[str, str]]:
    """Every caveat of a grant's token but its expiry and the agent it is bound to (the agent is a new
    key in each home): what the grant lets its holder do, and on which store, scope and region."""
    skip = {CaveatKind.EXPIRES_AT, CaveatKind.BOUND_TO}
    return sorted(
        (c.kind.value, json.dumps(dict(c.params), sort_keys=True, default=str))
        for c in grant.token.caveats
        if c.kind not in skip
    )


def renamed(scope_file: Path, folder: Path, new_id: str) -> Path:
    """``scope_file`` under another scope id, so its region is not stored yet."""
    text = scope_file.read_text(encoding="utf-8")
    old_id = Scope.from_toml(text).id
    out = folder / f"{new_id}.toml"
    out.write_text(text.replace(f'id = "{old_id}"', f'id = "{new_id}"', 1), encoding="utf-8")
    return out


# 1. One read of the store per grant -------------------------------------------------------------------------


def test_a_grant_on_a_stored_region_opens_the_store_once(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = counting_opens(monkeypatch)
    grant = grant_for_store(
        Home(tmp_path / "h"), store, agent="a", scope_path=SCOPES / "no-people.toml", ttl_seconds=60
    )
    assert opened == [True]  # was [True, True]: the scope check, then region.ensure's own read
    assert grant.store_id == "test-store"


def test_a_missing_region_still_goes_through_ensure_and_is_written(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope_file = renamed(SCOPES / "no-people.toml", tmp_path, "fresh")
    opened = counting_opens(monkeypatch)
    grant = grant_for_store(Home(tmp_path / "h"), store, agent="a", scope_path=scope_file, ttl_seconds=60)
    assert opened == [True, True, False]  # the check, then region.ensure: its read and its writer
    with Store.open(store) as st:
        stored = load(st, grant.region_id)
    assert stored is not None
    opened.clear()
    grant_for_store(Home(tmp_path / "h"), store, agent="a", scope_path=scope_file, ttl_seconds=60)
    assert opened == [True]


def test_a_region_that_shows_a_fenced_item_is_narrowed_as_before(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored region holding an item a fence now keeps out goes to region.ensure, which narrows it:
    the one-session check is ensure's own."""
    from edgewise.region import members
    from tests.test_fences import fence

    with Store.open(store) as st:
        scope = Scope.load(SCOPES / "open.toml")
        held = sorted(members(st, scope.region_id))
    item = next(i for i in held if i.startswith("Ticket:"))
    fence(store, "f1", [item])
    opened = counting_opens(monkeypatch)
    grant = grant_for_store(
        Home(tmp_path / "h"), store, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=60
    )
    assert opened == [True, True, False]  # found showing a fenced item: ensure narrows it
    with Store.open(store) as st:
        assert item not in members(st, grant.region_id)
    with Edgewise.open(store, grant=grant, home=Home(tmp_path / "h")) as ew, pytest.raises(EdgewiseError):
        ew.walk(item)


def test_a_batch_binds_what_one_grant_at_a_time_binds(store: Path, tmp_path: Path) -> None:
    one, many = Home(tmp_path / "one"), Home(tmp_path / "many")
    wanted = [
        GrantRequest("a", SCOPES / "no-people.toml", 600),
        GrantRequest("b", SCOPES / "open.toml", 1200, human="someone", write=True),
        GrantRequest("c", SCOPES / "project-only.toml", 60, brief=True, propose=True),
    ]
    batch = grants_for_store(many, store, wanted)
    for w, got in zip(wanted, batch, strict=True):
        single = grant_for_store(
            one,
            store,
            agent=w.agent,
            scope_path=w.scope_path,
            ttl_seconds=w.ttl_seconds,
            human=w.human,
            write=w.write,
            brief=w.brief,
            propose=w.propose,
        )
        for field in ("agent", "store_id", "scope_id", "scope_digest", "region_id", "scope_toml"):
            assert getattr(got, field) == getattr(single, field), field
        assert got.tools == single.tools
        assert got.call_args() == single.call_args()
        assert action_caveats(got) == action_caveats(single)
        assert got.token.root_id.startswith(f"human:{w.human}:")
        assert single.token.root_id.startswith(f"human:{w.human}:")
        assert abs(got.expires_at - single.expires_at) < 5
        assert abs(got.expires_at - (time.time() + w.ttl_seconds)) < 30
        verify_grant(many, got)
        assert grant_status(many, got) == "active"
        assert Grant.load(many.grant_path(w.agent, got.scope_id, got.store_id)).token_id == got.token_id
    # Each home signs with its own secret: a grant from one is refused by the other.
    with pytest.raises(GrantError):
        verify_grant(one, batch[0])


def test_a_bad_scope_file_in_a_batch_writes_no_region_and_issues_no_grant(
    store: Path, tmp_path: Path
) -> None:
    good = renamed(SCOPES / "no-people.toml", tmp_path, "fresh")
    bad = tmp_path / "bad.toml"
    bad.write_text('id = "bad"\nlabels = ["NoSuchLabel"]\n', encoding="utf-8")
    home = Home(tmp_path / "h")
    with pytest.raises(ScopeError):
        grants_for_store(home, store, [GrantRequest("a", good, 60), GrantRequest("b", bad, 60)])
    with Store.open(store) as st:
        assert load(st, Scope.load(good).region_id) is None
    assert not (home.root / "grants").exists()


def test_a_grant_for_another_store_is_refused_after_the_batch(store: Path, tmp_path: Path) -> None:
    """The store id a batch reads is the store's own: a walker on another store refuses the grant."""
    other = build_store(tmp_path / "other.rl", store_id="other-store")
    home = Home(tmp_path / "h")
    [grant] = grants_for_store(home, store, [GrantRequest("a", SCOPES / "open.toml", 60)])
    with pytest.raises(EdgewiseError):
        Edgewise.open(other, grant=grant, home=home)


# 2. The demo's grants ---------------------------------------------------------------------------------------


@pytest.fixture
def demo_store(v2_store_path: Path, tmp_path: Path) -> Path:
    """World v2 as ``build_v2`` leaves it: the demo agents' regions stored."""
    path = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_store_path, path)
    add(path, list(DEMO.values()))
    return path


def test_a_first_run_opens_the_store_once_for_both_grants_and_keeps_its_id(
    demo_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "h")
    opened = counting_opens(monkeypatch)
    grants = ensure_grants(home, demo_store, DEMO)
    assert opened == [True]  # was 5: the id, then two per grant
    assert list(grants) == list(DEMO)
    assert len({g.store_id for g in grants.values()}) == 1
    opened.clear()
    assert ensure_grants(home, demo_store, DEMO) == grants  # the same grants, reused
    assert store_id_of(demo_store) == next(iter(grants.values())).store_id
    assert opened == []  # the id the grants carried was kept


def test_a_later_start_reads_the_id_and_reuses_the_grants(
    demo_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "h")
    first = ensure_grants(home, demo_store, DEMO)
    monkeypatch.setattr(demo_seed, "_STORE_IDS", {})  # a new process
    opened = counting_opens(monkeypatch)
    again = ensure_grants(home, demo_store, DEMO)
    assert opened == [True]  # the store's id, nothing for the grants
    assert {a: g.token_id for a, g in again.items()} == {a: g.token_id for a, g in first.items()}


def test_an_expired_grant_is_issued_again_with_the_other_kept(
    demo_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "h")
    first = ensure_grants(home, demo_store, DEMO)
    short = grant_for_store(home, demo_store, agent="demo", scope_path=DEMO["demo"], ttl_seconds=0.01)
    time.sleep(0.05)
    assert grant_status(home, short) != "active"
    again = ensure_grants(home, demo_store, DEMO)
    assert again["demo"].token_id not in (first["demo"].token_id, short.token_id)
    assert grant_status(home, again["demo"]) == "active"
    assert again["demo-scoped"].token_id == first["demo-scoped"].token_id


def test_the_demo_grants_allow_brief_and_an_older_one_is_issued_again_with_it(
    demo_store: Path, tmp_path: Path
) -> None:
    """A home that holds an active demo grant from before brief: the grant is issued again with brief,
    for no longer than the old one had left, with its scope and the rest of its tools; the old token is
    revoked, and the receipts kept under it stay in the log, which still verifies."""
    from edgewise import audit
    from edgewise.demo.seed import seeded
    from edgewise.grants import BRIEF_TOOL, TOOLS, list_grants

    home = Home(tmp_path / "h")
    assert all(BRIEF_TOOL in g.tools for g in ensure_grants(home, demo_store, DEMO).values())
    old = grant_for_store(
        home, demo_store, agent="demo-scoped", scope_path=DEMO["demo-scoped"], ttl_seconds=600
    )
    assert old.tools == TOOLS
    with Edgewise.open(demo_store, grant=old, home=home) as ew:
        ew.answer("Nothing yet.", [], session=ew.start("What is open?"))
    held = list_grants(home)
    kept = ensure_grants(home, demo_store, DEMO)
    new = kept["demo-scoped"]
    assert new.tools == (*TOOLS, BRIEF_TOOL)
    assert (new.scope_id, new.scope_digest, new.region_id, new.budget) == (
        old.scope_id, old.scope_digest, old.region_id, old.budget,
    )  # fmt: skip
    assert old.expires_at - 2 <= new.expires_at <= old.expires_at
    assert grant_status(home, old) == "revoked"
    assert grant_status(home, new) == "active"
    assert ensure_grants(home, demo_store, DEMO) == kept  # issued again once, then reused
    assert any(r.token_id == old.token_id for r in audit.read_receipts(home.audit_path))
    assert audit.verify(home.audit_path).ok
    assert seeded(home, kept, held)  # the walks under the old token still count


def test_a_narrowed_demo_grant_is_never_widened_to_add_brief(demo_store: Path, tmp_path: Path) -> None:
    from edgewise.demo.seed import _with_brief

    home = Home(tmp_path / "h")
    old = grant_for_store(home, demo_store, agent="demo", scope_path=DEMO["demo"], ttl_seconds=600)
    narrowed = dataclasses.replace(old, narrowed_from=(old.binding,))
    assert _with_brief(narrowed, DEMO["demo"]) is None
    assert _with_brief(old, DEMO["demo-scoped"]) is None  # another scope text: not this grant's
    assert _with_brief(old, DEMO["demo"]) is not None


def test_a_replaced_store_is_read_again_and_gets_grants_of_its_own(
    demo_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kept id is keyed by the file: another store written to the same path is read again, and the
    grants on it are bound to its id, never the old store's grants reused."""
    home = Home(tmp_path / "h")
    old = ensure_grants(home, demo_store, DEMO)
    old_id = next(iter(old.values())).store_id
    other = tmp_path / "other.rl"
    write_store(build_v2_workspace(), other, v2_schema(), HashEmbedder(DIMS), store_id="another-world")
    add(other, list(DEMO.values()))
    shutil.copyfile(other, demo_store)
    opened = counting_opens(monkeypatch)
    new = ensure_grants(home, demo_store, DEMO)
    assert opened == [True, True]  # the new store's id, then one session for both grants
    assert {g.store_id for g in new.values()} == {"another-world"} != {old_id}
    assert all(g.token_id not in {o.token_id for o in old.values()} for g in new.values())
    assert store_id_of(demo_store) == "another-world"


def build_v2_workspace() -> Workspace:
    from edgewise.demo.generate_v2 import build_world

    return build_world(7, 0.25).workspace


# 3. The regions still to store, and the id with them --------------------------------------------------------


def test_regions_due_keeps_the_id_so_a_later_start_opens_once_for_both(
    demo_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "h")
    store_regions(home, demo_store, V2_SCOPES)
    ensure_grants(home, demo_store, DEMO)
    monkeypatch.setattr(demo_seed, "_STORE_IDS", {})  # a new process: a later demo start
    opened = counting_opens(monkeypatch)
    assert regions_due(demo_store, V2_SCOPES) == []
    ensure_grants(home, demo_store, DEMO)
    assert opened == [True]  # was two: the regions' check, and the id on its own


def test_store_regions_writes_what_regions_due_found(demo_store: Path, tmp_path: Path) -> None:
    due = regions_due(demo_store, V2_SCOPES)
    assert len(due) == len(list(V2_SCOPES.glob("*.toml")))
    written = store_regions(Home(tmp_path / "h"), demo_store, V2_SCOPES, due)
    assert sorted(written) == sorted(Scope.load(f).region_id for f in due)
    assert regions_due(demo_store, V2_SCOPES) == []
    # Writing them changed the file; the check after it read the id again, kept under the new key.
    key = demo_seed._stat_key(demo_store)
    assert key is not None
    assert key in demo_seed._STORE_IDS
