"""Rules, part 2: evaluating selectors and lifecycle lines per region (spec 3.3, 3.5, 13.2, G9, G10).

What these tests hold the evaluator to:

* every selector of 3.3 means what the spec says, on members only, with NFC on both sides of a comparison;
* a folder glob matches as a reference matcher does, and in bounded time on hostile patterns;
* every lifecycle statement gives exactly the facts the resolver's contract asks for, in run order, with a
  folder file's widening lines held back;
* G10: rewrite everything a region does not show (non-member items, hidden properties, hidden links, facts
  about non-members) and the rule facts are the same, byte for byte, in memory and on real stores, and the
  queries the evaluation runs (statements and row counts) are the same too;
* G9: the view built with rules names members only, and the region's members never move;
* A's resolver works end to end on a real store with rules applied, and fails closed on a text that no
  longer parses.
"""

from __future__ import annotations

import datetime as dt
import random
import tempfile
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import region as R
from edgewise.embed import HashEmbedder
from edgewise.grants import Home
from edgewise.lifecycle import facts as F
from edgewise.lifecycle import log as L
from edgewise.lifecycle import rules
from edgewise.lifecycle import select as S
from edgewise.lifecycle.resolve import RegionContext, gather, resolve
from edgewise.lifecycle.view import LifeView
from edgewise.scope import Scope, compile_scope
from edgewise.store import Store
from tests.conftest import DIMS, SCOPES, build_store, scope, test_schema

SID = "test-store"
NOW = "2026-12-01T12:00:00Z"
SCHEMA = test_schema()

# Unicode: the same name composed (NFC) and decomposed (NFD), as macOS hands file names out.
CAFE_NFC = unicodedata.normalize("NFC", "café")
CAFE_NFD = unicodedata.normalize("NFD", "café")


def program_lines(text: str) -> tuple[rules.RunLine, ...]:
    return tuple(r for r in rules.run_order({"home": text}) if rules.is_lifecycle(r.statement))


def applied(
    text: str, folders: Mapping[str, str] | None = None, ids: Mapping[str, str] | None = None
) -> L.AppliedRules:
    files = {**{f"folder:{k}": v for k, v in (folders or {}).items()}}
    files.update({f"ids:{k}": v for k, v in (ids or {}).items()})
    files["home"] = text
    digest = F.sha256(F.canonical(list(files.items())))
    return L.AppliedRules(1, digest, files)


# A small in-memory world -------------------------------------------------------------------------------


@dataclass
class World:
    nodes: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    links: list[tuple[str, str, str]] = field(default_factory=list)
    facts: dict[str, list[F.Fact]] = field(default_factory=dict)

    def add(self, label: str, **props: Any) -> str:
        key = props[SCHEMA.labels[label].key]
        node = f"{label}:{key}"
        self.nodes[node] = (label, props)
        return node

    def link(self, rel: str, a: str, b: str) -> None:
        if a != b:  # a store refuses a link from an item to itself
            self.links.append((rel, a, b))

    def note(
        self, subject: str, field_: str, value: str, op: F.Op = "add", seq: int = 1, at: str = ""
    ) -> None:
        f = F.Fact(
            seq=seq, source="note", actor="n.md", subject=subject, field=field_, op=op, value=value, at=at
        )
        self.facts.setdefault(subject, []).append(f)

    def selection(
        self, members: frozenset[str], vis: S.Visibility, as_of: str = NOW, **kw: Any
    ) -> S.Selection:
        book = S.FactBook({k: tuple(v) for k, v in self.facts.items()}, members, as_of)
        return S.Selection(S.MemorySource(self.nodes, self.links, members), vis, members, book, **kw)


def vis_of(name: str) -> S.Visibility:
    return S.Visibility.of_scope(scope(name))


OWNER = S.Visibility.owner(SCHEMA)
DAY = dt.datetime(2026, 11, 2, 9, tzinfo=dt.UTC)


def sample_world() -> World:
    w = World()
    w.add("Project", key="ATL", name="Atlas", summary="export service")
    w.add("Project", key="LDR", name="Leadership", summary="private plans")
    w.add(
        "Ticket",
        key="ATL-1",
        title="Export to CSV times out",
        body="deprecated path",
        status="open",
        priority="high",
        created=DAY,
        updated=DAY + dt.timedelta(days=18),
    )
    w.add(
        "Ticket",
        key="ATL-2",
        title="Move export to a queue",
        body="layoff plan",
        status="closed",
        priority="low",
        created=DAY + dt.timedelta(days=3),
    )
    w.add("Ticket", key="LDR-1", title="Reorg", body="layoff", status="open", priority="high")
    w.add("Doc", path="docs/export.md", title="Export design", body="Streams rows.")
    w.add("Doc", path=f"Work/{CAFE_NFD}/menu.md", title="Menu", body="Coffee.")
    w.add("Doc", path="Work/Clients/acme.md", title="Acme", body="Client.")
    w.add("Person", handle="ana", name="Ana", role="human")
    w.add("Decision", id="D-1", text="Queue it", decided_at=DAY + dt.timedelta(days=8))
    w.link("IN_PROJECT", "Ticket:ATL-1", "Project:ATL")
    w.link("IN_PROJECT", "Ticket:ATL-2", "Project:ATL")
    w.link("IN_PROJECT", "Ticket:LDR-1", "Project:LDR")
    w.link("IN_PROJECT", "Doc:docs/export.md", "Project:LDR")
    w.link("BLOCKS", "Ticket:ATL-2", "Ticket:ATL-1")
    w.link("REFERENCES", "Ticket:ATL-1", "Doc:docs/export.md")
    w.link("DECIDED_IN", "Decision:D-1", "Ticket:ATL-2")
    return w


