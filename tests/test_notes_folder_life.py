"""The notes folder with lifecycle marks: the front matter an Obsidian user would keep, from the region's
resolved view, and the same bytes as ever when the view says nothing (spec sections 5, 14 and 16.2)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
from edgewise.demo import plant_life as pl
from edgewise.demo.generate_v2 import build_world, private_ids, world_json
from edgewise.importers.front_matter import parse
from edgewise.importers.markdown import read_markdown
from edgewise.lifecycle.view import LifeView, Redirect
from edgewise.notes_folder import (
    NotesError,
    RegionItems,
    compiled_scope,
    content_sha256,
    ensure_notes,
    export_notes,
    life_marks,
    links_in,
    note_paths,
    read_region,
    render_notes,
)

ROOT = Path(__file__).resolve().parents[1]
CREW = ROOT / CREW_SCOPE
# Frozen at a3d0bb5 (tests/golden/life-freeze-v2.json on branch lane-i): the crew region of world v2.
CREW_NOTES_SHA256 = "1b15b6f1e7f2ec089948a5dd8444315745f8e6846d5615eaa061f2716a578a8b"


@pytest.fixture(scope="module")
def region(v2_store_path: Path) -> tuple[RegionItems, Any]:
    scope = compiled_scope(v2_store_path, CREW)
    return read_region(v2_store_path, scope), scope.schema


@pytest.fixture(scope="module")
def plan() -> pl.LifePlan:
    world = build_world(7)
    return pl.plant_life(world.workspace, private=private_ids(world_json(world)))


def view_of(plan: pl.LifePlan, members: set[str]) -> LifeView:
    """What a resolver would give the region from the plan: members only, as the walker's view is."""
    at = {f["subject"]: f["at"] for f in plan.facts if f["field"] == "replaced_by"}

    def inside(ids: Any) -> list[str]:
        return [i for i in ids if i in members]

    aliases: dict[str, list[str]] = {}
    for item, names in plan.aliases.items():
        for name in names if item in members else ():
            aliases.setdefault(name, []).append(item)
    return LifeView.build(
        "crew",
        as_of=plan.as_of,
        outdated=dict.fromkeys(inside(plan.outdated), ""),
        succ={
            old: Redirect(new, at.get(old, ""))
            for old, new in plan.redirects.items()
            if old in members and new in members
        },
        tier={i: t for i, t in plan.tiers.items() if i in members},
        decision=inside(plan.decisions),
        tags={i: t for i, t in plan.tags.items() if i in members},
        aliases=aliases,
        same_as={a: b for a, b in plan.same_as.items() if a in members and b in members},
        pins={topic: i for i, topic in plan.pins.items() if i in members},
        conflicts=[(a, b) for a, b in plan.conflicts if a in members and b in members],
    )


@pytest.fixture(scope="module")
def view(region: tuple[RegionItems, Any], plan: pl.LifePlan) -> LifeView:
    built = view_of(plan, set(region[0].items))
    assert built is not LifeView.EMPTY
    return built


def test_a_folder_with_no_marks_is_the_folder_it_always_was(v2_store_path: Path, tmp_path: Path) -> None:
    for name, life in (("none", None), ("empty", LifeView.EMPTY)):
        folder = export_notes(v2_store_path, CREW, tmp_path / name, life=life)
        assert folder.sha256 == CREW_NOTES_SHA256
        assert folder.life == ""
        assert "life" not in folder.record()


def test_a_view_that_says_nothing_changes_nothing(region: tuple[RegionItems, Any]) -> None:
    reg, schema = region
    plain = render_notes(reg, schema)
    assert render_notes(reg, schema, None) == plain
    assert render_notes(reg, schema, LifeView.EMPTY) == plain
    assert life_marks(None, {}) == {}
    assert life_marks(LifeView.EMPTY, {}) == {}


def test_marks_go_after_the_items_own_properties(region: tuple[RegionItems, Any], view: LifeView) -> None:
    reg, schema = region
    plain = render_notes(reg, schema)
    marked = render_notes(reg, schema, view)
    assert set(plain) == set(marked)
    changed = {rel for rel in plain if plain[rel] != marked[rel]}
    assert changed
    for rel in changed:
        head_plain = plain[rel].split("---\n")[1]
        head_marked = marked[rel].split("---\n")[1]
        assert head_marked.startswith(head_plain)  # nothing the note had is moved or lost
        assert marked[rel].split("---\n", 2)[2] == plain[rel].split("---\n", 2)[2]  # the body is the same
    assert render_notes(reg, schema, view) == marked  # the same bytes every time


