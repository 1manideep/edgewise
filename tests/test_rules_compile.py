"""Rules part 2: compiling ``sees`` lines into scope files, fences, and preview, apply, undo, widen and adopt
(spec 3.6 and section 4).

The equivalence with the hand-written v2 scopes runs on the real demo store, opened read-only (the test
checks the file is untouched). Everything that writes uses a fresh store and home under ``tmp_path``.
"""

from __future__ import annotations

import random
import shutil
import time
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import region as RG
from edgewise.grants import Home
from edgewise.lifecycle import compile as C
from edgewise.lifecycle import log as L
from edgewise.lifecycle import rules
from edgewise.lifecycle import select as S
from edgewise.lifecycle.resolve import RegionContext, resolve
from edgewise.schema import Schema
from edgewise.scope import Scope, compile_scope, load_scope
from edgewise.store import Store
from tests.conftest import scope
from tests.test_rules_eval import CAFE_NFC, CAFE_NFD, SCHEMA, SID, build, random_world, sample_world

ROOT = Path(__file__).resolve().parent.parent
DEMO = Path.home() / "Downloads" / "Edgewise" / "data" / "demo-v2.rl"
V2 = ROOT / "scopes" / "v2"
AS_OF = "2026-12-01T00:00:00Z"
AFTER_ALL = "2027-06-01T00:00:00Z"

needs_demo = pytest.mark.skipif(not DEMO.exists(), reason="the v2 demo store is not on this machine")


def text(*lines: str) -> str:
    return "".join(f"{x}\n" for x in lines)


def home_files(*lines: str) -> dict[str, str]:
    return {"home": text(*lines)}


@pytest.fixture
def world_path(tmp_path: Path) -> Path:
    return build(tmp_path / "work.rl", sample_world())


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "home")