# Folder globs ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "path", "hit"),
    [
        ("Work/**", "Work/a.md", True),
        ("Work/**", "Work/x/y/z.md", True),
        ("Work/**", "Work", False),
        ("Work/**", "Workshop/a.md", False),
        ("Work/", "Work/x/a.md", True),
        ("Work/*", "Work/a.md", True),
        ("Work/*", "Work/x/a.md", False),
        ("**/a.md", "a.md", True),
        ("**/a.md", "x/y/a.md", True),
        ("**/a.md", "x/ya.md", False),
        ("a/**/b/**/c.md", "a/b/c.md", True),
        ("a/**/b/**/c.md", "a/x/b/y/z/c.md", True),
        ("a/**/b/**/c.md", "a/x/y/c.md", False),
        ("docs/*.md", "docs/export.md", True),
        ("docs/*.md", "docs/export.txt", False),
        ("docs/e?port.md", "docs/export.md", True),
        ("docs/e?port.md", "docs/e/port.md", False),
        ("docs/*e*x*.md", "docs/rexex.md", True),
        ("Docs/**", "docs/a.md", False),  # case-sensitive
        ("docs/[a].md", "docs/[a].md", True),  # brackets are literal
        ("docs/[a].md", "docs/a.md", False),
        ("a.md", "a.md", True),
        ("**", "anything/at/all.md", True),
        (f"Work/{CAFE_NFC}/**", f"Work/{CAFE_NFD}/menu.md", True),  # NFC pattern, NFD path
        (f"Work/{CAFE_NFD}/*", f"Work/{CAFE_NFC}/menu.md", True),  # and the other way round
    ],
)
def test_glob_means_what_the_spec_says(pattern: str, path: str, hit: bool) -> None:
    assert S.Glob(pattern).match(path) is hit


def _ref_segment(p: str, s: str) -> bool:
    if not p:
        return not s
    if p[0] == "*":
        return any(_ref_segment(p[1:], s[i:]) for i in range(len(s) + 1))
    return bool(s) and (p[0] == "?" or p[0] == s[0]) and _ref_segment(p[1:], s[1:])


def _ref(p: list[str], s: list[str]) -> bool:
    if not p:
        return not s
    if p[0] == "**":
        if all(x == "**" for x in p):
            return len(s) >= 1
        return any(_ref(p[1:], s[i:]) for i in range(len(s) + 1))
    return bool(s) and _ref_segment(p[0], s[0]) and _ref(p[1:], s[1:])


def reference(pattern: str, path: str) -> bool:
    pattern = unicodedata.normalize("NFC", pattern)
    if pattern.endswith("/"):
        pattern += "**"
    return _ref(pattern.split("/"), unicodedata.normalize("NFC", path).split("/"))


@settings(max_examples=1500, deadline=None)
@given(
    pattern=st.text(alphabet="ab*?/", min_size=1, max_size=12),
    path=st.text(alphabet="ab/", min_size=1, max_size=10),
)
def test_glob_agrees_with_a_backtracking_reference(pattern: str, path: str) -> None:
    # ``**`` is special only as a whole segment; elsewhere it is a star (the reference reads it so too).
    assert S.Glob(pattern).match(path) is reference(pattern, path)


@pytest.mark.parametrize(
    "pattern",
    [
        "*a" * 2000,
        "**/" * 1300 + "z",
        "?" * 1023 + "*b",
        "*" + "?a" * 1500 + "*",
        "a/**/" * 800 + "b",
    ],
)
def test_glob_is_fast_on_hostile_patterns(pattern: str) -> None:
    paths = ["a" * 1000, "/".join(["a"] * 500), "a/" * 400 + "b", "ab" * 500]
    glob = S.Glob(pattern)
    start = time.perf_counter()
    for p in paths * 25:
        glob.match(p)
    assert time.perf_counter() - start < 2.0, "a hostile glob must cost a bounded time per path"


# Comparing values --------------------------------------------------------------------------------------


def where(text: str) -> rules.SelWhere:
    stmt = rules.parse(f"keep {text}").statements[0]
    assert isinstance(stmt, rules.Keep)
    sel = stmt.expr.first
    assert isinstance(sel, rules.SelWhere)
    return sel


@pytest.mark.parametrize(
    ("kind", "stored", "line", "hit"),
    [
        ("string", "open", 'where status = "open"', True),
        ("string", "open", 'where status != "open"', False),
        ("string", "Open", 'where status = "open"', False),  # = is exact
        ("string", CAFE_NFD, f'where status = "{CAFE_NFC}"', True),
        ("string", "closed", 'where status in ["open", "closed"]', True),
        ("text", "The export is DEPRECATED now", 'where body contains "deprecated"', True),
        ("text", "undeprecated", 'where body contains "deprecated"', False),  # words, not substrings
        ("text", "use the job queue today", 'where body contains "job queue"', True),
        ("text", "use the queue job", 'where body contains "job queue"', False),
        ("text", "ﬁle", 'where body contains "file"', True),  # NFKC
        ("text", "anything", 'where body contains "!!"', False),  # no words: nothing
        ("int", 3, "where n >= 3", True),
        ("int", 3, "where n < 3", False),
        ("float", 0.1, "where n = 0.1", True),
        ("int", 3, 'where n = "3"', False),  # wrong kind: never
        ("int", 3, 'where n != "3"', False),
        ("int", True, "where n = 1", False),  # a bool is not a number
        ("datetime", DAY, "where d = 2026-11-02", True),
        ("datetime", DAY, "where d > 2026-11-01", True),
        ("datetime", DAY, "where d in [2026-11-01, 2026-11-02]", True),
        ("datetime", "2026-11-02T23:30:00-05:00", "where d = 2026-11-03", True),  # UTC day
        ("bool", True, 'where flag = "true"', False),
    ],
)
def test_compare(kind: str, stored: Any, line: str, hit: bool) -> None:
    sel = where(line)
    assert S.compare(kind, stored, sel.op, sel.value) is hit


# Selectors over a region -------------------------------------------------------------------------------


def names(ids: frozenset[str]) -> set[str]:
    return set(ids)


def matched(sel: S.Selection, text: str) -> set[str]:
    stmt = rules.parse(f"keep {text}").statements[0]
    assert isinstance(stmt, rules.Keep)
    return set(rules.select(stmt.expr, sel))


