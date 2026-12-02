"""The scripted agent's side of the Edgewise tools, for the bench tests: a hand walk as tool calls, and
what a model would read back from the rendered text of each result."""

from __future__ import annotations

import re
from collections.abc import Sequence

from edgewise.bench.providers import ToolCall, ToolResult
from edgewise.demo.questions import Step

_SESSION = re.compile(r"session ([0-9a-f]+)\b")
_ID = re.compile(r"[A-Z][A-Za-z]*:\S+")

History = Sequence[tuple[ToolCall, ToolResult]]


def session_of(history: History) -> str | None:
    """The session the first successful result names, which a model copies back as asked."""
    for _, result in history:
        found = _SESSION.match(result.text)
        if found and not result.is_error:
            return found.group(1)
    return None


def node_ids(text: str) -> list[str]:
    """The ids of the node lines of a rendered result, in the order it shows them."""
    ids: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(("-", "<-")):
            line = line.partition(" ")[2]
        first = line.partition(" | ")[0]
        if _ID.fullmatch(first):
            ids.append(first)
    return ids


def labels_in(text: str) -> set[str]:
    return {i.split(":", 1)[0] for i in node_ids(text)}


def seen(history: History) -> set[str]:
    return {i for _, r in history if not r.is_error for i in node_ids(r.text)}


def step_call(call_id: str, step: Step, history: History) -> ToolCall:
    """One step of a question's hand walk: a find, or a walk without a goal."""
    args: dict[str, object]
    if step.find is not None:
        name, args = "find", {"text": step.find}
    else:
        name, args = "walk", {"node": step.neighbors}
        if step.types:
            args["types"] = list(step.types)
    sid = session_of(history)
    if sid is not None:
        args["session"] = sid
    return ToolCall(call_id, name, args)
