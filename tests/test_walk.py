"""Budgets, questions, walk with a goal, and path."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from edgewise import Edgewise, EdgewiseError, HashEmbedder, Home, Store, grant_for_store, load_agent
from edgewise.grants import Gate
from edgewise.render import node_line, path_lines
from edgewise.walker import NO_HOPS
from tests.conftest import walker

TIGHT = """
id = "tight"
labels = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"]
[relationships]
IN_PROJECT = "both"
ASSIGNED_TO = "both"
REPORTED_BY = "both"
BLOCKS = "both"
DUPLICATES = "both"
DECIDED_IN = "both"
DECIDED_BY = "both"
REFERENCES = "both"
FIXES = "both"
[limits]
max_hops_per_session = {hops}
max_items_per_session = {items}
max_chars_per_session = {chars}
max_items_per_call = {per_call}
"""


def tight(store_path: Path, tmp_path: Path, *, hops: int = 8, items: int = 25, chars: int = 12000,
          per_call: int = 10) -> Edgewise:  # fmt: skip
    tmp_path.mkdir(parents=True, exist_ok=True)
    scope = tmp_path / "tight.toml"
    scope.write_text(TIGHT.format(hops=hops, items=items, chars=chars, per_call=per_call))
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="tester", scope_path=scope, ttl_seconds=3600)
    return Edgewise.open(store_path, grant=grant, home=home)


def ids(nodes: list) -> list[str]:  # type: ignore[type-arg]
    return [n.id for n in nodes]


# Budgets ---------------------------------------------------------------------------------------------


def test_items_budget_returns_what_fits_and_says_so(store_path: Path, tmp_path: Path) -> None:
    with tight(store_path, tmp_path, items=3) as ew:
        s = ew.start("q")
        first = ew.find("export", k=5, session=s)
        assert len(first.nodes) == 3
        assert first.budget_exhausted
        assert first.message is not None
        assert first.message.startswith("Budget reached: 2 more results not returned.")
        assert first.budget.items_left == 0
        again = ew.find("export", k=1, session=s)
        assert again.nodes == []
        assert again.budget_exhausted


def test_chars_budget(store_path: Path, tmp_path: Path) -> None:
    with tight(store_path, tmp_path, chars=400) as ew:
        s = ew.start("q")
        result = ew.find("CSV export times out", k=5, session=s)
        # Each node costs the length of the line the agent reads for it.
        used = sum(len(node_line(n, full=True)) for n in result.nodes)
        assert 0 < used <= 400
        assert result.spent.chars == used
        assert result.budget.chars_left == 400 - used
        assert result.budget_exhausted


def test_hops_budget(store_path: Path, tmp_path: Path) -> None:
    with tight(store_path, tmp_path, hops=1) as ew:
        s = ew.start("q")
        ew.find("CSV export times out", k=1, session=s)
        assert ew.walk("Ticket:ATL-1", types=["BLOCKS"], session=s).budget.hops_left == 0
        for result in (
            ew.walk("Ticket:ATL-1", session=s),
            ew.walk("Ticket:ATL-1", goal="queue", session=s),
            ew.path("Ticket:ATL-1", "Ticket:ATL-2", max_hops=1, session=s),
        ):
            assert result.budget_exhausted
            assert result.message == NO_HOPS
            assert result.budget.hops_left == 0


def test_per_call_cap_on_walk(store_path: Path, tmp_path: Path) -> None:
    with tight(store_path, tmp_path, per_call=2) as ew:
        s = ew.start("q")
        ew.find("CSV export times out", k=1, session=s)
        result = ew.walk("Ticket:ATL-1", session=s)
        assert len(result.edges) == 2
        assert (result.links, result.more) == (7, 5)
        assert result.message == "and 5 more links; pass types or goal to narrow."
        assert not result.budget_exhausted
        ranked = ew.walk("Ticket:ATL-1", goal="the queue", session=s)
        assert len(ranked.edges) == 2  # the default of 5 gives way to the scope's limit
        assert ranked.message == "and 5 more links, ranked lower."
        assert len(ew.find("export", session=s).nodes) == 2
        with pytest.raises(EdgewiseError, match="k must be a whole number from 1 to 2"):
            ew.find("export", k=3, session=s)


def test_budgets_never_go_negative(store_path: Path, tmp_path: Path) -> None:
    with tight(store_path, tmp_path, hops=2, items=4, chars=900) as ew:
        s = ew.start("q")
        ew.find("export", k=2, session=s)
        for node_id in list(s.seen):
            ew.walk(node_id, session=s)
            ew.walk(node_id, goal="queue", k=2, session=s)
        b = s.budget
        assert b.hops_left >= 0
        assert b.items_left >= 0
        assert b.chars_left >= 0
        assert s.items_used <= 4
        assert s.chars_used <= 900
        assert s.hops_used <= 2


# Sessions --------------------------------------------------------------------------------------------


@pytest.fixture
def clocked(store_path: Path, home: Home) -> Iterator[tuple[Edgewise, list[float]]]:
    grant = grant_for_store(home, store_path, agent="tester", scope_path="scopes/open.toml", ttl_seconds=3600)
    now = [1000.0]
    store = Store.open(store_path)
    ew = Edgewise(
        store, Gate(home, grant, load_agent(home, "tester"), store.meta.store_id), clock=lambda: now[0]
    )
    with ew:
        yield ew, now


def test_sessions_time_out_after_15_idle_minutes(clocked: tuple[Edgewise, list[float]]) -> None:
    ew, now = clocked
    s = ew.start("q")
    now[0] += 14 * 60
    ew.find("export", k=1, session=s)  # still alive, and the clock restarts
    now[0] += 14 * 60
    ew.find("export", k=1, session=s)
    now[0] += 15 * 60 + 1
    with pytest.raises(EdgewiseError, match="timed out after 15 minutes idle"):
        ew.find("export", k=1, session=s)
    with pytest.raises(EdgewiseError, match="Unknown session"):
        ew.find("export", k=1, session=s)


def test_answer_ends_the_question(clocked: tuple[Edgewise, list[float]]) -> None:
    ew, _ = clocked
    s = ew.start("why is the export blocked?")
    assert s.question == "why is the export blocked?"
    ew.find("CSV export times out", k=2, session=s)
    ew.walk("Ticket:ATL-1", types=["BLOCKS"], session=s)
    done = ew.answer("ATL-2 blocks it.", ["Ticket:ATL-2"], session=s)
    assert (done.calls, done.total.nodes, done.total.hops) == (3, 3, 1)
    assert done.total.chars == s.chars_used
    assert done.spent.nodes == done.spent.chars == done.spent.hops == 0  # answering is free
    assert ew.sessions == []
    with pytest.raises(EdgewiseError) as ended:
        ew.find("export", session=s)
    assert str(ended.value) == f"Unknown session {s.id!r}. Leave session out to start a new question."


def test_steps_are_recorded(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    open_ew.find("CSV export times out", k=1, session=s)
    open_ew.walk("Ticket:ATL-1", types=["BLOCKS", "DUPLICATES"], session=s)
    find, nb = s.steps
    assert (find.tool, find.nodes, find.hops) == ("find", ["Ticket:ATL-1"], 0)
    assert nb.edges == [
        ("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),
        ("Ticket:ATL-5", "DUPLICATES", "Ticket:ATL-1"),
    ]
    assert nb.items == 2


# walk with a goal ------------------------------------------------------------------------------------


def test_walk_ranks_neighbors_by_goal(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    open_ew.find("CSV export times out", k=1, session=s)
    result = open_ew.walk("Ticket:ATL-1", goal="move the worker to a job queue", k=3, session=s)
    assert len(result.edges) == 3
    top = result.edges[0]
    assert (top.type, top.direction, top.node.id) == ("BLOCKS", "in", "Ticket:ATL-2")
    assert top.node.fields["body"] == "Run exports on the job queue so they can take longer."
    assert (result.goal, result.links, result.more) == (True, 7, 4)
    scores = [e.score for e in result.edges if e.score is not None]
    assert len(scores) == len(result.edges)
    assert all(0.0 <= x <= 1.0 for x in scores)
    assert scores == sorted(scores, reverse=True)
    assert result.budget.hops_left == 7


def test_walk_scores_labels_without_vectors_by_their_title(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    open_ew.find("CSV export times out", k=1, session=s)
    result = open_ew.walk("Ticket:ATL-1", goal="Kofi Brandt", k=1, session=s)
    assert result.edges[0].node.id == "Person:kofi"
    kofi = result.edges[0].node
    assert (kofi.title, kofi.fields) == ("Kofi Brandt", {"role": "human"})


def test_walk_with_a_goal_respects_the_scope(no_people_ew: Edgewise) -> None:
    s = no_people_ew.start("q")
    no_people_ew.find("CSV export times out", labels=["Ticket"], k=1, session=s)
    result = no_people_ew.walk("Ticket:ATL-1", goal="Kofi Brandt Ana", k=10, session=s)
    assert {e.node.label for e in result.edges} <= {"Ticket", "Project", "Doc", "Commit"}
    for e in result.edges:
        if e.node.label == "Ticket":
            assert "body" not in e.node.fields
    with pytest.raises(EdgewiseError, match="Say what you are looking for"):
        no_people_ew.walk("Ticket:ATL-1", goal=" ", session=s)


# path ------------------------------------------------------------------------------------------------


def _seen(ew: Edgewise, s: object, *queries: tuple[str, str]) -> None:
    for text, label in queries:
        ew.find(text, labels=[label], k=1, session=s)  # type: ignore[arg-type]


def test_path_through_a_person_in_the_open_scope(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    _seen(open_ew, s, ("Kofi", "Person"), ("Move the export worker to a queue", "Ticket"))
    result = open_ew.path("Person:kofi", "Ticket:ATL-2", max_hops=4, session=s)
    assert result.path is not None
    assert [n.id for n in result.path.nodes] == ["Person:kofi", "Ticket:ATL-1", "Ticket:ATL-2"]
    assert result.path.edges == [
        ("Ticket:ATL-1", "REPORTED_BY", "Person:kofi"),
        ("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),
    ]
    assert result.budget.hops_left == 6
    assert all(n.fields == {} for n in result.path.nodes)
    assert result.spent.chars == sum(len(line) for line in path_lines(result.path))
    assert "Ticket:ATL-1" in s.seen  # path nodes become usable  # type: ignore[attr-defined]


def test_path_follows_direction_rules(open_ew: Edgewise, no_people_ew: Edgewise) -> None:
    # Open: IN_PROJECT goes both ways, so the tie between the two 2-hop paths goes to the smaller ids.
    s = open_ew.start("q")
    _seen(open_ew, s, ("Move the export worker to a queue", "Ticket"), ("Export design", "Doc"))
    via = open_ew.path("Ticket:ATL-2", "Doc:docs/export.md", session=s).path
    assert via is not None
    assert [n.id for n in via.nodes] == ["Ticket:ATL-2", "Project:ATL", "Doc:docs/export.md"]
    # No-people: IN_PROJECT is out only, so the path cannot come back down from the project.
    s = no_people_ew.start("q")
    _seen(no_people_ew, s, ("Move the export worker to a queue", "Ticket"), ("Export design", "Doc"))
    via = no_people_ew.path("Ticket:ATL-2", "Doc:docs/export.md", session=s).path
    assert via is not None
    assert [n.id for n in via.nodes] == ["Ticket:ATL-2", "Ticket:ATL-1", "Doc:docs/export.md"]
    assert via.edges == [
        ("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),
        ("Ticket:ATL-1", "REFERENCES", "Doc:docs/export.md"),
    ]


def test_no_path_through_hidden_labels_or_backwards(no_people_ew: Edgewise, open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    _seen(open_ew, s, ("Login fails after password reset", "Ticket"), ("CSV export times out", "Ticket"))
    assert open_ew.path("Ticket:BCN-3", "Ticket:ATL-1", session=s).path is not None  # through Kofi

    s = no_people_ew.start("q")
    _seen(no_people_ew, s, ("Login fails after password reset", "Ticket"), ("CSV export times out", "Ticket"))
    blocked = no_people_ew.path("Ticket:BCN-3", "Ticket:ATL-1", max_hops=8, session=s)
    assert blocked.path is None
    assert blocked.message == "No allowed path within 8 hops."
    assert not blocked.budget_exhausted
    _seen(no_people_ew, s, ("Atlas", "Project"))
    assert no_people_ew.path("Project:ATL", "Ticket:ATL-1", session=s).path is None  # IN_PROJECT out only


def test_path_limits_and_checks(open_ew: Edgewise, store_path: Path, tmp_path: Path) -> None:
    s = open_ew.start("q")
    _seen(open_ew, s, ("Kofi", "Person"), ("Move the export worker to a queue", "Ticket"))
    short = open_ew.path("Person:kofi", "Ticket:ATL-2", max_hops=1, session=s)
    assert short.path is None
    assert short.message == "No allowed path within 1 hop."
    for bad in (0, 9, True, "2"):
        with pytest.raises(EdgewiseError, match="max_hops must be"):
            open_ew.path("Person:kofi", "Ticket:ATL-2", max_hops=bad, session=s)  # type: ignore[arg-type]
    with pytest.raises(EdgewiseError, match="same node"):
        open_ew.path("Person:kofi", "Person:kofi", session=s)
    with pytest.raises(EdgewiseError, match="Unknown node id"):
        open_ew.path("Person:kofi", "Ticket:ATL-1", session=s)  # not seen yet
    with tight(store_path, tmp_path, hops=2) as ew:
        t = ew.start("q")
        _seen(ew, t, ("Kofi", "Person"), ("Move the export worker to a queue", "Ticket"))
        ew.walk("Person:kofi", session=t)  # one of the two hops
        limited = ew.path("Person:kofi", "Ticket:ATL-2", max_hops=2, session=t)
        assert limited.path is None
        assert limited.message == "No allowed path within 1 hop. The hop budget limited the search."
    with tight(store_path, tmp_path / "b", items=4) as ew:
        t = ew.start("q")
        _seen(ew, t, ("Kofi", "Person"), ("Move the export worker to a queue", "Ticket"))
        full = ew.path("Person:kofi", "Ticket:ATL-2", session=t)
        assert full.path is None
        assert full.budget_exhausted
        assert full.message is not None
        assert full.message.startswith("Budget reached: the path has 3 nodes")


def test_walker_helper_matches_fixture(store_path: Path, home: Home) -> None:
    with walker(store_path, "project-only", home) as ew:
        assert ew.scope.labels == frozenset({"Project", "Ticket"})


def test_path_recheck_rejects_bad_paths(no_people_ew: Edgewise) -> None:
    ok = no_people_ew._path_ok
    good = (["Ticket:ATL-2", "Ticket:ATL-1"], [("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1")])
    assert ok(*good)
    assert not ok(["Ticket:ATL-2"], good[1])  # node and edge counts disagree
    assert not ok(good[0], [("Ticket:ATL-2", "BLOCKS", "Ticket:BCN-3")])  # the edge does not join the nodes
    assert not ok(
        ["Project:ATL", "Ticket:ATL-1"], [("Ticket:ATL-1", "IN_PROJECT", "Project:ATL")]
    )  # backwards
    assert not ok(["Ticket:ATL-1", "Person:ana"], [("Ticket:ATL-1", "ASSIGNED_TO", "Person:ana")])  # hidden
    assert not ok(["Ticket:ATL-1", "Nope:x"], [("Ticket:ATL-1", "BLOCKS", "Nope:x")])  # not a node id
    with pytest.raises(EdgewiseError, match="question is too long"):
        no_people_ew.start("x" * 1001)


class _NoModel(HashEmbedder):
    """Same name as the store's embedder, but the model never loads."""

    def __init__(self) -> None:
        super().__init__(64)

    def embed_query(self, text: str) -> list[float]:
        from edgewise.embed import EmbedderUnavailable

        raise EmbedderUnavailable("no model here")

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        from edgewise.embed import EmbedderUnavailable

        raise EmbedderUnavailable("no model here")


def test_without_the_model_find_and_walk_use_keywords(store_path: Path, home: Home) -> None:
    from edgewise.walker import MEANING_OFF

    grant = grant_for_store(home, store_path, agent="tester", scope_path="scopes/open.toml", ttl_seconds=600)
    with Edgewise.open(store_path, grant=grant, home=home, embedder=_NoModel()) as ew:
        s = ew.start("q")
        found = ew.find("CSV export times out", k=3, session=s)
        assert found.nodes[0].id == "Ticket:ATL-1"
        assert found.message == MEANING_OFF
        hop = ew.walk("Ticket:ATL-1", goal="Kofi Brandt", k=1, session=s)
        assert hop.edges[0].node.id == "Person:kofi"


def test_fastembed_failure_is_reported_plainly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import fastembed
    import huggingface_hub

    from edgewise.embed import EmbedderUnavailable, FastEmbedder

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError("offline")

    monkeypatch.setattr(fastembed, "TextEmbedding", broken)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", broken)
    with pytest.raises(EmbedderUnavailable, match="downloads once"):
        FastEmbedder(cache_dir=tmp_path).embed_query("x")
