"""Which fact wins (spec 2.3), and what one region's view holds (2.4, 7.2, 7.3, 10, G9, G10, G12).

Pure: every test here feeds facts to ``compute``, ``status_of``, ``winner`` or ``explain`` and reads the
view. Table tests pin each rule of precedence; property tests check the rules hold for any facts:

* owner over rule over note, agents never, and the owner's latest word always stands;
* the order facts arrive in never matters, only their source and seq;
* facts about non-members change nothing, and no view ever names a non-member (G9, G10);
* an export of a region resolves exactly as the region did, at any moment.
"""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from edgewise.lifecycle import facts as F
from edgewise.lifecycle.facts import Fact
from edgewise.lifecycle.resolve import (
    LifeSettings,
    compute,
    explain,
    export_from,
    status_of,
    winner,
)
from edgewise.lifecycle.view import LifeView, Redirect, Shortcut, Status

A, B, C, D, E = (f"Ticket:T-{n}" for n in range(1, 6))
HIDDEN = "Ticket:SECRET-9"
MEMBERS = frozenset({A, B, C, D, E})
NOW = "2026-12-01T12:00:00Z"
ACTORS = {"owner": "owner", "rule": "d41d8cd98f00:3", "note": "notes/t1.md", "agent": "contractor"}
ORIGINS = {"rule": "home", "note": "notes/t1.md"}


def fact(
    source: str,
    field: str,
    value: str = "",
    *,
    op: str | None = None,
    seq: int = 1,
    at: str = "",
    subject: str = A,
    origin: str | None = None,
    actor: str | None = None,
) -> Fact:
    how = op or ("add" if field in F.MULTI else "set")
    out = Fact(
        seq=seq,
        source=source,  # type: ignore[arg-type]
        actor=actor or ACTORS.get(source, "owner"),
        subject=subject,
        field=field,
        op=how,  # type: ignore[arg-type]
        value=value,
        at=at,
        origin=origin if origin is not None else ORIGINS.get(source, ""),
    )
    assert F.fact_problem(out) is None, F.fact_problem(out)
    return out


def view(*facts: Fact, as_of: str = NOW, **kw: Any) -> LifeView:
    return compute("r1", MEMBERS, facts, as_of, **kw)


def status(*facts: Fact, as_of: str = NOW, **kw: Any) -> str:
    return status_of(facts, as_of, **kw)[0].word


# Status: owner over rule over note, agents never ------------------------------------------------------------

RANKED = [("owner", "rule"), ("owner", "note"), ("rule", "note")]


@pytest.mark.parametrize(("high", "low"), RANKED)
@pytest.mark.parametrize(("says_high", "says_low"), [("live", "outdated"), ("outdated", "live")])
def test_the_higher_source_decides_status(high: str, low: str, says_high: str, says_low: str) -> None:
    facts = [fact(low, "status", says_low, seq=9), fact(high, "status", says_high, seq=1)]
    assert status(*facts) == says_high
    assert status(*reversed(facts)) == says_high


@pytest.mark.parametrize(("high", "low"), RANKED)
def test_a_clear_lets_the_source_below_show_through(high: str, low: str) -> None:
    facts = [fact(low, "status", "outdated"), fact(high, "status", "live", seq=1)]
    assert status(*facts) == "live"
    assert status(*facts, fact(high, "status", op="clear", seq=2)) == "outdated"


def test_unmark_is_not_live() -> None:
    rule = fact("rule", "status", "outdated")
    assert status(rule, fact("owner", "status", "live")) == "live"
    assert (
        status(rule, fact("owner", "status", "live"), fact("owner", "status", op="clear", seq=2))
        == "outdated"
    )


def test_an_agent_is_never_effective() -> None:
    assert status(fact("agent", "status", "outdated")) == "live"
    assert status(fact("note", "status", "outdated"), fact("agent", "status", "live", seq=5)) == "outdated"
    assert view(fact("agent", "status", "outdated"), fact("agent", "tag", "x")) is LifeView.EMPTY
    exported = fact("export", "status", "outdated", actor="agent")
    assert status(exported) == "live", "an export never carries an agent's word as anyone's"


