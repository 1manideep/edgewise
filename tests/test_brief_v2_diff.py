"""The world v2 differential sweep (``scripts/brief_v2_diff.py``): its allowed rule, how it reads that the
old brief found nothing, the coverage of its hand-written templates, and what it refuses to read.

These need no store: the sweep itself builds briefs on ``data/demo-v2.rl`` in subprocesses, and the lead
runs it. Here the logic it judges with is tested on brief lines in the baseline's own wording.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("brief_v2_diff", ROOT / "scripts" / "brief_v2_diff.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("brief_v2_diff", module)
    spec.loader.exec_module(module)
    return module


S = _load()


def _schema_links() -> dict[str, tuple[list[str], list[str]]]:
    data = tomllib.loads((ROOT / "world-v2.schema.toml").read_text(encoding="utf-8"))
    return {t: (list(e["from"]), list(e["to"])) for t, e in data["relationships"].items()}


# The allowed rule ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("tag", ["count", "ranking"])
def test_a_count_or_ranking_may_change_even_where_the_old_brief_found_items(tag: str) -> None:
    assert S.verdict(tag, "") == "allowed"


def test_any_other_question_may_change_only_where_the_old_brief_found_nothing() -> None:
    assert S.verdict("other", "") == "NOT allowed"
    assert S.verdict("other", "no node") == "allowed"
    assert S.verdict("other", "no link of the kind") == "allowed"


# Reading that the old path found nothing ----------------------------------------------------------------

ITEM = "QRY-49 (Ticket: Export button greys out) -ASSIGNED_TO-> orla (Person: Orla Fenwhistle)"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Nothing in this region matches the question's items. Say it is not here.", "nothing line"),
        ("No item named; closest match:\nQRY-49 (Ticket: Export button greys out)", "closest match"),
        (
            "QRY-49 (Ticket: Export): no AUTHORED_BY or FIXES link leads to a Person in this region.",
            "no link of the kind",
        ),
        ("TLY: no REFERENCES link leads to a Ticket in this region.", "no link of the kind"),
        ("Nothing -BLOCKS-> QRY-49 (Ticket: Export button greys out) in this region.", "empty side"),
        ("QRY-49 (Ticket: Export) -BLOCKS-> nothing in this region.", "empty side"),
        ("QRY-49, D-12: no item links all of them in this region.", "no link joins them"),
    ],
)
def test_the_baselines_own_nothing_lines_read_as_found_nothing(text: str, why: str) -> None:
    assert S.found_nothing(text, False, ["Ticket:QRY-49"]) == why


def test_an_empty_side_beside_a_full_one_is_not_nothing() -> None:
    old = (
        "D-260 (Decision: CSV export) -SUPERSEDES-> nothing in this region.\n"
        "D-260 <-SUPERSEDES- D-317 (Decision: For the CSV export, we rewrite it.)"
    )
    assert S.found_nothing(old, False, ["Decision:D-260", "Decision:D-317"]) == ""


def test_no_link_of_one_kind_counts_only_when_no_line_reaches_that_kind_by_that_link() -> None:
    none = "TLY (Project: Billing): no REFERENCES link leads to a Ticket in this region.\n"
    other_link = none + "TLY <-IN_PROJECT- TLY-1 (Ticket: Invoice totals drift)"
    assert S.found_nothing(other_link, False, ["Project:TLY", "Ticket:TLY-1"]) == "no link of the kind"
    same_link = none + "docs/a.md (Doc: A) <-REFERENCES- TLY-1 (Ticket: Invoice totals drift)"
    assert S.found_nothing(same_link, False, ["Project:TLY", "Ticket:TLY-1"]) == ""


def test_a_brief_that_names_items_found_something() -> None:
    assert S.found_nothing(ITEM, False, ["Ticket:QRY-49", "Person:orla"]) == ""


def test_an_error_or_a_brief_with_no_node_found_nothing() -> None:
    assert S.found_nothing("Error executing tool brief: no question", True, []) == "error"
    assert S.found_nothing(ITEM, False, []) == "no node"


def test_a_nothing_line_inside_an_items_title_is_not_read_as_nothing() -> None:
    title = "QRY-7 (Ticket: Nothing in this region matches the question's items) -BLOCKS-> QRY-8"
    assert S.found_nothing(title, False, ["Ticket:QRY-7"]) == ""


# Comparing and grouping ---------------------------------------------------------------------------------


def test_compare_counts_every_brief_and_judges_only_the_changed_ones() -> None:
    qs = [
        S.Question("How many tickets block QRY-1?", "count", "template"),
        S.Question("Who is on QRY-2?", "other", "t"),
    ]
    same = [ITEM, False, ["Ticket:QRY-49"]]
    base = {0: dict.fromkeys(S.ARMS, same), 1: dict.fromkeys(S.ARMS, same)}
    head = {0: {a: [ITEM + "\n3 tickets.", False, ["Ticket:QRY-49"]] for a in S.ARMS}, 1: dict(base[1])}
    head[1]["E"] = [ITEM + "\nmore", False, ["Ticket:QRY-49"]]
    changes, totals = S.compare(qs, base, head)
    assert [(c.arm, c.tag, c.verdict) for c in changes] == [
        ("P", "count", "allowed"),
        ("O", "count", "allowed"),
        ("E", "count", "allowed"),
        ("E", "other", "NOT allowed"),
    ]
    assert changes[-1].new == ["more"]
    assert changes[-1].gone == []
    assert totals[("P", "other", "briefs")] == 1
    assert totals[("E", "other", "NOT allowed")] == 1


def test_lines_of_one_cause_share_a_shape() -> None:
    a = S.shape("orla (Person: Orla) <-ASSIGNED_TO- 32 Tickets: QRY-2, QRY-9")
    b = S.shape("bram (Person: Orla) <-ASSIGNED_TO- 17 Tickets: HLP-12, D-4")
    assert a.split("(")[1] == b.split("(")[1]
    assert "32" not in a
    assert "QRY-2" not in a
    assert S.shape("docs/a.md 000e98ec76") == "# #"


# The templates ------------------------------------------------------------------------------------------


def test_every_template_carries_a_tag_and_only_known_slots() -> None:
    known = set(S.ANCHOR_SLOTS) | set(S.VALUE_SLOTS)
    for t in S.TEMPLATES:
        assert t.tag in S.TAGS, t.text
        assert set(t.slots()) <= known, t.text


def test_every_link_type_of_the_schema_is_asked_in_both_directions_from_every_end() -> None:
    links = _schema_links()
    have = {(t.link, t.way, S.ANCHOR_SLOTS[t.slots()[0]][0]) for t in S.LINK_TEMPLATES}
    assert {t.link for t in S.LINK_TEMPLATES} == set(links)
    for name, (sources, targets) in links.items():
        for label in sources:
            assert (name, "out", label) in have, (name, label)
        for label in targets:
            assert (name, "in", label) in have, (name, label)


def test_every_kind_of_anchor_has_templates_and_every_shape_is_asked() -> None:
    kinds = {S.primary_of(t) for t in S.TEMPLATES}
    assert kinds >= S.PRIMARY
    tags = {t.tag for t in S.TEMPLATES}
    assert tags == set(S.TAGS)
    words = " ".join(t.text.lower() for t in S.TEMPLATES)
    for end in ("current", "latest", "final", "now", "root", "first"):
        assert re.search(rf"\b{end}\b", words), end
    assert any('"{status}"' in t.text for t in S.TEMPLATES)
    assert any(t.text.startswith("Ticket {Ticket}") for t in S.TEMPLATES)


def test_the_sweep_asks_every_anchor_of_a_world() -> None:
    rows = {
        "Ticket": [
            {"key": f"QRY-{i}", "title": f"T{i}", "status": "open", "priority": "high"} for i in range(5)
        ],
        "Decision": [{"id": f"D-{i}"} for i in range(4)],
        "Person": [{"handle": f"p{i}", "name": f"P {i}"} for i in range(3)],
        "Doc": [{"path": f"docs/x/{i}.md", "title": f"Doc {i}"} for i in range(3)],
        "Commit": [{"sha": f"{i:010x}"} for i in range(4)],
        "Project": [{"key": f"PR{i}", "name": f"Proj {i}"} for i in range(2)],
    }
    qs = [q for _, q in S.template_questions(rows, 1)]
    assert not any("{" in q for q in qs)
    for label, field in (
        ("Ticket", "key"),
        ("Decision", "id"),
        ("Person", "handle"),
        ("Doc", "path"),
        ("Commit", "sha"),
        ("Project", "key"),
    ):
        for row in rows[label]:  # by its key, or (a person or a project) by its name
            names = [row[field], *([row["name"]] if "name" in row else [])]
            hit = re.compile("|".join(rf"(?<![\w/-]){re.escape(n)}(?![\w/-])" for n in names))
            assert any(hit.search(q) for q in qs), row[field]


def test_tags_of_questions_others_wrote_come_from_their_words() -> None:
    assert S.tag_of_text("How many tickets block QRY-1?") == "count"
    assert S.tag_of_text("Who is assigned the most tickets?") == "ranking"
    assert S.tag_of_text("Which ticket blocks QRY-1 now?") == "other"


# What it reads ------------------------------------------------------------------------------------------


def test_it_never_names_a_sealed_or_counted_source() -> None:
    text = (ROOT / "scripts" / "brief_v2_diff.py").read_text(encoding="utf-8")
    assert "questions-test" not in text
    assert "qgen" not in text
    assert "questions_v2" not in text
    assert not any(S.COUNTED.search(s) for s in S.REPLAY_SETS)


def test_the_replay_reads_brief_calls_of_arms_p_and_e_only(tmp_path: Path) -> None:
    run = tmp_path / S.REPLAY_SETS[0] / "runs" / "r1"
    for arm in ("E", "A"):
        (run / arm).mkdir(parents=True)
        events = [
            {"event": "question", "id": "d1"},
            {"event": "tool", "name": "brief", "input": {"question": "Who?"}, "result": "R1"},
            {"event": "tool", "name": "answer", "input": {"text": "x"}, "result": "ok"},
            {"event": "tool", "name": "brief", "input": {"question": "Who?", "types": ["X"]}, "result": "R2"},
        ]
        (run / arm / "d1.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    got = list(S.recorded_conversations(tmp_path))
    assert got == [
        (
            f"{S.REPLAY_SETS[0]}/r1/E/d1",
            "E",
            [{"question": "Who?"}, {"question": "Who?", "types": ["X"]}],
            ["R1", "R2"],
        )
    ]


def test_session_ids_read_x_when_the_replay_compares() -> None:
    assert S.plain("brief for session 0123abcd4567: x") == S.plain("brief for session ffffeeee0000: x")


def test_the_baselines_other_lines_of_nothing_count_as_nothing() -> None:
    # "no link to a KIND" counts only when no other line shows an item of that kind; a count of none counts.
    alone = "D-1 (Decision: a): no link to a Commit in this region."
    assert S.found_nothing(alone, False, ["D-1"]) == "no link to the kind"
    shown = alone + "\nD-1 <-FIXES- abc (Commit: b)"
    assert S.found_nothing(shown, False, ["D-1", "abc"]) == ""
    zero = "Count: 0 Project, each linked to SRH (Project: Search)."
    assert S.found_nothing(zero, False, ["SRH"]) == "counted none"


def test_a_superlative_of_time_is_a_ranking() -> None:
    assert S.tag_of_text("What is the latest decision that supersedes D-1?") == "ranking"
    assert S.tag_of_text("Which decision supersedes D-1 now?") == "other"
