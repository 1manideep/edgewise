"""Front matter: a strict reader for the small subset of YAML that notes use (spec section 5).

A note may open with a block between two ``---`` lines::

    ---
    status: outdated
    replaced_by: "[[Export runbook v3]]"
    expires: 2026-12-31
    tags: [area/export, q4]
    aliases:
      - CSV export
      - the exporter
    ---

What it reads, and nothing else:

* ``key: value``, where the key is plain text (or quoted) and starts in the first column;
* a value that is a bare word or phrase, a ``"double"`` or ``'single'`` quoted string, ``[a, b]`` (one
  line, no nesting), or nothing, followed by ``- item`` lines for a list;
* typed bare values: ``true`` and ``false`` (a boolean), ``null`` or ``~`` (none), whole numbers, a
  calendar date ``2026-11-03`` and a UTC instant ``2026-11-03T09:12:44Z``; every other bare value is a
  string, so ``1.10`` stays ``"1.10"``;
* ``[[Note]]`` written without quotes, which YAML itself would read as a list inside a list, is read as
  the text ``[[Note]]``, because every Obsidian user writes it that way once;
* ``#`` comments on their own line and after a value (a space before the ``#``).

Everything else is refused with an error that names the line: anchors and aliases (``&x``, ``*x``), tags
(``!!x``), block scalars (``|``, ``>``), flow maps (``{...}``), nested keys, a value that runs over more
than one line, a second ``key:`` inside one value (quote it), a duplicate key, a tab used to indent, a
control character, a block larger than ``MAX_BLOCK`` bytes and the other limits below. Nothing is ever
executed, expanded or fetched: the reader holds no tag handlers, no merge keys and no references, so a
hostile note cannot make it do work that grows faster than the note itself (every limit is checked
while reading, and every pass over the text is a single linear scan).

A note whose front matter does not parse is imported as if it had none (the importer keeps the whole
text as the body, as it always did) and the error is reported. One thing is still read from such a note:
``private_hint`` says whether a ``private:`` line is in its block, because a note that asked to be
private and could not be read must never become visible by that mistake.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final

# Limits. A real note's front matter is a few hundred bytes; these keep a hostile one cheap.
MAX_BLOCK: Final = 64 * 1024  # bytes (characters, for text that is not ASCII) between the two --- lines
MAX_LINE: Final = 8192
MAX_KEYS: Final = 256
MAX_KEY: Final = 128
MAX_ITEMS: Final = 1024  # items in one list
MAX_SCALAR: Final = 8192  # characters in one value or list item

Scalar = str | bool | int | date | datetime | None
Value = Scalar | tuple[Scalar, ...]

_TRUE: Final = frozenset({"true", "True", "TRUE"})
_FALSE: Final = frozenset({"false", "False", "FALSE"})
_NULL: Final = frozenset({"~", "null", "Null", "NULL"})
_INT = re.compile(r"-?(?:0|[1-9][0-9]{0,17})")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_INSTANT = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.[0-9]{1,9})?(Z|[+-][0-9]{2}:[0-9]{2})?"
)
_WIKI = re.compile(r"\[\[[^\[\]\n]*\]\]")
_COMMENT = re.compile(r"[ \t]#")
_PRIVATE_LINE = re.compile(r"private[ \t]*:[ \t]*(.*)", re.IGNORECASE)
_BAD_START: Final = {
    "&": "anchors (&name) are not supported",
    "*": "aliases (*name) are not supported",
    "!": "tags (!tag) are not supported",
    "|": "block scalars (|) are not supported; write the value on one line",
    ">": "block scalars (>) are not supported; write the value on one line",
    "{": "maps ({...}) are not supported",
    "%": "a value cannot start with %; put it in quotes",
    "@": "a value cannot start with @; put it in quotes",
    "`": "a value cannot start with a backtick; put it in quotes",
}
_KEY_BAD_START: Final = "-?[]{}&*!|>%@`#'\""
_ESCAPES: Final = {
    "\\": "\\",
    '"': '"',
    "/": "/",
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
}


class FrontMatterError(ValueError):
    """A front matter block that does not parse. ``line`` is the line in the note (the first line is 1)."""

    def __init__(self, message: str, *, line: int = 1, path: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.path = path

    def at(self, path: str) -> FrontMatterError:
        """The same error with the note's path filled in."""
        return FrontMatterError(self.message, line=self.line, path=path)

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.path else f"line {self.line}"
        return f"{where}: {self.message}"