@pytest.mark.parametrize("source", ["owner", "rule", "note"])
def test_within_one_source_the_later_seq_wins(source: str) -> None:
    early, late = fact(source, "status", "outdated", seq=1), fact(source, "status", "live", seq=2)
    assert status(early, late) == status(late, early) == "live"


def test_an_export_weighs_as_the_source_it_came_from() -> None:
    assert (
        status(fact("export", "status", "live", actor="owner"), fact("rule", "status", "outdated")) == "live"
    )
    assert (
        status(fact("export", "status", "live", actor="note"), fact("rule", "status", "outdated"))
        == "outdated"
    )


# Expiry, replacements, and time -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expires", "as_of", "want", "since"),
    [
        ("2026-11-01", NOW, "outdated", "2026-11-01"),
        ("2026-12-01", NOW, "outdated", "2026-12-01"),
        ("2026-12-02", NOW, "live", ""),
        ("2026-12-01T12:00:01Z", NOW, "live", ""),
        ("2026-12-01T12:00:00Z", NOW, "outdated", "2026-12-01"),
    ],
)
def test_expiry_is_a_status_with_a_date(expires: str, as_of: str, want: str, since: str) -> None:
    got, why = status_of([fact("note", "expires", expires)], as_of)
    assert (got.word, got.since) == (want, since)
    assert why is not None
    assert why.field == "expires"


def test_an_expiry_not_yet_passed_is_an_opinion_of_live() -> None:
    rule = fact("rule", "status", "outdated")
    rescue = fact("owner", "expires", "2027-01-01")
    assert status(rule, rescue) == "live"
    assert status(rule, rescue, as_of="2027-01-01T00:00:00Z") == "outdated"
    v = view(rule, rescue)
    assert v.next_change == "2027-01-01T00:00:00Z"
    assert not v.is_outdated(A)


def test_status_and_expiry_in_one_source_the_later_wins() -> None:
    assert (
        status(fact("owner", "status", "outdated", seq=1), fact("owner", "expires", "2030-01-01", seq=2))
        == "live"
    )
    assert (
        status(fact("owner", "expires", "2030-01-01", seq=1), fact("owner", "status", "outdated", seq=2))
        == "outdated"
    )
    # clearing one leaves the other standing
    both = [fact("owner", "expires", "2026-01-01", seq=1), fact("owner", "status", "live", seq=2)]
    assert status(*both, fact("owner", "status", op="clear", seq=3)) == "outdated"


def test_a_fact_not_yet_in_force_waits_for_its_moment() -> None:
    later = fact("owner", "status", "outdated", at="2027-03-01")
    assert status(later) == "live"
    v = view(later)
    assert v.next_change == "2027-03-01T00:00:00Z"
    assert v is not LifeView.EMPTY
    after = view(later, as_of="2027-03-02T00:00:00Z")
    assert after.status(A) == Status(True, "2027-03-01")
    assert after.next_change is None


def test_a_replacement_implies_outdated_unless_its_source_says_otherwise() -> None:
    assert status(fact("rule", "replaced_by", B)) == "outdated"
    assert status(fact("rule", "replaced_by", F.OUTSIDE)) == "outdated", "whatever the target"
    assert status(fact("rule", "replaced_by", B, seq=2), fact("rule", "status", "live", seq=1)) == "live"
    assert status(fact("rule", "replaced_by", B), fact("owner", "status", "live")) == "live"
    assert status(fact("owner", "replaced_by", B), fact("note", "status", "live")) == "outdated"
    assert status(fact("owner", "replaced_by", B), fact("owner", "replaced_by", op="clear", seq=2)) == "live"


def test_same_as_does_not_imply_outdated() -> None:
    assert status(fact("owner", "same_as", B)) == "live"


# Single and multi-valued fields -----------------------------------------------------------------------------


@pytest.mark.parametrize(("high", "low"), RANKED)
def test_the_higher_source_decides_a_badge(high: str, low: str) -> None:
    facts = [fact(low, "tier", "truth"), fact(high, "tier", "draft")]
    assert winner(facts, "tier", NOW) == facts[1]
    assert winner([*facts, fact(high, "tier", op="clear", seq=2)], "tier", NOW) == facts[0]


