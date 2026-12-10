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
    return hook_answer(ew, payload)[0]


def hook_answer(
    ew: Edgewise, payload: dict[str, Any], *, names: bool = False
) -> tuple[str | None, dict[str, Any] | None]:
    """``hook_output``, and with ``names`` what a prompt can name in the region (``region_names``), read
    only once a brief has run, so the walker's lifecycle view is the one that brief was served under."""
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None, None
    try:
        result = brief_once(ew, prompt)
    except EdgewiseError:  # a prompt the walker refuses (too long, say) is passed on without a block
        return None, None
    held = region_names(ew) if names else None
    if not names_an_item(result):
        return None, held
    out = {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": block(result.text)}
    }
    return json.dumps(out, ensure_ascii=False), held


def region_names(ew: Edgewise) -> dict[str, Any] | None:
    """What a prompt can name in the walker's region, for the hook's names file (hookfast.py): every key,
    every title or name (aliases and the names of outdated items among them), the words of each pin, and
    until when that holds. None under a lens, where a guessed brief leads with the lens line, so any
    prompt may get a block."""
    from .hookfast import next_change_epoch

    briefer = ew.briefer
    lex, life = briefer.lex, briefer.life
    view = ew.life_view
    if view is not None and view.lens_name is not None:
        return None
    pins = [sorted(stems) for stems, topic, _ in life.pins if not topic.startswith("tag:")] if life else []
    until = None if view is None or ew.clock_pinned else next_change_epoch(view.next_change)
    return {
        "keys": sorted({*lex.keys, *lex.ghost_keys}),
        "titles": sorted({*lex.titles, *lex.alias_titles, *lex.ghost_titles}),
        "pins": pins,
        "valid_until": until,
    }