@dataclass(frozen=True)
class FrontMatter:
    """A parsed block. ``values`` keeps the order of the note; ``lines`` is the line each key starts on;
    ``body_offset`` is where the text after the closing ``---`` line begins."""

    values: Mapping[str, Value]
    lines: Mapping[str, int]
    body_offset: int

    def get(self, key: str) -> Value:
        return self.values.get(key)

    def __contains__(self, key: object) -> bool:
        return key in self.values


# Reading a block -----------------------------------------------------------------------------------------


def _delimiter(line: str) -> bool:
    return line.rstrip(" \t\r") in ("---", "...")


def _lines_of(text: str) -> tuple[list[str], int] | None:
    """The lines between the two delimiters and the offset after the closing one; None when ``text`` does
    not open a block. Raises ``FrontMatterError`` for a block that never closes or is too large. Scans
    forward once and stops at the limit, so a huge file costs no more than a small one."""
    start = 1 if text.startswith("\ufeff") else 0
    if not text.startswith("---", start):
        return None
    first_end = text.find("\n", start)
    if first_end < 0 or text[start:first_end].rstrip(" \t\r") != "---":
        return None
    lines: list[str] = []
    pos = first_end + 1
    size = 0
    while pos <= len(text):
        end = text.find("\n", pos)
        stop = len(text) if end < 0 else end
        line = text[pos:stop]
        if _delimiter(line):
            return lines, (len(text) if end < 0 else end + 1)
        size += len(line) + 1
        if size > MAX_BLOCK:
            raise FrontMatterError(
                f"the front matter is larger than {MAX_BLOCK:,} characters or never closes", line=1
            )
        if end < 0:
            break
        lines.append(line)
        pos = end + 1
    raise FrontMatterError("the front matter opened on line 1 never closes with ---", line=1)


def has_front_matter(text: str) -> bool:
    """True when ``text`` opens with a front matter delimiter (whether or not the block parses)."""
    start = 1 if text.startswith("\ufeff") else 0
    if not text.startswith("---", start):
        return False
    first_end = text.find("\n", start)
    return first_end >= 0 and text[start:first_end].rstrip(" \t\r") == "---"


def parse(text: str, path: str = "") -> FrontMatter | None:
    """The front matter of a note: None when the note has none; a ``FrontMatter`` (empty for ``---`` over
    ``---``) when it does; ``FrontMatterError`` (with ``path`` and the line) when it opens a block that
    does not parse."""
    try:
        found = _lines_of(text)
        if found is None:
            return None
        lines, body = found
        values, where = _parse_block(lines)
    except FrontMatterError as e:
        raise e.at(path) if path else e from None
    return FrontMatter(values=values, lines=where, body_offset=body)


