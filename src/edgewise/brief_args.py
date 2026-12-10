"""The ``brief`` tool's arguments, read the way a person would read them, so a guess never dead-ends a call.

A model that calls ``brief`` guesses its optional arguments from their names alone. It writes ``types`` as
a label ("adr", "PullRequest"), as a link type in another case ("supersedes") or as words ("fixed by"), or
it gives a key as a number. The walker used to refuse the whole call over one such guess, and the model was
left with nothing. Here every argument is read for what it can mean, in two steps:

``read`` (the walker, before the brief) takes each argument's shape:

- **types**: a name the caller's scope allows is taken as it is, as it always was. Any other string is a
  guess, resolved by the engine (below); anything that is not a string is left out. A string is a list of
  one.
- **keys** are item keys. A string is a list of one; a whole number is the key written as digits.
- **history** is true or false; "true" and "false" written as text are read as such.
- **question** is the question in words. A list of strings is one question; with no question at all, the
  usable keys stand in for it. With neither there is nothing to brief, and the refusal (``NO_QUESTION``)
  says what to pass.

``resolve`` (the engine, ``Briefer.brief``) reads each guess against the names of the caller's own region:
the link types of its links and the labels of its members (``Briefer.region_names``). A guess in another
case or written as words names the types whose name has the stem of one of its words, as
``walker.named_types`` reads a question ("fixed by" is ``FIXES``). A guess that names no link type but is a
label's name ("adr", "pull_request") is the asked kind, the way the question's own words are
(``brief_kinds``). A guess that names neither is left out. A type or label that only items outside the
region carry is not a name of the region, so a guess at it reads exactly as a guess at nothing.

What was left out is told in one line at the end of the brief (``note``), with the names the caller may
pass: the region's link types and labels, and nothing else.

Every argument that was valid before reads exactly as before, and adds no line: a call that succeeded
then gives the same brief now, byte for byte. Only calls that were refused are read differently.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from . import brief_kinds
from .visible import visible

# How a name is cut into words: at case changes, underscores, spaces and any other mark.
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
# What a note shows of one value the caller gave, and how many values it shows of one argument.
ECHO_CHARS = 40
ECHO_VALUES = 4

NO_QUESTION = (
    "brief needs a question: pass question, the question in words. keys (item keys) and types (link types) "
    "are optional."
)


@dataclass(frozen=True)
class Reading:
    """What one ``brief`` call's arguments say: the values the brief uses, and what was left out of it.

    ``types`` are the scope's link types the call named exactly; ``guesses`` the other names it gave as
    types, for ``resolve``; ``kinds`` the labels a guess named, which the planner takes as the asked kind
    when the question names none. ``ignored`` maps an argument's name to the values of it that were left
    out, as the note shows them. ``stand_in`` is set when the keys stand in for a missing question."""

    question: str | None
    keys: tuple[str, ...] = ()
    types: tuple[str, ...] = ()
    guesses: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    history: bool = False
    ignored: dict[str, list[str]] = field(default_factory=dict)
    stand_in: bool = False

    @property
    def told(self) -> bool:
        """Whether the brief needs its note: something was left out, or the keys stand in."""
        return bool(self.ignored) or self.stand_in


def echo(value: object) -> str:
    """``value`` as a note shows it: text in quotes, anything else as JSON, one line, at most
    ``ECHO_CHARS`` characters, with nothing a terminal or a reader would not see."""
    if isinstance(value, str):
        text = " ".join(visible(value).split())
        clipped = text if len(text) <= ECHO_CHARS else text[: ECHO_CHARS - 3] + "..."
        return f'"{clipped}"'
    try:
        text = json.dumps(value, ensure_ascii=False, default=repr)
    except ValueError:  # a value that holds itself
        text = type(value).__name__
    text = " ".join(visible(text).split())
    return text if len(text) <= ECHO_CHARS else text[: ECHO_CHARS - 3] + "..."


def words(name: str) -> str:
    """A name as the words it is written in: "PullRequest", "pull_request" and "pull-request" are all
    "Pull Request" (case is kept; the readers match by stem)."""
    return " ".join(_PARTS.findall(name))


def _listed(raw: object) -> list[object] | None:
    """``raw`` as a list of values: a string is a list of one, a list or tuple is itself, and anything
    else (a number, an object) is None."""
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, Sequence):
        return list(raw)
    return None


def _left_out(ignored: dict[str, list[str]], arg: str, value: object) -> None:
    ignored.setdefault(arg, []).append(echo(value))


def read_types(
    raw: object, allowed: Sequence[str], ignored: dict[str, list[str]]
) -> tuple[list[str], list[str]]:
    """The scope's link types ``raw`` (the call's ``types``) names exactly, and its other names (the
    guesses ``resolve`` reads), each in the order given; a value that is no name is left out."""
    if not raw:
        return [], []
    given = _listed(raw)
    if given is None:
        _left_out(ignored, "types", raw)
        return [], []
    types: list[str] = []
    guesses: list[str] = []
    for name in given:
        if not isinstance(name, str):
            _left_out(ignored, "types", name)
        elif name in allowed:
            types.append(name)
        else:
            guesses.append(name)
    return types, guesses


def read_keys(raw: object, ignored: dict[str, list[str]]) -> list[str]:
    """The item keys ``raw`` (the call's ``keys``) gives, as text, in the order given; a value that is
    no key (an object, a list, a fraction, true or false) is left out."""
    if raw is None:
        return []
    given = [raw] if isinstance(raw, int) and not isinstance(raw, bool) else _listed(raw)
    if given is None:
        _left_out(ignored, "keys", raw)
        return []
    keys: list[str] = []
    for key in given:
        if isinstance(key, str):
            keys.append(key)
        elif isinstance(key, int) and not isinstance(key, bool):
            keys.append(str(key))
        else:
            _left_out(ignored, "keys", key)
    return keys


def read_history(raw: object, ignored: dict[str, list[str]]) -> bool:
    """``raw`` (the call's ``history``) as true or false; anything else is left out (false)."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
        return raw.strip().lower() == "true"
    _left_out(ignored, "history", raw)
    return False


def read_question(raw: object) -> str | None:
    """The question ``raw`` asks, as one text: a list of strings is joined; anything else, and a blank
    text, is no question."""
    if isinstance(raw, str):
        return raw if raw.strip() else None
    if isinstance(raw, Sequence) and raw and all(isinstance(x, str) for x in raw):
        joined = " ".join(str(x).strip() for x in raw)
        return joined if joined.strip() else None
    return None


def read(
    question: object, keys: object, types: object, history: object, *, allowed: Sequence[str]
) -> Reading:
    """The call's arguments by their shape (see the module's docstring); ``allowed`` are the scope's link
    types. ``question`` is None in the result only when there is no question and no key to stand in for
    one: the call can only be refused (``NO_QUESTION``)."""
    ignored: dict[str, list[str]] = {}
    got_keys = read_keys(keys, ignored)
    got_types, guesses = read_types(types, allowed, ignored)
    got_history = read_history(history, ignored)
    asked = read_question(question)
    stand_in = asked is None and bool(got_keys)
    return Reading(
        question=" ".join(got_keys) if stand_in else asked,
        keys=tuple(got_keys),
        types=tuple(got_types),
        guesses=tuple(guesses),
        history=got_history,
        ignored=ignored,
        stand_in=stand_in,
    )


def resolve(reading: Reading, region_types: Sequence[str], region_labels: Sequence[str]) -> Reading:
    """``reading`` with its guesses read against the region's names (see the module's docstring): the
    link types and asked kinds they name join ``types`` and ``kinds``, and what names neither is left
    out. A reading with no guesses is returned as it is."""
    from .walker import named_types

    if not reading.guesses:
        return reading
    types, kinds = list(reading.types), list(reading.kinds)
    ignored = {arg: list(values) for arg, values in reading.ignored.items()}
    for guess in reading.guesses:
        found = named_types(words(guess), region_types)
        if found:
            types += [t for t in found if t not in types]
            continue
        named = _kinds(guess, region_labels) or _kinds(words(guess), region_labels)
        if named:
            kinds += [k for k in named if k not in kinds]
            continue
        _left_out(ignored, "types", guess)
    return replace(reading, types=tuple(types), guesses=(), kinds=tuple(kinds), ignored=ignored)


def _kinds(text: str, labels: Sequence[str]) -> list[str]:
    """The labels ``text`` names, read as a question's words are (``brief_kinds``): "pull_request",
    "PullRequest" and "PRs" all name ``PullRequest``."""
    return [k for p in brief_kinds.phrases(brief_kinds.tokens(text, ()), labels) for k in p.kinds]


def _values(values: Sequence[str]) -> str:
    shown = list(values[:ECHO_VALUES])
    if len(values) > ECHO_VALUES:
        shown.append(f"{len(values) - ECHO_VALUES} more")
    if len(shown) == 1:
        return shown[0]
    return ", ".join(shown[:-1]) + " and " + shown[-1]


def note(reading: Reading, region_types: Sequence[str], region_labels: Sequence[str]) -> str:
    """The one line that says what the brief left out of the call and what to pass instead, or "" when
    nothing was. ``region_types`` and ``region_labels`` are the link types and labels of the caller's
    region: the only names the line ever lists."""
    parts: list[str] = []
    if reading.stand_in:
        parts.append("No question was given, so this brief is for the keys.")
    if bad := reading.ignored.get("types"):
        known = (
            f"Link types: {', '.join(region_types) or 'none'}; kinds: {', '.join(region_labels) or 'none'}."
        )
        parts.append(f"Left out types {_values(bad)}: no such link type or kind here. {known}")
    if bad := reading.ignored.get("keys"):
        parts.append(f"Left out keys {_values(bad)}: give each item key as text.")
    if bad := reading.ignored.get("history"):
        parts.append(f"Left out history {_values(bad)}: it is true or false.")
    return " ".join(parts)


__all__ = ["ECHO_CHARS", "ECHO_VALUES", "NO_QUESTION", "Reading", "echo", "note", "read", "resolve", "words"]
