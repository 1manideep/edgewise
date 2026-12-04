"""Auto-sync (edgewise.sync): a notes folder kept live in a store, tested on real temporary folders.

The debounce and the batches run on a hand-driven clock (``background=False``); the threads, the
rebuild running beside the watcher and the killed rebuild run for real.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from edgewise import Edgewise, HashEmbedder, Home, Store, grant_for_store, read_receipts, verify
from edgewise.graphio import dump_store
from edgewise.importers.markdown import read_markdown
from edgewise.sync import (
    DECISION,
    DefaultRules,
    Placement,
    Syncer,
    SyncError,
    SyncResult,
    last_receipt_seq,
    main,
    read_head,
    read_withdrawn,
    withdrawn_path,
)
from edgewise.sync_watch import Quiet, folder_matcher, scan_folder
from tests.conftest import DIMS, ROOT, SCOPES, test_schema

DEBOUNCE = 2.0


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class World:
    """A temporary notes folder, store and home, and a ``Syncer`` over them on a hand-driven clock."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.notes = root / "notes"
        self.notes.mkdir()
        self.store = root / "work" / "notes.rl"
        self.home = Home(root / "home")
        self.clock = Clock()
        self.syncers: list[Syncer] = []

    def write(self, rel: str, text: str) -> Path:
        path = self.notes / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def syncer(self, **options: Any) -> Syncer:
        options.setdefault("background", False)
        options.setdefault("clock", self.clock)
        options.setdefault("schema", test_schema())
        options.setdefault("embedder", HashEmbedder(DIMS))
        options.setdefault("debounce", DEBOUNCE)
        s = Syncer(self.notes, self.store, home=self.home, **options)
        self.syncers.append(s)
        return s

    def settle(self, s: Syncer, *, seconds: float = 10.0, step: float = 0.5) -> int:
        """Tick the hand-driven clock for ``seconds``; returns how many batches ran."""
        before = s.builds + s.checks
        for _ in range(int(seconds / step)):
            self.clock.advance(step)
            s.tick()
        return s.builds + s.checks - before

    def docs(self) -> dict[str, dict[str, Any]]:
        with Store.open(self.store) as st:
            return {r["path"]: r for r in dump_store(st)["nodes"].get("Doc", [])}

    def edges(self) -> set[tuple[str, str]]:
        with Store.open(self.store) as st:
            return {tuple(e) for e in dump_store(st)["edges"].get("REFERENCES", [])}  # type: ignore[misc]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    for s in w.syncers:
        s.stop()


def receipts(home: Home) -> list[dict[str, Any]]:
    """The args of every SYNC entry in the home's chain, oldest first."""
    out = []
    for line in home.audit_path.read_text().splitlines():
        rec = json.loads(line)
        if rec["decision"] == DECISION:
            out.append(
                {"code": rec["reason_code"], "resource": rec["resource"], **json.loads(rec["args_digest"])}
            )
    return out


# The watcher: snapshots, folder rules, the debounce -------------------------------------------------------


def test_scan_never_enters_an_excluded_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "Personal" / "deep").mkdir(parents=True)
    (tmp_path / "Personal" / "deep" / "x.md").write_text("private")
    (tmp_path / "Work").mkdir()
    (tmp_path / "Work" / "a.md").write_text("a")
    (tmp_path / "top.md").write_text("t")
    listed: list[str] = []
    real = os.scandir

    def spy(path: Any) -> Any:
        listed.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr("edgewise.sync_watch.os.scandir", spy)
    scan = scan_folder(tmp_path, folder_matcher(("personal",)))
    assert sorted(scan.files) == ["Work/a.md", "top.md"]
    assert scan.excluded == 1  # the folder, counted; what is inside it never was
    assert not any("Personal" in p for p in listed)


def test_scan_passes_over_hidden_names_links_and_other_files(tmp_path: Path) -> None:
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "n.md").write_text("config")
    (tmp_path / ".hidden.md").write_text("hidden")
    (tmp_path / "note.md").write_text("n")
    (tmp_path / "pic.png").write_bytes(b"\x89PNG")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (outside / "secret.md").write_text("outside the folder")
    (tmp_path / "link.md").symlink_to(outside / "secret.md")
    (tmp_path / "linked").symlink_to(outside, target_is_directory=True)
    scan = scan_folder(tmp_path, lambda rel: False)
    assert sorted(scan.files) == ["note.md"]
    assert scan.skipped == 2  # the two links, never followed


def test_an_evicted_icloud_note_is_not_a_deleted_one(world: World) -> None:
    world.write("kept.md", "# Kept\nbody")
    world.write("gone-to-cloud.md", "# Cloud\nbody")
    s = world.syncer().start()
    s.sync_now()
    path = world.notes / "gone-to-cloud.md"
    path.unlink()
    (world.notes / ".gone-to-cloud.md.icloud").write_bytes(b"placeholder")
    world.settle(s)
    assert sorted(world.docs()) == ["gone-to-cloud.md", "kept.md"]
    assert not read_withdrawn(world.home, s._old.store_id)  # type: ignore[union-attr]