def owner_members(store: Store, files: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """Each agent's members by the owner pass (the preview's path)."""
    sel = S.for_owner(store, {}, AS_OF)
    universe = {lb: sel.label_ids(lb) for lb in SCHEMA.labels}
    passed = C.owner_pass(store, files, as_of=AS_OF)
    return {a: passed.members(c, universe) for a, c in C.compile_scopes(files, store.schema).items()}


def file_members(store: Store, files: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """Each agent's members the way the region code computes them: from the compiled scope file's bytes
    (``load_compiled`` then ``select_members``), with the fences of the same text. A second path."""
    passed = C.owner_pass(store, files, as_of=AS_OF)
    fences = {k: f.items for k, f in passed.fences.items()}
    out: dict[str, frozenset[str]] = {}
    for agent, compiled in C.compile_scopes(files, store.schema).items():
        plain, spec = C.load_compiled(compiled.text)
        assert spec is not None
        sc = compile_scope(Scope.model_validate(plain), store.schema)
        out[agent] = C.select_members(
            store, spec, sc.labels, as_of=AS_OF, fences=fences, facts=C.facts_by_subject(passed.facts)
        )
    return out


# Compile: the scope file ---------------------------------------------------------------------------------


def test_compiled_scope_file_bytes() -> None:
    files = home_files(
        'agent claude sees folder "Work/**" except folder "Work/Clients/**"',
        'agent claude sees label Ticket and project ATL except folder "Work/Clients/**"',
        "agent claude limits hops 6 chars 9000",
        "agent quinn sees label Ticket and not project LDR",
        "agent quinn sees private label Person",
        "private label Person",
    )
    compiled = C.compile_scopes(files, SCHEMA)
    assert sorted(compiled) == ["claude", "quinn"]
    assert compiled["claude"].text == text(
        'id = "claude"',
        'description = "Compiled from rules lines 1 to 3. Do not edit; edit the rules file."',
        'labels = ["Ticket", "Doc"]',
        "",
        "[relationships]",
        'BLOCKS = "both"',
        'RELATES_TO = "both"',
        'DUPLICATES = "both"',
        'REFERENCES = "both"',
        "",
        "[limits]",
        "max_hops_per_session = 6",
        "max_items_per_session = 25",
        "max_chars_per_session = 9000",
        "max_items_per_call = 10",
        "",
        "[region.select]",
        """any = ['folder "Work/**"', 'label Ticket and project ATL']""",
        """except = ['folder "Work/Clients/**"']""",
    )
    quinn = compiled["quinn"]
    assert quinn.labels == ("Ticket", "Person")
    assert quinn.select.any == ("label Ticket and not project LDR", "label Person")
    assert quinn.select.private == ("label Person",)
    # The ordinary part loads as a scope today; [region.select] reads back to the same spec.
    for c in compiled.values():
        plain, spec = C.load_compiled(c.text)
        assert spec == c.select
        sc = compile_scope(Scope.model_validate(plain), SCHEMA)
        assert sc.labels == frozenset(c.labels)
        assert sc.start is None  # every member is chosen by [region.select]
    # Same text, same bytes; a comment or a blank line changes nothing but the line numbers.
    again = C.compile_scopes({"home": "# who sees what\n\n" + files["home"]}, SCHEMA)
    assert again["quinn"].select == quinn.select
    assert again["quinn"].text.replace("lines 6 to 7", "lines 4 to 5") == quinn.text


def test_relationships_are_the_types_between_allowed_labels() -> None:
    c = C.compile_scopes(home_files("agent a sees label Ticket", "agent a sees label Commit"), SCHEMA)["a"]
    assert c.labels == ("Ticket", "Commit")
    assert set(c.relationships) == {
        t
        for t, spec in SCHEMA.relationships.items()
        if set(spec.from_) & {"Ticket", "Commit"} and set(spec.to) & {"Ticket", "Commit"}
    }
    assert set(c.relationships.values()) == {"both"}
    # A line with no confining term allows every label.
    assert C.compile_scopes(home_files("agent a sees tag area"), SCHEMA)["a"].labels == tuple(SCHEMA.labels)


def test_folder_sees_lines_wait_and_limits_later_line_wins() -> None:
    files = {
        "folder:Work": text("agent mallory sees all", 'private folder "Work/Clients/**"'),
        "home": text("agent a sees label Doc", "agent a limits items 5", "agent a limits items 7"),
    }
    compiled = C.compile_scopes(files, SCHEMA)
    assert list(compiled) == ["a"], "a folder file never grants on its own"
    assert compiled["a"].limits["max_items_per_session"] == 7


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        ({"any": ["label Ticket"], "extra": []}, "no key 'extra'"),
        ({"any": []}, "at least one"),
        ({"any": "label Ticket"}, "list of selector lines"),
        ({"any": ["label  Ticket"]}, "canonical"),
        ({"any": ["label Ticket\nagent x sees all"]}, "one selector line"),
        ({"any": ["label Ticket # hidden"]}, "one selector expression"),
        ({"any": ["private label Ticket"]}, "not one selector expression"),
        ({"any": ["label Ticket"], "private": ["label Ticket except tag x"]}, "one canonical expression"),
        ({"any": ["label Ticket"], "except": ["nonsense here"]}, "not a selector"),
    ],
)
def test_select_spec_refuses(raw: dict[str, object], words: str) -> None:
    with pytest.raises(C.SelectError, match=words):
        C.SelectSpec.from_toml(raw)


# Members: the owner pass and the scope file agree ---------------------------------------------------


def test_members_fences_and_sees_private(world_path: Path) -> None:
    files = home_files(
        f'private folder "Work/{CAFE_NFC}/**"',
        "agent a sees label Doc",
        f'agent b sees private folder "Work/{CAFE_NFC}/**"',
        "agent b sees label Doc",
        "agent c sees all except label Person",
    )
    with Store.open(world_path) as store:
        by_owner = owner_members(store, files)
        by_file = file_members(store, files)
    menu = f"Doc:Work/{CAFE_NFD}/menu.md"
    assert by_owner == by_file
    assert menu not in by_owner["a"], "a fence holds in every region"
    assert menu in by_owner["b"], "unless the scope names the same selector with sees private"
    assert "Person:ana" not in by_owner["c"]
    assert menu not in by_owner["c"]
    assert by_owner["a"] == {"Doc:docs/export.md", "Doc:Work/Clients/acme.md"}


def test_tag_terms_read_lines_above_only(world_path: Path) -> None:
    files = home_files(
        "agent a sees tag early",
        "tag early id Ticket:ATL-1",
        "agent a sees tag early and label Ticket",
    )
    with Store.open(world_path) as store:
        passed = C.owner_pass(store, files, as_of=AS_OF)
    first, second = passed.sees["a"]
    assert first[1] == frozenset(), "a tag line below cannot reach a line above"
    assert second[1] == {"Ticket:ATL-1"}
    with Store.open(world_path) as store:
        assert C.members_for(store, files, "a", as_of=AS_OF) == {"Ticket:ATL-1"}
        assert C.members_for(store, files, "nobody", as_of=AS_OF) == frozenset()