def test_every_selector_on_the_owner_view() -> None:
    w = sample_world()
    w.note("Ticket:ATL-1", "tag", "area/q4")
    w.note("Ticket:ATL-2", "tag", "area")
    w.note("Ticket:ATL-2", "tier", "verified", op="set")
    w.note("Doc:docs/export.md", "batch", "2026-11-30T09-12-44Z")
    w.note("Doc:docs/export.md", "decision", "yes", op="set")
    sel = w.selection(
        frozenset(w.nodes), OWNER, ids_files={"old.txt": "# old ones\nTicket:ATL-2\n\nATL-1\nnope\n"}
    )
    assert matched(sel, "all") == set(w.nodes)
    assert matched(sel, "label Ticket") == {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:LDR-1"}
    assert matched(sel, 'folder "Work/**"') == {f"Doc:Work/{CAFE_NFD}/menu.md", "Doc:Work/Clients/acme.md"}
    assert matched(sel, f'folder "Work/{CAFE_NFC}/*"') == {f"Doc:Work/{CAFE_NFD}/menu.md"}
    assert matched(sel, "tag area") == {"Ticket:ATL-1", "Ticket:ATL-2"}
    assert matched(sel, "tag area/q4") == {"Ticket:ATL-1"}
    assert matched(sel, "badge verified") == {"Ticket:ATL-2"}
    assert matched(sel, "badge decision") == {"Doc:docs/export.md"}
    assert matched(sel, "project ATL") == {"Ticket:ATL-1", "Ticket:ATL-2"}
    assert matched(sel, "project LDR") == {"Ticket:LDR-1", "Doc:docs/export.md"}
    assert matched(sel, "id Ticket:ATL-1") == {"Ticket:ATL-1"}
    assert matched(sel, "id ATL-1") == {"Ticket:ATL-1"}, "a bare key that names one member"
    assert matched(sel, 'ids from "old.txt"') == {"Ticket:ATL-2", "Ticket:ATL-1"}
    assert matched(sel, 'ids from "missing.txt"') == set()
    assert matched(sel, "import 2026-11-30T09-12-44Z") == {"Doc:docs/export.md"}
    assert matched(sel, "created before 2026-11-03") == {"Ticket:ATL-1"}
    assert matched(sel, "created from 2026-11-02 to 2026-11-05") == {"Ticket:ATL-1", "Ticket:ATL-2"}
    assert matched(sel, "decided after 2026-11-09") == {"Decision:D-1"}
    # ``date``: the first visible date in schema order (updated, decided_at, at, created).
    assert matched(sel, "date after 2026-11-09") == {"Ticket:ATL-1", "Decision:D-1"}
    assert matched(sel, "date after 2026-11-10") == {"Ticket:ATL-1"}, "after is strict"
    assert matched(sel, "date before 2026-11-10") == {"Ticket:ATL-2"}
    assert matched(sel, 'where status = "open"') == {"Ticket:ATL-1", "Ticket:LDR-1"}
    assert matched(sel, 'where body contains "layoff"') == {"Ticket:ATL-2", "Ticket:LDR-1"}
    assert matched(sel, 'label Ticket and where status = "open" and not project LDR') == {"Ticket:ATL-1"}


def test_a_region_sees_only_what_its_scope_shows() -> None:
    w = sample_world()
    vis = vis_of("project-only")  # Project and Ticket; titles and status only; IN_PROJECT, BLOCKS, DUPLICATES
    members = frozenset({"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2"})
    sel = w.selection(members, vis)
    assert matched(sel, 'where body contains "layoff"') == set(), "a hidden property matches nothing"
    assert matched(sel, "created before 2027-01-01") == set(), "a hidden date matches nothing"
    assert matched(sel, "project LDR") == set(), "a project that is not a member matches nothing"
    assert matched(sel, "id Ticket:LDR-1") == set()
    assert matched(sel, "label Doc") == set(), "a hidden label matches nothing"
    assert matched(sel, 'folder "**"') == set()
    assert matched(sel, "project ATL") == {"Ticket:ATL-1", "Ticket:ATL-2"}
    assert matched(sel, 'where status = "open"') == {"Ticket:ATL-1"}
    assert matched(sel, "all") == set(members)
    # A link type the scope does not follow is not seen, even between two members.
    no_in = replace(vis, edges=frozenset(e for e in vis.edges if e[0] != "IN_PROJECT"))
    assert matched(w.selection(members, no_in), "project ATL") == set()


def test_a_bare_key_names_one_member_whatever_is_hidden() -> None:
    w = sample_world()
    w.add("Doc", path="ATL-1", title="a doc keyed like a ticket", body="")
    both = frozenset({"Ticket:ATL-1", "Doc:ATL-1"})
    assert matched(w.selection(both, OWNER), "id ATL-1") == set(), "two members share the key: nothing"
    one = frozenset({"Ticket:ATL-1"})
    assert matched(w.selection(one, OWNER), "id ATL-1") == {"Ticket:ATL-1"}, "the hidden Doc is never asked"


def test_fact_book_drops_malformed_and_foreign_facts() -> None:
    good = F.Fact(seq=1, source="note", actor="a", subject="Ticket:A-1", field="tag", op="add", value="x")
    bad = replace(good, value="Not Lower")
    foreign = replace(good, subject="Ticket:B-1")
    book = S.FactBook(
        {"Ticket:A-1": (good, bad, foreign), "Ticket:B-1": (foreign,)}, frozenset({"Ticket:A-1"}), NOW
    )
    assert book.about("Ticket:A-1") == [good]
    assert book.about("Ticket:B-1") == ()
    assert book.tagged("x") == {"Ticket:A-1"}


def test_tags_respect_precedence_and_as_of() -> None:
    w = sample_world()
    w.note("Ticket:ATL-1", "tag", "q4", at="2026-12-10")
    w.facts["Ticket:ATL-2"] = [
        F.Fact(seq=1, source="note", actor="n", subject="Ticket:ATL-2", field="tag", op="add", value="q4"),
        F.Fact(
            seq=2, source="owner", actor="owner", subject="Ticket:ATL-2", field="tag", op="remove", value="q4"
        ),
        F.Fact(seq=3, source="agent", actor="bot", subject="Ticket:ATL-2", field="tag", op="add", value="q4"),
    ]
    members = frozenset(w.nodes)
    assert matched(w.selection(members, OWNER), "tag q4") == set(), "not yet in force; removed by the owner"
    later = w.selection(members, OWNER, as_of="2026-12-11T00:00:00Z")
    assert matched(later, "tag q4") == {"Ticket:ATL-1"}


# Lifecycle lines ---------------------------------------------------------------------------------------


def run(
    w: World,
    text: str,
    members: frozenset[str] | None = None,
    vis: S.Visibility = OWNER,
    folders: Mapping[str, str] | None = None,
    **kw: Any,
) -> list[F.Fact]:
    a = applied(text, folders)
    lines = rules.lifecycle_lines(a.files)
    sel = w.selection(members if members is not None else frozenset(w.nodes), vis, **kw)
    return rules.run_lifecycle(lines, sel, a.digest)


def triples(facts: Sequence[F.Fact]) -> set[tuple[str, str, str, str]]:
    return {(f.subject, f.field, f.op, f.value) for f in facts}


def test_every_lifecycle_statement_gives_the_contracted_facts() -> None:
    w = sample_world()
    w.note("Ticket:ATL-2", "tier", "truth", op="set")
    text = "\n".join(
        [
            'outdated where status = "open" and project ATL replaced-by Ticket:ATL-2 on 2026-11-03',
            "redirect Doc:docs/export.md to ATL-2",
            "redirect along BLOCKS",
            "expires label Decision on 2027-01-01",
            "keep id Ticket:ATL-2",
            'badge draft folder "Work/**"',
            "badge decision label Decision",
            "unbadge truth label Ticket",
            "unbadge decision id Decision:D-1",
            'tag customer folder "Work/Clients/**"',
            "untag customer id Doc:Work/Clients/acme.md",
            'alias "Bob" is Person:ana',
            "same Ticket:ATL-1 as Ticket:ATL-2",
            'pin Doc:docs/export.md for "CSV  Export"',
            "lens q4 label Decision",
            "conflict Ticket:ATL-1 and Ticket:LDR-1",
            "shortcut person-tickets Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket",
            'exclude folder ".obsidian/**"',
            "agent claude sees label Ticket",
        ]
    )
    out = run(w, text)
    assert triples(out) == {
        ("Ticket:ATL-1", "status", "set", "outdated"),
        ("Ticket:ATL-1", "replaced_by", "set", "Ticket:ATL-2"),
        ("Doc:docs/export.md", "replaced_by", "set", "Ticket:ATL-2"),
        ("Ticket:ATL-1", "replaced_by", "set", "Ticket:ATL-2"),  # along BLOCKS: ATL-2 -BLOCKS-> ATL-1
        ("Decision:D-1", "expires", "set", "2027-01-01"),
        ("Ticket:ATL-2", "status", "set", "live"),
        (f"Doc:Work/{CAFE_NFD}/menu.md", "tier", "set", "draft"),
        ("Doc:Work/Clients/acme.md", "tier", "set", "draft"),
        ("Decision:D-1", "decision", "set", "yes"),
        ("Ticket:ATL-2", "tier", "clear", ""),  # only where the badge is truth
        ("Decision:D-1", "decision", "set", "no"),
        ("Doc:Work/Clients/acme.md", "tag", "add", "customer"),
        ("Doc:Work/Clients/acme.md", "tag", "remove", "customer"),
        ("Person:ana", "alias", "add", "Bob"),
        ("Ticket:ATL-1", "same_as", "set", "Ticket:ATL-2"),
        ("Doc:docs/export.md", "pin", "set", "csv export"),
        ("Decision:D-1", "lens", "add", "q4"),
        ("Ticket:ATL-1", "conflict", "add", "Ticket:LDR-1"),
        ("~shortcut:person-tickets", "shortcut", "set", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"),
    }
    for f in out:
        assert F.fact_problem(f) is None
        assert f.source == "rule"
        assert f.origin == "home"
        assert f.actor.startswith(applied(text).digest + ":")
    first = [f for f in out if f.field == "status" and f.value == "outdated"]
    assert {f.at for f in first} == {"2026-11-03"}
    assert {f.seq for f in first} == {1}
    assert [f.seq for f in out] == sorted(f.seq for f in out), "facts come in run order"


def test_a_replacement_never_replaces_itself_and_unknown_targets_stay_as_written() -> None:
    w = sample_world()
    out = run(
        w, "outdated label Ticket replaced-by Ticket:ATL-2\noutdated id Ticket:LDR-1 replaced-by Doc:gone.md"
    )
    assert ("Ticket:ATL-2", "status", "set", "outdated") not in triples(out)
    assert ("Ticket:LDR-1", "replaced_by", "set", "Doc:gone.md") in triples(out)


def test_later_lines_see_earlier_tags_and_badges_never_later_ones() -> None:
    w = sample_world()
    text = "outdated tag hot\ntag hot label Ticket\nbadge truth tag hot\noutdated badge truth"
    out = run(w, text)
    outdated = {f.subject for f in out if f.field == "status"}
    assert outdated == {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:LDR-1"}
    assert all(f.seq == 4 for f in out if f.field == "status"), "line 1 cannot see line 2's tag"


def test_folder_rules_narrow_only() -> None:
    w = sample_world()
    folder = "\n".join(
        [
            "outdated label Ticket",  # narrowing: runs
            "badge truth label Ticket",  # raises rank: held
            "keep id Ticket:ATL-1",  # live: held
            'pin Ticket:ATL-1 for "export"',  # held
            "lens all-of-it all # yes, all",  # held
            "agent crew sees all",  # access: never per region, and held
            "tag old label Ticket",  # narrowing: runs
        ]
    )
    out = run(w, "", folders={"vault": folder})
    assert {(f.field, f.value) for f in out} == {("status", "outdated"), ("tag", "old")}
    assert {f.origin for f in out} == {"folder:vault"}
    home = run(w, "keep id Ticket:ATL-1", folders={"vault": folder})
    assert [f.seq for f in home][-1] > max(f.seq for f in home if f.origin != "home"), "home lines run last"


def test_ids_snapshots_are_not_rules_files() -> None:
    a = applied('outdated ids from "old.txt"', ids={"old.txt": "Ticket:ATL-1\n"})
    assert [name for name, _ in rules.rules_files(a.files)] == ["home"]
    assert rules.ids_files(a.files) == {"old.txt": "Ticket:ATL-1\n"}
    w = sample_world()
    lines = rules.lifecycle_lines(a.files)
    sel = w.selection(frozenset(w.nodes), OWNER, ids_files=rules.ids_files(a.files))
    assert triples(rules.run_lifecycle(lines, sel, a.digest)) == {
        ("Ticket:ATL-1", "status", "set", "outdated")
    }


# G10: hidden data changes nothing (in memory, many graphs) -------------------------------------------------

TAGS = ("area", "area/q4", "billing", "export")
WORDS = ("export", "queue", "layoff", "error", "csv", "token")
STATUSES = ("open", "closed", "in progress")
KEYS = ("ATL", "BCN", "LDR")
FOLDERS = ("docs", "docs/api", "Work", "Work/Clients", f"Work/{CAFE_NFC}", f"Work/{CAFE_NFD}")
DATES = ("2026-10-01", "2026-11-02", "2026-11-20", "2026-12-24")
BATCH = "2026-11-30T09-12-44Z"


def _when(rnd: random.Random) -> dt.datetime | None:
    if rnd.random() < 0.2:
        return None
    return dt.datetime(2026, rnd.randint(9, 12), rnd.randint(1, 28), rnd.randint(0, 23), tzinfo=dt.UTC)


def _text(rnd: random.Random) -> str:
    return " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(0, 4)))


def random_world(rnd: random.Random) -> World:
    w = World()
    for key in KEYS:
        w.add("Project", key=key, name=f"P {key}", summary=_text(rnd))
    tickets = []
    for i in range(rnd.randint(1, 7)):
        t = w.add(
            "Ticket",
            key=f"{rnd.choice(KEYS)}-{i}",
            title=_text(rnd),
            body=_text(rnd),
            status=rnd.choice(STATUSES),
            priority=rnd.choice(("high", "low")),
            created=_when(rnd),
            updated=_when(rnd),
        )
        tickets.append(t)
        if rnd.random() < 0.8:
            w.link("IN_PROJECT", t, f"Project:{rnd.choice(KEYS)}")
    docs = []
    for i in range(rnd.randint(0, 4)):
        d = w.add("Doc", path=f"{rnd.choice(FOLDERS)}/n{i}.md", title=_text(rnd), body=_text(rnd))
        docs.append(d)
        if rnd.random() < 0.5:
            w.link("IN_PROJECT", d, f"Project:{rnd.choice(KEYS)}")
    w.add("Person", handle="ana", name="Ana", role="human")
    w.add("Decision", id="D-1", text=_text(rnd), decided_at=_when(rnd))
    for _ in range(rnd.randint(0, 5)):
        if tickets:
            w.link(
                rnd.choice(("BLOCKS", "DUPLICATES", "RELATES_TO")), rnd.choice(tickets), rnd.choice(tickets)
            )
    for d in docs:
        if tickets and rnd.random() < 0.5:
            w.link("REFERENCES", rnd.choice(tickets), d)
    for node in list(w.nodes):
        for _ in range(rnd.randint(0, 2)):
            kind = rnd.random()
            if kind < 0.5:
                w.note(
                    node,
                    "tag",
                    rnd.choice(TAGS),
                    op=rnd.choice(("add", "add", "remove")),
                    seq=rnd.randint(1, 3),
                )
            elif kind < 0.7:
                w.note(node, "tier", rnd.choice(F.TIERS), op="set", seq=rnd.randint(1, 3))
            elif kind < 0.85:
                w.note(node, "batch", BATCH)
            else:
                w.note(node, "decision", rnd.choice(("yes", "no")), op="set", at=rnd.choice(("", *DATES)))
    return w


def random_program(rnd: random.Random, w: World) -> str:
    ids = [*sorted(w.nodes), "Ticket:GONE-1", "Doc:nowhere.md"]
    bare = [n.partition(":")[2] for n in ids]

    def sel() -> str:
        return rnd.choice(
            [
                "all # yes, all",
                f"label {rnd.choice(('Ticket', 'Doc', 'Project', 'Person', 'Decision'))}",
                f'folder "{rnd.choice(FOLDERS)}/*"',
                f'folder "{rnd.choice(("Work/**", "**/n1.md", "docs/", f"Work/{CAFE_NFC}/**"))}"',
                f"tag {rnd.choice(TAGS)}",
                f"badge {rnd.choice(rules.BADGES)}",
                f"project {rnd.choice(KEYS)}",
                f"id {rnd.choice(ids)}",
                f"id {rnd.choice(bare)}",
                f"import {BATCH}",
                f"{rnd.choice(rules.DATE_KEYS)} {rnd.choice(('before', 'after'))} {rnd.choice(DATES)}",
                f"{rnd.choice(rules.DATE_KEYS)} from {DATES[0]} to {rnd.choice(DATES[1:])}",
                f'where {rnd.choice(("title", "body", "summary", "text"))} contains "{rnd.choice(WORDS)}"',
                f'where status {rnd.choice(("=", "!="))} "{rnd.choice(STATUSES)}"',
                f'where priority in ["high", "{rnd.choice(("low", "x"))}"]',
                f"where created {rnd.choice(('<', '>=', '='))} {rnd.choice(DATES)}",
            ]
        ).replace(" # yes, all", "")

    def expr() -> str:
        out = sel()
        for _ in range(rnd.randint(0, 2)):
            out += f" and {'not ' if rnd.random() < 0.4 else ''}{sel()}"
        return out

    lines = []
    for _ in range(rnd.randint(1, 8)):
        lines.append(
            rnd.choice(
                [
                    f"outdated {expr()}",
                    f"outdated {expr()} replaced-by {rnd.choice(ids)} on {rnd.choice(DATES)}",
                    f"redirect {rnd.choice(ids)} to {rnd.choice(ids)}",
                    f"redirect along {rnd.choice(('BLOCKS', 'DUPLICATES', 'REFERENCES', 'IN_PROJECT'))}",
                    f"expires {expr()} on {rnd.choice(DATES)}",
                    f"keep {expr()}",
                    f"badge {rnd.choice(rules.BADGES)} {expr()}",
                    f"unbadge {rnd.choice(rules.BADGES)} {expr()}",
                    f"tag {rnd.choice(TAGS)} {expr()}",
                    f"untag {rnd.choice(TAGS)} {expr()}",
                    f'alias "{rnd.choice(WORDS)}" is {rnd.choice(ids)}',
                    f"same {rnd.choice(ids)} as {rnd.choice(ids)}",
                    f'pin {rnd.choice(ids)} for "{rnd.choice(WORDS)}"',
                    f"lens {rnd.choice(('q4', 'mine'))} {expr()}",
                    f"conflict {rnd.choice(ids)} and {rnd.choice(ids)}",
                ]
            )
        )
    text = "\n".join(lines) + "\n"
    rules.parse(text)  # every generated program is a valid file
    return text


def visible_link(vis: S.Visibility, w: World, rel: str, a: str, b: str, members: frozenset[str]) -> bool:
    return a in members and b in members and vis.link_shown(rel, w.nodes[a][0], w.nodes[b][0])


def scramble(
    w: World,
    members: frozenset[str],
    vis: S.Visibility,
    rnd: random.Random,
    new_labels: Sequence[str] = ("Project", "Ticket", "Doc", "Person", "Decision"),
) -> World:
    """``w`` with everything ``members`` and ``vis`` do not show rewritten at random: other items' properties
    changed, some removed, new ones added (under keys members use, and a hidden LDR project); hidden
    properties of members changed; every link that is not seen replaced; facts about non-members replaced."""
    out = World()
    for node, (label, props) in w.nodes.items():
        if node in members:
            shown = {k: v for k, v in props.items() if vis.shows(label, k)}
            hidden = {
                k: _text(rnd) if isinstance(v, str) else _when(rnd)
                for k, v in props.items()
                if not vis.shows(label, k)
            }
            out.nodes[node] = (label, {**hidden, **shown})
        elif rnd.random() < 0.7:
            spec = SCHEMA.labels[label]
            new = {
                k: (_text(rnd) or "x") if t in ("string", "text") else _when(rnd)
                for k, t in spec.properties.items()
            }
            new[spec.key] = props[spec.key]
            out.nodes[node] = (label, new)
    for i, member in enumerate(sorted(members)):
        label = rnd.choice(new_labels)
        node = f"{label}:{member.partition(':')[2]}"
        if node not in members and label in SCHEMA.labels and (rnd.random() < 0.5 or i == 0):
            spec = SCHEMA.labels[label]
            props = {k: _text(rnd) or "y" for k, t in spec.properties.items() if t in ("string", "text")}
            props[spec.key] = member.partition(":")[2]
            out.nodes[node] = (label, props)
    if "Project:LDR" not in members and "Project" in new_labels:
        out.nodes["Project:LDR"] = ("Project", {"key": "LDR", "name": "secret", "summary": "layoff"})
    out.links = [lk for lk in w.links if visible_link(vis, w, *lk, members)]
    every = sorted(out.nodes)
    for _ in range(rnd.randint(0, 12)):
        rel = rnd.choice(sorted(SCHEMA.relationships))
        a, b = rnd.choice(every), rnd.choice(every)
        if not visible_link(vis, out, rel, a, b, members):
            out.links.append((rel, a, b))
    out.facts = {k: v for k, v in w.facts.items() if k in members}
    for node in every:
        if node not in members and rnd.random() < 0.6:
            out.note(node, "tag", rnd.choice(TAGS))
            out.note(node, "tier", "truth", op="set")
            out.note(node, "batch", BATCH)
    return out


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1), scope_name=st.sampled_from(["project-only", "no-people", "open"]))
def test_g10_evaluation_never_depends_on_hidden_data(seed: int, scope_name: str) -> None:
    rnd = random.Random(seed)
    w = random_world(rnd)
    vis = vis_of(scope_name)
    members = frozenset(n for n, (label, _) in w.nodes.items() if label in vis.labels and rnd.random() < 0.8)
    text = random_program(rnd, w)
    a = applied(text)
    lines = rules.lifecycle_lines(a.files)
    first = rules.run_lifecycle(lines, w.selection(members, vis), a.digest)
    other = scramble(w, members, vis, rnd)
    second = rules.run_lifecycle(lines, other.selection(members, vis), a.digest)
    assert first == second
    assert all(f.subject in members or f.subject.startswith(F.SHORTCUT_PREFIX) for f in first)
    assert all(F.fact_problem(f) is None for f in first)


@settings(max_examples=200, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_output_depends_on_as_of_only_through_facts(seed: int) -> None:
    rnd = random.Random(seed)
    w = random_world(rnd)
    w.facts = {k: [replace(f, at="") for f in v] for k, v in w.facts.items()}  # no fact moves in time
    a = applied(random_program(rnd, w))
    lines = rules.lifecycle_lines(a.files)
    members = frozenset(w.nodes)
    at_one = rules.run_lifecycle(lines, w.selection(members, OWNER, as_of="2020-01-01T00:00:00Z"), a.digest)
    at_two = rules.run_lifecycle(lines, w.selection(members, OWNER, as_of="2030-06-01T00:00:00Z"), a.digest)
    assert at_one == at_two


def test_the_g10_property_is_not_vacuous() -> None:
    """The control: change a property the region does show, and the facts change."""
    w = sample_world()
    vis = vis_of("project-only")
    members = frozenset({"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2"})
    a = applied('outdated where status = "open"\noutdated where body contains "deprecated"')
    lines = rules.lifecycle_lines(a.files)
    before = rules.run_lifecycle(lines, w.selection(members, vis), a.digest)
    label, props = w.nodes["Ticket:ATL-2"]
    w.nodes["Ticket:ATL-2"] = (label, {**props, "status": "open"})
    after = rules.run_lifecycle(lines, w.selection(members, vis), a.digest)
    assert len(after) == len(before) + 1


# On real stores --------------------------------------------------------------------------------------------

STORE_SCOPES = ("open", "project-only", "no-people")


def build(path: Path, w: World) -> Path:
    store = Store.create(path, SCHEMA, HashEmbedder(DIMS), store_id=SID)
    with store:
        for label in SCHEMA.labels:
            rows = [
                {k: v for k, v in props.items() if v is not None}
                for lb, props in w.nodes.values()
                if lb == label
            ]
            if rows:
                store.add_nodes(label, rows)
        by_rel: dict[str, list[tuple[str, str]]] = {}
        for rel, a, b in w.links:
            if a in w.nodes and b in w.nodes and a != b:  # a store refuses a self-link
                spec = SCHEMA.relationships[rel]
                if w.nodes[a][0] in spec.from_ and w.nodes[b][0] in spec.to:
                    by_rel.setdefault(rel, []).append((a, b))
        for rel, pairs in by_rel.items():
            store.add_edges(rel, sorted(set(pairs)))
        for name in STORE_SCOPES:
            compiled = scope(name)
            R.write(store, compiled, R.compute(store, compiled))
    return path


class Counting:
    """Every statement a store handle runs, with how many rows came back."""

    def __init__(self, store: Store) -> None:
        self.calls: list[tuple[str, int]] = []
        real = store.run

        def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            rows = real(cypher, params)
            self.calls.append((cypher, len(rows)))
            return rows

        store.run = run  # type: ignore[method-assign]


def evaluate_on(
    path: Path, scope_name: str, a: L.AppliedRules, facts: Mapping[str, Sequence[F.Fact]]
) -> tuple[list[F.Fact], list[tuple[str, int]], frozenset[str]]:
    with Store.open(path) as st:
        ctx = RegionContext.open(st, scope(scope_name))
        counter = Counting(st)
        about = {k: tuple(v) for k, v in facts.items()}
        out = list(rules.evaluate(a, ctx, about, NOW))
        return out, counter.calls, ctx.members


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(seed=st.integers(0, 2**32 - 1), scope_name=st.sampled_from(["project-only", "no-people"]))
def test_g10_on_real_stores_same_facts_same_queries_same_rows(
    tmp_path: Path, seed: int, scope_name: str
) -> None:
    rnd = random.Random(seed)
    w = random_world(rnd)
    vis = vis_of(scope_name)
    members = frozenset(
        n for n, (label, _) in w.nodes.items() if label in vis.labels
    )  # these scopes keep all
    hidden_labels = [lb for lb in SCHEMA.labels if lb not in vis.labels]
    other = scramble(w, members, vis, rnd, new_labels=hidden_labels)
    a = applied(random_program(rnd, w))
    where = Path(tempfile.mkdtemp(dir=tmp_path))  # hypothesis may replay an example: a fresh folder each run
    one = build(where / "one.rl", w)
    two = build(where / "two.rl", other)
    facts_one, calls_one, members_one = evaluate_on(one, scope_name, a, w.facts)
    facts_two, calls_two, members_two = evaluate_on(two, scope_name, a, other.facts)
    assert members_one == members_two == members
    assert facts_one == facts_two
    assert calls_one == calls_two, "the same statements, and the same number of rows from each"


def test_store_and_memory_sources_agree(tmp_path: Path) -> None:
    rnd = random.Random(7)
    for i in range(6):
        w = random_world(rnd)
        path = build(tmp_path / f"w{i}.rl", w)
        with Store.open(path) as st:
            for name in STORE_SCOPES:
                ctx = RegionContext.open(st, scope(name))
                vis = S.Visibility.of_scope(ctx.scope)
                mem = S.MemorySource(
                    {
                        n: (lb, {k: v for k, v in p.items() if v is not None})
                        for n, (lb, p) in w.nodes.items()
                    },
                    w.links,
                    ctx.members,
                )
                real = S.StoreSource(st, ctx.members, ctx.id)
                for label in sorted(vis.labels):
                    assert real.ids(label) == mem.ids(label)
                    for prop in sorted(vis.props[label]):
                        got, want = real.column(label, prop), mem.column(label, prop)
                        assert got.keys() == want.keys()
                for rel in sorted(SCHEMA.relationships):
                    for x, y in vis.link_pairs(rel):
                        assert real.links(rel, x, y) == sorted(set(mem.links(rel, x, y)))


def test_store_source_names_members_only_in_a_walk_region(tmp_path: Path) -> None:
    """A region that keeps part of a label: the store source answers with members only, for ids, columns
    and links, even where a link leaves the region (the query joins SEES and the result is cut again)."""
    w = sample_world()
    w.link("BLOCKS", "Ticket:LDR-1", "Ticket:ATL-1")  # into the region
    w.link("BLOCKS", "Ticket:ATL-2", "Ticket:LDR-1")  # out of it
    path = build(tmp_path / "walk.rl", w)
    walk = compile_scope(
        Scope.from_toml(
            'id = "walk"\ndescription = "Atlas and what it holds."\nlabels = ["Project", "Ticket"]\n'
            '[relationships]\nIN_PROJECT = "both"\nBLOCKS = "both"\n'
            '[region]\nstart = ["Project:ATL"]\ndepth = 1\n'
        ),
        SCHEMA,
    )
    with Store.open(path, read_only=False) as st:
        R.write(st, walk, R.compute(st, walk))
    with Store.open(path) as st:
        ctx = RegionContext.open(st, walk)
        assert ctx.members == {"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2"}
        real = S.StoreSource(st, ctx.members, ctx.id)
        assert real.ids("Ticket") == ["Ticket:ATL-1", "Ticket:ATL-2"]
        assert set(real.column("Ticket", "title")) == {"Ticket:ATL-1", "Ticket:ATL-2"}
        assert real.links("BLOCKS", "Ticket", "Ticket") == [("Ticket:ATL-2", "Ticket:ATL-1")]
        sel = S.for_region(st, walk, ctx.id, ctx.members, {}, "2026-12-01T00:00:00Z")
        assert matched(sel, "label Ticket") == {"Ticket:ATL-1", "Ticket:ATL-2"}
        assert matched(sel, 'where status = "open"') == {"Ticket:ATL-1"}, "LDR-1 is open too, and hidden"


# End to end through lane A's resolver ----------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return build_store(tmp_path / "work.rl")


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "home")


def view(path: Path, home: Home, name: str, as_of: str = NOW) -> LifeView:
    with Store.open(path) as st:
        return resolve(st, scope(name), home, as_of, use_cache=False)


def test_resolver_works_end_to_end_with_rules_applied(store: Path, home: Home) -> None:
    L.mark(home, SID, "Ticket:ATL-5", "tag", "export", op="add")
    L.record_rules(
        home,
        SID,
        {
            "home": "\n".join(
                [
                    'outdated project ATL and where status = "open" replaced-by Ticket:ATL-2 on 2026-11-03',
                    "badge truth tag export",
                    'alias "the queue ticket" is Ticket:ATL-2',
                    "expires id Ticket:BCN-3 on 2026-12-15",
                ]
            )
        },
    )
    open_view = view(store, home, "open")
    assert "Ticket:ATL-1" in open_view.outdated
    assert open_view.succ["Ticket:ATL-1"].to == "Ticket:ATL-2"
    assert open_view.tier == {"Ticket:ATL-5": "truth"}
    assert open_view.aliases["the queue ticket"] == ("Ticket:ATL-2",)
    assert "Ticket:BCN-3" not in open_view.outdated
    assert open_view.next_change is not None
    assert open_view.next_change.startswith("2026-12-15")
    assert "Ticket:BCN-3" in view(store, home, "open", "2026-12-16T00:00:00Z").outdated


def test_rules_hidden_property(store: Path, home: Home) -> None:
    """``outdated where body contains ...`` reaches only regions that show ``body`` (13.2)."""
    L.record_rules(home, SID, {"home": 'outdated where body contains "error"'})
    assert set(view(store, home, "open").outdated) == {"Ticket:BCN-3"}
    assert view(store, home, "project-only") is LifeView.EMPTY, "a region that hides body sees no change"


def test_rules_hidden_project(store: Path, home: Home, tmp_path: Path) -> None:
    """``outdated project KEY`` marks nothing where the project is not a member, and the view is the same
    whatever the hidden project's links are (13.2)."""
    L.record_rules(home, SID, {"home": "outdated project ATL"})
    full = view(store, home, "open")
    assert set(full.outdated) == {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5", "Doc:docs/export.md"}
    custom = Scope.load(SCOPES / "project-only.toml").model_copy(
        update={"id": "no-projects", "labels": ("Ticket",), "properties": {"Ticket": ("key", "title")}}
    )
    compiled = compile_scope(custom, test_schema())
    with Store.open(store, read_only=False) as st:
        R.write(st, compiled, R.compute(st, compiled))
    with Store.open(store) as st:
        assert resolve(st, compiled, home, NOW, use_cache=False) is LifeView.EMPTY


def test_g9_a_view_from_rules_names_members_only_and_members_never_move(store: Path, home: Home) -> None:
    rnd = random.Random(3)
    w = sample_world()
    for _ in range(30):
        text = random_program(rnd, w)
        L.record_rules(home, SID, {"home": text})
        for name in STORE_SCOPES:
            with Store.open(store) as st:
                ctx = RegionContext.open(st, scope(name))
                v = resolve(st, ctx, home, NOW, use_cache=False)
                named = set(v.outdated) | set(v.tier) | set(v.decision) | set(v.tags) | set(v.same_as)
                named |= {r.to for r in v.succ.values()} | set(v.same_as.values()) | set(v.pins.values())
                named |= {x for pair in v.conflicts for x in pair} | {
                    x for ids in v.aliases.values() for x in ids
                }
                named |= {x for ids in v.lenses.values() for x in ids}
                assert named <= ctx.members
                again = RegionContext.open(st, scope(name))
                assert again.members == ctx.members
                assert again.region.members_digest == ctx.region.members_digest


def test_facts_about_non_members_change_nothing_through_the_resolver(store: Path, home: Home) -> None:
    L.record_rules(home, SID, {"home": "outdated tag secret\nbadge truth tag secret"})
    before = view(store, home, "project-only")
    # Owner facts about items project-only does not hold (a person, a doc), tagged with what the rules read.
    for item in ("Person:ana", "Doc:docs/export.md", "Decision:D-1"):
        L.mark(home, SID, item, "tag", "secret", op="add")
    after = view(store, home, "project-only")
    assert after.life_digest == before.life_digest
    assert "Doc:docs/export.md" in view(store, home, "open").outdated, "the control: a member is reached"


def test_a_text_that_no_longer_parses_fails_closed(store: Path, home: Home) -> None:
    L.record_rules(home, SID, {"home": "outdated nonsense here\n"})
    with pytest.raises(L.LifecycleError, match="no longer parse"):
        view(store, home, "open")


def test_gather_passes_rule_facts_through_unchanged(store: Path, home: Home) -> None:
    L.record_rules(home, SID, {"home": "tag x label Ticket"})
    with Store.open(store) as st:
        ctx = RegionContext.open(st, scope("project-only"))
        produced = [f for f in gather(ctx, home, NOW) if f.source == "rule"]
    assert {f.subject for f in produced} == {m for m in ctx.members if m.startswith("Ticket:")}