def test_folder_matcher_is_case_blind_and_matches_whole_folders() -> None:
    m = folder_matcher(("Personal", "Work/Private", "*/drafts"))
    assert m("personal")
    assert m("PERSONAL/x.md")
    assert m("Work/Private/a.md")
    assert not m("PersonalNotes")
    assert not m("Work/Public")
    assert not m("Work")
    assert m("a/drafts")
    assert m("a/drafts/b.md")
    assert not m("a/draft")


def test_quiet_waits_the_debounce_from_the_last_move() -> None:
    q = Quiet(2.0)
    assert not q.ready(0.0, pending=False)
    q.moved(10.0)
    assert not q.ready(11.9, pending=True)
    q.moved(11.5)
    assert not q.ready(13.4, pending=True)
    assert q.ready(13.5, pending=True)
    assert not q.ready(20.0, pending=False)  # nothing pending: the clock starts over
    assert not q.ready(20.1, pending=True)


# The first build, and the folder as the importer reads it -------------------------------------------------


def test_the_store_is_what_import_markdown_makes_of_the_folder(world: World) -> None:
    world.write("alpha.md", "# Alpha\nSee [[beta]] and [the gamma note](sub/gamma.md).\n")
    world.write("beta.md", "# Beta\nBack to [[alpha]].\n")
    world.write("sub/gamma.md", "No heading here.\nLinks up: [a](../alpha.md#part) and [[missing]].\n")
    world.write("sub/deeper/delta-note.md", "# Delta\n[[BETA]] case does not matter.\n")
    s = world.syncer()
    s.start()
    result = s.sync_now()
    assert result is not None
    assert result.seq == 1
    assert result.reason == "start"
    with Store.open(world.store) as st:
        built = dump_store(st)
    assert built == read_markdown(world.notes).to_json(test_schema())
    assert world.docs()["sub/gamma.md"]["title"] == "gamma"
    assert world.edges() >= {("Doc:alpha.md", "Doc:beta.md"), ("Doc:sub/gamma.md", "Doc:alpha.md")}


def test_an_empty_folder_makes_an_empty_store_and_a_second_look_changes_nothing(world: World) -> None:
    s = world.syncer().start()
    assert s.sync_now() is not None
    assert world.docs() == {}
    assert s.sync_now() is None
    assert s.builds == 1
    assert s.checks == 1


# Create, edit, delete, rename, move -----------------------------------------------------------------------


def test_create_edit_delete(world: World) -> None:
    world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    world.write("b.md", "# B\n[[a]]")
    world.write("a.md", "# A\ntwo")
    assert world.settle(s) == 1
    assert world.docs()["a.md"]["body"] == "# A\ntwo"
    assert ("Doc:b.md", "Doc:a.md") in world.edges()
    assert s.last is not None
    assert s.last.added == ("Doc:b.md",)
    assert s.last.changed == ("Doc:a.md",)
    (world.notes / "a.md").unlink()
    assert world.settle(s) == 1
    assert sorted(world.docs()) == ["b.md"]
    assert world.edges() == set()
    assert s.last is not None
    assert s.last.removed == ("Doc:a.md",)


def test_a_touch_or_a_save_with_the_same_text_rebuilds_nothing(world: World) -> None:
    path = world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    stamp = world.store.stat().st_mtime_ns
    path.write_text("# A\none", encoding="utf-8")  # a new mtime, the same text
    os.utime(path, ns=(1, 2_000_000_000_000_000_000))
    assert world.settle(s) == 1  # one look
    assert s.builds == 1
    assert s.checks == 1
    assert world.store.stat().st_mtime_ns == stamp


def test_rename_is_a_remove_and_an_add_matched_by_text(world: World) -> None:
    world.write("old-name.md", "# Plan\nship the sync on Friday")
    world.write("other.md", "# Other\nstays")
    s = world.syncer().start()
    s.sync_now()
    (world.notes / "old-name.md").rename(world.notes / "new-name.md")
    world.settle(s)
    assert s.last is not None
    assert s.last.renamed == (("Doc:old-name.md", "Doc:new-name.md"),)
    assert sorted(world.docs()) == ["new-name.md", "other.md"]


def test_move_between_folders(world: World) -> None:
    world.write("inbox/idea.md", "# Idea\nlink to [[anchor]]")
    world.write("anchor.md", "# Anchor\nx")
    s = world.syncer().start()
    s.sync_now()
    (world.notes / "projects").mkdir()
    (world.notes / "inbox" / "idea.md").rename(world.notes / "projects" / "idea.md")
    world.settle(s)
    assert sorted(world.docs()) == ["anchor.md", "projects/idea.md"]
    assert ("Doc:projects/idea.md", "Doc:anchor.md") in world.edges()
    assert s.last is not None
    assert s.last.renamed == (("Doc:inbox/idea.md", "Doc:projects/idea.md"),)


def test_a_note_that_is_not_utf8_is_skipped_not_fatal(world: World) -> None:
    world.write("good.md", "# Good\nfine")
    (world.notes / "bad.md").write_bytes(b"\xff\xfe not utf-8 \x80")
    s = world.syncer().start()
    result = s.sync_now()
    assert result is not None
    assert result.skipped == 1
    assert sorted(world.docs()) == ["good.md"]
    assert s.sync_now() is None  # and it does not make every later look a rebuild