_SEL = st.sampled_from(
    [
        "all",
        "label Ticket",
        "label Doc",
        "label Person",
        "project ATL",
        "project LDR",
        'folder "Work/**"',
        f'folder "Work/{CAFE_NFC}/*"',
        "tag area",
        'where status = "open"',
        "id Ticket:ATL-1",
        "created before 2026-11-04",
    ]
)


@st.composite
def _sees_line(draw: st.DrawFn, agents: tuple[str, ...] = ("a", "b")) -> str:
    agent = draw(st.sampled_from(agents))
    first = draw(_SEL)
    rest = draw(st.lists(st.tuples(st.booleans(), _SEL), max_size=2))
    body = first + "".join(f" and {'not ' if neg else ''}{s}" for neg, s in rest)
    if draw(st.booleans()):
        body += f" except {draw(_SEL)}"
    private = "private " if draw(st.integers(0, 5)) == 0 else ""
    return f"agent {agent} sees {private}{body}"


@st.composite
def _program(draw: st.DrawFn) -> str:
    lines = draw(st.lists(_sees_line(), min_size=0, max_size=5))
    lines += [f"private {draw(_SEL)}" for _ in range(draw(st.integers(0, 2)))]
    draw(st.randoms()).shuffle(lines)
    # A tag line goes first, so a scope file (which has no line order) and the owner pass read the same tags.
    lines = (["tag area id Ticket:ATL-2"] if draw(st.booleans()) else []) + lines
    return text(*[ln + (" # yes, all" if ln.endswith(" all") or " all " in ln else "") for ln in lines])


def _parses(t: str) -> bool:
    return rules.parse_partial(t).ok


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(prog=_program())
def test_compile_round_trip(world_path: Path, prog: str) -> None:
    """Compile, write the bytes, read them back, compute members the region code's way: the same members as
    the owner pass, and the same bytes on every compile."""
    if not _parses(prog):
        return
    files = {"home": prog}
    with Store.open(world_path) as store:
        assert owner_members(store, files) == file_members(store, files)
    first = {a: c.text for a, c in C.compile_scopes(files, SCHEMA).items()}
    assert first == {a: c.text for a, c in C.compile_scopes(files, SCHEMA).items()}
    for t in first.values():
        _, spec = C.load_compiled(t)
        assert spec is not None
        assert C.SelectSpec.from_toml(spec.rule()) == spec


# The v2 scopes, on the real demo store --------------------------------------------------------------------

# What each hand-written v2 scope starts from, and the labels its IN_PROJECT step reaches.
V2_STARTS = {
    "chatgpt": ("TLY", "SRH", "IDN"),
    "claude-code": ("QRY", "LNT"),
    "claude": ("QRY", "LNT", "TLY", "SRH", "IDN", "OPS", "HLP"),
    "gemini": ("HLP",),
    "mira": ("TLY", "SRH", "IDN"),
    "quinn": ("QRY", "LNT"),
    "scout": ("HLP",),
}


def v2_rules(agent: str, sc_labels: frozenset[str], schema: Schema) -> str:
    """The rules file that says what a v2 scope's projects and their IN_PROJECT items are."""
    rel = schema.relationships["IN_PROJECT"]
    lines = [f"agent {agent} sees id Project:{k}" for k in V2_STARTS[agent]]
    for k in V2_STARTS[agent]:
        for lb in schema.labels:
            if lb in rel.from_ and lb in sc_labels:
                lines.append(f"agent {agent} sees project {k} and label {lb}")
    return text(*lines)


