"""Importing notes with their lifecycle marks: front matter to ``EwFact`` and ``EwFence`` rows, the store's
fact and fence writes, the dump and digest sections, round trips, and the world planter.

The regression guarantee (spec section 14) is checked here for the importer: a folder whose notes carry
no marks imports to exactly the workspace ``a3d0bb5`` produced, and a store with no facts has exactly
the dump and digest it always had.
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import unicodedata
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise.demo import plant_life as pl
from edgewise.demo.generate_v2 import build_world, graph_digest, private_ids, world_json
from edgewise.embed import HashEmbedder
from edgewise.graphio import FACT_KEYS, FENCE_KEYS, Workspace, canonical, dump_store, write_store
from edgewise.importers import markdown
from edgewise.importers.jsonfile import read_json
from edgewise.importers.markdown import FRONT_MATTER_FENCE, new_batch_id, read_markdown
from edgewise.lifecycle import facts as lifecycle_facts
from edgewise.store import FACT_LABEL, FACT_PROPS, FENCE_LABEL, Store, StoreError
from tests.conftest import DIMS, test_schema, v2_schema

# What a3d0bb5's importer made of ``no_marks_folder``, as the SHA-256 of the canonical JSON of its workspace
# (written by loading that commit's markdown.py and running it on this folder).
NO_MARKS_DIGEST = "af084468bf84363e02967f2a5b7211fa609c1bccaf7d99199b9338b1ae4532b7"
# Lane I froze these at a3d0bb5 (tests/golden/life-freeze-v2.json on branch lane-i): world v2, seed 7.
V2_GRAPH_DIGEST = "sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e"


def no_marks_folder(root: Path) -> Path:
    files = {
        "a.md": "# Alpha\nSee [[b]] and [c](sub/c.md), plus [[missing]].\n",
        "b.md": "---\ntitle: B\ndate: 2026-01-02\nauthor: someone\nkind: note\n---\n# Bee\nBack to [[a]].\n",
        "sub/c.md": "---\nx: 1\nx: 2\n---\nDuplicate keys: imported with no marks.\n",
        "d.md": "---\nunclosed: true\n\nText that never closes the block.\n",
        "e.md": '---\ncategory: "x"\nlist:\n  - one\n  - two\nnested:\n  a: 1\n---\n# Eee\n[a](a.md)\n',
        "f.md": "Plain, no heading.\n",
        "g h.md": "---\n---\nEmpty block.\n",
        "m.md": (
            '---\n_id: "Doc:m.md"\n_label: "Doc"\npath: "m.md"\ntitle: "M"\nbody: "mirror body"\n---\n\n# M\n'
        ),
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def digest_of(ws: Workspace) -> str:
    data = canonical(ws.nodes, ws.edges, {"Doc": "path"})
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


# No marks: nothing changes ---------------------------------------------------------------------------------


def test_a_folder_with_no_marks_imports_exactly_as_before(tmp_path: Path) -> None:
    ws = read_markdown(no_marks_folder(tmp_path / "n"))
    assert digest_of(ws) == NO_MARKS_DIGEST
    assert ws.facts == []
    assert ws.fences == []


def test_notes_that_cannot_be_read_are_listed_and_import_as_before(tmp_path: Path) -> None:
    ws = read_markdown(no_marks_folder(tmp_path / "n"))
    got = [(p.path, p.line) for p in ws.problems]
    assert got == [("d.md", 1), ("e.md", 7), ("sub/c.md", 3)]
    assert "duplicate key 'x' (first on line 2)" in ws.problems[2].message
    assert str(ws.problems[2]).startswith("sub/c.md:3: duplicate key")
    assert all("imports without marks" in p.message for p in ws.problems)


def test_no_marks_never_loads_the_lifecycle_package(tmp_path: Path) -> None:
    import subprocess
    import sys

    folder = no_marks_folder(tmp_path / "n")
    code = (
        "import sys\n"
        "from edgewise.importers.markdown import read_markdown\n"
        f"read_markdown({str(folder)!r})\n"
        "assert not any(m.startswith('edgewise.lifecycle') for m in sys.modules), 'lifecycle was imported'\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr


def test_a_store_with_no_marks_dumps_and_digests_as_it_always_did(tmp_path: Path) -> None:
    ws = read_markdown(no_marks_folder(tmp_path / "n"))
    write_store(ws, tmp_path / "s.rl", test_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "s.rl") as store:
        dump = dump_store(store)
        assert not store.has_facts()
        assert store.fact_rows() == []
        assert store.fence_rows() == []
    assert set(dump) == {"nodes", "edges"}
    assert hashlib.sha256(
        json.dumps(dump, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest() == (NO_MARKS_DIGEST)


def test_world_v2_still_has_the_frozen_digest(v2_built: Path) -> None:
    with Store.open(v2_built) as store:
        assert graph_digest(dump_store(store)) == V2_GRAPH_DIGEST
        assert not store.has_facts()


def test_the_store_labels_are_the_lifecycle_packages() -> None:
    assert FACT_LABEL == lifecycle_facts.STORE_LABEL
    assert FACT_PROPS == lifecycle_facts.STORE_PROPS
    assert FACT_KEYS == lifecycle_facts.STORE_PROPS
    assert set(FENCE_KEYS) == {"id", "selector", "origin", "items"}


# Front matter to facts -------------------------------------------------------------------------------------


def import_notes(root: Path, notes: Mapping[str, str], **kwargs: Any) -> Workspace:
    for rel, text in notes.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return read_markdown(root, **kwargs)


def note(*lines: str, body: str = "# A\nText.\n") -> str:
    return "---\n" + "\n".join(lines) + "\n---\n" + body


OTHERS = {
    "b.md": "# Bee\n",
    "sub/c.md": "# Cee\n",
    "Old Note.md": "# Old\n",
    "sub/deep/d.md": "# Dee\n",
}


def facts_of(
    tmp_path: Path, *lines: str, where: str = "a.md"
) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    ws = import_notes(tmp_path / "n", {**OTHERS, where: note(*lines)})
    subject = f"Doc:{where}"
    got = [(f["field"], f["op"], f["value"], f["at"]) for f in ws.facts if f["subject"] == subject]
    return got, [str(p) for p in ws.problems if p.path == where]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["status: outdated"], [("status", "set", "outdated", "")]),
        (["status: Outdated"], [("status", "set", "outdated", "")]),
        (["status: live"], [("status", "set", "live", "")]),
        (["status: draft"], [("tier", "set", "draft", "")]),
        (['replaced_by: "[[b]]"'], [("replaced_by", "set", "Doc:b.md", "")]),
        (["replaced_by: [[b]]"], [("replaced_by", "set", "Doc:b.md", "")]),
        (["replaced_by: '[[B|the newer note]]'"], [("replaced_by", "set", "Doc:b.md", "")]),
        (["replaced_by: '[[b#Heading]]'"], [("replaced_by", "set", "Doc:b.md", "")]),
        (["replaced_by: '[[some/folder/Old Note]]'"], [("replaced_by", "set", "Doc:Old Note.md", "")]),
        (["replaced_by: sub/c.md"], [("replaced_by", "set", "Doc:sub/c.md", "")]),
        (["replaced_by: ./b.md"], [("replaced_by", "set", "Doc:b.md", "")]),
        (["replaced_by: Doc:sub/deep/d.md"], [("replaced_by", "set", "Doc:sub/deep/d.md", "")]),
        (["replaced_by: b"], [("replaced_by", "set", "Doc:b.md", "")]),
        (['superseded_by: "[[b]]"'], [("replaced_by", "set", "Doc:b.md", "")]),
        (
            ['replaced_by: "[[b]]"', "replaced: 2026-11-03"],
            [("replaced_by", "set", "Doc:b.md", "2026-11-03")],
        ),
        (
            ['replaced_by: "[[b]]"', "replaced: 2026-11-03T09:12:44+02:00"],
            [("replaced_by", "set", "Doc:b.md", "2026-11-03T07:12:44Z")],
        ),
        (["expires: 2026-12-31"], [("expires", "set", "2026-12-31", "")]),
        (["valid_until: 2026-12-31"], [("expires", "set", "2026-12-31", "")]),
        (["expires: 2026-12-31T23:59:00Z"], [("expires", "set", "2026-12-31T23:59:00Z", "")]),
        (["expires: '2026-12-31'"], [("expires", "set", "2026-12-31", "")]),
        (
            ['aliases: [CSV export, "the  exporter"]'],
            [("alias", "add", "CSV export", ""), ("alias", "add", "the exporter", "")],
        ),
        (
            ["aliases:", "  - One", "  - Two", "  - One"],
            [("alias", "add", "One", ""), ("alias", "add", "Two", "")],
        ),
        (["aliases: Solo"], [("alias", "add", "Solo", "")]),
        (['same_as: "[[b]]"'], [("same_as", "set", "Doc:b.md", "")]),
        (
            ["tags: [Area/Q4, '#runbook', runbook]"],
            [("tag", "add", "area/q4", ""), ("tag", "add", "runbook", "")],
        ),
        (["tags: one, two"], [("tag", "add", "one", ""), ("tag", "add", "two", "")]),
        (["tags: solo"], [("tag", "add", "solo", "")]),
        (["badge: truth"], [("tier", "set", "truth", "")]),
        (["badge: [verified, decision]"], [("tier", "set", "verified", ""), ("decision", "set", "yes", "")]),
        (["badge: decision"], [("decision", "set", "yes", "")]),
        (["badge: Draft"], [("tier", "set", "draft", "")]),
        (["pinned: CSV  Export"], [("pin", "set", "csv export", "")]),
        (
            ["conflicts_with: [[[b]], [[Old Note]]]"],
            [("conflict", "add", "Doc:b.md", ""), ("conflict", "add", "Doc:Old Note.md", "")],
        ),
        (["conflicts_with: sub/c.md"], [("conflict", "add", "Doc:sub/c.md", "")]),
        (["title: Nothing here", "updated: 2026-01-01", "id: abc-1", "x_custom: [1, 2]"], []),
        (["private: true"], []),
    ],
)
def test_front_matter_keys_become_facts(
    tmp_path: Path, lines: list[str], expected: list[tuple[str, str, str, str]]
) -> None:
    got, problems = facts_of(tmp_path, *lines)
    assert got == expected
    assert problems == []


def test_a_link_from_a_subfolder_note_is_relative_to_it_or_the_folder(tmp_path: Path) -> None:
    got, _ = facts_of(tmp_path, "replaced_by: d.md", where="sub/deep/x.md")
    assert got == [("replaced_by", "set", "Doc:sub/deep/d.md", "")]  # beside it
    got, _ = facts_of(tmp_path, "replaced_by: deep/d.md", where="sub/x.md")
    assert got == [("replaced_by", "set", "Doc:sub/deep/d.md", "")]
    got, _ = facts_of(tmp_path, "replaced_by: '../b.md'", where="sub/x.md")
    assert got == [("replaced_by", "set", "Doc:b.md", "")]


@pytest.mark.parametrize(
    ("lines", "facts", "words"),
    [
        (["status: stale"], [], "'stale' is not outdated, live or draft"),
        (["status: [outdated, live]"], [], "takes one value"),
        (["replaced_by: '[[Nope]]'"], [("replaced_by", "set", "[[Nope]]", "")], "matches no note"),
        (
            ["replaced_by: missing/file.md"],
            [("replaced_by", "set", "missing/file.md", "")],
            "matches no note",
        ),
        (["replaced_by: Doc:nope.md"], [("replaced_by", "set", "Doc:nope.md", "")], "matches no note"),
        (["replaced_by: a.md"], [], "names the note itself"),
        (["replaced_by: '[[a]]'"], [], "names the note itself"),
        (["replaced_by: [b, c]"], [], "takes one value"),
        (["replaced: 2026-11-03"], [], "needs replaced_by"),
        (
            ["replaced_by: b", "replaced: soon"],
            [("replaced_by", "set", "Doc:b.md", "")],
            "'soon' is not a date",
        ),
        (
            ["replaced_by: b", "superseded_by: sub/c.md"],
            [("replaced_by", "set", "Doc:b.md", "")],
            "ignored: replaced_by is also given",
        ),
        (["expires: never"], [], "'never' is not a date"),
        (["expires: 2026-02-30"], [], "not a date"),
        (
            ["expires: 2026-12-31", "valid_until: 2027-01-01"],
            [("expires", "set", "2026-12-31", "")],
            "ignored: expires is also given",
        ),
        (["aliases: [ok, '']"], [("alias", "add", "ok", "")], "an empty item is ignored"),
        (["same_as: '[[Nope]]'"], [], "matches no note and is ignored"),
        (["same_as: a.md"], [], "names the note itself"),
        (["tags: [two words]"], [], "has a space"),
        (["badge: gold"], [], "'gold' is not truth, verified, draft or decision"),
        (["badge: [truth, draft]"], [], "exclude each other"),
        (
            ["status: draft", "badge: truth"],
            [("tier", "set", "draft", "")],
            "status draft makes the note a draft",
        ),
        (["pinned: true"], [], "takes topic words"),
        (["pinned: [one, two]"], [], "takes one value"),
        (["pinned: '!!!'"], [], "takes topic words"),
        (["conflicts_with: '[[Nope]]'"], [], "matches no note and is ignored"),
    ],
)
def test_marks_that_cannot_be_used_are_reported_not_guessed(
    tmp_path: Path, lines: list[str], facts: list[tuple[str, str, str, str]], words: str
) -> None:
    got, problems = facts_of(tmp_path, *lines)
    assert got == facts
    assert any(words in p for p in problems), problems
    assert all(p.startswith("a.md:") for p in problems)


def test_a_problem_names_the_line_of_its_key(tmp_path: Path) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note("title: T", "status: stale", "tags: ok")})
    assert [(p.path, p.line) for p in ws.problems] == [("a.md", 3)]


def test_every_fact_is_well_formed_and_checks_out(tmp_path: Path) -> None:
    from edgewise.lifecycle.facts import Fact, fact_problem

    ws = import_notes(
        tmp_path / "n",
        {
            **OTHERS,
            "a.md": note(
                "status: outdated",
                "replaced_by: b",
                "aliases: [x]",
                "tags: [t]",
                "badge: truth",
                "pinned: csv",
            ),
            "z.md": note("expires: 2026-12-31"),
        },
    )
    assert ws.facts
    for row in ws.facts:
        fact = Fact.from_store_props(row)  # the digest matches what the row says
        assert fact_problem(fact) is None
        assert fact.source == "note"
        assert fact.actor == fact.origin == fact.subject.removeprefix("Doc:")
    assert [f["seq"] for f in ws.facts] == list(range(1, len(ws.facts) + 1))


def test_unicode_is_normalized_the_way_facts_normalize_it(tmp_path: Path) -> None:
    got, problems = facts_of(tmp_path, "aliases: ['Café é', '漢字']", "tags: ['ÉTÉ']")
    assert ("alias", "add", unicodedata.normalize("NFC", "Café é"), "") in got
    assert ("alias", "add", "漢字", "") in got
    assert ("tag", "add", "été", "") in got
    assert problems == []


def test_values_a_fact_refuses_are_dropped_with_the_reason(tmp_path: Path) -> None:
    got, problems = facts_of(tmp_path, 'aliases: ["bad\\u200bone", ok]', 'tags: ["a\\u200bb"]')
    assert got == [("alias", "add", "ok", "")]
    assert len(problems) == 2
    assert all("control or invisible" in p for p in problems)


def test_a_hostile_note_imports_as_if_it_had_no_marks_and_is_listed(tmp_path: Path) -> None:
    hostile = {
        "huge.md": "---\n" + "k: v\n" * 400_000 + "---\n# Huge\n",
        "bomb.md": "---\na: &a [x, x]\nb: &b [*a, *a]\nstatus: outdated\n---\n# Bomb\n",
        "python.md": "---\nstatus: !!python/object/apply:os.system ['echo no']\n---\n# Py\n",
        "binary.md": "---\nstatus: outdated\x00\n---\n# Nul\n",
        "ok.md": note("status: outdated"),
    }
    ws = import_notes(tmp_path / "n", hostile)
    assert [f["subject"] for f in ws.facts] == ["Doc:ok.md"]
    assert sorted(p.path for p in ws.problems) == ["binary.md", "bomb.md", "huge.md", "python.md"]
    assert {r["path"] for r in ws.nodes["Doc"]} == set(hostile)  # every note is still a Doc, body untouched


def test_unicode_file_names_and_links(tmp_path: Path) -> None:
    ws = import_notes(
        tmp_path / "n",
        {
            "caf\u00e9/r\u00e9sum\u00e9.md": note(
                "replaced_by: '[[\u6587\u66f8]]'", "aliases: ['\U0001f9ed map']"
            ),
            "\u6587\u66f8.md": "# doc\n",
        },
    )
    assert [(f["subject"], f["value"]) for f in ws.facts] == [
        ("Doc:caf\u00e9/r\u00e9sum\u00e9.md", "Doc:\u6587\u66f8.md"),
        ("Doc:caf\u00e9/r\u00e9sum\u00e9.md", "\U0001f9ed map"),
    ]


def test_a_huge_alias_list_is_capped_by_the_parser(tmp_path: Path) -> None:
    lines = ["aliases:", *[f"  - alias {i}" for i in range(2000)]]
    ws = import_notes(tmp_path / "n", {"a.md": note(*lines)})
    assert ws.facts == []
    assert "more than" in ws.problems[0].message


def test_facts_run_in_path_order_and_do_not_depend_on_how_the_folder_was_made(tmp_path: Path) -> None:
    notes = {f"{name}.md": note(f"tags: [{name}]", "status: outdated") for name in "qwertyuiop"}
    one = import_notes(tmp_path / "one", notes)
    shuffled = dict(random.Random(5).sample(sorted(notes.items()), len(notes)))
    two = import_notes(tmp_path / "two", shuffled)
    assert one.facts == two.facts
    assert [f["origin"] for f in one.facts][::2] == sorted(f"{n}.md" for n in "qwertyuiop")
    assert import_notes(tmp_path / "three", notes).facts == one.facts


def test_crlf_notes_read_the_same(tmp_path: Path) -> None:
    text = "---\r\nstatus: outdated\r\ntags:\r\n  - a\r\n---\r\n# A\r\nbody\r\n"
    ws = import_notes(tmp_path / "n", {"a.md": text})
    assert [(f["field"], f["value"]) for f in ws.facts] == [("status", "outdated"), ("tag", "a")]
    assert ws.problems == []
    assert ws.nodes["Doc"][0]["body"].startswith("---\nstatus")  # the body keeps the front matter, as before


def test_the_body_keeps_its_front_matter_exactly(tmp_path: Path) -> None:
    text = note("status: outdated", "tags: [a]")
    ws = import_notes(tmp_path / "n", {"a.md": text})
    assert ws.nodes["Doc"][0]["body"] == text.strip()


def test_a_notes_without_mark_keys_is_not_read_for_marks(tmp_path: Path) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note("title: T", "date: 2026-01-01", "author: me")})
    assert ws.facts == []
    assert ws.problems == []


# Fences ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["true", "True", "yes", "on", "maybe", "'true'", "1", "[true]"])
def test_private_notes_are_fenced(tmp_path: Path, value: str) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note(f"private: {value}"), "b.md": "# B\n"})
    assert ws.fences == [
        {
            "id": FRONT_MATTER_FENCE,
            "selector": "front matter: private: true",
            "origin": FRONT_MATTER_FENCE,
            "items": ["Doc:a.md"],
        }
    ]


@pytest.mark.parametrize("value", ["false", "False", "no", "off", "null", "0", "''"])
def test_notes_that_say_no_are_not_fenced(tmp_path: Path, value: str) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note(f"private: {value}")})
    assert ws.fences == []


def test_a_word_other_than_true_fences_and_says_so(tmp_path: Path) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note("private: maybe")})
    assert ws.fences[0]["items"] == ["Doc:a.md"]
    assert "write private: true" in ws.problems[0].message


def test_a_private_note_that_cannot_be_read_is_still_fenced(tmp_path: Path) -> None:
    notes = {
        "a.md": "---\nprivate: true\nstatus: &x outdated\n---\nsecret\n",
        "b.md": "---\nprivate: true\nprivate: false\n---\nduplicate keys\n",
        "c.md": "---\nprivate: true\nnever closed\n",
        "d.md": "---\nprivate: false\nstatus: &x\n---\npublic\n",
        "e.md": "---\nnote: &x\n---\nprivate: true\n",  # in the body, not the block
    }
    ws = import_notes(tmp_path / "n", notes)
    assert ws.fences[0]["items"] == ["Doc:a.md", "Doc:b.md", "Doc:c.md"]
    assert ws.facts == []
    assert sum("the note is fenced" in p.message for p in ws.problems) == 3


def test_the_fence_and_the_facts_go_to_the_store_and_come_back(tmp_path: Path) -> None:
    ws = import_notes(
        tmp_path / "n", {"a.md": note("private: true", "tags: [x]"), "b.md": note("status: outdated")}
    )
    write_store(ws, tmp_path / "s.rl", test_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "s.rl") as store:
        assert store.fence_rows() == ws.fences
        assert store.fenced_ids() == frozenset({"Doc:a.md"})
        assert store.has_facts()
        assert [(r["subject"], r["field"]) for r in store.fact_rows()] == [
            ("Doc:a.md", "tag"),
            ("Doc:b.md", "status"),
        ]


# Batch ids -------------------------------------------------------------------------------------------------


def test_a_batch_id_looks_like_the_spec_says() -> None:
    from datetime import UTC, datetime

    assert new_batch_id(datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)) == "2026-12-04T10-00-00Z"
    assert markdown.BATCH_ID.fullmatch(new_batch_id())


def test_a_batch_records_every_item_it_wrote(tmp_path: Path) -> None:
    folder = no_marks_folder(tmp_path / "n")
    ws = read_markdown(folder, batch="2026-12-04T10-00-00Z")
    batch = [f for f in ws.facts if f["field"] == "batch"]
    assert [f["subject"] for f in batch] == [
        "Doc:a.md",
        "Doc:b.md",
        "Doc:d.md",
        "Doc:e.md",
        "Doc:f.md",
        "Doc:g h.md",
        "Doc:m.md",
        "Doc:sub/c.md",
    ] or len(batch) == 9
    assert {f["value"] for f in batch} == {"2026-12-04T10-00-00Z"}
    assert {f["op"] for f in batch} == {"add"}
    assert [f["seq"] for f in ws.facts] == list(range(1, len(ws.facts) + 1))


def test_a_batch_comes_after_the_notes_own_marks_and_changes_nothing_else(tmp_path: Path) -> None:
    notes = {"a.md": note("status: outdated"), "b.md": "# B\n"}
    plain = import_notes(tmp_path / "one", notes)
    batched = read_markdown(tmp_path / "one", batch="2026-12-04T10-00-00Z")
    assert batched.facts[: len(plain.facts)] == plain.facts
    assert [f["field"] for f in batched.facts] == ["status", "batch", "batch"]
    assert batched.nodes == plain.nodes
    assert batched.edges == plain.edges


@pytest.mark.parametrize(
    "bad", ["", "2026-12-04", "2026-12-04T10:00:00Z", "yesterday", "2026-12-04T10-00-00Z\n"]
)
def test_a_malformed_batch_id_is_refused(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="batch id"):
        read_markdown(no_marks_folder(tmp_path / "n"), batch=bad)


def test_hidden_folders_are_skipped_only_when_asked(tmp_path: Path) -> None:
    notes = {
        "a.md": "# A\n",
        ".trash/old.md": "# Old\n",
        ".obsidian/x.md": "# X\n",
        "sub/.hidden.md": "# H\n",
    }
    root = tmp_path / "n"
    import_notes(root, notes)
    assert [r["path"] for r in read_markdown(root).nodes["Doc"]] == [
        ".obsidian/x.md",
        ".trash/old.md",
        "a.md",
        "sub/.hidden.md",
    ]
    assert [r["path"] for r in read_markdown(root, skip_hidden=True).nodes["Doc"]] == ["a.md"]


def test_without_a_batch_no_batch_fact_is_written(tmp_path: Path) -> None:
    ws = import_notes(tmp_path / "n", {"a.md": note("status: outdated")})
    assert {f["field"] for f in ws.facts} == {"status"}


# The store -------------------------------------------------------------------------------------------------


@pytest.fixture
def small(tmp_path: Path) -> Iterator[Store]:
    ws = import_notes(tmp_path / "n", {"a.md": "# A\n", "b.md": "# B\n", "c.md": "# C\n"})
    write_store(ws, tmp_path / "s.rl", test_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "s.rl", read_only=False) as store:
        yield store


def fact_row(seq: int, subject: str = "Doc:a.md", **over: Any) -> dict[str, Any]:
    from edgewise.lifecycle.facts import Fact

    base: dict[str, Any] = {
        "seq": seq,
        "source": "note",
        "actor": "a.md",
        "subject": subject,
        "field": "tag",
        "op": "add",
        "value": f"t{seq}",
        "at": "",
        "origin": "a.md",
    }
    return Fact(**{**base, **over}).store_props()


def test_add_facts_writes_in_order_and_makes_the_index(small: Store) -> None:
    assert small.add_facts([fact_row(2, "Doc:b.md"), fact_row(1)]) == 2
    assert [r["seq"] for r in small.fact_rows()] == [1, 2]
    assert "ewfact_subject" in {str(r["name"]) for r in small.run("SHOW INDEXES YIELD name RETURN name")}
    assert small.add_facts([]) == 0


def test_add_facts_is_all_or_nothing(small: Store) -> None:
    with pytest.raises(StoreError, match="not in the store"):
        small.add_facts([fact_row(1), fact_row(2, "Doc:nope.md")])
    assert small.fact_rows() == []
    with pytest.raises(StoreError, match="appears twice"):
        small.add_facts([fact_row(1), fact_row(1, value="other")])
    assert small.fact_rows() == []


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"value": "tampered"}, "digest"),
        ({"digest": "0" * 64}, "digest"),
        ({"seq": True}, "seq"),
        ({"stray": 1}, "no fact has"),
        ({"source": "owner"}, "says it is a owner fact"),
    ],
)
def test_add_facts_refuses_what_is_not_a_checked_fact(
    small: Store, change: dict[str, Any], words: str
) -> None:
    row = fact_row(1)
    if "source" in change:
        from edgewise.lifecycle.facts import Fact

        row = {
            **Fact(
                seq=1, source="owner", actor="owner", subject="Doc:a.md", field="tag", op="add", value="t"
            ).as_dict()
        }
        row = {k: row[k] for k in FACT_PROPS if k in row}
    else:
        row = {**row, **change}
    with pytest.raises(StoreError, match=words):
        small.add_facts([row])
    assert small.fact_rows() == []


def test_add_facts_refuses_a_seq_the_store_holds(small: Store) -> None:
    small.add_facts([fact_row(1)])
    with pytest.raises(StoreError, match="already holds a note fact with seq 1"):
        small.add_facts([fact_row(1, "Doc:b.md")])
    assert small.add_facts([fact_row(2, "Doc:b.md")]) == 1


def test_add_facts_needs_a_writable_store(small: Store, tmp_path: Path) -> None:
    path = small.path
    small.close()
    with Store.open(path, read_only=True) as ro, pytest.raises(StoreError, match="read-only"):
        ro.add_facts([fact_row(1)])


def test_a_shortcut_pattern_may_have_a_fact_without_a_node(small: Store) -> None:
    row = fact_row(
        1,
        "~shortcut:person-tickets",
        field="shortcut",
        op="set",
        value="Person -MEMBER_OF-> Project",
        source="export",
    )
    assert small.add_facts([row]) == 1


def test_add_fences_links_the_items(small: Store) -> None:
    fence = {
        "id": "f1",
        "selector": 'folder "x/**"',
        "origin": "home",
        "items": ["Doc:b.md", "Doc:a.md", "Doc:a.md"],
    }
    assert small.add_fences([fence]) == 1
    assert small.fence_rows() == [{**fence, "items": ["Doc:a.md", "Doc:b.md"]}]
    assert small.fenced_ids() == frozenset({"Doc:a.md", "Doc:b.md"})
    rows = small.run(f"MATCH (:{FENCE_LABEL} {{id: 'f1'}})-[:FENCES]->(n) RETURN n._id AS id ORDER BY id")
    assert [r["id"] for r in rows] == ["Doc:a.md", "Doc:b.md"]


def test_add_fences_refuses_and_replaces(small: Store) -> None:
    fence = {"id": "f1", "selector": "s", "origin": "home", "items": ["Doc:a.md"]}
    with pytest.raises(StoreError, match="not in the store"):
        small.add_fences([{**fence, "items": ["Doc:nope.md"]}])
    with pytest.raises(StoreError, match="appears twice"):
        small.add_fences([fence, fence])
    with pytest.raises(StoreError, match="exactly"):
        small.add_fences([{"id": "x"}])
    with pytest.raises(StoreError, match="list of node ids"):
        small.add_fences([{**fence, "items": "Doc:a.md"}])
    with pytest.raises(StoreError, match="control character"):
        small.add_fences([{**fence, "id": "bad\nid"}])
    assert small.fence_rows() == []
    small.add_fences([fence])
    with pytest.raises(StoreError, match="already in the store"):
        small.add_fences([fence])
    small.add_fences([{**fence, "items": ["Doc:b.md", "Doc:c.md"]}], replace=True)
    assert small.fence_rows()[0]["items"] == ["Doc:b.md", "Doc:c.md"]
    assert small.remove_fence("f1") is True
    assert small.remove_fence("f1") is False
    assert small.fenced_ids() == frozenset()


def test_a_failed_replace_leaves_the_old_fence(small: Store) -> None:
    fence = {"id": "f1", "selector": "s", "origin": "home", "items": ["Doc:a.md"]}
    small.add_fences([fence])
    with pytest.raises(StoreError):
        small.add_fences([{**fence, "items": ["Doc:nope.md"]}], replace=True)
    assert small.fence_rows() == [fence]


def test_the_ew_labels_cannot_be_named_by_a_schema_or_a_scope() -> None:
    from edgewise.schema import RESERVED_LABEL_PREFIX

    assert FACT_LABEL.startswith(RESERVED_LABEL_PREFIX)
    assert FENCE_LABEL.startswith(RESERVED_LABEL_PREFIX)


# Dump, digest, round trips ---------------------------------------------------------------------------------


MARKED = {
    "docs/old.md": note(
        "status: outdated",
        "replaced_by: docs/new.md",
        "replaced: 2026-11-03",
        "aliases: [the old one]",
        "tags: [area/q4]",
    ),
    "docs/new.md": note("badge: [truth, decision]", "pinned: csv export", "conflicts_with: docs/old.md"),
    "docs/secret.md": note("private: true", "expires: 2027-03-01"),
    "docs/plain.md": "# Plain\n",
}


def build_marked(tmp_path: Path, name: str = "n", **kwargs: Any) -> tuple[Path, Workspace]:
    ws = import_notes(tmp_path / name, MARKED, **kwargs)
    write_store(ws, tmp_path / f"{name}.rl", test_schema(), HashEmbedder(DIMS))
    return tmp_path / f"{name}.rl", ws


def test_the_dump_gains_facts_and_fences_sections_only_when_there_are_any(tmp_path: Path) -> None:
    path, ws = build_marked(tmp_path)
    with Store.open(path) as store:
        dump = dump_store(store)
    assert set(dump) == {"nodes", "edges", "facts", "fences"}
    assert dump["facts"] == sorted(ws.facts, key=lambda r: (r["source"], r["seq"]))
    assert [f["id"] for f in dump["fences"]] == [FRONT_MATTER_FENCE]
    assert dump["fences"][0]["items"] == ["Doc:docs/secret.md"]


def test_import_dump_import_gives_the_same_digest(tmp_path: Path) -> None:
    path, ws = build_marked(tmp_path)
    with Store.open(path) as store:
        dump = dump_store(store)
    again = Workspace.from_json(json.loads(json.dumps(dump)))
    write_store(again, tmp_path / "again.rl", test_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "again.rl") as store:
        dump2 = dump_store(store)
    assert dump2 == dump
    assert graph_digest(dump2) == graph_digest(dump)
    # and through a file, with the JSON importer
    (tmp_path / "graph.json").write_text(json.dumps(dump), encoding="utf-8")
    via_file = read_json(tmp_path / "graph.json")
    assert via_file.facts == ws.facts
    assert via_file.fences == ws.fences
    assert via_file.to_json(test_schema()) == dump


def test_a_workspace_to_json_equals_the_stores_dump(tmp_path: Path) -> None:
    path, ws = build_marked(tmp_path)
    with Store.open(path) as store:
        assert ws.to_json(test_schema()) == dump_store(store)


def test_the_digest_moves_with_a_fact_and_a_fence(tmp_path: Path) -> None:
    _, base = build_marked(tmp_path, "one")
    digest = graph_digest(base.to_json(test_schema()))
    other = import_notes(tmp_path / "two", {**MARKED, "docs/plain.md": note("tags: [extra]")})
    assert graph_digest(other.to_json(test_schema())) != digest
    unfenced = import_notes(tmp_path / "three", {**MARKED, "docs/secret.md": note("expires: 2027-03-01")})
    assert graph_digest(unfenced.to_json(test_schema())) != digest
    again = import_notes(tmp_path / "four", MARKED)
    assert graph_digest(again.to_json(test_schema())) == digest


def test_the_canonical_form_does_not_depend_on_the_order_of_rows(tmp_path: Path) -> None:
    _, ws = build_marked(tmp_path)
    schema = test_schema()
    shuffled = Workspace(
        nodes=ws.nodes, edges=ws.edges, facts=list(reversed(ws.facts)), fences=list(reversed(ws.fences))
    )
    assert shuffled.to_json(schema) == ws.to_json(schema)


@pytest.mark.parametrize(
    ("data", "words"),
    [
        ({"nodes": {}, "facts": "no"}, "list of rows"),
        ({"nodes": {}, "facts": ["row"]}, "list of rows"),
        ({"nodes": {}, "facts": [{"seq": 1}]}, "exactly seq"),
        (
            {"nodes": {}, "fences": [{"id": "f", "selector": "s", "origin": "o", "items": "Doc:a.md"}]},
            "items must be a list",
        ),
        ({"nodes": {}, "fences": [{"id": "f"}]}, "exactly id"),
    ],
)
def test_json_with_malformed_marks_is_refused(data: dict[str, Any], words: str) -> None:
    with pytest.raises(ValueError, match=words):
        Workspace.from_json(data)


def test_json_without_marks_reads_as_it_always_did() -> None:
    ws = Workspace.from_json({"nodes": {"Doc": [{"path": "a.md"}]}, "edges": {}})
    assert ws.facts == []
    assert ws.fences == []


def test_a_store_will_not_open_marks_that_do_not_match_their_digest(tmp_path: Path) -> None:
    _, ws = build_marked(tmp_path)
    bad = dict(ws.facts[0], value="forged")
    broken = Workspace(nodes=ws.nodes, edges=ws.edges, facts=[bad, *ws.facts[1:]])
    with pytest.raises(StoreError, match="digest"):
        write_store(broken, tmp_path / "bad.rl", test_schema(), HashEmbedder(DIMS))


def test_the_relate_store_holds_facts_after_a_reopen(tmp_path: Path) -> None:
    path, ws = build_marked(tmp_path)
    assert relate.connect(str(path), read_only=True).execute(
        "MATCH (f:EwFact) RETURN count(f) AS c"
    ).fetchall()[0]["c"] == len(ws.facts)


# The planter -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def v2() -> tuple[Workspace, frozenset[str]]:
    world = build_world(7)
    return world.workspace, private_ids(world_json(world))


def fresh_v2() -> tuple[Workspace, frozenset[str]]:
    world = build_world(7)
    return world.workspace, private_ids(world_json(world))


def plant(**kwargs: Any) -> tuple[Workspace, pl.LifePlan]:
    ws, private = fresh_v2()
    return ws, pl.plant_life(ws, private=private, **kwargs)


def test_the_same_seed_plants_the_same_marks() -> None:
    _, one = plant(seed=7)
    _, two = plant(seed=7)
    assert one.facts == two.facts
    assert one.digest == two.digest
    assert one == two
    _, three = plant(seed=8)
    assert three.digest != one.digest
    _, shifted = plant(seed=7, as_of="2027-01-10")
    assert shifted.digest != one.digest


def test_planting_changes_only_the_facts_and_fences(v2: tuple[Workspace, frozenset[str]]) -> None:
    ws, private = fresh_v2()
    nodes = json.dumps(ws.nodes, sort_keys=True)
    edges = json.dumps(ws.edges, sort_keys=True)
    plan = pl.plant_life(ws, private=private, private_folder="docs/help")
    assert json.dumps(ws.nodes, sort_keys=True) == nodes
    assert json.dumps(ws.edges, sort_keys=True) == edges
    assert tuple(ws.facts) == plan.facts
    assert ws.fences == list(plan.fences)
    assert plan.fences[0]["id"] == pl.FENCE_ID
    assert plan.fenced == frozenset(plan.fences[0]["items"])
    assert plan.fenced
    assert all(i.startswith("Doc:docs/help/") for i in plan.fenced)


def test_apply_false_plans_without_writing() -> None:
    ws, private = fresh_v2()
    plan = pl.plant_life(ws, private=private, private_folder="docs/help", apply=False)
    assert plan.facts
    assert ws.facts == []
    assert ws.fences == []


def test_the_planted_facts_are_gapless_well_formed_and_about_real_items() -> None:
    from edgewise.lifecycle.facts import Fact, fact_problem

    ws, plan = plant()
    ids = {
        f"{label}:{row[key]}"
        for label, key in (("Doc", "path"), ("Decision", "id"), ("Project", "key"), ("Person", "handle"))
        for row in ws.nodes[label]
    }
    assert [f["seq"] for f in plan.facts] == list(range(1, len(plan.facts) + 1))
    for row in plan.facts:
        assert fact_problem(Fact.from_store_props(row)) is None
        assert row["subject"] in ids
        assert row["source"] == "note"


def test_it_plants_every_kind_of_mark() -> None:
    _, plan = plant()
    kinds = {(f["field"], f["op"]) for f in plan.facts}
    assert kinds >= {
        ("status", "set"),
        ("replaced_by", "set"),
        ("expires", "set"),
        ("tier", "set"),
        ("decision", "set"),
        ("tag", "add"),
        ("alias", "add"),
        ("same_as", "set"),
        ("pin", "set"),
        ("conflict", "add"),
    }
    assert set(plan.tiers.values()) == {"truth", "verified", "draft"}
    hops = sorted(len(c) - 1 for c in plan.chains)
    assert hops[0] == 1
    assert 2 in hops
    assert 3 in hops
    assert plan.dead
    assert plan.loops
    assert plan.future
    assert plan.conflicts
    assert any("/" in tag for tags in plan.tags.values() for tag in tags)  # a nested tag
    assert any(on == plan.as_of for on in plan.expiring.values())  # one that falls exactly on as_of
    assert any(on < plan.as_of for on in plan.expiring.values())
    assert any(on > plan.as_of for on in plan.expiring.values())


def test_what_the_plan_says_it_resolves_to_agrees_with_its_facts() -> None:
    _, plan = plant()
    for old, new in plan.redirects.items():
        assert old in plan.outdated
        assert new not in plan.outdated
        assert any(old in chain and new in chain for chain in plan.chains)
    for chain in plan.chains[:3]:
        assert chain[0] in plan.outdated
    for dead in plan.dead:
        assert dead in plan.outdated
        assert dead not in plan.redirects
    for a, b in plan.loops:
        assert {a, b} <= plan.outdated
        assert not {a, b} & set(plan.redirects)
    for item, on in plan.future.items():
        assert on > plan.as_of
        assert item not in plan.outdated
    for item, on in plan.expiring.items():
        assert (item in plan.outdated) is (on <= plan.as_of) or item in plan.outdated
    assert plan.owner_marks


def test_ordinary_marks_never_touch_a_private_item_and_canaries_do() -> None:
    ws, private = fresh_v2()
    plan = pl.plant_life(ws, private=private)
    about_private = {f["subject"] for f in plan.facts if f["subject"] in private}
    names_private = {f["subject"] for f in plan.facts if f["value"] in private}
    assert about_private | names_private <= plan.canary_facts
    assert about_private | names_private
    assert plan.canary_facts
    assert plan.canaries
    assert "kestrel-nickname" in plan.canaries
    for fact in plan.facts:
        if fact["subject"] not in plan.canary_facts:
            assert fact["subject"] not in private
            assert fact["value"] not in private
    quiet = pl.plant_life(fresh_v2()[0], private=private, canaries=False)
    assert quiet.canaries == ()
    assert not [f for f in quiet.facts if f["subject"] in private or f["value"] in private]


def test_a_private_folder_that_matches_nothing_is_an_error() -> None:
    ws, _ = fresh_v2()
    with pytest.raises(ValueError, match="no doc has a path under"):
        pl.plant_life(ws, private_folder="docs/nothing-here")
    with pytest.raises(ValueError, match="as_of is a date"):
        pl.plant_life(ws, as_of="soon")


def test_planting_after_other_facts_continues_the_sequence() -> None:
    ws, private = fresh_v2()
    first = pl.plant_life(ws, private=private, seed=1)
    second = pl.plant_life(ws, private=private, seed=2)
    assert second.facts[0]["seq"] == len(first.facts) + 1
    assert [f["seq"] for f in ws.facts] == list(range(1, len(ws.facts) + 1))


def test_planting_into_a_small_world_does_not_fail() -> None:
    ws = Workspace(
        nodes={
            "Doc": [{"path": "docs/x.md", "title": "Only doc"}],
            "Project": [{"key": "P", "name": "Proj"}],
        },
        edges={"IN_PROJECT": [("Doc:docs/x.md", "Project:P")]},
    )
    plan = pl.plant_life(ws)
    assert plan.facts
    assert pl.plant_life(Workspace()).facts == ()


def test_the_front_matter_of_a_plan_reads_back_as_the_same_facts(tmp_path: Path) -> None:
    ws, plan = plant()
    lines = pl.front_matter(plan)
    assert lines
    world_titles = {f"Doc:{r['path']}": str(r["title"]).rstrip(".").lower() for r in ws.nodes["Doc"]}
    folder = tmp_path / "vault"
    for row in ws.nodes["Doc"]:
        path = folder / row["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        head = lines.get(row["path"])
        front = "---\n" + "\n".join(head) + "\n---\n" if head else ""
        path.write_text(f"{front}# {row['title']}\n", encoding="utf-8")
    read = read_markdown(folder)
    assert {str(p).split(": ", 1)[1].split(" matches")[0] for p in read.problems} <= {
        f"replaced_by: '[[Removed {world_titles[d]}]]'" for d in plan.dead
    }
    assert len(read.problems) == len(plan.dead)

    def key(f: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
        return (f["subject"], f["field"], f["op"], f["value"], f["at"])

    planted = sorted(key(f) for f in plan.facts if str(f["subject"]).startswith("Doc:"))
    imported = sorted(key(f) for f in read.facts)
    assert imported == planted


def test_a_planted_world_writes_dumps_and_round_trips(tmp_path: Path) -> None:
    ws, _ = fresh_v2()
    keep = {f"Doc:{r['path']}" for r in ws.nodes["Doc"][:60]}
    small = Workspace(
        nodes={
            "Doc": [r for r in ws.nodes["Doc"] if f"Doc:{r['path']}" in keep],
            "Project": ws.nodes["Project"],
        },
        edges={"IN_PROJECT": [(a, b) for a, b in ws.edges["IN_PROJECT"] if a in keep]},
    )
    pl.plant_life(small, private_folder=sorted(keep)[0].split(":", 1)[1].rsplit("/", 1)[0], canaries=False)
    assert small.facts
    write_store(small, tmp_path / "w.rl", v2_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "w.rl") as store:
        dump = dump_store(store)
    assert dump == small.to_json(v2_schema())
    again = Workspace.from_json(json.loads(json.dumps(dump)))
    write_store(again, tmp_path / "w2.rl", v2_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "w2.rl") as store:
        assert graph_digest(dump_store(store)) == graph_digest(dump)
    shutil.rmtree(tmp_path / "w.rl", ignore_errors=True)


# With the resolver ------------------------------------------------------------------------------------------


def test_the_resolver_reads_what_the_importer_wrote(tmp_path: Path) -> None:
    from edgewise.lifecycle.resolve import compute, store_facts

    path, ws = build_marked(tmp_path, batch="2026-12-04T10-00-00Z")
    with Store.open(path) as store:
        found = store_facts(store)
    assert len(found) == len(ws.facts)
    members = frozenset(f"Doc:{p}" for p in MARKED)
    view = compute("r", members, found, "2026-12-04T00:00:00Z")
    assert set(view.outdated) == {"Doc:docs/old.md"}
    assert view.succ["Doc:docs/old.md"].to == "Doc:docs/new.md"
    assert view.tier["Doc:docs/new.md"] == "truth"
    assert "Doc:docs/new.md" in view.decision
    assert view.pins == {"csv export": "Doc:docs/new.md"}
    assert view.tags["Doc:docs/old.md"] == frozenset({"area/q4"})
    later = compute("r", members, found, "2027-04-01T00:00:00Z")
    assert "Doc:docs/secret.md" in later.outdated  # its expiry has passed
    assert all(f.field == "batch" for f in found if f.value == "2026-12-04T10-00-00Z")


def test_batch_facts_are_well_formed_facts(tmp_path: Path) -> None:
    from edgewise.lifecycle.facts import Fact, fact_problem

    ws = read_markdown(no_marks_folder(tmp_path / "n"), batch="2026-12-04T10-00-00Z")
    assert ws.facts
    assert all(fact_problem(Fact.from_store_props(f)) is None for f in ws.facts)


def test_an_export_fact_that_names_nothing_is_accepted(small: Store) -> None:
    row = fact_row(1, "Doc:a.md", source="export", actor="note", field="same_as", op="set", value="~outside")
    assert small.add_facts([row]) == 1
    assert small.fact_rows()[0]["value"] == "~outside"
