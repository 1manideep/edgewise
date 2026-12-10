"""Chains on the real relate world: arm P's brief holds the answer when the question's types do not reach
the asked kind in one walk (two, three and four links), and when a same-kind chain is followed to its end
because the question asks for an extreme of it ("the newest", "the most recent").

Hand paraphrases of the bench's questions, three per variant, worded so that they do not depend on how
anchors and the asked kind are read (no quoted "relate", the asked kind named before any other kind).
Each skips when the store is not built (``relate_briefs.need_store``)."""

from __future__ import annotations

import pytest

from edgewise.brief import BUDGET_CHARS
from tests.relate_briefs import brief, private_ids

SHAPE = "relate/relate/src/statement_notifications/shape"
MODULES = (".changes", "relate/relate", "relate/relate-parser")

CASES = [
    # Two links, PullRequest -MERGED_AS-> Commit -TOUCHES-> File, no type or only TOUCHES named.
    ("What files were changed by pull request #848?", (f"{SHAPE}.rs", f"{SHAPE}_tests.rs")),
    ("Which source files does PR #848 touch?", (f"{SHAPE}.rs", f"{SHAPE}_tests.rs")),
    (
        "List the files that pull request #793 modified.",
        (".changes/793-wasm-randomuuid-clock.md", "relate/relate-executor/src/eval/function/entity.rs"),
    ),
    # Three links, Issue <-FIXES- PullRequest -MERGED_AS-> Commit <-INCLUDES- Release, FIXES named.
    ("In which release did the fix for issue #438 first ship?", ("v1.1.0",)),
    ("Which release first included the fix for issue #913?", ("v1.4.0",)),
    ("Which release was the first to ship the fix for issue #576?", ("v1.3.0",)),
    # Four links, ... -TOUCHES-> File -IN_MODULE-> Module.
    ("Which modules contain the files touched by the fix for issue #1064?", MODULES),
    ("Which modules hold the files that the pull request fixing issue #1064 touched?", MODULES),
    ("In which modules are the files that the fix of issue #1064 changed?", MODULES),
    # A same-kind chain to its end, asked as an extreme of it (a ranking along the chain):
    # ADR <-SUPERSEDES- ADR <-SUPERSEDES- ...
    ("What is the newest ADR that supersedes ADR-0016, however many steps away?", ("ADR-0023",)),
    ("Which is the latest ADR to supersede ADR-0226, one replacement after another?", ("ADR-0487",)),
    ("ADR-0232 was superseded. What is the most recent ADR in that line?", ("ADR-0435",)),
]


@pytest.mark.parametrize(("question", "gold"), CASES, ids=[q for q, _ in CASES])
def test_the_brief_holds_the_end_of_the_chain(question: str, gold: tuple[str, ...]) -> None:
    text, shown = brief(question)
    assert [g for g in gold if g not in text] == [], text
    assert not shown & private_ids()
    assert len(text) <= BUDGET_CHARS


def test_the_top_of_a_superseding_chain_is_said_plainly() -> None:
    text, _ = brief("Which is the latest ADR in the chain of SUPERSEDES links from ADR-0232?")
    assert "ADR-0232 <-SUPERSEDES- ADR-0237 (ADR: " in text  # the next link, with its gist
    assert "<-SUPERSEDES- ADR-0435 (ADR: " in text
    assert "Nothing in this region -SUPERSEDES-> ADR-0435: the chain from ADR-0232 ends at ADR-0435." in text


def test_many_ends_through_one_commit_are_told_once_each() -> None:
    text, _ = brief("Which modules contain the files touched by the fix for issue #1064?")
    assert "3 Modules, 4 links away: .changes, relate/relate, relate/relate-parser." in text
    assert text.count("-MERGED_AS->") == 1