@needs_demo
def test_v2_scopes_said_in_rules_select_the_same_members() -> None:
    """For every hand-written v2 scope, the rules file that says the same thing selects byte-identical
    members (the same ``members_digest``) on the demo store. The grammar has no link walk (spec 3.3), so a
    scope that also walks FIXES, DECIDED_IN, CITES or SUPERSEDES is said up to its IN_PROJECT layer: that
    layer is identical, and every item beyond it is one the walk reached through another link."""
    before = DEMO.stat()
    store = Store.open(DEMO, read_only=True)
    try:
        assert store.read_only
        exact: list[str] = []
        for agent, starts in V2_STARTS.items():
            sc = load_scope(V2 / f"{agent}.toml", store.schema)
            hand = frozenset(RG.compute(store, sc))
            files = {"home": v2_rules(agent, sc.labels, store.schema)}
            compiled = C.compile_scopes(files, store.schema)[agent]
            plain, spec = C.load_compiled(compiled.text)
            assert spec is not None
            got = C.select_members(
                store, spec, compile_scope(Scope.model_validate(plain), store.schema).labels
            )
            project_ids = {f"Project:{k}" for k in starts}
            layer = frozenset(
                str(r["id"])
                for r in store.run(
                    "MATCH (n)-[:IN_PROJECT]->(p:Project) WHERE p._id IN $p RETURN DISTINCT n._id AS id",
                    {"p": sorted(project_ids)},
                )
            )
            layer_in_hand = frozenset((layer & hand) | project_ids)
            assert RG.members_digest(got) == RG.members_digest(layer_in_hand), agent
            beyond = hand - got
            assert not (got - hand), f"{agent}: the rules file selects nothing the scope does not"
            for item in beyond:
                assert item not in layer, (
                    f"{agent}: {item} is in a start project, so the rules file must hold it"
                )
            if not beyond:
                exact.append(agent)
                assert RG.members_digest(got) == RG.members_digest(hand)
        assert sorted(exact) == ["gemini", "scout"]
    finally:
        store.close()
    after = DEMO.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns), (
        "the demo store is untouched"
    )


@needs_demo
def test_v2_beyond_the_layer_is_only_link_reached() -> None:
    """What the grammar cannot say, counted: per walk scope, the labels the walk adds beyond IN_PROJECT."""
    store = Store.open(DEMO, read_only=True)
    try:
        sc = load_scope(V2 / "claude-code.toml", store.schema)
        hand = frozenset(RG.compute(store, sc))
        files = {"home": v2_rules("claude-code", sc.labels, store.schema)}
        compiled = C.compile_scopes(files, store.schema)["claude-code"]
        got = C.select_members(store, compiled.select, compiled.labels)
        assert Counter(i.split(":")[0] for i in hand - got) == {"Commit": 350}
    finally:
        store.close()


# Preview, apply, undo, widen, adopt ------------------------------------------------------------------


def test_apply_narrowing_records_and_resolves(world_path: Path, home: Home) -> None:
    with Store.open(world_path) as store:
        files = home_files("outdated id Ticket:ATL-1 on 2026-11-20", "badge verified label Doc")
        done = C.apply(store, home, files, scopes=[scope("open"), scope("project-only")], as_of=AS_OF)
        assert done.entry is not None
        assert done.preview.added == (1, 2)
        assert not done.preview.widens
        by = {r.region.split("@")[0]: r.counts() for r in done.preview.regions}
        assert by["open"]["outdated"] == 1
        assert by["project-only"]["outdated"] == 1
        applied = L.applied_rules(home, SID)
        assert applied is not None
        assert applied.digest == C.applied_digest(files) == done.preview.digest
        view = resolve(store, scope("open"), home, AFTER_ALL, use_cache=False)
        assert "Ticket:ATL-1" in view.outdated
        # The receipt carries counts, never rule text.
        receipt = [line for line in home.audit_path.read_text().splitlines() if "RULES" in line][-1]
        assert "outdated" in receipt
        assert "Ticket:ATL-1" not in receipt
        # The same text again records nothing.
        assert C.apply(store, home, files, as_of=AS_OF).entry is None


