"""A brief made before the model's turn: the evidence rides in with the prompt, and no tool is called.

Bench arm P and the Claude Code hook (``edgewise brief-hook``) both use it. Each prompt is a question of
its own under the grant, so it gets the whole budget and leaves its own receipt, exactly as a ``brief``
tool call would. The grant must allow ``brief`` (``edgewise grant issue --brief``).
"""

from __future__ import annotations

import json
from typing import Any

from .brief import GUESSED_LINE, NOTHING_LINE
from .results import BriefResult
from .walker import Edgewise, EdgewiseError

HEAD = "Evidence from the team's graph for this question (A -TYPE-> B: A links to B):"
CLIENT = "edgewise pre-brief"


def brief_once(ew: Edgewise, question: str, *, client: str = CLIENT) -> BriefResult:
    """``brief`` for ``question`` as a new question of ``client``'s."""
    return ew.brief(question, session=ew.start(client=client), client=client)


def block(text: str) -> str:
    """The brief as it is attached after the prompt."""
    return HEAD + "\n" + text


def names_an_item(result: BriefResult) -> bool:
    """Whether the prompt named an item of the region. A prompt that names none (most coding prompts)
    gets no block from the hook: a closest guess on every prompt would be noise."""
    first = result.text.split("\n", 1)[0]
    return bool(result.nodes) and first not in (GUESSED_LINE, NOTHING_LINE)


def hook_output(ew: Edgewise, payload: dict[str, Any]) -> str | None:
    """The reply of a Claude Code ``UserPromptSubmit`` hook to ``payload`` (the event's JSON), or None
    to add nothing. The prompt is never stored; its receipt names the question, as a tool call's would."""
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        result = brief_once(ew, prompt)
    except EdgewiseError:  # a prompt the walker refuses (too long, say) is passed on without a block
        return None
    if not names_an_item(result):
        return None
    out = {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": block(result.text)}
    }
    return json.dumps(out, ensure_ascii=False)