def test_tags_are_decided_per_value() -> None:
    note = [fact("note", "tag", "billing"), fact("note", "tag", "q4")]
    rule = fact("rule", "tag", "billing", op="remove")
    owner = fact("owner", "tag", "billing")
    assert view(*note).tags[A] == {"billing", "q4"}
    assert view(*note, rule).tags[A] == {"q4"}
    assert view(*note, rule, owner).tags[A] == {"billing", "q4"}
    assert view(*note, rule, owner, fact("owner", "tag", op="clear", seq=2)).tags[A] == {"q4"}
    withdrawn = fact("owner", "tag", "billing", op="clear", seq=3)
    assert view(*note, rule, owner, withdrawn).tags[A] == {"q4"}, "the rule's remove shows through"
    assert winner(note, "tag", NOW, value="q4") == note[1]
    with pytest.raises(ValueError, match="multi-valued"):
        winner(note, "tag", NOW)


def test_badges_decisions_and_aliases_reach_the_view() -> None:
    v = view(
        fact("owner", "tier", "truth"),
        fact("rule", "decision", "yes", subject=B),
        fact("note", "decision", "no", subject=C),
        fact("note", "alias", "the old one"),
        fact("rule", "alias", "the old one", subject=B),
        fact("note", "alias", "gone", subject=C),
        fact("owner", "alias", "gone", subject=C, op="remove"),
    )
    assert dict(v.tier) == {A: "truth"}
    assert v.decision == {B}
    assert dict(v.aliases) == {"the old one": (A, B)}


# note_marks and folder files --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("marks", "truth", "draft", "pin", "outdated"),
    [
        ("all", True, True, True, True),
        ("descriptive", False, True, False, True),
        ("none", False, False, False, False),
    ],
)
def test_note_marks_decides_which_note_facts_count(
    marks: str, truth: bool, draft: bool, pin: bool, outdated: bool
) -> None:
    s = LifeSettings(note_marks=marks)  # type: ignore[arg-type]
    v = view(
        fact("note", "tier", "truth"),
        fact("note", "tier", "draft", subject=B),
        fact("note", "pin", "csv export", subject=C),
        fact("note", "status", "outdated", subject=D),
        settings=s,
    )
    assert (A in v.tier, B in v.tier, "csv export" in v.pins, v.is_outdated(D)) == (
        truth,
        draft,
        pin,
        outdated,
    )
    assert winner(
        [fact("note", "batch", "2026-12-04T10-00-00Z")],
        "batch",
        NOW,
        value="2026-12-04T10-00-00Z",
        settings=s,
    )


@pytest.mark.parametrize(
    ("field", "value", "op", "kept"),
    [
        ("status", "outdated", "set", True),
        ("tier", "draft", "set", True),
        ("tag", "old", "add", True),
        ("replaced_by", B, "set", True),
        ("status", "live", "set", False),
        ("tier", "truth", "set", False),
        ("tier", "verified", "set", False),
        ("pin", "export", "set", False),
        ("lens", "decisions", "add", False),
        ("tag", "old", "remove", False),
        ("status", "", "clear", False),
    ],
)
def test_a_folder_file_only_narrows(field: str, value: str, op: str, kept: bool) -> None:
    folder = fact("rule", field, value, op=op, origin=F.folder_origin("notes/old"))
    home = fact("rule", field, value, op=op, origin="home")
    base = [fact("note", "status", "outdated"), fact("note", "tag", "old"), fact("note", "tier", "truth")]
    if kept:
        assert view(folder) is not LifeView.EMPTY
        assert view(folder) == view(home)
    else:
        assert view(folder) is LifeView.EMPTY
        assert view(*base, folder) == view(*base), "a folder line that would widen does nothing"


def test_a_rule_fact_from_nowhere_does_not_count() -> None:
    stray = fact("rule", "status", "outdated", origin="elsewhere")
    assert view(stray) is LifeView.EMPTY


def test_owner_live_beats_a_bulk_rule_on_one_item_only() -> None:
    rules = [fact("rule", "status", "outdated", subject=x) for x in (A, B, C)]
    v = view(*rules, fact("owner", "status", "live", subject=B))
    assert set(v.outdated) == {A, C}


# Redirects (7.3) --------------------------------------------------------------------------------------------