# The debounce and the burst -------------------------------------------------------------------------------


def test_the_rebuild_runs_two_seconds_after_the_last_change(world: World) -> None:
    world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    world.clock.advance(5)
    s.tick()
    world.write("a.md", "# A\ntwo")
    s.tick()  # sees the change at t0
    for _ in range(3):  # 1.5 s on: still waiting
        world.clock.advance(0.5)
        s.tick()
    assert s.builds == 1
    world.write("a.md", "# A\nthree")  # a new change at t0 + 1.5 restarts the wait
    s.tick()
    for _ in range(3):  # t0 + 3.0, 1.5 s after the second change
        world.clock.advance(0.5)
        s.tick()
    assert s.builds == 1
    world.clock.advance(0.5)  # 2.0 s after the second change
    s.tick()
    assert s.builds == 2
    assert world.docs()["a.md"]["body"] == "# A\nthree"


def test_a_burst_of_a_thousand_changes_is_one_rebuild(world: World) -> None:
    for i in range(300):
        world.write(f"set/n{i:04d}.md", f"# Note {i}\noriginal text {i}")
    s = world.syncer().start()
    s.sync_now()
    builds = s.builds
    n = 0
    for _ in range(10):  # 1,000 changes in ten chunks, a look between chunks, all inside one second
        for _ in range(100):
            kind = n % 10
            if kind < 6:
                world.write(f"set/new{n:04d}.md", f"# New {n}\nlinks [[n{n % 300:04d}]]")
            elif kind < 9:
                world.write(f"set/n{n % 300:04d}.md", f"# Note {n % 300}\nedit {n}")
            else:
                (world.notes / f"set/n{(n * 7) % 300:04d}.md").unlink(missing_ok=True)
            n += 1
        world.clock.advance(0.1)
        s.tick()
    assert s.builds == builds, "no rebuild while changes keep coming"
    assert world.settle(s) == 1
    assert s.builds == builds + 1
    assert s.checks == 0
    assert len(receipts(world.home)) == 2
    with Store.open(world.store) as st:
        built = dump_store(st)
    assert built == read_markdown(world.notes).to_json(test_schema())


# Edits during a rebuild -----------------------------------------------------------------------------------


def test_an_edit_while_a_rebuild_runs_is_caught_by_the_next_batch(world: World) -> None:
    world.write("a.md", "# A\none")
    world.write("b.md", "# B\none")
    during: list[str] = []

    def edit_midway(name: str, info: Mapping[str, Any]) -> None:
        if name == "parsed" and not during:
            during.append(name)
            world.write("b.md", "# B\nedited while the build ran")
            world.write("c.md", "# C\nnew while the build ran")

    s = world.syncer(on_phase=edit_midway).start()
    s.sync_now()  # the hook fires in this first batch, after the notes were read
    assert sorted(world.docs()) == ["a.md", "b.md"]
    assert world.docs()["b.md"]["body"] == "# B\none"
    assert world.settle(s) == 1
    assert sorted(world.docs()) == ["a.md", "b.md", "c.md"]
    assert world.docs()["b.md"]["body"] == "# B\nedited while the build ran"
    assert s.builds == 2


def test_the_watcher_keeps_looking_and_the_old_store_serves_while_a_rebuild_runs(world: World) -> None:
    world.write("a.md", "# A\nold text")
    gate_open = threading.Event()
    reached = threading.Event()
    seen: list[str] = []

    def hold(name: str, info: Mapping[str, Any]) -> None:
        if name == "staged" and info["seq"] == 2:
            reached.set()
            assert gate_open.wait(20)
        seen.append(name)

    s = world.syncer(background=True, clock=time.monotonic, debounce=0.15, poll_interval=0.03, on_phase=hold)
    s.start()
    assert s.wait_idle(20)
    assert s.builds == 1
    world.write("a.md", "# A\nnew text")
    assert reached.wait(20), "the second rebuild is under way"
    assert world.docs()["a.md"]["body"] == "# A\nold text"  # readers still get the old file
    assert s.status()["busy"]
    world.write("late.md", "# Late\nwritten while building")
    time.sleep(0.4)  # the watcher kept looking, and did not start a second build on top
    assert s.builds == 1
    gate_open.set()
    assert s.wait_idle(30)
    assert s.builds == 3  # the late note got its own batch
    assert sorted(world.docs()) == ["a.md", "late.md"]
    assert world.docs()["a.md"]["body"] == "# A\nnew text"
    s.stop()


# A rebuild that fails or is killed ------------------------------------------------------------------------


def test_a_failed_build_leaves_the_served_store_and_no_leftovers(world: World) -> None:
    world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    before = world.store.read_bytes()
    world.write("a.md", "# A\ntwo")

    def boom(name: str, info: Mapping[str, Any]) -> None:
        if name == "staged":
            raise RuntimeError("the disk filled")

    s._on_phase = boom
    with pytest.raises(RuntimeError, match="disk filled"):
        s.sync_now()
    assert world.store.read_bytes() == before
    assert not list(world.store.parent.glob(".notes.sync-*"))
    assert s.error is not None
    assert s.builds == 1
    s._on_phase = None
    result = s.sync_now()
    assert result is not None
    assert world.docs()["a.md"]["body"] == "# A\ntwo"
    assert s.error is None


