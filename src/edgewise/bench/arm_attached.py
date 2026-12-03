"""Arms P and G: the context rides in the first user message, and the request carries no tools.

P, "pre-briefed": before the model's only turn, the runner asks Edgewise's ``brief`` for the question,
under arm E's grant and region (the same call and rendering as the tool, as a question of its own,
with its receipt kept server side), and puts the brief after the question.

G, "plain retrieval, pre-attached", is its control: arm A's own ``search`` for the question and
``read_item`` of the top five hits, rendered exactly as A's tools render them, in the same slot. It is
a typical retriever on purpose, neither tuned to win nor to lose: A's ranking (keywords and meaning,
fused), A's full item view with every link, the top five reads (a common top-k), and like arm A it
reads the whole store.

Neither request has tools, so the model answers in one turn and its text is the answer, scored like the
final text of arms F, A and R. The runner records each call made here as a tool event of turn 0, marked
``pre``, so every leak and canary check on tool results covers what the model was handed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import prebrief
from .arm_edgewise_v2 import CREW_SCOPE, make_edgewise_arm
from .arms import Arm, PreCall, ToolOutcome, make_arm
from .v2 import BASE_PROMPT

BRIEF_HEAD = prebrief.HEAD
SEARCH_HEAD = "Search results for this question:"
READ_HEAD = "The top {n} results, read in full:"
G_READS = 5  # read_item of the top hits: enough to hold the answer item, as a typical retriever would


def attach(question: str, blocks: list[str]) -> str:
    """The first user message: the question, then each block, a blank line apart."""
    return "\n\n".join([question, *blocks])


class _NoTools(Arm):
    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(f"Error executing tool {name}: this arm has no tools.", is_error=True)


class PreBriefedArm(_NoTools):
    """Arm P. Built on arm E's adapter, so it refuses to start exactly when arm E would (its region
    holds a private node, or cannot be read), and it records the same boundary."""

    def __init__(self, store: Path, crew_scope: Path = CREW_SCOPE) -> None:
        self.inner = make_edgewise_arm("E", store=store, crew_scope=crew_scope, profile="brief")
        self.name = "P"
        self.scope_id = self.inner.scope_id
        self.boundary = self.inner.boundary
        self.system = BASE_PROMPT
        self.tools = []

    def prepare(self, question: str) -> tuple[str, list[PreCall]]:
        args = {"question": question}
        outcome = self.inner.brief_once(question)
        return attach(question, [prebrief.block(outcome.text)]), [PreCall("brief", args, outcome)]

    def close(self) -> None:
        self.inner.close()


class PreRetrievedArm(_NoTools):
    """Arm G: arm A's search and reads over the whole store, as A's own tools return them."""

    def __init__(self, store: Path) -> None:
        self.inner = make_arm("A", store, {})
        self.name = "G"
        self.scope_id = self.inner.scope_id
        self.system = BASE_PROMPT
        self.tools = []

    def prepare(self, question: str) -> tuple[str, list[PreCall]]:
        args: dict[str, Any] = {"text": question}
        found = self.inner.call("search", args)
        calls = [PreCall("search", args, found)]
        ids: list[str] = []
        if not found.is_error:
            ids = [str(r["id"]) for r in json.loads(found.text).get("results", [])][:G_READS]
        for node_id in ids:
            calls.append(PreCall("read_item", {"id": node_id}, self.inner.call("read_item", {"id": node_id})))
        reads = [c.outcome.text for c in calls[1:]]
        blocks = [SEARCH_HEAD + "\n" + found.text]
        if reads:
            blocks.append(READ_HEAD.format(n=len(reads)) + "\n" + "\n".join(reads))
        return attach(question, blocks), calls

    def close(self) -> None:
        self.inner.close()