def _parse_block(block: list[str]) -> tuple[dict[str, Value], dict[str, int]]:
    values: dict[str, Value] = {}
    where: dict[str, int] = {}
    pending: tuple[str, int, list[Scalar]] | None = None

    def finish() -> None:
        nonlocal pending
        if pending is not None:
            key, line, items = pending
            values[key] = tuple(items) if items else None
            where[key] = line
            pending = None

    for index, raw in enumerate(block):
        number = index + 2  # the opening --- is line 1
        line = raw.rstrip("\r")
        if len(line) > MAX_LINE:
            raise FrontMatterError(f"a line is longer than {MAX_LINE:,} characters", line=number)
        _check_text(line, number, allow_tab=True)
        body = line.lstrip(" ")
        if not body.strip():
            continue
        if body.startswith("\t"):
            raise FrontMatterError("a tab cannot indent a line; use spaces", line=number)
        if body.startswith("#"):
            continue
        indent = len(line) - len(body)
        if body == "-" or body.startswith("- "):
            if pending is None:
                raise FrontMatterError("a list item (- ...) needs a key with no value above it", line=number)
            if len(pending[2]) >= MAX_ITEMS:
                raise FrontMatterError(f"a list holds more than {MAX_ITEMS} items", line=number)
            pending[2].append(_item(body[1:].strip(), number))
            continue
        if indent:
            raise FrontMatterError(
                "an indented line is not supported: keys start in the first column and a value fits one line",
                line=number,
            )
        finish()
        key, rest = _key(body, number)
        if key in values:
            raise FrontMatterError(f"duplicate key {key!r} (first on line {where[key]})", line=number)
        if len(values) >= MAX_KEYS:
            raise FrontMatterError(f"more than {MAX_KEYS} keys", line=number)
        value, empty = _value(rest, number)
        if empty:
            pending = (key, number, [])
            where[key] = number
            values[key] = None  # reserves the key: a later duplicate is caught above
        else:
            values[key] = value
            where[key] = number
    finish()
    return values, where


def _check_text(text: str, line: int, *, allow_tab: bool = False) -> None:
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cs", "Zl", "Zp") and not (allow_tab and ch == "\t"):
            raise FrontMatterError(
                f"a control or line-break character (U+{ord(ch):04X}) is not allowed", line=line
            )


def _key(body: str, line: int) -> tuple[str, str]:
    """The key of a ``key: value`` line and the text after its colon."""
    if body[0] in "\"'":
        key, after = _quoted(body, line)
        rest = after.lstrip(" \t")
        if not rest.startswith(":") or (len(rest) > 1 and rest[1] not in " \t"):
            raise FrontMatterError("expected a colon after the quoted key", line=line)
        rest = rest[1:]
    else:
        match = re.search(r":(?:[ \t]|$)", body)
        if match is None:
            raise FrontMatterError("expected key: value (a line with no colon)", line=line)
        key = body[: match.start()].strip()
        rest = body[match.end() :]
        if key and key[0] in _KEY_BAD_START:
            raise FrontMatterError(f"a key cannot start with {key[0]!r}; put it in quotes", line=line)
    if not key:
        raise FrontMatterError("a key is empty", line=line)
    if len(key) > MAX_KEY:
        raise FrontMatterError(f"a key is longer than {MAX_KEY} characters", line=line)
    return key, rest


def _value(text: str, line: int) -> tuple[Value, bool]:
    """The value after a key's colon, and whether it is empty (a list may follow on later lines)."""
    text = text.strip()
    if not text or text.startswith("#"):
        return None, True
    if text[0] == "[":
        wiki = _WIKI.match(text)
        if wiki is not None and _only_comment(text[wiki.end() :]):
            return _checked(wiki.group(0), line), False
        items, rest = _flow_list(text, line)
        if not _only_comment(rest):
            raise FrontMatterError("unexpected text after the closing ]", line=line)
        return tuple(items), False
    if text[0] in "\"'":
        value, rest = _quoted(text, line)
        if not _only_comment(rest):
            raise FrontMatterError("unexpected text after the closing quote", line=line)
        return _checked(value, line), False
    return _bare(_cut_comment(text), line), False


def _item(text: str, line: int) -> Scalar:
    """One ``- item`` of a block list."""
    if not text or text.startswith("#"):
        return None
    if text[0] == "[":
        wiki = _WIKI.match(text)
        if wiki is not None and _only_comment(text[wiki.end() :]):
            return _checked(wiki.group(0), line)
        raise FrontMatterError("a list inside a list is not supported", line=line)
    if text[0] in "\"'":
        value, rest = _quoted(text, line)
        if not _only_comment(rest):
            raise FrontMatterError("unexpected text after the closing quote", line=line)
        return _checked(value, line)
    if text[0] == "-" and text[1:2] in ("", " "):
        raise FrontMatterError("a list inside a list is not supported", line=line)
    return _bare(_cut_comment(text), line)


