"""The walker's tools under the lifecycle (spec sections 2.5, 7.2 to 7.5, 10.3, 12.3 and 14).

Every tool is run with outdated, redirected, fenced and missing ids on the demo world's Atlas region
(``Project:ATL`` and its four neighbours), and the guarantees the spec states are checked as properties:

* a fenced item is never returned, named, counted or stepped on, and every refusal about it reads word for
  word as one about an id the store lacks;
* live search shows kept members only, and every redirect it writes names a successor it shows;
* history lifts the outdated half of the mask, never a fence;
* a store with no facts reads byte for byte as one with lifecycle off.
"""

from __future__ import annotations

import itertools
import json
import re
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, lifecycle
from edgewise.embed import HashEmbedder
from edgewise.relate_world import leaks
from edgewise.relate_world.leaks import LifeCanary
from edgewise.render import (
    dead_line,
    life_date,
    now_outdated_line,
    redirect_line,
    render,
    skipped_hits_line,
    skipped_links_line,
)
from edgewise.trace import TraceLog, Tracer
from edgewise.walker import HISTORY_NOT_BOOL, KEY_NOT_HERE, LIFE_LOG_FAILS, WITHDRAWN_FAILS
from tests.conftest import DIMS, build_store

AS_OF = "2026-12-01"
MEMBERS = frozenset({"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5", "Doc:docs/export.md"})
NOWHERE = "Ticket:NOPE-9"
ATL_SCOPE = """id = "atl"
labels = ["Project", "Ticket", "Doc"]

[region]
start = ["Project:ATL"]
depth = 1

[relationships]
IN_PROJECT = "both"
REFERENCES = "both"
DUPLICATES = "both"
BLOCKS = "both"

[properties]
Ticket = ["key", "title", "status"]
"""


@dataclass
class Atlas:
    path: Path
    scope: Path
    home: Home
    sid: str

    def mark(self, subject: str, field: str, value: str = "", *, at: str = "", op: str = "set") -> None:
        lifecycle.mark(self.home, self.sid, subject, field, value, op=op, at=at)  # type: ignore[arg-type]

    def fence(self, *ids: str) -> None:
        """Fence ``ids`` as a private folder does (``EwFence``), the way lane I's harness plants it."""
        leaks.plant_life(self.path, [LifeCanary("fence", (), (), (), (), (), fenced=tuple(ids))])

    def open(self, agent: str = "life", **options: Any) -> Edgewise:
        """A walker on this world; a second grant for the same agent revokes the first, so two walkers open
        at once need two agents."""
        options.setdefault("as_of", AS_OF)
        grant = grant_for_store(
            self.home, self.path, agent=agent, scope_path=self.scope, ttl_seconds=600, brief=True
        )
        return Edgewise.open(self.path, grant=grant, home=self.home, embedder=HashEmbedder(DIMS), **options)


_BUILT: dict[str, Path] = {}