def chain(*steps: tuple[str, str], source: str = "owner") -> list[Fact]:
    return [
        fact(source, "replaced_by", to, subject=frm, seq=n, at=f"2026-11-0{n % 9 + 1}")
        for n, (frm, to) in enumerate(steps, 1)
    ]


def test_a_chain_resolves_to_the_latest_live_member() -> None:
    v = view(*chain((A, B), (B, C)))
    assert v.successor(A) == Redirect(C, "2026-11-02")
    assert v.successor(B) == Redirect(C, "2026-11-03")
    assert v.successor(C) is None
    assert not v.is_outdated(C)


def test_a_chain_never_steps_over_a_hidden_item() -> None:
    v = compute("r1", MEMBERS - {B}, chain((A, B), (B, C)), NOW)
    assert v.is_outdated(A)
    assert v.successor(A) is None, "jumping over a hidden step would reveal a hidden link"


@pytest.mark.parametrize("target", [HIDDEN, F.OUTSIDE, "Ticket:NEVER-0"])
def test_a_target_outside_reads_as_no_target(target: str) -> None:
    outside = view(*chain((A, target)))
    nothing = view(fact("owner", "status", "outdated"))
    assert outside.is_outdated(A)
    assert outside.successor(A) is None
    assert nothing.successor(A) is None


def test_a_loop_has_no_successor() -> None:
    v = view(*chain((A, B), (B, C), (C, A)))
    assert all(v.is_outdated(x) for x in (A, B, C))
    assert all(v.successor(x) is None for x in (A, B, C))


def test_a_chain_past_the_cap_has_no_successor() -> None:
    members = frozenset(f"Ticket:C-{n}" for n in range(20))
    steps = [fact("rule", "replaced_by", f"Ticket:C-{n + 1}", subject=f"Ticket:C-{n}") for n in range(19)]
    for cap, reaches in [(16, False), (19, True)]:
        v = compute("r1", members, steps, NOW, settings=LifeSettings(redirect_max_steps=cap))
        assert (v.successor("Ticket:C-0") is not None) == reaches
        assert v.successor("Ticket:C-3") == Redirect("Ticket:C-19", "")
    short = compute("r1", members, steps, NOW, settings=LifeSettings(redirect_max_steps=1))
    assert short.successor("Ticket:C-18") == Redirect("Ticket:C-19", "")
    assert short.successor("Ticket:C-17") is None


def test_a_chain_steps_only_onto_members_in_the_lens() -> None:
    facts = [*chain((A, B)), fact("rule", "lens", "q4", subject=A), fact("rule", "lens", "q4", subject=C)]
    v = view(*facts, lens="q4")
    assert v.lens == frozenset({A, C})
    assert v.successor(A) is None
    assert view(*facts, fact("rule", "lens", "q4", subject=B)).successor(A) == Redirect(B, "2026-11-02")


@pytest.mark.parametrize("bad", [0, 65, True, "16"])
def test_the_cap_is_bounded(bad: Any) -> None:
    with pytest.raises(ValueError):
        LifeSettings(redirect_max_steps=bad)
    with pytest.raises(ValueError):
        LifeSettings(note_marks="some")  # type: ignore[arg-type]


# same_as, pins, conflicts, lenses, shortcuts ----------------------------------------------------------------


def test_same_as_follows_chains_and_leaves_loops_and_outsiders_out() -> None:
    v = view(
        fact("owner", "same_as", B, subject=A),
        fact("owner", "same_as", C, subject=B),
        fact("owner", "same_as", E, subject=D),
        fact("owner", "same_as", D, subject=E),
        fact("owner", "same_as", HIDDEN, subject=C),
    )
    assert dict(v.same_as) == {A: C, B: C}
    assert v.canonical(A) == C
    assert view(fact("owner", "same_as", B), settings=LifeSettings(same_as=False)) is LifeView.EMPTY


def test_a_pin_lands_on_a_live_member_in_the_lens() -> None:
    pin = fact("owner", "pin", "csv export")
    assert dict(view(pin).pins) == {"csv export": A}
    moved = view(pin, *chain((A, B)))
    assert dict(moved.pins) == {"csv export": B}, "an outdated pin follows its successor"
    assert view(pin, fact("owner", "status", "outdated")).pins == {}
    assert view(pin, fact("rule", "lens", "q4", subject=B), lens="q4").pins == {}
    assert view(pin, settings=LifeSettings(pins=False)) is LifeView.EMPTY