def test_the_marks_say_what_the_view_says(region: tuple[RegionItems, Any], view: LifeView) -> None:
    reg, schema = region
    stems, paths = note_paths(reg, schema)
    marked = render_notes(reg, schema, view)
    seen: dict[str, dict[str, Any]] = {}
    for node, rel in paths.items():
        parsed = parse(marked[rel], rel)
        assert parsed is not None
        seen[node] = {k: v for k, v in parsed.values.items() if not k.startswith("_")}
    for node in view.outdated:
        if node.startswith("Doc:"):
            assert seen[node]["status"] == "outdated"
    for node, redirect in view.succ.items():
        assert seen[node]["replaced_by"] == f"[[{stems[redirect.to]}]]"
        assert seen[node].get("replaced", "") == redirect.on
    for node, tags in view.tags.items():
        assert list(seen[node]["tags"]) == sorted(tags)
    for alias, ids in view.aliases.items():
        for node in ids:
            assert alias in seen[node]["aliases"]
    for node, canonical in view.same_as.items():
        assert seen[node]["same_as"] == f"[[{stems[canonical]}]]"
    for node, tier in view.tier.items():
        assert tier in seen[node]["badge"]
    for node in view.decision:
        assert "decision" in seen[node]["badge"]
    for topic, node in view.pins.items():
        said = seen[node]["pinned"]
        assert topic in ([said] if isinstance(said, str) else said)
    for a, b in view.conflicts:
        assert f"[[{stems[b]}]]" in seen[a]["conflicts_with"]
        assert f"[[{stems[a]}]]" in seen[b]["conflicts_with"]
    unmarked = [n for n, found in seen.items() if not {"status", "tags", "badge", "aliases"} & set(found)]
    assert unmarked  # most of the folder is as it was


def test_every_link_in_a_mark_is_a_note_of_the_folder(
    region: tuple[RegionItems, Any], view: LifeView
) -> None:
    reg, schema = region
    stems, _ = note_paths(reg, schema)
    names = set(stems.values())
    marked = render_notes(reg, schema, view)
    plain = render_notes(reg, schema)
    for text in marked.values():
        head = text.split("---\n")[1]
        for name in links_in(head):
            assert name in names
    assert sum(len(links_in(t.split("---\n")[1])) for t in marked.values()) > 0
    assert sum(len(links_in(t.split("---\n")[1])) for t in plain.values()) == 0


def test_a_key_the_item_already_has_is_not_written_twice(
    region: tuple[RegionItems, Any], plan: pl.LifePlan
) -> None:
    reg, schema = region
    tickets = sorted(
        n for n, (label, props) in reg.items.items() if label == "Ticket" and props.get("status")
    )
    assert tickets
    ticket = tickets[0]
    view = LifeView.build("crew", as_of=plan.as_of, outdated={ticket: ""})
    rel = note_paths(reg, schema)[1][ticket]
    head = render_notes(reg, schema, view)[rel].split("---\n")[1]
    assert len(re.findall(r"^status: ", head, re.MULTILINE)) == 1
    assert render_notes(reg, schema, view)[rel] == render_notes(reg, schema)[rel]


def test_nothing_outside_the_region_is_in_the_folder(
    region: tuple[RegionItems, Any], plan: pl.LifePlan, view: LifeView
) -> None:
    reg, schema = region
    marked = "\n".join(render_notes(reg, schema, view).values())
    assert plan.canaries
    for forbidden in plan.canaries:
        assert forbidden not in marked
    members = set(reg.items)
    about = set(view.outdated) | set(view.tags) | set(view.tier) | set(view.pins.values())
    assert about <= members


def test_the_marks_read_back_through_the_importer(
    region: tuple[RegionItems, Any], view: LifeView, tmp_path: Path
) -> None:
    """The keys the folder writes are the keys the importer reads: strip each doc note to its marks, import
    the folder, and the facts are the view's."""
    reg, schema = region
    stems, paths = note_paths(reg, schema)
    marked = render_notes(reg, schema, view)
    docs = {node: rel for node, rel in paths.items() if node.startswith("Doc:")}
    vault = tmp_path / "vault"
    for node, rel in docs.items():
        parsed = parse(marked[rel], rel)
        assert parsed is not None
        keep = [
            f"{k}: {json.dumps(v, ensure_ascii=False)}"
            for k, v in parsed.values.items()
            if k
            in (
                "status",
                "replaced_by",
                "replaced",
                "aliases",
                "same_as",
                "tags",
                "badge",
                "pinned",
                "conflicts_with",
            )
        ]
        target = vault / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            ("---\n" + "\n".join(keep) + "\n---\n" if keep else "") + f"# {stems[node]}\n", encoding="utf-8"
        )
    read = read_markdown(vault)
    assert read.problems == []
    item_of = {f"Doc:{rel}": node for node, rel in docs.items()}

    def back(value: str) -> str:
        return item_of.get(value, value)

    got = {(item_of[f["subject"]], f["field"], f["op"], back(f["value"])) for f in read.facts}
    want: set[tuple[str, str, str, str]] = set()
    for node in view.outdated:
        if node in docs:
            want.add((node, "status", "set", "outdated"))
    for node, redirect in view.succ.items():
        if node in docs:
            want.add((node, "replaced_by", "set", redirect.to))
    for node, tags in view.tags.items():
        if node in docs:
            want |= {(node, "tag", "add", t) for t in tags}
    for alias, ids in view.aliases.items():
        want |= {(n, "alias", "add", alias) for n in ids if n in docs}
    for node, tier in view.tier.items():
        if node in docs:
            want.add((node, "tier", "set", tier))
    for node in view.decision:
        if node in docs:
            want.add((node, "decision", "set", "yes"))
    for node, canonical in view.same_as.items():
        if node in docs:
            want.add((node, "same_as", "set", canonical))
    for topic, node in view.pins.items():
        if node in docs:
            want.add((node, "pin", "set", topic))
    for a, b in view.conflicts:
        want |= {(x, "conflict", "add", y) for x, y in ((a, b), (b, a)) if x in docs and y in docs}
    assert want
    assert got == want


