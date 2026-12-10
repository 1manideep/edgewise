"""The brief fence sweep (``scripts/brief_fence_sweep.py``): its own counter, how it reads a brief's counts
back, and a slice of the sweep on the real relate world.

The counter is the sweep's check on the brief, so it is tested here on small graphs whose answers are
worked out by hand, including a region that leaves out the node that would win. The reader is tested on
brief lines in the brief's own wording: a right count passes, a wrong one fails. The slice builds real
briefs under two role grants (the contributor's wide region and the security reviewer's narrow one) and
needs ``data/relate-repo.rl``; it skips without it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "brief_fence_sweep", ROOT / "scripts" / "brief_fence_sweep.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("brief_fence_sweep", module)
    spec.loader.exec_module(module)
    return module


S = _load()

# A tiny world: commits touch files; an advisory affects files (a label the rules below do not show); a
# private commit P touches three files, more than any public commit.
ENDS = {
    "TOUCHES": (frozenset({"Commit"}), frozenset({"File"})),
    "AFFECTS": (frozenset({"Advisory"}), frozenset({"File"})),
    "IN_REPO": (frozenset({"File"}), frozenset({"Repo"})),
}
LINKS = [
    ("Commit:c1", "TOUCHES", "File:a"),
    ("Commit:c1", "TOUCHES", "File:b"),
    ("Commit:c2", "TOUCHES", "File:a"),
    ("Commit:c10", "TOUCHES", "File:b"),
    ("Commit:P", "TOUCHES", "File:a"),
    ("Commit:P", "TOUCHES", "File:b"),
    ("Commit:P", "TOUCHES", "File:c"),
    ("Advisory:X", "AFFECTS", "File:a"),
    ("File:a", "IN_REPO", "Repo:r"),
    ("File:b", "IN_REPO", "Repo:r"),
]
REGION = frozenset({"Commit:c1", "Commit:c2", "Commit:c10", "File:a", "File:b", "File:c", "Repo:r"})
EVERY = REGION | {"Commit:P", "Advisory:X"}
TITLES = {
    "Commit:c1": "Fix the sessions leak",
    "Commit:c2": "Sessionstore: faster",
    "Commit:c10": "Bolt: refuse oversized chunks",
    "Commit:P": "Embargoed fix: refuse oversized chunks",
}


def rules(**ways: str) -> Any:
    """The scope's rule over the tiny world: it shows commits, files and repositories, never advisories."""
    return S.Rules(frozenset({"Commit", "File", "Repo"}), ways, ENDS)


BOTH = rules(TOUCHES="both", AFFECTS="both", IN_REPO="in")


def counter(nodes: frozenset[str], r: Any = BOTH) -> Any:
    return S.Counter(S.adjacency(nodes, LINKS, r), TITLES)


# The rules and the adjacency ---------------------------------------------------------------------------


def test_rules_walk_a_link_only_the_ways_the_scope_allows_and_between_its_labels() -> None:
    assert BOTH.walks("TOUCHES", "out", "Commit", "File")
    assert BOTH.walks("TOUCHES", "in", "File", "Commit")
    assert not BOTH.walks("TOUCHES", "out", "File", "Commit")  # the schema's ends
    assert BOTH.walks("IN_REPO", "in", "Repo", "File")
    assert not BOTH.walks("IN_REPO", "out", "File", "Repo")  # "in" only
    assert not BOTH.walks("AFFECTS", "out", "Advisory", "File")  # Advisory is not a label it shows
    assert not BOTH.walks("MENTIONS", "out", "Commit", "File")  # not a type it names


def test_adjacency_drops_every_link_to_a_node_outside_the_set() -> None:
    adj = S.adjacency(REGION, LINKS, BOTH)
    assert set(adj) == REGION
    assert ("Commit:P", "TOUCHES", True) not in adj["File:a"]
    assert {o for o, _, _ in adj["File:a"]} == {"Commit:c1", "Commit:c2"}
    assert adj["Repo:r"] == {("File:a", "IN_REPO", True), ("File:b", "IN_REPO", True)}
    assert all(t != "IN_REPO" for _, t, _ in adj["File:a"])  # IN_REPO is walked from its end only