def test_the_pin_with_most_authority_wins_a_topic() -> None:
    v = view(
        fact("rule", "pin", "csv export", subject=B, seq=9), fact("owner", "pin", "csv export", subject=C)
    )
    assert v.pins["csv export"] == C
    later = view(
        fact("owner", "pin", "csv export", subject=B, seq=2), fact("owner", "pin", "csv export", subject=C)
    )
    assert later.pins["csv export"] == B


def test_a_conflict_needs_two_live_members_and_either_side_decides() -> None:
    flag = fact("note", "conflict", B)
    assert view(flag).conflicts == ((A, B),)
    assert view(fact("note", "conflict", A, subject=B)).conflicts == ((A, B),)
    assert view(flag, fact("owner", "conflict", A, subject=B, op="remove")).conflicts == ()
    assert view(flag, fact("owner", "status", "outdated", subject=B)).conflicts == ()
    assert view(fact("note", "conflict", HIDDEN)) is LifeView.EMPTY
    assert view(flag, fact("rule", "lens", "q4", subject=A), lens="q4").conflicts == ()
    assert view(flag, fact("note", "conflict", op="clear", seq=2)).conflicts == ()
    assert view(flag, settings=LifeSettings(conflicts=False)) is LifeView.EMPTY


def test_lenses_are_unions_of_their_lines() -> None:
    v = view(
        fact("rule", "lens", "decisions", subject=A), fact("rule", "lens", "decisions", subject=B, seq=2)
    )
    assert v.lenses["decisions"] == {A, B}
    assert v.lens is None
    focused = view(fact("rule", "lens", "decisions", subject=A), lens="decisions")
    assert focused.kept([A, B, C]) == [A]
    assert view(lens="nothing").lens == frozenset()


def test_a_same_as_outside_the_region_shadows_an_earlier_one() -> None:
    earlier = fact("owner", "same_as", B, seq=1, subject=C)
    assert view(earlier).same_as == {C: B}
    for target in (HIDDEN, F.OUTSIDE):
        assert view(earlier, fact("owner", "same_as", target, seq=2, subject=C)) is LifeView.EMPTY


def test_shortcuts_are_region_wide_patterns() -> None:
    sc = fact("owner", "shortcut", "Person -> Project -> Ticket", subject=F.shortcut_subject("mine"))
    assert view(sc).shortcuts == (Shortcut("mine", "Person -> Project -> Ticket"),)
    assert view(sc, settings=LifeSettings(shortcuts=False)) is LifeView.EMPTY


def test_a_view_with_nothing_to_say_is_the_sentinel() -> None:
    assert view() is LifeView.EMPTY
    assert view(fact("owner", "status", "outdated", subject=HIDDEN)) is LifeView.EMPTY
    assert view(fact("owner", "status", "live")) is LifeView.EMPTY, "live by the owner's word is today's view"
    assert view(fact("note", "batch", "2026-12-04T10-00-00Z")) is LifeView.EMPTY


def test_explain_names_every_field_and_what_did_not_count() -> None:
    facts = [
        fact("rule", "status", "outdated"),
        fact("owner", "expires", "2030-01-01"),
        fact("agent", "status", "outdated"),
        fact("note", "tag", "billing"),
        fact("rule", "tag", "billing", op="remove"),
        fact("note", "tier", "truth"),
    ]
    lines = {(w.field, w.value) for w in explain(facts, NOW)}
    assert ("status", "live") in lines
    assert ("expires", "2030-01-01") in lines
    assert ("tag", None) in lines
    assert ("tier", "truth") in lines
    (s,) = [w for w in explain(facts, NOW) if w.field == "status"]
    assert s.fact == facts[1]
    assert facts[2] in s.facts, "the agent's proposal is shown, and did not count"


# Properties -------------------------------------------------------------------------------------------------

SOURCES = st.sampled_from(["owner", "rule", "note", "agent"])
ITEMS = st.sampled_from([A, B, C, D, E, HIDDEN])
DATES = st.sampled_from(["", "2026-06-01", "2026-12-01", "2027-06-01"])