def test_the_cache_names_the_view_and_checks_the_notes(
    v2_store_path: Path, view: LifeView, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    plain = ensure_notes(v2_store_path, CREW, cache)
    marked = ensure_notes(v2_store_path, CREW, cache, life=view)
    assert plain.root != marked.root
    assert plain.sha256 == CREW_NOTES_SHA256
    assert marked.sha256 != plain.sha256
    assert marked.life == view.life_digest
    assert json.loads((marked.root.parent / "notes.json").read_text())["life"] == view.life_digest
    assert "life" not in json.loads((plain.root.parent / "notes.json").read_text())
    assert ensure_notes(v2_store_path, CREW, cache, life=view).sha256 == marked.sha256  # opened, not rebuilt
    assert ensure_notes(v2_store_path, CREW, cache, life=LifeView.EMPTY).root == plain.root
    edited = next(p for p in sorted(marked.root.rglob("*.md")) if "status" in p.read_text())
    edited.write_text(edited.read_text() + "tampered\n", encoding="utf-8")
    with pytest.raises(NotesError, match="not the notes that were built"):
        ensure_notes(v2_store_path, CREW, cache, life=view)
    assert content_sha256(plain.root)[0] == CREW_NOTES_SHA256


def test_two_views_with_different_marks_make_different_folders(
    v2_store_path: Path, region: tuple[RegionItems, Any], tmp_path: Path
) -> None:
    reg, _ = region
    doc = sorted(n for n in reg.items if n.startswith("Doc:"))[0]
    one = LifeView.build("crew", as_of="2026-12-04", outdated={doc: ""})
    two = LifeView.build("crew", as_of="2026-12-04", tags={doc: ["q4"]})
    a = export_notes(v2_store_path, CREW, tmp_path / "a", life=one)
    b = export_notes(v2_store_path, CREW, tmp_path / "b", life=two)
    assert len({a.sha256, b.sha256, CREW_NOTES_SHA256}) == 3
    assert a.files == b.files
    assert a.index == b.index


def view_marks_keys(marks: Mapping[str, list[tuple[str, Any]]]) -> list[str]:
    return [k for rows in marks.values() for k, _ in rows]


def test_marks_are_listed_in_a_fixed_order() -> None:
    stems = {"Doc:a.md": "A", "Doc:b.md": "B"}
    view = LifeView.build(
        "r",
        as_of="2026-12-04",
        outdated={"Doc:a.md": "2026-11-01"},
        succ={"Doc:a.md": Redirect("Doc:b.md", "2026-11-01")},
        tier={"Doc:b.md": "truth"},
        decision=["Doc:b.md"],
        tags={"Doc:a.md": ["x", "area/q4"]},
        aliases={"old name": ["Doc:a.md"]},
        pins={"csv export": "Doc:b.md"},
        conflicts=[("Doc:a.md", "Doc:b.md")],
        same_as={"Doc:a.md": "Doc:b.md"},
    )
    marks = life_marks(view, stems)
    assert marks["Doc:a.md"] == [
        ("status", "outdated"),
        ("replaced_by", "[[B]]"),
        ("replaced", "2026-11-01"),
        ("aliases", ["old name"]),
        ("same_as", "[[B]]"),
        ("tags", ["area/q4", "x"]),
        ("conflicts_with", ["[[B]]"]),
    ]
    assert marks["Doc:b.md"] == [
        ("badge", ["decision", "truth"]),
        ("pinned", "csv export"),
        ("conflicts_with", ["[[A]]"]),
    ]
    assert life_marks(view, {"Doc:a.md": "A"})["Doc:a.md"][0] == ("status", "outdated")
    assert "Doc:b.md" not in life_marks(view, {"Doc:a.md": "A"})
    assert ("replaced_by", "[[B]]") not in life_marks(view, {"Doc:a.md": "A"})["Doc:a.md"]