def _only_comment(rest: str) -> bool:
    """True when what follows a value is nothing or a comment (a # after white space)."""
    stripped = rest.strip()
    return not stripped or (stripped.startswith("#") and rest[:1] in " \t")


def _cut_comment(text: str) -> str:
    match = _COMMENT.search(text)
    return (text[: match.start()] if match else text).strip()


def _checked(value: str, line: int) -> str:
    if len(value) > MAX_SCALAR:
        raise FrontMatterError(f"a value is longer than {MAX_SCALAR:,} characters", line=line)
    return value


def _quoted(text: str, line: int) -> tuple[str, str]:
    """A quoted string at the start of ``text``: its value and what follows the closing quote."""
    quote = text[0]
    out: list[str] = []
    i = 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return _checked("".join(out), line), text[i + 1 :]
        if ch == "\\" and quote == '"':
            i += 1
            if i >= n:
                break
            code = text[i]
            if code in _ESCAPES:
                out.append(_ESCAPES[code])
                i += 1
            elif code in "xuU":
                width = {"x": 2, "u": 4, "U": 8}[code]
                digits = text[i + 1 : i + 1 + width]
                if len(digits) != width or not re.fullmatch(r"[0-9A-Fa-f]+", digits):
                    raise FrontMatterError(f"\\{code} needs {width} hex digits", line=line)
                point = int(digits, 16)
                if point > 0x10FFFF:
                    raise FrontMatterError(f"\\{code}{digits} is not a character", line=line)
                decoded = chr(point)
                if unicodedata.category(decoded) in ("Cs", "Cc", "Zl", "Zp") and decoded not in "\t":
                    raise FrontMatterError(
                        f"\\{code}{digits} is a control, surrogate or line-break character", line=line
                    )
                out.append(decoded)
                i += 1 + width
            else:
                raise FrontMatterError(f"unknown escape \\{code}", line=line)
            continue
        out.append(ch)
        i += 1
        if len(out) > MAX_SCALAR:
            raise FrontMatterError(f"a value is longer than {MAX_SCALAR:,} characters", line=line)
    raise FrontMatterError("a quoted value is never closed (values fit on one line)", line=line)


def _flow_list(text: str, line: int) -> tuple[list[Scalar], str]:
    """``[a, "b", [[Note]]]`` at the start of ``text``: the items and what follows the closing bracket."""
    items: list[Scalar] = []
    i = 1
    n = len(text)
    while True:
        while i < n and text[i] in " \t":
            i += 1
        if i >= n:
            raise FrontMatterError("a [list] is never closed on its line", line=line)
        if text[i] == "]":
            return items, text[i + 1 :]
        if len(items) >= MAX_ITEMS:
            raise FrontMatterError(f"a list holds more than {MAX_ITEMS} items", line=line)
        ch = text[i]
        if ch in "\"'":
            value, rest = _quoted(text[i:], line)
            items.append(_checked(value, line))
            i = n - len(rest)
        elif ch == "[":
            wiki = _WIKI.match(text, i)
            if wiki is None:
                raise FrontMatterError("a list inside a list is not supported", line=line)
            items.append(_checked(wiki.group(0), line))
            i = wiki.end()
        elif ch == "{":
            raise FrontMatterError("maps ({...}) are not supported", line=line)
        elif ch in "&*!|>":
            raise FrontMatterError(_BAD_START[ch], line=line)
        else:
            j = i
            while j < n and text[j] not in ",]":
                if text[j] in "[{":
                    raise FrontMatterError("a list item holds a bracket; put it in quotes", line=line)
                j += 1
            if j >= n:
                raise FrontMatterError("a [list] is never closed on its line", line=line)
            word = text[i:j].strip()
            if re.search(r":(?:[ \t]|$)", word):
                raise FrontMatterError("a list item holds 'key: value'; put it in quotes", line=line)
            items.append(_bare(word, line))
            i = j
        while i < n and text[i] in " \t":
            i += 1
        if i >= n:
            raise FrontMatterError("a [list] is never closed on its line", line=line)
        if text[i] == ",":
            i += 1
        elif text[i] != "]":
            raise FrontMatterError("expected , or ] after a list item", line=line)