KINDS = (
    "status",
    "expires",
    "replaced_by",
    "tier",
    "decision",
    "same_as",
    "pin",
    "tag",
    "alias",
    "conflict",
    "lens",
    "clear",
    "batch",
)


@st.composite
def any_fact(draw: st.DrawFn, subject: st.SearchStrategy[str] = ITEMS, *, region_wide: bool = True) -> Fact:
    """Any well-formed fact about ``subject``, or (``region_wide``) a shortcut pattern, about no item."""
    source = draw(SOURCES)
    who = draw(subject)
    kind = draw(st.sampled_from((*KINDS, "shortcut") if region_wide else KINDS))
    at = draw(DATES)
    seq = draw(st.integers(1, 40))
    if kind == "shortcut":
        name = F.shortcut_subject(draw(st.sampled_from(["why", "who"])))
        pattern = draw(st.sampled_from(["", "Ticket -> Decision", "Person -> Project -> Ticket"]))
        return fact(
            source, "shortcut", pattern, op="clear" if not pattern else None, subject=name, seq=seq, at=at
        )
    if kind == "clear":
        field = draw(st.sampled_from((*F.FIELDS[:7], "tag", "conflict")))
        return fact(source, field, op="clear", subject=who, seq=seq, at=at)
    value = {
        "status": st.sampled_from(["outdated", "live"]),
        "expires": st.sampled_from(["2026-01-01", "2026-12-01", "2027-01-01"]),
        "replaced_by": ITEMS,
        "tier": st.sampled_from(F.TIERS),
        "decision": st.sampled_from(["yes", "no"]),
        "same_as": ITEMS,
        "pin": st.sampled_from(["csv export", "tag:q4"]),
        "tag": st.sampled_from(["q4", "billing"]),
        "alias": st.sampled_from(["old", "new"]),
        "conflict": ITEMS,
        "lens": st.sampled_from(["q4", "decisions"]),
        "batch": st.sampled_from(["run.1", "2026-12-04T10-00-00Z"]),
    }[kind]
    op = None
    if kind in F.MULTI:
        op = draw(st.sampled_from(["add", "remove"]))
    return fact(source, kind, draw(value), op=op, subject=who, seq=seq, at=at)


def unique(facts: list[Fact]) -> list[Fact]:
    """Give each fact a seq of its own within its source, so order is the facts', not the list's."""
    counters: dict[str, itertools.count[int]] = {}
    out = []
    for f in facts:
        n = next(counters.setdefault(f.source, itertools.count(1)))
        out.append(Fact(**{**f.as_dict(), "seq": n}))
    return out


FACTS = st.lists(any_fact(), max_size=30).map(unique)
MOMENTS = st.sampled_from(["2026-01-01T00:00:00Z", NOW, "2027-01-01T00:00:00Z", "2028-01-01T00:00:00Z"])
LENSES = st.sampled_from([None, "q4"])


def ids_in(v: LifeView) -> set[str]:
    found = set(v.outdated) | set(v.tier) | set(v.decision) | set(v.tags) | set(v.pins.values())
    found |= {r.to for r in v.succ.values()} | set(v.succ)
    found |= {x for ids in v.aliases.values() for x in ids} | set(v.same_as) | set(v.same_as.values())
    found |= {x for pair in v.conflicts for x in pair} | {x for ids in v.lenses.values() for x in ids}
    return found


@settings(max_examples=400, deadline=None)
@given(facts=FACTS, as_of=MOMENTS, lens=LENSES, shuffle=st.randoms(use_true_random=False))
def test_the_order_facts_arrive_in_never_matters(
    facts: list[Fact], as_of: str, lens: str | None, shuffle: Any
) -> None:
    other = list(facts)
    shuffle.shuffle(other)
    one, two = (
        compute("r1", MEMBERS, facts, as_of, lens=lens),
        compute("r1", MEMBERS, other, as_of, lens=lens),
    )
    assert one.life_digest == two.life_digest