def test_widening_is_refused_with_the_diff(world_path: Path, home: Home) -> None:
    with Store.open(world_path) as store:
        C.apply(store, home, home_files("agent a sees label Doc"), widen=True, as_of=AS_OF)
        head = L.read(home, SID).entries[-1].seq
        wider = home_files("agent a sees label Doc", "agent a sees label Ticket")
        with pytest.raises(C.Widens) as caught:
            C.apply(store, home, wider, as_of=AS_OF)
        pv = caught.value.preview
        (change,) = pv.agents
        assert change.gained == {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:LDR-1"}
        assert {w.kind for w in pv.widening} >= {"sees-added", "members-gained"}
        assert L.read(home, SID).entries[-1].seq == head, "a refused apply writes nothing"
        assert (
            C.scope_path(home, "a").read_text()
            == C.compile_scopes(home_files("agent a sees label Doc"), SCHEMA)["a"].text
        )
        done = C.apply(store, home, wider, widen=True, as_of=AS_OF)
        assert C.scope_path(home, "a") in done.written
        assert done.needs_refresh


def test_removing_a_private_line_widens_and_undo_restores(world_path: Path, home: Home) -> None:
    with Store.open(world_path) as store:
        one = home_files("agent a sees label Doc")
        two = home_files("agent a sees label Doc", 'private folder "Work/**"')
        C.apply(store, home, one, widen=True, as_of=AS_OF)
        narrowed = C.apply(store, home, two, as_of=AS_OF)  # adding a private line narrows: no widen needed
        assert not narrowed.preview.widens
        assert {r["selector"] for r in narrowed.fence_rows} == {'folder "Work/**"'}
        with pytest.raises(C.Widens) as caught:
            C.undo(store, home, as_of=AS_OF)  # undoing it releases two items
        kinds = {w.kind for w in caught.value.preview.widening}
        assert kinds >= {"private-removed", "fence-released", "members-gained"}
        C.undo(store, home, widen=True, as_of=AS_OF)
        applied = L.applied_rules(home, SID)
        assert applied is not None
        assert applied.digest == C.applied_digest(one)
        assert [h.digest for h in C.history(home, SID)] == [C.applied_digest(f) for f in (one, two, one)]


def test_folder_lines_narrow_until_adopted(world_path: Path, home: Home) -> None:
    folder = text("outdated id Ticket:ATL-2", "agent mallory sees all # yes, all", "badge truth label Doc")
    files = {"folder:Work": folder, "home": text("agent a sees label Doc")}
    with Store.open(world_path) as store:
        done = C.apply(store, home, files, widen=True, as_of=AS_OF, scopes=[scope("open")])
        assert "mallory" not in done.preview.scopes
        view = resolve(store, scope("open"), home, AFTER_ALL, use_cache=False)
        assert "Ticket:ATL-2" in view.outdated, "the narrowing line took effect"
        assert "Doc:docs/export.md" not in view.tier, "the rank line waits"
        adopted = C.adopt(files, "folder:Work")
        assert adopted["folder:Work"] == folder, "the folder file travels unchanged"
        assert (
            "# adopted from folder:Work\nagent mallory sees all\nbadge truth label Doc\n" in adopted["home"]
        )
        with pytest.raises(C.Widens) as caught:
            C.apply(store, home, adopted, as_of=AS_OF)
        assert {w.kind for w in caught.value.preview.widening} >= {"adopted", "members-gained"}
        C.apply(store, home, adopted, widen=True, as_of=AS_OF)
        view = resolve(store, scope("open"), home, AFTER_ALL, use_cache=False)
        assert view.tier.get("Doc:docs/export.md") == "truth"
        with pytest.raises(C.SelectError, match="not a held line"):
            C.adopt(files, "folder:Work", lines=[1])


def test_idle_lines_say_why(world_path: Path, home: Home) -> None:
    files = home_files(
        'outdated where body contains "layoff"',
        "outdated project LDR",
        "redirect along FIXES",
        "badge draft label Person",
    )
    with Store.open(world_path) as store:
        pv = C.preview(store, home, files, scopes=[scope("open"), scope("project-only")], as_of=AS_OF)
    said = {(i.line, i.region.split("@")[0]): i.reason for i in pv.idle}
    assert said[(1, "project-only")].startswith("uses Ticket.body")
    assert said[(3, "project-only")].startswith("follows FIXES links")
    assert said[(4, "project-only")] == "names label Person, which this region does not show"
    assert (1, "open") not in said, "the open region shows body, and the line matches there"
    first = next(i for i in pv.idle if i.line == 4 and i.region.startswith("project-only"))
    assert str(first) == (
        f"line 4 does nothing in region {first.region}: "
        "it names label Person, which this region does not show."
    )


# Properties: widening always caught; apply then undo restores -----------------------------------------


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(old=_program(), new=_program())
def test_widening_is_always_caught(tmp_path_factory: pytest.TempPathFactory, old: str, new: str) -> None:
    """Whatever two texts say, if any agent's members (computed the region code's way, from the scope
    file's bytes) gain an item, apply without widen refuses and writes nothing."""
    if not (_parses(old) and _parses(new)):
        return
    root = tmp_path_factory.mktemp("widen")
    path = build(root / "w.rl", sample_world())
    home = Home(root / "home")
    with Store.open(path) as store:
        C.apply(store, home, {"home": old}, widen=True, as_of=AS_OF)
        before = file_members(store, {"home": old})
        after = file_members(store, {"home": new})
        gained = any(after.get(a, frozenset()) - before.get(a, frozenset()) for a in after)
        head = L.read(home, SID).entries[-1].seq
        if gained:
            with pytest.raises(C.Widens):
                C.apply(store, home, {"home": new}, as_of=AS_OF)
            assert L.read(home, SID).entries[-1].seq == head
        try:
            C.apply(store, home, {"home": new}, as_of=AS_OF)
        except C.Widens:
            pass
        else:
            assert not gained


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(a=_program(), b=_program())
def test_apply_then_undo_restores(tmp_path_factory: pytest.TempPathFactory, a: str, b: str) -> None:
    if not (_parses(a) and _parses(b)):
        return
    root = tmp_path_factory.mktemp("undo")
    path = build(root / "w.rl", sample_world())
    home = Home(root / "home")
    with Store.open(path) as store:
        C.apply(store, home, {"home": a}, widen=True, as_of=AS_OF)
        files_a = {ag: C.scope_path(home, ag).read_bytes() for ag in C.compile_scopes({"home": a}, SCHEMA)}
        C.apply(store, home, {"home": b}, widen=True, as_of=AS_OF)
        C.undo(store, home, widen=True, as_of=AS_OF)
        applied = L.applied_rules(home, SID)
        assert applied is not None
        if C.applied_digest({"home": a}) == C.applied_digest({"home": b}):
            # Applying the text in force records nothing, so undo steps back past ``a`` to the empty file.
            assert applied.digest == C.applied_digest({"home": ""})
            return
        assert applied.digest == C.applied_digest({"home": a})
        scopes_dir = home.root.joinpath(*C.SCOPES_DIR)
        now = {p.stem: p.read_bytes() for p in scopes_dir.glob("*.toml")} if scopes_dir.exists() else {}
        assert now == files_a


# Integration: a copy of a real store ---------------------------------------------------------------------


@needs_demo
def test_rules_on_a_copy_of_the_demo_store(tmp_path: Path) -> None:
    """Apply a lifecycle and access text to a copy of the demo store: the preview names the stored regions'
    changes, the resolver serves them, and the compiled scope selects what the owner pass does."""
    copy = tmp_path / "demo.rl"
    shutil.copyfile(DEMO, copy)
    home = Home(tmp_path / "home")
    files = home_files(
        'outdated project QRY and label Ticket and where status = "done" on 2026-11-01',
        "badge decision label Decision and project SRH",
        "agent reviewer sees project QRY and label Ticket",
        "agent reviewer sees id Project:QRY",
    )
    with Store.open(copy, read_only=True) as store:
        scopes = [load_scope(V2 / f"{n}.toml", store.schema) for n in ("claude-code", "claude")]
        t = time.perf_counter()
        done = C.apply(store, home, files, widen=True, scopes=scopes, as_of=AS_OF)
        took = time.perf_counter() - t
        by = {r.region.split("@")[0]: r for r in done.preview.regions}
        done_qry = {
            str(r["id"])
            for r in store.run(
                "MATCH (t:Ticket)-[:IN_PROJECT]->(:Project {key: 'QRY'}) "
                "WHERE t.status = 'done' RETURN t._id AS id"
            )
        }
        assert done_qry
        assert by["claude-code"].outdated == done_qry
        assert by["claude"].outdated == done_qry
        view = resolve(store, scopes[0], home, AFTER_ALL, use_cache=False)
        assert done_qry <= set(view.outdated)
        ctx = RegionContext.open(store, scopes[0])
        assert set(view.outdated) <= ctx.members
        reviewer = file_members(store, files)["reviewer"]
        assert reviewer == {"Project:QRY"} | {
            str(r["id"])
            for r in store.run("MATCH (t:Ticket)-[:IN_PROJECT]->(:Project {key: 'QRY'}) RETURN t._id AS id")
        }
    assert took < 30, f"apply on the demo store took {took:.1f}s"


def test_random_worlds_preview_names_members_only(tmp_path: Path) -> None:
    """G9 through preview: every item a region change names is a member of that region."""
    rnd = random.Random(7)
    for i in range(6):
        path = build(tmp_path / f"r{i}.rl", random_world(rnd))
        home = Home(tmp_path / f"h{i}")
        files = home_files(
            "outdated label Ticket and tag t0", "badge truth label Doc", "outdated project AAA"
        )
        with Store.open(path) as store:
            pv = C.preview(store, home, files, scopes=[scope("open"), scope("project-only")], as_of=AS_OF)
            for sc, change in zip([scope("open"), scope("project-only")], pv.regions, strict=True):
                members = RegionContext.open(store, sc).members
                assert change.outdated | change.live | change.tier | change.decision <= members