KILLED = """
import os, signal, sys
from pathlib import Path
from edgewise import HashEmbedder, Home
from edgewise.sync import Syncer
from tests.conftest import DIMS, test_schema

root = Path(sys.argv[1])
def die(name, info):
    if name == sys.argv[2]:
        os.kill(os.getpid(), signal.SIGKILL)

s = Syncer(root / "notes", root / "work" / "notes.rl", home=Home(root / "home"), schema=test_schema(),
           embedder=HashEmbedder(DIMS), background=False, on_phase=die)
s.start()
s.sync_now()
"""


@pytest.mark.parametrize("phase", ["written", "staged", "verified"])
def test_a_killed_rebuild_leaves_the_old_store_serving(world: World, phase: str) -> None:
    world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    s.stop()
    served = world.store.read_bytes()
    world.write("a.md", "# A\nchanged")
    world.write("b.md", "# B\nnew")
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}"}
    proc = subprocess.run(
        [sys.executable, "-c", KILLED, str(world.root), phase], env=env, cwd=ROOT, timeout=120
    )
    assert proc.returncode == -signal.SIGKILL
    assert world.store.read_bytes() == served  # not a byte of it moved
    assert world.docs()["a.md"]["body"] == "# A\none"  # and it opens and answers
    assert list(world.store.parent.glob(".notes.sync-*")), "the dead build left its staged file"
    fresh = world.syncer().start()  # the next start cleans up and finishes the job
    assert not list(world.store.parent.glob(".notes.sync-*"))
    result = fresh.sync_now()
    assert result is not None
    assert result.seq == 2
    assert sorted(world.docs()) == ["a.md", "b.md"]
    assert verify(world.home.audit_path).ok


def test_a_crash_between_the_swap_and_the_receipt_is_repaired_at_the_next_start(world: World) -> None:
    world.write("a.md", "# A\none")
    s = world.syncer().start()
    s.sync_now()
    world.write("a.md", "# A\ntwo")

    def die_after_swap(name: str, info: Mapping[str, Any]) -> None:
        if name == "swapped":
            raise RuntimeError("power cut")

    s._on_phase = die_after_swap
    with pytest.raises(RuntimeError, match="power cut"):
        s.sync_now()
    s.stop()
    assert world.docs()["a.md"]["body"] == "# A\ntwo"
    assert last_receipt_seq(world.home, _store_id(world)) == 1
    again = world.syncer().start()
    log = receipts(world.home)
    assert [r["seq"] for r in log] == [1, 2]
    assert log[-1]["code"] == "RECOVERED"
    assert log[-1]["recovered"] is True
    assert last_receipt_seq(world.home, _store_id(world)) == 2
    assert verify(world.home.audit_path).ok
    assert again.sync_now() is None


def _store_id(world: World) -> str:
    with Store.open(world.store) as st:
        return st.meta.store_id


# Grants across the swap -----------------------------------------------------------------------------------


def grant(world: World, agent: str = "reader", scope: str = "open") -> Any:
    return grant_for_store(
        world.home, world.store, agent=agent, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=3600
    )


def open_walker(world: World, g: Any) -> Edgewise:
    return Edgewise.open(world.store, grant=g, home=world.home, embedder=HashEmbedder(DIMS))


def found(ew: Edgewise, text: str) -> list[str]:
    session = ew.start(text)
    return [n.id for n in ew.find(text, k=10, session=session).nodes]


def test_a_grant_issued_before_a_swap_works_after_it_and_sees_the_new_note(world: World) -> None:
    world.write("export.md", "# Export design\nHow the export worker streams rows to CSV.")
    world.write("login.md", "# Login\nPassword reset flow.")
    s = world.syncer().start()
    s.sync_now()
    g = grant(world)
    old_walker = open_walker(world, g)
    assert found(old_walker, "export worker CSV")[0] == "Doc:export.md"
    assert "Doc:falcon.md" not in found(old_walker, "falcon rollout")
    world.write("falcon.md", "# Falcon\nThe falcon rollout plan for dark mode.")
    (world.notes / "login.md").unlink()
    assert world.settle(s) == 1
    assert s.last is not None
    assert s.last.seq == 2
    # the walker that was open keeps reading the file it opened: consistent, and unchanged
    assert "Doc:falcon.md" not in found(old_walker, "falcon rollout")
    # the same grant file, a new walker, the new store
    new_walker = open_walker(world, g)
    assert found(new_walker, "falcon rollout dark mode")[0] == "Doc:falcon.md"
    assert "Doc:login.md" not in found(new_walker, "password reset")
    assert new_walker.region.id == old_walker.region.id == g.region_id
    assert len(new_walker.members) == 2
    assert len(old_walker.members) == 2
    old_walker.close()
    new_walker.close()
    assert any(c["token"] == g.token_id for c in s.last.grants_changed)