@settings(max_examples=400, deadline=None)
@given(
    facts=FACTS,
    extra=st.lists(any_fact(st.just(HIDDEN), region_wide=False), max_size=10),
    as_of=MOMENTS,
    lens=LENSES,
)
def test_facts_about_non_members_change_nothing_g10(
    facts: list[Fact], extra: list[Fact], as_of: str, lens: str | None
) -> None:
    base = compute("r1", MEMBERS, facts, as_of, lens=lens)
    more = compute("r1", MEMBERS, unique([*facts, *extra]), as_of, lens=lens)
    assert base.life_digest == more.life_digest
    renamed = [Fact(**{**f.as_dict(), "value": "Ticket:OTHER-1"}) if f.value == HIDDEN else f for f in facts]
    assert compute("r1", MEMBERS, renamed, as_of, lens=lens).life_digest == base.life_digest


@settings(max_examples=400, deadline=None)
@given(facts=FACTS, as_of=MOMENTS, lens=LENSES)
def test_a_view_names_members_only_g9(facts: list[Fact], as_of: str, lens: str | None) -> None:
    v = compute("r1", MEMBERS, facts, as_of, lens=lens)
    assert ids_in(v) <= MEMBERS
    assert all(v.keeps(x) for pair in v.conflicts for x in pair)
    assert all(v.keeps(r.to) and v.is_outdated(x) for x, r in v.succ.items())
    assert all(v.keeps(x) for x in v.pins.values())
    if v.next_change is not None:
        assert v.next_change > as_of


@settings(max_examples=400, deadline=None)
@given(facts=FACTS, word=st.sampled_from(["outdated", "live"]), as_of=MOMENTS)
def test_the_owners_latest_word_always_stands_g12(facts: list[Fact], word: str, as_of: str) -> None:
    mine = [f for f in facts if f.subject == A]
    last = max((f.seq for f in mine if f.source == "owner"), default=0) + 1
    final = fact("owner", "status", word, seq=last)
    assert status_of([*mine, final], as_of)[0].word == word
    agents = [f for f in mine if f.source == "agent"]
    without = [f for f in mine if f.source != "agent"]
    assert status_of(without, as_of) == status_of(without + agents, as_of)


KEEPS: dict[str, Any] = {
    "every pattern": lambda _: True,
    "no pattern": None,
    "short patterns": lambda p: p.count("->") == 1,
}


@settings(max_examples=600, deadline=None)
@given(facts=FACTS, as_of=MOMENTS, later=MOMENTS, lens=LENSES, keep=st.sampled_from(sorted(KEEPS)))
def test_an_export_resolves_as_its_region_did(
    facts: list[Fact], as_of: str, later: str, lens: str | None, keep: str
) -> None:
    keep_shortcut = KEEPS[keep]
    exported = export_from(MEMBERS, facts, keep_shortcut=keep_shortcut)
    assert all(f.source == "export" and F.fact_problem(f) is None for f in exported)
    assert [f.seq for f in exported] == list(range(1, len(exported) + 1))
    assert all(f.subject in MEMBERS or f.subject.startswith(F.SHORTCUT_PREFIX) for f in exported)
    assert all(f.value != HIDDEN for f in exported), "nothing in an export names a hidden item"
    assert all(f.field != "batch" for f in exported)
    pin_tags = {
        f.value.removeprefix("tag:") for f in exported if f.field == "pin" and f.value.startswith("tag:")
    }
    refused = {
        f.subject.removeprefix(F.SHORTCUT_PREFIX)
        for f in facts
        if f.field == "shortcut"
        and f.rank > 0
        and (keep_shortcut is None or (f.value and not keep_shortcut(f.value)))
    }
    for moment in (as_of, later):
        here = compute("r1", MEMBERS, facts, moment, lens=lens).content()
        there = compute("r1", MEMBERS, exported, moment, lens=lens).content()
        # An export carries only the tags a pin is about, and only the shortcuts whose every pattern may
        # leave: those are what it must agree on.
        here["tags"] = {k: [t for t in v if t in pin_tags] for k, v in here["tags"].items()}
        here["tags"] = {k: v for k, v in here["tags"].items() if v}
        here["shortcuts"] = [[name, p] for name, p in here["shortcuts"] if name not in refused]
        here.pop("region")
        there.pop("region")  # the sentinel when the region said only what an export leaves out
        # What the export leaves out can schedule a change the export never sees; nothing can come sooner.
        soon, theirs = here.pop("next_change"), there.pop("next_change")
        assert theirs is None or (soon is not None and theirs >= soon)
        assert there == here