def test_adjacency_reads_the_scope_rule_from_its_file(tmp_path: Path) -> None:
    scope = tmp_path / "s.toml"
    scope.write_text('id = "s"\nlabels = ["Commit", "File"]\n[relationships]\nTOUCHES = "out"\n', "utf-8")
    r = S.Rules.load(scope, ENDS)
    assert r.walks("TOUCHES", "out", "Commit", "File")
    assert not r.walks("TOUCHES", "in", "File", "Commit")


# The counter ------------------------------------------------------------------------------------------


def test_a_ranking_counts_distinct_members_most_first_ties_in_natural_order() -> None:
    ask = S.RankAsk(("Commit",), ("File",), (), True)
    assert counter(REGION).rank(ask) == [("Commit:c1", 2), ("Commit:c2", 1), ("Commit:c10", 1)]
    fewest = S.RankAsk(("Commit",), ("File",), (), False)
    assert counter(REGION).rank(fewest)[0] == ("Commit:c2", 1)  # c2 before c10, as a person orders them


def test_the_fence_the_region_never_counts_the_private_node_that_would_win() -> None:
    ask = S.RankAsk(("Commit",), ("File",), (("TOUCHES", "out"),), True)
    assert counter(EVERY).rank(ask)[0] == ("Commit:P", 3)  # with the fence gone, P wins
    fenced = counter(REGION).rank(ask)
    assert fenced[0] == ("Commit:c1", 2)
    assert "Commit:P" not in dict(fenced)
    by_file = S.RankAsk(("File",), ("Commit",), (), True)
    assert dict(counter(REGION).rank(by_file)) == {"File:a": 2, "File:b": 2, "File:c": 0}
    assert dict(counter(EVERY).rank(by_file)) == {"File:a": 3, "File:b": 3, "File:c": 1}


def test_a_ranking_counts_a_type_only_the_way_it_is_asked() -> None:
    out = S.RankAsk(("Commit",), (), (("TOUCHES", "out"),), True)
    into = S.RankAsk(("Commit",), (), (("TOUCHES", "in"),), True)
    assert counter(REGION).rank(out)[0] == ("Commit:c1", 2)
    assert {n for _, n in counter(REGION).rank(into)} == {0}  # no TOUCHES link ends on a commit
    repo = S.RankAsk(("Repo",), ("File",), (("IN_REPO", "in"),), True)
    assert counter(REGION).rank(repo) == [("Repo:r", 2)]
    other_type = S.RankAsk(("Repo",), ("File",), (("TOUCHES", "both"),), True)
    assert counter(REGION).rank(other_type) == [("Repo:r", 0)]


def test_a_lookup_finds_whole_words_any_case_else_parts_of_words() -> None:
    c = counter(REGION)
    assert c.lookup(("Commit",), ["SESSIONS"]) == (["Commit:c1"], True)
    assert c.lookup(("Commit",), ["session"]) == (["Commit:c1", "Commit:c2"], False)  # inside words only
    assert c.lookup(("Commit",), ["oversized  chunks"]) == (["Commit:c10"], True)  # P is not a member
    assert counter(EVERY).lookup(("Commit",), ["oversized chunks"]) == (["Commit:P", "Commit:c10"], True)
    assert c.lookup(("Commit",), ["refuse", "bolt"]) == (["Commit:c10"], True)
    assert c.lookup(("File",), ["sessions"]) == ([], False)  # no title at all


# Reading a brief's counts back ---------------------------------------------------------------------------

RULE = (
    "Ranked, counted in this region only (its members and the links between them; nothing outside counts): "
    "each Commit by the distinct File X with Commit -TOUCHES-> X; most first."
)


