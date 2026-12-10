"""Hand paraphrases of old relate-world questions that name no item, ask for a kind of several words or ask
for several kinds: each paraphrase says the same thing in other words, and its brief must still carry the
old question's gold answer, and show no private item.

The gold comes from the question file itself (``facts`` and ``needs`` of the old question), never from
this file. Briefs are arm P's, on a copy of the store (``tests/relate_briefs.py``); the tests skip where the
store is not built.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path

import pytest

from tests.relate_briefs import brief, need_store, private_ids

ROOT = Path(__file__).resolve().parents[1]
FILES = (ROOT / "bench/relate-repo/questions-test.toml", ROOT / "bench/relate-repo/questions-dev.toml")

# The old question, then three paraphrases of it by hand.
PARAPHRASES: dict[str, tuple[str, str, str]] = {
    # Which pull request is mentioned by the largest number of issues, pull requests and docs?
    "gen-test-15": (
        "Which PR has the most issues, PRs and docs mentioning it?",
        "Of all pull requests, which one do the most issues, pull requests and docs mention?",
        "Which pull request gets mentioned by more issues, pull requests and docs than any other?",
    ),
    # Which doc is referenced by the largest number of ADRs, docs, issues and pull requests?
    "gen-test-21": (
        "Which doc do the most ADRs, docs, issues and pull requests reference?",
        "What is the most referenced doc, counting references from ADRs, docs, issues and pull requests?",
        "Which doc has the highest number of ADRs, docs, issues and pull requests referencing it?",
    ),
    # Which pull request mentions the largest number of other issues and pull requests?
    "gen-test-24": (
        "Which PR mentions the most other issues and PRs?",
        "Which pull request has mentioned the greatest number of issues and pull requests?",
        "Find the pull request that mentions more issues and pull requests than any other.",
    ),
    # Which ADR is referenced by the largest number of ADRs, docs, issues and pull requests?
    "gen-test-27": (
        "Which ADR is cited by the most ADRs, docs, issues and pull requests via references?",
        "Which is the most referenced ADR, counting ADRs, docs, issues and pull requests that reference it?",
        "Which ADR do the largest number of ADRs, docs, issues and pull requests reference?",
    ),
    # Which label is on the most issues and pull requests?
    "gen-test-29": (
        "Which label is attached to the most issues and pull requests?",
        "Which label has been applied to the largest number of issues and PRs?",
        "What label labels the most issues and pull requests?",
    ),
    # Only one ADR title contains "observability". Which ADR is it?
    "gen-test-38": (
        'Which single ADR has "observability" in its title?',
        'Name the ADR whose title includes the word "observability".',
        'Find the ADR titled with the word "observability".',
    ),
    # Which issue has the word "sessions" in its title?
    "gen-test-40": (
        'Which issue\'s title mentions "sessions"?',
        'Find the issue with "sessions" in the title.',
        'What issue is titled with the word "sessions"?',
    ),
    # Which pull request has the word "remainder" in its title?
    "gen-test-42": (
        'Which PR\'s title has the word "remainder"?',
        'Find the pull request whose title contains "remainder".',
        'Which pull request is called something with "remainder"?',
    ),
    # Which person is the author of the most issues?
    "gen-test-48": (
        "Who authored the most issues?",
        "Which person wrote the most issues?",
        "Which person has authored the largest number of issues?",
    ),
    # Which ADR supersedes the most other ADRs?
    "gen-test-49": (
        "Which ADR has superseded the most other ADRs?",
        "Which ADR replaces the most other ADRs by superseding them?",
        "Which ADR supersedes more ADRs than any other ADR?",
    ),
    # Which file has been changed by the most commits?
    "gen-dev-14": (
        "Which file did the most commits touch?",
        "Which file has been touched by the largest number of commits?",
        "Which file has the most commits touching it?",
    ),
    # Which pull requests fix issue #862?
    "gen-test-09": (
        "Which PRs fix issue #862?",
        "Which pull-requests fixed issue #862?",
        "What pull request fixes issue #862?",
    ),
    # What links to issue #322: which issues or pull requests fix or mention it?
    "gen-test-45": (
        "Which issues or PRs fix or mention issue #322?",
        "Which issues and pull requests are linked to issue #322 by a fix or a mention?",
        "Name every issue or pull request that fixes or mentions issue #322.",
    ),
}


# A number a ranking writes for how many it asks is a count, never an item's key (review r2, finding 3):
# three paraphrases each, by hand, of one old question, each writing its count as digits.
COUNTS: dict[str, tuple[str, str, str]] = {
    # Which ADR is referenced by the largest number of ADRs, docs, issues and pull requests?
    "gen-test-27": (
        "Which 10 ADRs are referenced by the most ADRs, docs, issues and pull requests?",
        "List the top 10 ADRs by how many ADRs, docs, issues and pull requests reference them.",
        "Which are the 5 most referenced ADRs, counting ADRs, docs, issues and pull requests?",
    ),
    # Which person is the author of the most pull requests?
    "gen-dev-17": (
        "List the top 3 people by the pull requests they authored.",
        "Which 3 people are the authors of the most pull requests?",
        "Name the 10 people who authored the most pull requests.",
    ),
}


@cache
def old_questions() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for path in FILES:
        for q in tomllib.loads(path.read_text(encoding="utf-8"))["question"]:
            out[str(q["id"])] = q
    return out


def gold(qid: str) -> list[str]:
    """The ids of the old question's gold facts: the needs whose key is a fact's form (``#388`` is the
    item ``PullRequest:388``)."""
    q = old_questions()[qid]
    forms = {str(f).removeprefix("#") for fact in q["facts"] for f in fact}  # type: ignore[attr-defined]
    found = [str(n) for n in q["needs"] if str(n).partition(":")[2] in forms]  # type: ignore[attr-defined]
    assert len(found) == len(q["facts"]), (qid, found)  # type: ignore[arg-type]
    return found


@pytest.mark.parametrize(
    ("qid", "question"),
    [(qid, q) for qid, qs in PARAPHRASES.items() for q in qs],
)
def test_a_paraphrase_carries_the_old_answer(qid: str, question: str) -> None:
    need_store()
    text, shown = brief(question)
    for g in gold(qid):
        assert g in shown, f"{question!r} lost {g}:\n{text}"
    assert not shown & private_ids(), text


@pytest.mark.parametrize(
    ("qid", "question"),
    [(qid, q) for qid, qs in COUNTS.items() for q in qs],
)
def test_a_count_in_a_ranking_is_never_read_as_a_key(qid: str, question: str) -> None:
    need_store()
    text, shown = brief(question)
    assert text.startswith("Ranked, counted in this region only"), text
    for g in gold(qid):
        assert g in shown, f"{question!r} lost {g}:\n{text}"
    assert not shown & private_ids(), text


@pytest.mark.parametrize("qid", sorted(PARAPHRASES))
def test_the_old_question_itself_carries_its_answer(qid: str) -> None:
    need_store()
    text, shown = brief(str(old_questions()[qid]["question"]))
    for g in gold(qid):
        assert g in shown, text
    assert not shown & private_ids(), text


def test_a_ranking_says_its_counts_cover_only_the_region() -> None:
    need_store()
    text, _ = brief("Which file has been changed by the most commits?")
    assert text.startswith("Ranked, counted in this region only")