@pytest.fixture
def atlas(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Atlas:
    if "store" not in _BUILT:
        _BUILT["store"] = build_store(tmp_path_factory.mktemp("atlas") / "w.rl")
    path = tmp_path / "w.rl"
    if _BUILT["store"].is_dir():
        shutil.copytree(_BUILT["store"], path)
    else:
        shutil.copyfile(_BUILT["store"], path)
    scope = tmp_path / "atl.toml"
    scope.write_text(ATL_SCOPE)
    with Store.open(path, read_only=True) as st_:
        sid = st_.meta.store_id
    return Atlas(path, scope, Home(tmp_path / "home"), sid)


@contextmanager
def counted() -> Iterator[None]:
    """Session and answer ids from a counter, so two runs compare byte for byte."""
    count = itertools.count(1)
    with mock.patch("secrets.token_hex", lambda nbytes=32: f"{next(count):0{2 * nbytes}x}"):
        yield


def receipts(home: Home, tool: str) -> list[dict[str, Any]]:
    out = []
    for line in home.audit_path.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("decision") == "RESULT" and rec.get("tool_name") == tool:
            out.append(json.loads(rec["args_digest"]))
    return out


def ids_of(result: Any) -> list[str]:
    return [n.id for n in result.nodes]


def text_of(result: Any) -> str:
    return f"{render(result)}\n{result.model_dump_json()}"


# The empty view: today's code path, byte for byte (spec 14) -------------------------------------------------


def _transcript(ew: Edgewise) -> list[str]:
    out: list[str] = []
    s = ew.start("export")
    calls: list[Callable[[], Any]] = [
        lambda: ew.find("CSV export never finishes", k=4, session=s),
        lambda: ew.find("export worker", goal="what blocks it", session=s),
        lambda: ew.walk("Project:ATL", session=s),
        lambda: ew.walk("Ticket:ATL-1", goal="the design doc", session=s),
        lambda: ew.path("Ticket:ATL-5", "Doc:docs/export.md", session=s),
        lambda: ew.brief("What blocks the CSV export?", session=s),
        lambda: ew.answer("ATL-2 blocks it.", ["Ticket:ATL-1", "Ticket:ATL-2"], session=s),
    ]
    for call in calls:
        try:
            out.append(text_of(call()))
        except EdgewiseError as err:
            out.append(f"refused: {err}")
    return out


def test_no_facts_reads_exactly_as_lifecycle_off(atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    with counted(), atlas.open() as ew:
        assert ew.life_view is None
        on = _transcript(ew)
    on_receipts = [r for t in ("find", "walk", "path", "brief", "answer") for r in receipts(atlas.home, t)]
    assert all("life" not in r for r in on_receipts)
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_ENABLED", "off")
    with counted(), atlas.open() as ew:
        assert ew._life is None  # the package is never consulted with lifecycle off
        off = _transcript(ew)
    assert on == off


def test_trace_on_or_off_changes_no_byte(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
    with counted(), atlas.open(tracer=Tracer(enabled=True)) as ew:
        on = _transcript(ew)
    with counted(), atlas.open(tracer=Tracer(enabled=False)) as ew:
        off = _transcript(ew)
    assert on == off


# find -------------------------------------------------------------------------------------------------------


def test_find_swaps_an_outdated_hit_for_its_successor_with_one_line(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
    with atlas.open() as ew:
        assert ew.life_view is not None
        s = ew.start()
        live = ew.find("CSV export never finishes", k=3, session=s)
        assert "Ticket:ATL-5" not in ids_of(live)
        assert ids_of(live).count("Ticket:ATL-1") == 1
        line = redirect_line("Ticket:ATL-5", "Ticket:ATL-1", "Nov 15")
        assert line == "Ticket:ATL-5 is outdated, use Ticket:ATL-1 (replaced Nov 15)."
        assert line in (live.message or "")
        # the old id came back in this question, so a path may end on it (spec 7.5)
        ew.path("Ticket:ATL-5", "Ticket:ATL-1", session=s)
        old = ew.find("CSV export never finishes", k=3, session=ew.start(), history=True)
        assert "Ticket:ATL-5" in ids_of(old)
        assert line in (old.message or "")
    (rec,) = [r for r in receipts(atlas.home, "find") if r.get("life", {}).get("history")]
    assert rec["life"]["redirects"] == [["Ticket:ATL-5", "Ticket:ATL-1"]]
    first = receipts(atlas.home, "find")[0]["life"]
    assert first["redirects"] == [["Ticket:ATL-5", "Ticket:ATL-1"]]
    assert first["as_of"].startswith(AS_OF)
    assert set(first) == {"life_digest", "redirects", "as_of"}


def test_find_names_an_outdated_key_with_no_successor_and_shows_it_only_in_history(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-2", "status", "outdated", at="2026-11-12")
    with atlas.open() as ew:
        by_key = ew.find("ATL-2", session=ew.start())
        assert "Ticket:ATL-2" not in ids_of(by_key)
        assert dead_line("Ticket:ATL-2") in (by_key.message or "")
        # by its words: not indexed at all (spec 7.4 item 2), so not counted either
        words = ew.find("Move the export worker to a queue", k=5, session=ew.start())
        assert "Ticket:ATL-2" not in ids_of(words)
        assert "skipped" not in (words.message or "")
        history = ew.find("Move the export worker to a queue", k=5, session=ew.start(), history=True)
        assert "Ticket:ATL-2" in ids_of(history)
        assert dead_line("Ticket:ATL-2") in (history.message or "")


def test_a_successor_of_a_label_the_call_did_not_ask_for_is_skipped_and_counted(atlas: Atlas) -> None:
    atlas.mark("Doc:docs/export.md", "replaced_by", "Ticket:ATL-2")
    with atlas.open() as ew:
        result = ew.find("Export design", labels=["Doc"], session=ew.start())
        assert result.nodes == []
        assert skipped_hits_line(1) in (result.message or "")
        assert "Nothing matched." not in (result.message or "")
    assert receipts(atlas.home, "find")[-1]["life"]["skipped"] == 1


def test_find_goal_links_leave_outdated_neighbours_out(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-2", "status", "outdated")
    with atlas.open() as ew:
        result = ew.find("Export to CSV times out", goal="what blocks it", session=ew.start())
        assert ids_of(result)[0] == "Ticket:ATL-1"
        assert "Ticket:ATL-2" not in {e.node.id for e in result.neighbors}


def test_history_must_be_a_bool(atlas: Atlas) -> None:
    with atlas.open() as ew:
        with pytest.raises(EdgewiseError, match=HISTORY_NOT_BOOL):
            ew.find("export", session=ew.start(), history="yes")  # type: ignore[arg-type]
        # brief reads its arguments leniently (``brief_args``): an odd history is left out (false) and
        # its last line says so, rather than refusing the whole call.
        odd = ew.brief("export", session=ew.start(), history=1)  # type: ignore[arg-type]
        plain = ew.brief("export", session=ew.start())
        assert odd.text == plain.text + "\nLeft out history 1: it is true or false."


# walk, path, brief, answer, why -----------------------------------------------------------------------------


def test_walk_leaves_links_to_outdated_items_out_of_the_list_and_the_count(atlas: Atlas) -> None:
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL", labels=["Project"], session=s)
        before = ew.walk("Project:ATL", session=s)
    atlas.mark("Ticket:ATL-2", "status", "outdated")
    atlas.mark("Ticket:ATL-5", "status", "outdated")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL", labels=["Project"], session=s)
        after = ew.walk("Project:ATL", session=s)
        assert before.links is not None
        assert after.links == before.links - 2
        assert {"Ticket:ATL-2", "Ticket:ATL-5"}.isdisjoint(e.node.id for e in after.edges)
        assert skipped_links_line(2) in (after.message or "")
        ranked = ew.walk("Ticket:ATL-1", goal="the queue work", session=s)
        assert "Ticket:ATL-2" not in {e.node.id for e in ranked.edges}
        assert skipped_links_line(2) in (ranked.message or "")  # BLOCKS ATL-2 and DUPLICATES ATL-5
    assert skipped_links_line(1) == "1 link to an outdated item skipped."


def test_path_never_steps_through_an_outdated_item(atlas: Atlas) -> None:
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL-5 docs/export.md", k=5, session=s)
        assert ew.path("Ticket:ATL-5", "Doc:docs/export.md", session=s).path is not None
    atlas.mark("Ticket:ATL-1", "status", "outdated")
    atlas.mark("Project:ATL", "status", "outdated")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL-5 docs/export.md", k=5, session=s)
        blocked = ew.path("Ticket:ATL-5", "Doc:docs/export.md", session=s)
        assert blocked.path is None
        assert blocked.message is not None
        assert blocked.message.startswith("No allowed path within")


def test_brief_walks_kept_members_and_history_lifts_the_mask(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-2", "status", "outdated")
    with atlas.open() as ew:
        live = ew.brief("What blocks the export to CSV, ATL-1?", session=ew.start())
        assert "Ticket:ATL-2" not in ids_of(live)
        assert "ATL-2" not in live.text
        old = ew.brief("What blocks the export to CSV, ATL-1?", session=ew.start(), history=True)
        assert "Ticket:ATL-2" in ids_of(old)
    life = [r["life"] for r in receipts(atlas.home, "brief")]
    assert [x.get("history", False) for x in life] == [False, True]


def test_brief_search_anchor_through_a_pointer_says_so(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
    with atlas.open() as ew:
        result = ew.brief("CSV export never finishes", session=ew.start())
        assert "Ticket:ATL-5" not in ids_of(result)
        if "Ticket:ATL-1" in ids_of(result):
            assert redirect_line("ATL-5", "ATL-1", "Nov 15") in result.text
            assert result.message is None


def test_why_says_which_cited_items_are_outdated_now(atlas: Atlas) -> None:
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL-1 ATL-2", k=2, session=s)
        answer_id = ew.answer("ATL-2 blocks it.", ["Ticket:ATL-1", "Ticket:ATL-2"], session=s).answer_id
        assert ew.why(answer_id).message is None
    atlas.mark("Ticket:ATL-2", "replaced_by", "Ticket:ATL-5", at="2026-11-20")
    atlas.mark("Ticket:ATL-1", "status", "outdated")
    with atlas.open() as ew:
        why = ew.why(answer_id)
        assert why.message is not None
        assert now_outdated_line("Ticket:ATL-1", None) in why.message
        assert now_outdated_line("Ticket:ATL-2", "Ticket:ATL-5", "Nov 20") in why.message
        assert why.message.index("Ticket:ATL-1") < why.message.index("Ticket:ATL-2")
    life = receipts(atlas.home, "why")[-1]["life"]
    assert life["redirects"] == [["Ticket:ATL-1", None], ["Ticket:ATL-2", "Ticket:ATL-5"]]


def test_an_outdated_id_returned_in_this_question_may_be_cited(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("CSV export never finishes", k=3, session=s)
        done = ew.answer("ATL-5 was replaced by ATL-1.", ["Ticket:ATL-5", "Ticket:ATL-1"], session=s)
        assert done.cites == ["Ticket:ATL-5", "Ticket:ATL-1"]


# as_of ------------------------------------------------------------------------------------------------------


def test_as_of_before_and_after_a_fact(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "status", "outdated", at="2026-11-15")
    with atlas.open(as_of="2026-11-14") as before:
        assert before.life_view is None or not before.life_view.is_outdated("Ticket:ATL-5")
        assert "Ticket:ATL-5" in ids_of(before.find("ATL-5", session=before.start()))
    with atlas.open(as_of="2026-11-16") as after:
        assert after.life_view is not None
        assert after.life_view.is_outdated("Ticket:ATL-5")
        assert "Ticket:ATL-5" not in ids_of(after.find("ATL-5", session=after.start()))


def test_a_bad_as_of_refuses_to_open(atlas: Atlas) -> None:
    with pytest.raises(EdgewiseError, match="as_of must be a date"):
        atlas.open(as_of="the day after tomorrow")


def test_the_date_reads_short_in_the_view_year_and_long_in_another() -> None:
    assert life_date("2026-11-03", "2026-12-01T00:00:00Z") == "Nov 3"
    assert life_date("2025-11-03", "2026-12-01T00:00:00Z") == "Nov 3 2025"
    assert life_date("2026-11-03", "2026-12-01T00:00:00Z", "2026-11-03") == "2026-11-03"
    assert life_date("", "2026-12-01") == ""
    assert redirect_line("A:1", "A:2") == "A:1 is outdated, use A:2."


# Fences: never returned, named, counted or stepped on; refusals read as for a missing id --------------------


def _refusal(call: Callable[[], Any], node_id: str) -> str:
    try:
        call()
    except EdgewiseError as err:
        return str(err).replace(repr(node_id), "<id>").replace(node_id, "<id>")
    raise AssertionError("not refused")


def test_a_fenced_item_reads_exactly_as_a_missing_one(atlas: Atlas) -> None:
    atlas.fence("Ticket:ATL-2")
    with atlas.open() as ew:
        assert ew.members == MEMBERS - {"Ticket:ATL-2"}
        assert ew.opening.region == len(MEMBERS) - 1
        s = ew.start()
        for text in ("ATL-2", "Move the export worker to a queue", "queue worker ATL-2 blocks"):
            for history in (False, True):
                result = ew.find(text, k=5, session=s, history=history)
                assert "Ticket:ATL-2" not in text_of(result)
        assert "Ticket:ATL-1" in ids_of(ew.find("ATL-1", session=s))
        assert "ATL-2" not in text_of(ew.walk("Ticket:ATL-1", session=s))  # ATL-2 BLOCKS ATL-1
        missing = _refusal(partial(ew.walk, NOWHERE, session=s), NOWHERE)
        assert _refusal(partial(ew.walk, "Ticket:ATL-2", session=s), "Ticket:ATL-2") == missing
        cite_missing = _refusal(partial(ew.answer, "x", [NOWHERE], session=ew.start()), NOWHERE)
        cite_fenced = _refusal(partial(ew.answer, "x", ["Ticket:ATL-2"], session=ew.start()), "Ticket:ATL-2")
        assert cite_fenced == cite_missing
        brief = ew.brief("What blocks ATL-1? ATL-2", keys=["ATL-2"], session=ew.start())
        with Store.open(atlas.path, read_only=True) as st_:
            rows = list(st_.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id, n.title AS title"))
        ids = [str(r["id"]) for r in rows]
        outside = [i.split(":", 1)[1] for i in ids if i not in ew.members]
        titles = [str(r["title"]) for r in rows if r["id"] not in ew.members and r["title"]]
        assert "ATL-2" in outside
        assert len(outside) > 1
        assert titles

        def names(text: str) -> list[str]:  # keys and titles of items outside the region named in text
            keys = [k for k in outside if re.search(rf"(?<![\w/-]){re.escape(k)}(?![\w/-])", text)]
            return keys + [t for t in titles if t.lower() in text.lower()]

        kept, closest = leaks.reply(brief)
        # The closest match lines, apart: every item they name is in the region, and nothing outside it.
        shown = "\n".join(closest)
        assert [i for i in ids_of(brief) if leaks._named_by(i, shown) and i not in ew.members] == []
        assert names(shown) == []
        for never in ("ATL-9", "ATL-8"):  # keys this world never had, as long as ATL-2
            assert not [i for i in ids if i.split(":", 1)[1] == never]
            other = ew.brief(f"What blocks ATL-1? {never}", keys=[never], session=ew.start())
            # The asker's own word may come back, and only word for word as a key that never existed does,
            # in every line but the closest match lines; that reply names nothing outside the region.
            assert kept == leaks.reply(other)[0].replace(never, "ATL-2")
            assert names(text_of(other)) == []
    for tool in ("find", "walk", "brief"):
        for r in receipts(atlas.home, tool):
            # A refusal echoes the id the caller sent, word for word as it does a missing one; nothing else
            # in a receipt may name the fenced item.
            error = str(r.pop("error", "")).replace(repr("Ticket:ATL-2"), "<asked>")
            assert "Ticket:ATL-2" not in error
            assert "Ticket:ATL-2" not in json.dumps(r)
            assert "alarm" not in r  # a fence is the owner's choice, not a failed first check


def test_find_says_a_fenced_key_is_not_here_word_for_word_as_a_key_that_never_existed(atlas: Atlas) -> None:
    atlas.fence("Ticket:ATL-2")
    for marked in (False, True):  # without a lifecycle view, then with one (the pointer index's search)
        if marked:
            atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
        with atlas.open(agent=f"key-{int(marked)}") as ew:
            assert (ew.life_view is not None) is marked
            for fenced, never in (("ATL-2", "ATL-9"), ("Ticket:ATL-2", "Ticket:ATL-9"), ("atl-2", "atl-9")):
                assert not [i for i in ew.members if i.lower().endswith(never.split(":")[-1].lower())]
                got = ew.find(fenced, k=5, session=ew.start())
                other = ew.find(never, k=5, session=ew.start())
                assert "Ticket:ATL-2" not in ids_of(got)
                assert (got.message or "").startswith(KEY_NOT_HERE)
                assert got.message == other.message  # byte for byte: the note names no key


def test_walk_never_counts_a_fenced_link(atlas: Atlas) -> None:
    with atlas.open() as ew:
        s = ew.start()
        ew.find("Atlas", labels=["Project"], session=s)
        before = ew.walk("Project:ATL", session=s)
    atlas.fence("Ticket:ATL-2")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("Atlas", labels=["Project"], session=s)
        after = ew.walk("Project:ATL", session=s)
    assert before.links is not None
    assert after.links == before.links - 1
    assert "ATL-2" not in text_of(after)
    assert "skipped" not in (after.message or "")


def test_path_never_steps_through_a_fenced_item(atlas: Atlas) -> None:
    atlas.fence("Ticket:ATL-1")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL-5 docs/export.md", k=5, session=s)
        route = ew.path("Ticket:ATL-5", "Doc:docs/export.md", session=s)
        assert route.path is not None
        assert [n.id for n in route.path.nodes] == ["Ticket:ATL-5", "Project:ATL", "Doc:docs/export.md"]
    assert all("alarm" not in r for r in receipts(atlas.home, "path"))


def test_history_never_lifts_a_fence(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-2", "status", "outdated")
    atlas.mark("Ticket:ATL-5", "status", "outdated")
    atlas.fence("Ticket:ATL-2")
    with atlas.open() as ew:
        seen: set[str] = set()
        for text in ("ATL-2 ATL-5", "Move the export worker to a queue", "CSV export never finishes"):
            seen |= set(ids_of(ew.find(text, k=5, session=ew.start(), history=True)))
            seen |= set(ids_of(ew.brief(text, session=ew.start(), history=True)))
        assert "Ticket:ATL-5" in seen
        assert "Ticket:ATL-2" not in seen
        assert seen <= MEMBERS - {"Ticket:ATL-2"}


def test_a_redirect_to_a_fenced_item_is_no_redirect(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-2", at="2026-11-15")
    atlas.fence("Ticket:ATL-2")
    with atlas.open() as fenced:
        a = fenced.find("ATL-5", session=fenced.start())
    with atlas.open() as same:
        assert same.find("ATL-5", session=same.start()).message == a.message
    assert a.message == dead_line("Ticket:ATL-5")
    assert "ATL-2" not in text_of(a)


# The trace --------------------------------------------------------------------------------------------------


def test_every_call_leaves_a_trace_of_members_only(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1")
    atlas.fence("Ticket:ATL-2")
    log = TraceLog()
    with atlas.open(tracer=Tracer(log=log)) as ew:
        s = ew.start()
        ew.find("CSV export never finishes", k=3, session=s)
        ew.walk("Ticket:ATL-1", session=s)
        ew.brief("What blocks ATL-1?", session=s)
        traces = log.traces(s.id)
        digest = ew.life_view.life_digest if ew.life_view else None
    assert [t.tool for t in traces] == ["find", "walk", "brief"]
    assert [t.call for t in traces] == [1, 2, 3]
    first = traces[0].to_dict()
    assert digest is not None
    assert digest.startswith(first["life_digest"])  # the trace keeps the policy's prefix of it
    assert {"from": "Ticket:ATL-5", "to": "Ticket:ATL-1"} in first["redirects"]
    for t in traces:
        assert "Ticket:ATL-2" not in t.to_json()
        assert set(t.to_dict().get("shown", [])) <= MEMBERS


# The lifecycle log, the sync and reopening ------------------------------------------------------------------


def test_a_log_that_does_not_verify_refuses_to_open_and_to_serve(atlas: Atlas) -> None:
    atlas.mark("Ticket:ATL-5", "status", "outdated")
    with atlas.open() as ew:
        s = ew.start()
        ew.find("ATL-5", session=s)
        from edgewise.lifecycle.log import log_path

        log = log_path(atlas.home, atlas.sid)
        assert b"outdated" in log.read_bytes()
        log.write_bytes(log.read_bytes().replace(b"outdated", b"0utdated"))  # edited by hand while served
        with pytest.raises(EdgewiseError, match=LIFE_LOG_FAILS):
            ew.find("ATL-5", session=s)
    with pytest.raises(EdgewiseError, match=LIFE_LOG_FAILS):
        atlas.open()


def test_a_withdrawn_note_leaves_at_once_and_a_forged_list_refuses(atlas: Atlas) -> None:
    from edgewise import sync

    with atlas.open() as ew:
        s = ew.start()
        assert "Ticket:ATL-2" in ids_of(ew.find("ATL-2", session=s))
        sync._write_withdrawn(atlas.home, atlas.sid, ["Ticket:ATL-2"])
        result = ew.find("ATL-2 Move the export worker to a queue", k=5, session=ew.start())
        assert "Ticket:ATL-2" not in text_of(result)
        assert "Ticket:ATL-2" not in ew.members
        with pytest.raises(EdgewiseError, match="cite ids returned"):
            ew.answer("x", ["Ticket:ATL-2"], session=s)  # returned before it was withdrawn
        path = sync.withdrawn_path(atlas.home, atlas.sid)
        body = json.loads(path.read_text())
        body["ids"] = []
        path.write_text(json.dumps(body))
        with pytest.raises(EdgewiseError) as refused:
            ew.find("ATL-2", session=ew.start())
        assert str(refused.value) == WITHDRAWN_FAILS
        assert str(atlas.home.root) not in str(refused.value)
        sync._write_withdrawn(atlas.home, atlas.sid, [])
        assert "Ticket:ATL-2" in ids_of(ew.find("ATL-2", session=ew.start()))


def test_follow_sync_reopens_when_the_head_moves(tmp_path: Path) -> None:
    from tests.test_sync import World, found, grant

    world = World(tmp_path)
    world.write("export.md", "# Export design\nHow the export worker streams rows to CSV.")
    s = world.syncer().start()
    try:
        s.sync_now()
        g = grant(world)
        stay = Edgewise.open(world.store, grant=g, home=world.home, embedder=HashEmbedder(DIMS))
        follow = Edgewise.open(
            world.store, grant=g, home=world.home, embedder=HashEmbedder(DIMS), follow_sync=True
        )
        try:
            assert "Doc:falcon.md" not in found(follow, "falcon rollout")
            world.write("falcon.md", "# Falcon\nThe falcon rollout plan for dark mode.")
            assert world.settle(s) == 1
            assert found(follow, "falcon rollout dark mode")[0] == "Doc:falcon.md"
            assert len(follow.members) == 2
            assert "Doc:falcon.md" not in found(stay, "falcon rollout")  # the old file, consistent
            assert follow.region.id == stay.region.id == g.region_id
        finally:
            stay.close()
            follow.close()
    finally:
        s.stop()


def test_a_served_link_follows_the_sync(tmp_path: Path) -> None:
    """The MCP worker's walker opens with ``follow_sync``: a note the sync adds after the link was first used
    is found on the same link, without restarting the server."""
    from starlette.testclient import TestClient

    from edgewise.mcp_server import Links, http_app, open_served
    from tests.conftest import grant_file
    from tests.test_mcp import Rpc
    from tests.test_sync import World, grant

    world = World(tmp_path)
    world.write("export.md", "# Export design\nHow the export worker streams rows to CSV.")
    s = world.syncer().start()
    try:
        s.sync_now()
        g = grant(world)
        with open_served(world.store, g, world.home) as ew:
            assert ew.follow_sync
        url = "/mcp/" + Links(world.home).add(grant_file(world.home, "reader", "open"))
        with TestClient(http_app(world.store, world.home), base_url="http://127.0.0.1:7480") as client:
            rpc = Rpc(client, url)
            rpc(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            )
            assert "Doc:falcon.md" not in rpc.text("find", text="falcon rollout")
            world.write("falcon.md", "# Falcon\nThe falcon rollout plan for dark mode.")
            assert world.settle(s) == 1
            after = rpc.text("find", text="falcon rollout dark mode").splitlines()
            assert after[1].startswith("Doc:falcon.md | Falcon")
    finally:
        s.stop()


# Properties the spec states ---------------------------------------------------------------------------------

PROPERTY = settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
WORDS = [
    "export",
    "CSV",
    "queue",
    "worker",
    "times",
    "out",
    "never",
    "finishes",
    "design",
    "Atlas",
    "ATL-1",
    "ATL-2",
    "ATL-5",
    "docs/export.md",
    "blocks",
]
TEXTS = st.lists(st.sampled_from(WORDS), min_size=1, max_size=5).map(" ".join)
ORDERED = sorted(MEMBERS)


@pytest.fixture(scope="module")
def outdated_world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Edgewise]:
    """Atlas with ATL-5 replaced by ATL-1, ATL-2 outdated with no successor, and Doc fenced."""
    root = tmp_path_factory.mktemp("outdated")
    path = build_store(root / "w.rl")
    scope = root / "atl.toml"
    scope.write_text(ATL_SCOPE)
    with Store.open(path, read_only=True) as st_:
        sid = st_.meta.store_id
    world = Atlas(path, scope, Home(root / "home"), sid)
    world.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
    world.mark("Ticket:ATL-2", "status", "outdated")
    world.fence("Doc:docs/export.md")
    ew = world.open()
    yield ew
    ew.close()


@PROPERTY
@given(text=TEXTS, k=st.integers(1, 5), history=st.booleans())
def test_search_shows_what_the_view_keeps_and_every_redirect_names_a_shown_successor(
    outdated_world: Edgewise, text: str, k: int, history: bool
) -> None:
    ew = outdated_world
    lv = ew.life_view
    assert lv is not None
    result = ew.find(text, k=k, session=ew.start(), history=history)
    shown = ids_of(result)
    assert len(shown) == len(set(shown))
    assert "Doc:docs/export.md" not in text_of(result)  # fenced: never named, in either mode
    if history:
        assert set(shown) <= ew.members
    else:
        assert all(lv.keeps(i) for i in shown)
    for line in (result.message or "").split(". "):
        if ", use " in line:
            named = line.split(", use ")[1].split(" ")[0].rstrip(".")
            # Live: the successor a line names is in the results. History (spec 7.5: "redirect lines still
            # appear, so the agent sees both"): it is a live member, which the line names when it is cut.
            assert named in shown if not history else lv.keeps(named) and named in ew.members


@PROPERTY
@given(
    text=TEXTS,
    start=st.sampled_from(ORDERED),
    end=st.sampled_from(ORDERED),
)
def test_no_tool_ever_names_a_fenced_item(outdated_world: Edgewise, text: str, start: str, end: str) -> None:
    ew = outdated_world
    s = ew.start()
    out = [text_of(ew.find(text, k=5, session=s)), text_of(ew.brief(text, session=s))]
    for node_id in {start, end}:
        try:
            out.append(text_of(ew.walk(node_id, session=s)))
        except EdgewiseError as err:
            out.append(str(err).replace(repr(node_id), ""))
    if start != end:
        with suppress(EdgewiseError):  # no allowed path is a refusal; its text is checked above
            out.append(text_of(ew.path(start, end, session=s)))
    assert not any("docs/export.md" in o for o in out)


@PROPERTY
@given(text=TEXTS)
def test_an_empty_view_and_lifecycle_off_agree_on_every_find(text: str) -> None:
    ew_on, ew_off = _EMPTY_PAIR
    with counted():
        on = text_of(ew_on.find(text, k=5, session=ew_on.start()))
    with counted():
        off = text_of(ew_off.find(text, k=5, session=ew_off.start()))
    assert on == off


_EMPTY_PAIR: tuple[Edgewise, Edgewise]


@pytest.fixture(scope="module", autouse=True)
def _empty_pair(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    global _EMPTY_PAIR
    root = tmp_path_factory.mktemp("empty")
    path = build_store(root / "w.rl")
    scope = root / "atl.toml"
    scope.write_text(ATL_SCOPE)
    with Store.open(path, read_only=True) as st_:
        sid = st_.meta.store_id
    world = Atlas(path, scope, Home(root / "home"), sid)
    on = world.open()
    with mock.patch.dict("os.environ", {"EDGEWISE_LIFECYCLE_ENABLED": "off"}):
        off = world.open(agent="off")
    assert on.life_view is None
    _EMPTY_PAIR = (on, off)
    yield
    on.close()
    off.close()