def test_the_store_id_and_the_regions_survive_every_swap(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    g1, g2 = grant(world, "one", "open"), grant(world, "two", "no-people")
    store_id = _store_id(world)
    for i in range(3):
        world.write(f"n{i}.md", f"# N{i}\ntext {i}")
        world.settle(s)
        assert _store_id(world) == store_id
        for g in (g1, g2):
            with open_walker(world, g) as ew:
                assert ew.region.id == g.region_id
    with Store.open(world.store) as st:
        from edgewise import region

        assert {r.id for r in region.all_regions(st)} == {g1.region_id, g2.region_id}


def test_a_grant_issued_while_the_sync_runs_gets_its_region_at_the_next_batch(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    g = grant(world, "late", "open")  # written into the served store in place, as `grant` does
    world.write("b.md", "# B\ny")
    world.settle(s)
    with open_walker(world, g) as ew:  # the swap kept it: the sync reads the home's grants
        assert ew.region.id == g.region_id
        assert len(ew.members) == 2


def test_a_grant_for_a_scope_the_sync_was_told_about_has_its_region_before_any_grant(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer(scopes=[SCOPES / "open.toml"]).start()
    result = s.sync_now()
    assert result is not None
    assert len(result.regions) == 1
    g = grant(world)
    with open_walker(world, g) as ew:
        assert ew.region.id == g.region_id


# Receipts -------------------------------------------------------------------------------------------------


def test_every_batch_leaves_a_sync_receipt_in_the_chain(world: World) -> None:
    world.write("a.md", "# A\nthe secret sentence nobody may read in the log")
    world.write("Personal/diary.md", "# Diary\nprivate")
    s = world.syncer(exclude=["Personal"], scopes=[SCOPES / "open.toml"]).start()
    s.sync_now()
    g = grant(world)
    world.write("b.md", "# B\nsecond")
    world.write("a.md", "# A\nedited")
    world.settle(s)
    (world.notes / "b.md").unlink()
    world.settle(s)
    log = receipts(world.home)
    assert [r["seq"] for r in log] == [1, 2, 3]
    first, second, third = log
    assert first["reason"] == "start"
    assert first["added"]["ids"] == ["Doc:a.md"]
    assert second["added"]["ids"] == ["Doc:b.md"]
    assert second["changed"]["ids"] == ["Doc:a.md"]
    assert third["removed"]["ids"] == ["Doc:b.md"]
    assert third["withdrawn"] == 1
    assert second["store_before"] == first["store_after"]
    assert third["store_before"] == second["store_after"]
    region_id = g.region_id
    assert second["regions"][region_id]["before"] != second["regions"][region_id]["after"]
    assert second["grants_changed"] == [{"token": g.token_id, "agent": "reader", "region": region_id}]
    assert all(r["resource"] == f"edgewise://{_store_id(world)}" for r in log)
    assert first["excluded"] == 1  # the Personal folder, counted
    text = world.home.audit_path.read_text()
    assert "Personal" not in text
    assert "diary" not in text.lower()
    assert "secret sentence" not in text
    assert "edited" not in text
    assert verify(world.home.audit_path).ok
    assert read_head(world.home, _store_id(world)) == (3, third["store_after"])


def test_a_big_batch_names_a_bounded_list_of_ids_and_a_digest_of_all(world: World) -> None:
    for i in range(620):
        world.write(f"n{i:04d}.md", f"# N{i}\nbody {i}")
    s = world.syncer().start()
    result = s.sync_now()
    assert result is not None
    assert len(result.added) == 620
    (entry,) = receipts(world.home)
    assert entry["added"]["n"] == 620
    assert len(entry["added"]["ids"]) == 500
    assert entry["added"]["sha256"] == _sha(sorted(result.added))
    assert verify(world.home.audit_path).ok


def _sha(ids: list[str]) -> str:
    import hashlib

    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def test_receipts_show_up_in_the_audit_readers(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    got = read_receipts(world.home.audit_path)
    assert [(r.tool, r.decision) for r in got] == [("sync", "SYNC")]


# Withdrawn list: removals do not wait ---------------------------------------------------------------------


def test_a_deleted_note_is_withdrawn_at_the_first_look_not_at_the_swap(world: World) -> None:
    world.write("keep.md", "# Keep\nx")
    world.write("drop.md", "# Drop\ny")
    s = world.syncer().start()
    s.sync_now()
    sid = _store_id(world)
    assert read_withdrawn(world.home, sid) == frozenset()
    (world.notes / "drop.md").unlink()
    s.tick()  # one look: no debounce, no rebuild yet
    assert s.builds == 1
    assert read_withdrawn(world.home, sid) == {"Doc:drop.md"}
    assert "drop.md" in world.docs()  # still in the served store, hidden by the list
    world.settle(s)
    assert s.builds == 2
    assert "drop.md" not in world.docs()
    assert read_withdrawn(world.home, sid) == frozenset()
    assert s.last is not None
    assert s.last.withdrawn == ("Doc:drop.md",)
    assert not withdrawn_path(world.home, sid).exists()


def test_a_note_moved_into_a_private_folder_is_withdrawn_at_once(world: World) -> None:
    world.write("shared/plan.md", "# Plan\nx")
    s = world.syncer(exclude=["Personal"]).start()
    s.sync_now()
    (world.notes / "Personal").mkdir()
    (world.notes / "shared" / "plan.md").rename(world.notes / "Personal" / "plan.md")
    s.tick()
    assert read_withdrawn(world.home, _store_id(world)) == {"Doc:shared/plan.md"}
    world.settle(s)
    assert world.docs() == {}


def test_a_note_deleted_while_the_build_runs_stays_withdrawn_until_the_next_swap(world: World) -> None:
    world.write("a.md", "# A\nx")
    world.write("b.md", "# B\ny")
    s = world.syncer().start()
    s.sync_now()
    world.write("c.md", "# C\nnew")

    def delete_midway(name: str, info: Mapping[str, Any]) -> None:
        if name == "parsed":
            (world.notes / "b.md").unlink()
            s.tick()  # the watcher looks while the build runs

    s._on_phase = delete_midway
    s.sync_now()
    s._on_phase = None
    assert "b.md" in world.docs()  # the build had already read it
    assert read_withdrawn(world.home, _store_id(world)) == {"Doc:b.md"}  # and the list still hides it
    world.settle(s)
    assert "b.md" not in world.docs()
    assert read_withdrawn(world.home, _store_id(world)) == frozenset()


def test_a_withdrawn_list_that_was_edited_is_refused_not_ignored(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    (world.notes / "a.md").unlink()
    s.tick()
    path = withdrawn_path(world.home, _store_id(world))
    body = json.loads(path.read_text())
    body["ids"] = []  # someone empties the list
    path.write_text(json.dumps(body))
    with pytest.raises(SyncError, match="signature"):
        read_withdrawn(world.home, _store_id(world))
    path.write_text("not json")
    with pytest.raises(SyncError):
        read_withdrawn(world.home, _store_id(world))


# Excluded folders are never opened ------------------------------------------------------------------------


def test_nothing_in_an_excluded_folder_is_read_listed_or_embedded(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.write("pub/a.md", "# A\nopen")
    world.write("Personal/diary.md", "# Diary\nprivate words")
    world.write("Personal/deep/more.md", "# More\nmore private words")
    opened: list[str] = []
    real_read = Path.read_bytes

    def read_spy(self: Path) -> bytes:
        opened.append(str(self))
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_spy)
    embedded: list[str] = []

    class Spy(HashEmbedder):
        def embed_passages(self, texts: Any) -> Any:
            embedded.extend(texts)
            return super().embed_passages(texts)

    s = world.syncer(exclude=["personal"], embedder=Spy(DIMS)).start()
    s.sync_now()
    world.write("Personal/new.md", "# New\nmore")
    s.tick()
    s.sync_now()
    assert not [p for p in opened if "Personal" in p]
    assert not [t for t in embedded if "private" in t or "Diary" in t or "More" in t or "New" in t]
    assert sorted(world.docs()) == ["pub/a.md"]


# Folder rules: the hook B fills ---------------------------------------------------------------------------


class ProjectRules:
    """Notes under ``team/`` join the Project ``team``; a note with ``private: yes`` is dropped."""

    def __init__(self, tag: str = "v1") -> None:
        self.tag = tag

    @property
    def digest(self) -> str:
        return f"project-rules-{self.tag}"

    def excludes(self, rel_path: str) -> bool:
        return rel_path.lower() == "vault"

    def place(self, rel_path: str, front_matter: Mapping[str, str]) -> Placement:
        if front_matter.get("private") == "yes":
            return Placement(include=False)
        if rel_path.startswith("team/"):
            return Placement(edges=(("IN_PROJECT", "Project:team"),))
        return Placement()

    def anchors(self) -> list[tuple[str, Mapping[str, Any]]]:
        return [("Project", {"key": "team", "name": "Team", "summary": "Shared notes"})]


def test_rules_decide_what_a_note_is_joined_to_and_whether_it_is_kept(world: World) -> None:
    world.write("team/plan.md", "# Plan\nship it")
    world.write("mine/diary.md", "# Diary\nmine")
    world.write("team/draft.md", "---\nprivate: yes\n---\n# Draft\nnot for the team")
    world.write("vault/key.md", "# Key\nnever")
    scope = _team_scope()
    s = world.syncer(rules=ProjectRules(), scopes=[scope]).start()
    s.sync_now()
    assert sorted(world.docs()) == ["mine/diary.md", "team/plan.md"]
    with Store.open(world.store) as st:
        from edgewise import region

        (reg,) = region.all_regions(st)
        members = set(region.members(st, reg.id))
    assert members == {"Project:team", "Doc:team/plan.md"}  # the diary is in nobody's team region
    s.rules = ProjectRules("v2")  # a rule change is a rebuild even when no note changed
    result = s.sync_now()
    assert result is not None
    assert result.reason == "rules"


def _team_scope() -> Any:
    from edgewise import Scope

    return Scope.from_toml(
        """
id = "team"
labels = ["Project", "Doc"]
[relationships]
IN_PROJECT = "both"
[region]
start = ["Project:team"]
depth = 2
"""
    )


def test_a_rule_that_names_something_the_schema_does_not_allow_fails_the_batch_only(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    before = world.store.read_bytes()

    class Bad(DefaultRules):
        def place(self, rel_path: str, front_matter: Mapping[str, str]) -> Placement:
            return Placement(edges=(("NOPE", "Doc:a.md"),))

    world.write("b.md", "# B\ny")
    s.rules = Bad()
    with pytest.raises(Exception, match=r"NOPE|schema"):
        s.sync_now(force=True)
    assert world.store.read_bytes() == before


# Embeddings and restarts ----------------------------------------------------------------------------------


def test_only_new_and_changed_text_is_embedded(world: World) -> None:
    for i in range(20):
        world.write(f"n{i}.md", f"# N{i}\ntext {i}")
    s = world.syncer().start()
    first = s.sync_now()
    assert first is not None
    assert first.embedded == 60
    world.write("n3.md", "# N3\nchanged text")
    world.write("fresh.md", "# Fresh\nnew text")
    second = world.settle(s) and s.last
    assert second is not None
    assert second.embedded == 5
    assert second.reused == 58


def test_a_restart_embeds_only_what_changed_while_it_was_off(world: World) -> None:
    for i in range(10):
        world.write(f"n{i}.md", f"# N{i}\ntext {i}")
    first = world.syncer().start()
    first.sync_now()
    first.stop()
    world.write("n2.md", "# N2\nedited while the sync was off")
    again = world.syncer().start()
    result = again.sync_now()
    assert result is not None
    assert result.reason == "changes"
    assert result.embedded == 2
    assert result.changed == ("Doc:n2.md",)
    # nothing changed since: nothing to do
    assert again.sync_now() is None


def test_a_restart_with_nothing_changed_does_not_rebuild(world: World) -> None:
    world.write("a.md", "# A\nx")
    first = world.syncer().start()
    first.sync_now()
    first.stop()
    served = world.store.read_bytes()
    second = world.syncer().start()
    assert second.sync_now() is None
    assert world.store.read_bytes() == served


# Safety around the store ----------------------------------------------------------------------------------


def test_a_store_that_is_not_a_notes_store_is_not_replaced(world: World) -> None:
    from tests.conftest import build_store

    build_store(world.store)  # the demo workspace: tickets, people, decisions
    world.write("a.md", "# A\nx")
    with pytest.raises(SyncError, match="not notes"):
        world.syncer().start()
    with Store.open(world.store) as st:
        assert st.counts()["nodes"]["Ticket"] == 5  # untouched
    adopting = world.syncer(adopt=True).start()
    assert adopting.sync_now() is not None
    assert sorted(world.docs()) == ["a.md"]


def test_one_sync_per_store(world: World) -> None:
    world.write("a.md", "# A\nx")
    first = world.syncer().start()
    with pytest.raises(SyncError, match="already running"):
        world.syncer().start()
    first.stop()
    world.syncer().start()  # the lease was released


def test_the_store_may_not_live_inside_the_notes(tmp_path: Path) -> None:
    (tmp_path / "notes").mkdir()
    with pytest.raises(SyncError, match="outside the notes"):
        Syncer(tmp_path / "notes", tmp_path / "notes" / "sub" / "x.rl", home=Home(tmp_path / "home"))
    with pytest.raises(SyncError, match=r"single \.rl"):
        Syncer(tmp_path / "notes", tmp_path / "x.db", home=Home(tmp_path / "home"))


def test_the_notes_are_never_written(world: World) -> None:
    world.write("a.md", "# A\nx")
    world.write("sub/b.md", "# B\n[[a]]")
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in world.notes.rglob("*") if p.is_file()}
    dirs = {p: p.stat().st_mtime_ns for p in world.notes.rglob("*") if p.is_dir()} | {
        world.notes: world.notes.stat().st_mtime_ns
    }
    s = world.syncer().start()
    s.sync_now()
    world.settle(s)
    assert before == {
        p: (p.stat().st_mtime_ns, p.read_bytes()) for p in world.notes.rglob("*") if p.is_file()
    }
    assert dirs == {
        p: p.stat().st_mtime_ns for p in [*list(world.notes.rglob("*")), world.notes] if p.is_dir()
    }


# The threaded syncer and the command line -----------------------------------------------------------------


def test_the_watcher_thread_follows_the_folder_end_to_end(world: World) -> None:
    world.write("a.md", "# A\none")
    batches: list[SyncResult] = []
    s = world.syncer(
        background=True, clock=time.monotonic, debounce=0.2, poll_interval=0.05, on_batch=batches.append
    )
    s.start()
    assert s.wait_idle(30)
    assert [b.seq for b in batches] == [1]
    world.write("b.md", "# B\ntwo")
    world.write("a.md", "# A\nthree")
    assert s.wait_idle(30)
    assert [b.seq for b in batches] == [1, 2]
    (world.notes / "b.md").unlink()
    assert s.wait_idle(30)
    assert sorted(world.docs()) == ["a.md"]
    assert s.status()["builds"] == 3
    assert s.status()["error"] is None
    s.stop()
    assert verify(world.home.audit_path).ok
    assert len(receipts(world.home)) == 3


def hash_schema_file(tmp: Path) -> Path:
    import re

    text = (ROOT / "edgewise.schema.toml").read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    path = tmp / "hash.schema.toml"
    path.write_text(text)
    return path


def test_the_command_line_catches_up_once(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.write("a.md", "# A\nx")
    world.write("Personal/p.md", "# P\nprivate")
    args = [
        str(world.notes), "--store", str(world.store), "--home", str(world.home.root), "--once",
        "--schema", str(hash_schema_file(world.root)), "--exclude", "Personal",
    ]  # fmt: skip
    assert main(args) == 0
    assert "sync 1: +1 ~0 -0 notes" in capsys.readouterr().out
    assert sorted(world.docs()) == ["a.md"]
    assert main(args) == 0
    assert "already up to date" in capsys.readouterr().out
    assert main([str(world.root / "missing"), "--store", str(world.store), "--once"]) == 1


def test_python_dash_m_runs_the_sync(world: World) -> None:
    world.write("a.md", "# A\nx")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    cmd = [
        sys.executable, "-m", "edgewise.sync", str(world.notes), "--store", str(world.store),
        "--home", str(world.home.root), "--schema", str(hash_schema_file(world.root)), "--once",
    ]  # fmt: skip
    done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "sync 1:" in done.stdout
    assert sorted(world.docs()) == ["a.md"]


def test_the_log_stays_verifiable_across_syncs_and_shares_with_other_writers(world: World) -> None:
    world.write("a.md", "# A\nx")
    s = world.syncer().start()
    s.sync_now()
    grant(world)  # a grant: the store secret is already there from the first receipt
    world.write("a.md", "# A\ny")
    world.settle(s)
    got: Callable[[], Any] = lambda: verify(world.home.audit_path)  # noqa: E731
    assert got().ok
    assert got().entries == 2


def test_a_reader_never_sees_a_half_built_store_while_swaps_happen(world: World) -> None:
    for i in range(30):
        world.write(f"n{i:02d}.md", f"# N{i}\nbase text {i}")
    s = world.syncer().start()
    s.sync_now()
    stop = threading.Event()
    seen: set[int] = set()
    failures: list[str] = []

    def reader() -> None:
        while not stop.is_set():
            try:
                with Store.open(world.store) as st:
                    docs = int(st.counts()["nodes"]["Doc"])
                    links = int(st.counts()["edges"]["REFERENCES"])
                    marker = st.run("MATCH (m:EwSync) RETURN m.seq AS seq")
                    vectors = st.run("MATCH (n:Doc) WHERE n._embedding IS NULL RETURN count(n) AS c")[0]["c"]
            except Exception as e:  # any failure to open or read is a half state
                failures.append(f"{type(e).__name__}: {e}")
                continue
            seen.add(int(marker[0]["seq"]))
            # each swap adds one note linking to the first: a whole store has 29 + seq docs, seq - 1 links
            seq = int(marker[0]["seq"])
            if (docs, links, vectors) != (29 + seq, seq - 1, 0):
                failures.append(f"seq {seq}: {docs} docs, {links} links, {vectors} without vectors")

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    for k in range(2, 8):
        world.write(f"added{k}.md", f"# Added {k}\nlinks [[n00]]")
        assert s.sync_now() is not None
    stop.set()
    thread.join(30)
    assert not failures, failures[:3]
    assert len(seen) >= 2  # it really read across swaps


def test_an_unchanged_note_keeps_exactly_the_vector_it_had(world: World) -> None:
    class Jitter(HashEmbedder):
        """Like the real model, a text's vector depends a little on what else is in the batch."""

        def embed_passages(self, texts: Any) -> Any:
            return [[v + 0.001 * len(texts) for v in vec] for vec in super().embed_passages(texts)]

    for i in range(6):
        world.write(f"n{i}.md", f"# N{i}\ntext {i}")
    s = world.syncer(embedder=Jitter(DIMS)).start()
    s.sync_now()

    def vectors() -> dict[str, list[float]]:
        with Store.open(world.store) as st:
            rows = st.run("MATCH (n:Doc) RETURN n.path AS p, n._embedding AS v")
            return {r["p"]: list(r["v"].values) for r in rows}

    before = vectors()
    world.write("n1.md", "# N1\nchanged")
    s.sync_now()
    after = vectors()
    assert after["n0.md"] == before["n0.md"]
    assert after["n5.md"] == before["n5.md"]
    assert after["n1.md"] != before["n1.md"]


def test_a_store_made_by_import_markdown_is_taken_over_and_its_grants_keep_working(world: World) -> None:
    from edgewise.graphio import write_store

    world.write("export.md", "# Export design\nHow the export worker streams rows to CSV.")
    world.write("login.md", "# Login\nPassword reset flow.")
    write_store(
        read_markdown(world.notes), world.store, test_schema(), HashEmbedder(DIMS), store_id="imported-1"
    )
    g = grant(world)  # issued on the imported store, before any sync ran
    world.write("falcon.md", "# Falcon\nThe falcon rollout plan.")
    s = world.syncer().start()
    result = s.sync_now()
    assert result is not None
    assert result.reason == "start"
    assert result.added == ("Doc:falcon.md",)
    assert _store_id(world) == "imported-1"
    with open_walker(world, g) as ew:
        assert found(ew, "falcon rollout")[0] == "Doc:falcon.md"
        assert ew.region.id == g.region_id
    assert receipts(world.home)[0]["resource"] == "edgewise://imported-1"
    assert verify(world.home.audit_path).ok