def _bare(text: str, line: int) -> Scalar:
    """A bare value, typed. An empty one is None."""
    if not text:
        return None
    if text[0] in _BAD_START:
        raise FrontMatterError(_BAD_START[text[0]], line=line)
    if text[0] == "[":
        raise FrontMatterError("unexpected [ in a value; put it in quotes", line=line)
    if text[0] in "\"'":
        raise FrontMatterError("unexpected quote in a value", line=line)
    if re.search(r":(?:[ \t]|$)", text):
        raise FrontMatterError(
            "a value holds 'key: value' (nested keys are not supported); put it in quotes", line=line
        )
    if text in _NULL:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    if _INT.fullmatch(text):
        return int(text)
    if _DATE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return _checked(text, line)
    m = _INSTANT.fullmatch(text)
    if m:
        zone = m.group(5) or "Z"
        stamp = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}{'+00:00' if zone == 'Z' else zone}"
        try:
            return datetime.fromisoformat(stamp).astimezone(UTC)
        except ValueError:
            return _checked(text, line)
    return _checked(text, line)


# Reading values ------------------------------------------------------------------------------------------


def as_text(value: Scalar) -> str | None:
    """A scalar as the text it was written as: booleans ``true`` or ``false``, whole numbers as digits, a
    date as ``2026-11-03``, an instant as ``2026-11-03T09:12:44Z``, None as None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def texts(value: Value) -> list[str | None]:
    """A value as a list of texts: a list as its items, a lone scalar as one item, none as nothing."""
    if value is None:
        return []
    if isinstance(value, tuple):
        return [as_text(v) for v in value]
    return [as_text(value)]


# The fail-closed read of ``private`` ---------------------------------------------------------------------

_FALSY: Final = frozenset({"", "false", "no", "off", "null", "~", "0", "n"})


def private_value(value: Value) -> bool:
    """Whether a parsed ``private`` value asks for a fence. Only a plain no (false, no, off, none, 0, empty)
    leaves the note public: anything else, including a word nobody expected, fences it. A fence only
    narrows what agents may see, so a doubt resolves to private."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, tuple):
        return any(private_value(v) for v in value)
    if isinstance(value, int):
        return value != 0
    text = as_text(value) or ""
    return text.strip().casefold() not in _FALSY


def private_hint(text: str) -> bool:
    """Whether a note's block holds a ``private:`` line that asks for a fence, read by a scan that needs no
    valid front matter. Used only when the block did not parse. It looks at the lines up to the closing
    ``---`` (or the first 200 lines if there is none)."""
    start = 1 if text.startswith("\ufeff") else 0
    if not text.startswith("---", start):
        return False
    for seen, raw in enumerate(text[start : start + MAX_BLOCK].split("\n")[1:]):
        if _delimiter(raw) or seen >= 200:
            break
        m = _PRIVATE_LINE.fullmatch(raw.rstrip("\r").rstrip())
        if m:
            word = _cut_comment(m.group(1)).strip("\"' \t").casefold()
            if word not in _FALSY:
                return True
    return False


__all__ = [
    "MAX_BLOCK",
    "MAX_ITEMS",
    "MAX_KEY",
    "MAX_KEYS",
    "MAX_LINE",
    "MAX_SCALAR",
    "FrontMatter",
    "FrontMatterError",
    "Scalar",
    "Value",
    "as_text",
    "has_front_matter",
    "parse",
    "private_hint",
    "private_value",
    "texts",
]