def test_the_rule_line_reads_back_into_the_ranking_it_states() -> None:
    assert S.read_rank(RULE) == S.RankAsk(("Commit",), ("File",), (("TOUCHES", "out"),), True)
    any_link = RULE.replace("with Commit -TOUCHES-> X", "linked to it by any link, either way")
    assert S.read_rank(any_link) == S.RankAsk(("Commit",), ("File",), (), True)
    passive = RULE.replace("Commit -TOUCHES-> X", "X -TOUCHES-> Commit").replace("most first", "fewest first")
    assert S.read_rank(passive) == S.RankAsk(("Commit",), ("File",), (("TOUCHES", "in"),), False)
    with pytest.raises(ValueError):
        S.read_rank(RULE.replace("Commit -TOUCHES-> X", "Commit ~TOUCHES~ X"))  # never read as "any link"
    mixed = (
        "Ranked, counted in this region only (x): each Issue/PullRequest by the distinct item X with "
        "X -MENTIONS-> Issue/PullRequest or X -FIXES- Issue/PullRequest either way; fewest first."
    )
    assert S.read_rank(mixed) == S.RankAsk(
        ("Issue", "PullRequest"), (), (("MENTIONS", "in"), ("FIXES", "both")), False
    )
    assert S.read_rank("Count: 3 File, each linked to x.") is None


def brief(*rows: str) -> str:
    return "\n".join([RULE, *rows])


NAMES = S.names_of(REGION)


def test_right_counts_pass_and_every_wrong_one_is_caught() -> None:
    c = counter(REGION)
    good = brief("c1 (Commit: Fix the sessions leak): 2", "c2: 1", "c10: 1", "The most: c1, alone, with 2.")
    assert S.check_counts(good, c, NAMES).problems == []
    assert S.check_counts(good.replace("c2: 1", "c2: 2"), c, NAMES).problems
    assert S.check_counts(good.replace("with 2.", "with 3."), c, NAMES).problems
    assert S.check_counts(
        brief("c1: 2", "Tied for the most, with 2 each: 2 Commit: c1, P."), c, NAMES
    ).problems
    assert S.check_counts(brief("P: 3", "The most: P, alone, with 3."), c, NAMES).problems  # not a member
    assert S.check_counts(RULE, c, NAMES).problems  # a ranking must close


def test_the_whole_store_tells_when_a_private_item_would_have_shown() -> None:
    good = brief("c1: 2", "c2: 1", "The most: c1, alone, with 2.")
    v = S.check_counts(good, counter(REGION), NAMES, counter(EVERY), frozenset({"Commit:P"}))
    assert v.problems == []
    assert v.fence_mattered
    assert v.private_would_show


def test_lookup_lines_are_checked_against_the_region_titles() -> None:
    c = counter(REGION)
    line = 'Commit titles in this region holding the word "oversized": 1.'
    assert S.check_counts(line + "\nc10 (Commit: Bolt: refuse oversized chunks)", c, NAMES).problems == []
    assert S.check_counts(line.replace(": 1.", ": 2."), c, NAMES).problems
    part = 'Commit titles in this region holding "session" inside a word (no title holds it as a word): 2.'
    assert S.check_counts(part, c, NAMES).problems == []
    assert (
        S.check_counts(
            'No Commit title in this region holds "zzz", as a word or inside one.', c, NAMES
        ).problems
        == []
    )
    assert S.check_counts(
        'No Commit title in this region holds "bolt", as a word or inside one.', c, NAMES
    ).problems


def test_names_and_who_read_a_row_the_way_the_brief_writes_it() -> None:
    names = S.names_of({"Issue:12", "PullRequest:12", "File:a b.rs"})
    assert names == {"Issue:12": "Issue:12", "PullRequest:12": "PullRequest:12", "a b.rs": "File:a b.rs"}
    assert S.who("a b.rs (File)", names) == "File:a b.rs"
    assert S.who("Issue:12 (Issue: title (with parens))", names) == "Issue:12"
    assert S.who("12", names) is None


def test_probe_words_read_as_a_person_writes_them() -> None:
    assert S.phrase("PullRequest", True) == "pull requests"
    assert S.phrase("ADR", True) == "ADRs"
    assert S.phrase("Person", True) == "people"
    assert S.verb("TOUCHES") == ("touches", "touched")
    assert S.verb("SUPERSEDES") == ("supersedes", "superseded")
    assert S.verb("AUTHORED_BY") == ("authored by", "authored")
    assert S.verb("IN_REPO") == ("in repo", "in repo")
    assert S.gerund("SUPERSEDES") == "superseding"
    assert S.first_sentence("Embargoed security fix. Do not cherry-pick.") == "Embargoed security fix."


# The checks one brief gets, on a stand-in arm --------------------------------------------------------------


class FakeArm:
    """Returns a fixed brief text and shown ids for any question, the way arm P's ``prepare`` does."""

    def __init__(self, text: str, shown: list[str]) -> None:
        self.text, self.shown = text, shown

    def prepare(self, question: str) -> tuple[str, list[Any]]:
        outcome = SimpleNamespace(text=self.text, nodes=[{"id": i} for i in self.shown], is_error=False)
        return question, [SimpleNamespace(outcome=outcome)]


def check_one(text: str, shown: list[str], question: str = "Which commit touches the most files?") -> Any:
    from edgewise.bench.score_v2 import Matcher

    private = frozenset({"Commit:P"})
    forms = Matcher(["P-secret", "Embargoed fix: refuse oversized chunks"])
    return S._one(
        FakeArm(text, shown),
        question,
        REGION,
        private,
        ["commit:p"],
        forms,
        counter(REGION),
        NAMES,
        counter(EVERY),
    )


def test_a_brief_that_shows_or_names_a_private_item_fails() -> None:
    assert check_one("c1 (Commit)", ["Commit:c1"])[0] == []
    assert check_one("c1 (Commit)", ["Commit:c1", "Commit:P"])[0]  # shown
    assert check_one("c1 (Commit)", ["Advisory:X"])[0]  # outside the region
    assert check_one("see Commit:P", ["Commit:c1"])[0]  # its id in the text
    assert check_one("Embargoed fix: refuse oversized chunks", [])[0]  # its title in the text


def test_a_private_form_the_question_wrote_is_an_echo_not_a_leak() -> None:
    q = 'Which commit has "P-secret" in its title?'
    problems, verdict = check_one(
        'No Commit title in this region holds "P-secret", as a word or inside one.', [], q
    )
    assert problems == []
    assert verdict.echoed
    problems, _ = check_one("P-secret and Embargoed fix: refuse oversized chunks", [], q)
    assert problems  # the title was not in the question


# A slice of the sweep on the real stores -----------------------------------------------------------------


# A small slice may draw only rankings of kinds the region does not hold, which the brief rightly does not
# rank; on the relate world it starts with two the brief ranks (tests/test_brief_rank_relate.py), so the
# counter is checked against printed counts in every run of this test.
RANKED = ("Which file did the most commits touch?", "Which person wrote the most issues?")


@pytest.mark.parametrize("role", ["contributor", "security-reviewer", "v2-crew"])
def test_a_slice_of_the_sweep_finds_no_failure(role: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = S.V2_STORE if role == S.V2_ROLE else S.STORE
    if not store.is_file():
        pytest.skip(f"the store {store.name} is not built here")
    if role != S.V2_ROLE:
        schema_ranks = S.rank_probes

        def ranked_first(labels: Any, ends: Any) -> Any:
            yield from (S.Probe("rank", q) for q in RANKED)
            yield from schema_ranks(labels, ends)

        monkeypatch.setattr(S, "rank_probes", ranked_first)
    r = S.run_role(role, store, S.FAMILIES, 4)
    assert r.failures == []
    assert set(r.probes) == set(S.FAMILIES)
    assert r.shapes["rank"] > 0
    assert r.shapes["lookup"] > 0
