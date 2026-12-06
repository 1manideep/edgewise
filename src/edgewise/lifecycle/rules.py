"""The rules file: one grammar for import, access and lifecycle (spec section 3).

This module is the parser, the typed syntax tree, the canonical printer and the checker, and the
lifecycle evaluator the resolver calls (``evaluate``, at the bottom). Selectors are matched against a
region by ``edgewise.lifecycle.select``; ``sees`` lines become scope files in
``edgewise.lifecycle.compile``.

What it gives you:

* ``parse(text)`` and ``parse_partial(text)``: the grammar of section 3.2, exactly, line by line. A line is
  one statement, a comment, or blank; every node carries its source position (``Span``). ``parse`` raises
  ``RulesError`` when any line is wrong, with every problem listed; ``parse_partial`` keeps the good lines
  and returns the problems beside them (what the UI shows while the owner is typing).
* ``format_program(program)``: the canonical text. One output line per input line, so the line numbers in
  receipts and errors never move; ``parse(format_program(parse(t)))`` is the same tree as ``parse(t)``.
* ``check(program, options)``: what the grammar cannot say. Unknown labels, types, properties, tags and
  agents, wrong value kinds, dates out of order, paths that leave the vault, loops of redirects, duplicate
  and conflicting lines, ``all`` without ``# yes, all``, lines that widen access without the owner step,
  and lines of a folder's own file that wait for the owner (13.4). Each problem names the line, the column,
  what is wrong and how to fix it.
* ``widening(previous, current)``: the lines a rules apply would widen with (3.6), as data.
* ``Selectable`` and ``select``: the contract part 2 implements to evaluate a selector, and the set
  algebra of a selector expression (``and`` intersects, ``and not`` subtracts).

Three small additions beyond the EBNF, all strict supersets, none changing what a spec line means:
an ID or a project KEY may be written as a quoted string when it holds a space or a ``#`` (note names do:
``id "Doc:Work/Q4 plan.md"``); a shortcut step may be spaced (``- MEMBER_OF ->``); and the checker guards
``exclude all`` and ``expires all`` with ``# yes, all`` as it does ``outdated all`` and ``private all``.

A rules file is data: this module never evaluates, imports or executes anything it reads, and its work is
linear in the size of the text (bounded by ``MAX_*`` below), so a hostile file costs a bounded time.
"""

from __future__ import annotations

import datetime as dt
import difflib
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Final, Literal, Protocol

from ..schema import IDENT, Schema

if TYPE_CHECKING:
    from .facts import Fact
    from .log import AppliedRules
    from .resolve import RegionContext
    from .select import Selection

# Limits: a rules file is the owner's text, but a folder's own file or a visitor's is not, so every size
# is bounded and every error is cheap.
MAX_SOURCE_CHARS: Final = 4_000_000
MAX_LINES: Final = 100_000
MAX_LINE_CHARS: Final = 8_192
MAX_STRING_CHARS: Final = 4_096
MAX_ID_CHARS: Final = 1_024
MAX_INT_DIGITS: Final = 12
MAX_NUMBER_CHARS: Final = 40
MAX_NAME_CHARS: Final = 64
MAX_TAG_CHARS: Final = 128
MAX_DIAGNOSTICS: Final = 200
REDIRECT_CHAIN_CAP: Final = 16  # the resolver follows at most this many steps (13.3)

Severity = Literal["error", "warning", "held"]
BadgeName = Literal["truth", "verified", "draft", "decision"]
DateKey = Literal["date", "created", "updated", "decided"]
OpName = Literal["=", "!=", "<", "<=", ">", ">=", "contains", "in"]
LimitName = Literal["hops", "items", "chars", "per-call"]
Origin = Literal["home", "folder"]

BADGES: Final[tuple[BadgeName, ...]] = ("truth", "verified", "draft", "decision")
TIER_BADGES: Final = frozenset({"truth", "verified", "draft"})  # one field, ``tier`` (8.1)
DATE_KEYS: Final[tuple[DateKey, ...]] = ("date", "created", "updated", "decided")
OPS: Final[tuple[OpName, ...]] = ("=", "!=", "<", "<=", ">", ">=", "contains", "in")
LIMITS: Final[tuple[LimitName, ...]] = ("hops", "items", "chars", "per-call")
# The scope defaults (scope.Limits): what a ``limits`` line is compared with when it is the first.
LIMIT_DEFAULTS: Final[Mapping[LimitName, int]] = {"hops": 8, "items": 25, "chars": 12_000, "per-call": 10}
LIMIT_RANGES: Final[Mapping[LimitName, tuple[int, int]]] = {
    "hops": (0, 1000),
    "items": (1, 100_000),
    "chars": (1, 10_000_000),
    "per-call": (1, 1000),
}
SELECTOR_WORDS: Final = (
    "all",
    "folder",
    "tag",
    "project",
    "label",
    "badge",
    "id",
    "ids",
    "import",
    *DATE_KEYS,
    "where",
)
STATEMENT_WORDS: Final = (
    "exclude",
    "private",
    "kind",
    "agent",
    "outdated",
    "redirect",
    "expires",
    "keep",
    "badge",
    "unbadge",
    "tag",
    "untag",
    "alias",
    "same",
    "pin",
    "lens",
    "conflict",
    "shortcut",
)
AGENT_VERBS: Final = ("sees", "limits", "lens", "memory")
# The statements whose ``all`` needs ``# yes, all`` (3.3): the two the spec names, and two more that are
# as hard to take back by hand.
ALL_GUARDED: Final = frozenset({"outdated", "private", "exclude", "expires"})
YES_ALL: Final = "yes, all"

_TAG = re.compile(rf"[a-z][a-z0-9/_-]{{0,{MAX_TAG_CHARS - 1}}}")
_NAME = re.compile(rf"[a-z][a-z0-9-]{{0,{MAX_NAME_CHARS - 1}}}")
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_BATCH = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2})-([0-9]{2})-([0-9]{2})Z")
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_INT = re.compile(r"[0-9]+")
_LABELED = re.compile(r"([A-Za-z][A-Za-z0-9_]{0,62}):(.*)", re.DOTALL)
_OP_STUCK = re.compile(r"([A-Za-z][A-Za-z0-9_]*)(!=|<=|>=|=|<|>)(.*)")
_NEWLINE = re.compile(r"\r\n|\r|\n")
_BOM: Final = chr(0xFEFF)
_ASCII_BARE = re.compile(r"[\x21\x24-\x7e]+")
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


# Positions and problems ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Span:
    """Where a node sits in the source: a 1-based line, a 1-based column, and the column just after the last
    character. ``Span(0, 0, 0)`` means "no position" (a tree built in code)."""

    line: int
    col: int
    end_col: int


NOSPAN: Final = Span(0, 0, 0)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One problem, or one note, about one place in a rules file.

    ``severity``: ``error`` (the file cannot be applied), ``warning`` (it can, and the line probably does not
    do what its writer meant), ``held`` (a line of a folder's own file that waits for the owner, 13.4).
    ``line`` 0 means the problem is not on a line of this file (a line the new text no longer has)."""

    severity: Severity
    code: str
    line: int
    col: int
    end_col: int
    message: str
    fix: str

    def __str__(self) -> str:
        where = f"line {self.line}, column {self.col}" if self.line else "the file"
        fix = f" Fix: {self.fix}" if self.fix else ""
        return f"{where}: {self.message}.{fix}"

    def to_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "code": self.code,
            "line": self.line,
            "col": self.col,
            "end_col": self.end_col,
            "message": self.message,
            "fix": self.fix,
        }


class RulesError(ValueError):
    """The text is not a rules file. ``diagnostics`` lists every problem found, in file order."""

    def __init__(self, diagnostics: Sequence[Diagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        first = str(self.diagnostics[0]) if self.diagnostics else "the rules text is not valid"
        more = len(self.diagnostics) - 1
        super().__init__(first + (f" (and {more} more)" if more > 0 else ""))


# The tree -----------------------------------------------------------------------------------------
# Every node is immutable and compares by meaning: ``span`` is left out of equality, so two parses of the
# same statement written differently (spacing, comments, a quoted id) are equal.


@dataclass(frozen=True, slots=True)
class Node:
    span: Span = field(default=NOSPAN, compare=False, repr=False, kw_only=True)


def _bad_char(ch: str, *, in_string: bool) -> str | None:
    cat = unicodedata.category(ch)
    if cat in _BAD_CATEGORIES or (cat == "Zs" and ch != " " and not in_string):
        name = unicodedata.name(ch, "control character")
        return f"U+{ord(ch):04X} ({name})"
    return None


def _clean(text: str, *, in_string: bool = True) -> bool:
    if text.isascii() and text.isprintable():
        return True
    return all(_bad_char(c, in_string=in_string) is None for c in text)


def _bare_ok(text: str) -> bool:
    """Can ``text`` be written as one bare word (no space, ``#`` or quote, no hidden characters)?"""
    if text.isascii():
        return _ASCII_BARE.fullmatch(text) is not None
    return all(not c.isspace() and c not in '#"' and _bad_char(c, in_string=False) is None for c in text)


@dataclass(frozen=True, slots=True)
class ItemId(Node):
    """``Label:key``, or a bare ``key`` (which must name exactly one item in the store: ``rules check`` with
    a store reports the ones that do not)."""

    label: str | None
    key: str

    def __post_init__(self) -> None:
        if not self.key or len(self.key) > MAX_ID_CHARS or not _clean(self.key):
            raise ValueError(f"{self.key!r} is not an item key")
        if self.label is not None and not IDENT.fullmatch(self.label):
            raise ValueError(f"{self.label!r} is not a label name")
        if self.label is None and _LABELED.fullmatch(self.key):
            raise ValueError(f"{self.key!r} reads as Label:key; give the label")

    @classmethod
    def of(cls, text: str) -> ItemId:
        """The id written ``text``: split at the first colon when what precedes it is a label name."""
        m = _LABELED.fullmatch(text)
        return cls(m.group(1), m.group(2)) if m else cls(None, text)

    def __str__(self) -> str:
        return self.key if self.label is None else f"{self.label}:{self.key}"


# Values (the right side of ``where``) -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StrValue(Node):
    text: str


@dataclass(frozen=True, slots=True)
class NumValue(Node):
    """A number as written (``3``, ``0.5``): ``number`` is its exact decimal value."""

    text: str

    def __post_init__(self) -> None:
        if not _NUMBER.fullmatch(self.text) or len(self.text) > MAX_NUMBER_CHARS:
            raise ValueError(f"{self.text!r} is not a number")

    @property
    def number(self) -> Decimal:
        return Decimal(self.text)


@dataclass(frozen=True, slots=True)
class DateValue(Node):
    date: dt.date


@dataclass(frozen=True, slots=True)
class ListValue(Node):
    items: tuple[StrValue | NumValue | DateValue, ...]


Value = StrValue | NumValue | DateValue | ListValue

# Selectors (3.3) ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SelAll(Node):
    pass


@dataclass(frozen=True, slots=True)
class SelFolder(Node):
    glob: str


@dataclass(frozen=True, slots=True)
class SelTag(Node):
    tag: str


@dataclass(frozen=True, slots=True)
class SelProject(Node):
    key: str


@dataclass(frozen=True, slots=True)
class SelLabel(Node):
    label: str


@dataclass(frozen=True, slots=True)
class SelBadge(Node):
    badge: BadgeName


@dataclass(frozen=True, slots=True)
class SelId(Node):
    id: ItemId


@dataclass(frozen=True, slots=True)
class SelIdsFrom(Node):
    file: str


@dataclass(frozen=True, slots=True)
class SelImport(Node):
    batch: str


@dataclass(frozen=True, slots=True)
class SelDate(Node):
    """``date before D``, ``created after D``, ``updated from D1 to D2``. ``kind`` is ``before``, ``after`` or
    ``range`` (then ``end`` is set; ``start`` and ``end`` are both included)."""

    key: DateKey
    kind: Literal["before", "after", "range"]
    start: dt.date
    end: dt.date | None = None

    def __post_init__(self) -> None:
        if (self.kind == "range") != (self.end is not None):
            raise ValueError("a date range has an end date; before and after have none")


@dataclass(frozen=True, slots=True)
class SelWhere(Node):
    prop: str
    op: OpName
    value: Value


Selector = (
    SelAll
    | SelFolder
    | SelTag
    | SelProject
    | SelLabel
    | SelBadge
    | SelId
    | SelIdsFrom
    | SelImport
    | SelDate
    | SelWhere
)


@dataclass(frozen=True, slots=True)
class Term(Node):
    """``and`` (``negated`` False) or ``and not`` (True), then a selector."""

    negated: bool
    selector: Selector


@dataclass(frozen=True, slots=True)
class SelExpr(Node):
    """``first and [not] second and ...``: the items matching ``first`` and every positive term, minus the
    items matching any negated term. There is no ``or``: two lines with the same head are a union."""

    first: Selector
    rest: tuple[Term, ...] = ()

    @property
    def positives(self) -> tuple[Selector, ...]:
        return (self.first, *(t.selector for t in self.rest if not t.negated))

    @property
    def negatives(self) -> tuple[Selector, ...]:
        return tuple(t.selector for t in self.rest if t.negated)

    @property
    def selectors(self) -> tuple[Selector, ...]:
        return (self.first, *(t.selector for t in self.rest))


# Statements (3.2, 3.4) ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Exclude(Node):
    selector: Selector
    floor: bool = False


@dataclass(frozen=True, slots=True)
class Private(Node):
    selector: Selector


@dataclass(frozen=True, slots=True)
class Kind(Node):
    selector: Selector
    label: str


@dataclass(frozen=True, slots=True)
class AgentSees(Node):
    agent: str
    private: bool
    expr: SelExpr
    except_: SelExpr | None = None


@dataclass(frozen=True, slots=True)
class Limit(Node):
    name: LimitName
    value: int


@dataclass(frozen=True, slots=True)
class AgentLimits(Node):
    agent: str
    limits: tuple[Limit, ...]


@dataclass(frozen=True, slots=True)
class Outdated(Node):
    expr: SelExpr
    replaced_by: ItemId | None = None
    on: dt.date | None = None


@dataclass(frozen=True, slots=True)
class Redirect(Node):
    source: ItemId
    target: ItemId
    on: dt.date | None = None


@dataclass(frozen=True, slots=True)
class RedirectAlong(Node):
    type: str


@dataclass(frozen=True, slots=True)
class Expires(Node):
    expr: SelExpr
    on: dt.date


@dataclass(frozen=True, slots=True)
class Keep(Node):
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class SetBadge(Node):
    badge: BadgeName
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class ClearBadge(Node):
    badge: BadgeName
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class SetTag(Node):
    tag: str
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class ClearTag(Node):
    tag: str
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class Alias(Node):
    name: str
    target: ItemId


@dataclass(frozen=True, slots=True)
class Same(Node):
    first: ItemId
    second: ItemId


@dataclass(frozen=True, slots=True)
class Pin(Node):
    item: ItemId
    topic: str


@dataclass(frozen=True, slots=True)
class Lens(Node):
    name: str
    expr: SelExpr


@dataclass(frozen=True, slots=True)
class AgentLens(Node):
    agent: str
    lens: str


@dataclass(frozen=True, slots=True)
class AgentMemory(Node):
    agent: str
    on: bool


@dataclass(frozen=True, slots=True)
class Conflict(Node):
    first: ItemId
    second: ItemId


@dataclass(frozen=True, slots=True)
class Step(Node):
    """``-TYPE->`` (``direction`` ``out``: the link leaves the label before it) or ``<-TYPE-`` (``in``)."""

    direction: Literal["out", "in"]
    type: str
    label: str


@dataclass(frozen=True, slots=True)
class Shortcut(Node):
    name: str
    start: str
    steps: tuple[Step, ...]


Statement = (
    Exclude
    | Private
    | Kind
    | AgentSees
    | AgentLimits
    | Outdated
    | Redirect
    | RedirectAlong
    | Expires
    | Keep
    | SetBadge
    | ClearBadge
    | SetTag
    | ClearTag
    | Alias
    | Same
    | Pin
    | Lens
    | AgentLens
    | AgentMemory
    | Conflict
    | Shortcut
)


@dataclass(frozen=True, slots=True)
class Line:
    """One line of the file: a statement, a comment, both, or neither (blank). ``comment`` is the text after
    ``#``, trimmed (``None`` when the line has no ``#``)."""

    number: int
    statement: Statement | None = None
    comment: str | None = None

    def __post_init__(self) -> None:
        c = self.comment
        if c is not None and (c != c.strip() or not _clean(c.replace("\t", "")) or "\n" in c or "\r" in c):
            raise ValueError(f"{c!r} cannot be a comment: no outer space, hidden characters or line breaks")


@dataclass(frozen=True, slots=True)
class Program:
    """A parsed rules file. ``lines`` holds every line, so a line number is an index plus one."""

    lines: tuple[Line, ...] = ()

    @property
    def statements(self) -> tuple[Statement, ...]:
        return tuple(ln.statement for ln in self.lines if ln.statement is not None)

    def numbered(self) -> Iterator[tuple[int, Statement, str | None]]:
        """``(line number, statement, trailing comment)`` for every statement, in file order."""
        for ln in self.lines:
            if ln.statement is not None:
                yield ln.number, ln.statement, ln.comment

    @classmethod
    def of(cls, statements: Iterable[Statement], comments: Sequence[str | None] = ()) -> Program:
        """A program of one statement per line (a tree built in code), numbered from 1."""
        lines = [
            Line(i, st, comments[i - 1] if i <= len(comments) else None) for i, st in enumerate(statements, 1)
        ]
        return cls(tuple(lines))


@dataclass(frozen=True, slots=True)
class ParseResult:
    """``program`` holds the lines that parsed (a line that did not is blank in it) and ``diagnostics`` the
    problems of the others."""

    program: Program
    diagnostics: tuple[Diagnostic, ...]

    @property
    def ok(self) -> bool:
        return not self.diagnostics


# The parser ---------------------------------------------------------------------------------------


class _Fail(Exception):
    """One problem on the line being parsed (columns are 0-based here, 1-based in a ``Diagnostic``)."""

    def __init__(self, start: int, end: int, code: str, message: str, fix: str) -> None:
        super().__init__(message)
        self.start = start
        self.end = max(end, start + 1)
        self.code = code
        self.message = message
        self.fix = fix


def _near(word: str, choices: Iterable[str]) -> str | None:
    hits = difflib.get_close_matches(word[:64].lower(), list(choices), n=1, cutoff=0.6)
    return hits[0] if hits else None


def _show(word: str) -> str:
    shown = word if len(word) <= 40 else word[:37] + "..."
    return f"`{shown}`"


_SELECTOR_FORMS: Final = (
    'all, folder "glob", tag name, project KEY, label Label, badge name, id Label:key, ids from "file", '
    "import BATCH, date|created|updated|decided before|after|from..to DATE, where prop op value"
)


class _Cursor:
    """A cursor over one line: words, strings, and the problems with them."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.last_end = 0

    # Looking -------------------------------------------------------------------------------------

    def skip(self) -> None:
        t, n = self.text, len(self.text)
        while self.pos < n and t[self.pos] in " \t":
            self.pos += 1

    def at_end(self) -> bool:
        self.skip()
        return self.pos >= len(self.text) or self.text[self.pos] == "#"

    def peek(self) -> str | None:
        """The next bare word, not consumed (None at the end of the statement or before a string)."""
        save, save_end = self.pos, self.last_end
        try:
            if self.at_end() or self.text[self.pos] == '"':
                return None
            return self._read_word(extra="")[0]
        except _Fail:
            return None
        finally:
            self.pos, self.last_end = save, save_end

    # Taking --------------------------------------------------------------------------------------

    def _read_word(self, extra: str) -> tuple[str, int, int]:
        t, n = self.text, len(self.text)
        start = self.pos
        stop = ' \t#"' + extra
        while self.pos < n and t[self.pos] not in stop:
            bad = _bad_char(t[self.pos], in_string=False)
            if bad:
                raise _Fail(
                    self.pos,
                    self.pos + 1,
                    "hidden-character",
                    f"the character {bad} is not allowed here",
                    "delete it, and retype the line with ordinary spaces",
                )
            self.pos += 1
        self.last_end = self.pos
        return t[start : self.pos], start, self.pos

    def word(self, what: str, fix: str = "", *, extra: str = "") -> tuple[str, int, int]:
        """The next bare word. ``what`` finishes "expected ...". ``extra`` are more characters that end it."""
        self.skip()
        if self.at_end():
            col = min(self.pos, len(self.text))
            raise _Fail(
                col, col + 1, "expected", f"the line ends where {what} should be", fix or f"write {what}"
            )
        if self.text[self.pos] == '"':
            end = self._string_end(self.pos)
            raise _Fail(
                self.pos, end, "expected", f"expected {what}, found a quoted string", fix or f"write {what}"
            )
        if extra and self.text[self.pos] in extra:
            raise _Fail(
                self.pos,
                self.pos + 1,
                "expected",
                f"expected {what}, found `{self.text[self.pos]}`",
                fix or f"write {what}",
            )
        return self._read_word(extra)

    def _string_end(self, start: int) -> int:
        t, n, i = self.text, len(self.text), start + 1
        while i < n:
            if t[i] == "\\":
                i += 2
                continue
            if t[i] == '"':
                return i + 1
            i += 1
        return n

    def string(self, what: str, fix: str = "") -> tuple[str, int, int]:
        """A double-quoted string: ``\\"`` and ``\\\\`` are the only escapes."""
        self.skip()
        if self.at_end() or self.text[self.pos] != '"':
            col = min(self.pos, len(self.text))
            found = "the line ends" if self.at_end() else f"found {_show(self._peek_raw())}"
            raise _Fail(
                col,
                col + 1,
                "expected-string",
                f"expected {what} in double quotes, {found}",
                fix or "put it in double quotes",
            )
        t, n = self.text, len(self.text)
        start = self.pos
        i = start + 1
        out: list[str] = []
        while i < n:
            ch = t[i]
            if ch == '"':
                self.pos = i + 1
                self.last_end = self.pos
                return "".join(out), start, self.pos
            if ch == "\\":
                nxt = t[i + 1] if i + 1 < n else ""
                if nxt not in ('"', "\\"):
                    raise _Fail(
                        i,
                        i + 2,
                        "bad-escape",
                        'a backslash in a string can only be written `\\\\` or `\\"`',
                        'write `\\\\` for a backslash and `\\"` for a quote; paths use `/`',
                    )
                out.append(nxt)
                i += 2
                continue
            bad = _bad_char(ch, in_string=True)
            if bad:
                raise _Fail(
                    i,
                    i + 1,
                    "hidden-character",
                    f"the character {bad} is not allowed in a string",
                    "delete it, and retype the text",
                )
            out.append(ch)
            if len(out) > MAX_STRING_CHARS:
                raise _Fail(
                    start,
                    i,
                    "too-long",
                    f"a string may hold at most {MAX_STRING_CHARS} characters",
                    "shorten it",
                )
            i += 1
        raise _Fail(start, n, "unterminated-string", "the string has no closing quote", 'add the closing `"`')

    def _peek_raw(self) -> str:
        self.skip()
        i = self.pos
        while i < len(self.text) and self.text[i] not in " \t":
            i += 1
        return self.text[self.pos : i]

    def keyword(self, word: str, after: str) -> None:
        """Take exactly the word ``word``."""
        self.skip()
        if self.at_end():
            col = min(self.pos, len(self.text))
            raise _Fail(
                col, col + 1, "expected", f"the line ends where `{word}` should be", f"write `{word}` {after}"
            )
        got, s, e = self.word(f"`{word}`")
        if got != word:
            raise _Fail(
                s, e, "expected", f"expected `{word}` {after}, found {_show(got)}", f"write `{word}` {after}"
            )

    def take_if(self, word: str) -> bool:
        if self.peek() == word:
            self.word(word)
            return True
        return False

    def end(self, hint: str = "") -> None:
        """Nothing but a comment may follow."""
        if self.at_end():
            return
        if self.text[self.pos] == '"':
            s, e = self.pos, self._string_end(self.pos)
            found = "a quoted string"
        else:
            _, s, e = self._read_word("")
            found = _show(self.text[s:e])
        word = self.text[s:e]
        if word == "or":
            raise _Fail(
                s,
                e,
                "no-or",
                "there is no `or` in a rules line",
                "write two lines with the same head: they are a union",
            )
        fix = hint or "remove it, or move it to its own line; a comment starts with #"
        raise _Fail(s, e, "unexpected", f"unexpected {found} after the end of the statement", fix)


def _parse_date(cur: _Cursor, what: str = "a date like 2026-11-03") -> dt.date:
    word, s, e = cur.word(what, "write the date as YYYY-MM-DD (UTC)", extra=",]")
    return _date_of(word, s, e, what)


def _date_of(word: str, s: int, e: int, what: str = "a date like 2026-11-03") -> dt.date:
    m = _DATE.fullmatch(word)
    if not m:
        raise _Fail(
            s, e, "bad-date", f"expected {what}, found {_show(word)}", "write the date as YYYY-MM-DD, in UTC"
        )
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise _Fail(
            s,
            e,
            "bad-date",
            f"{word} is not a real calendar date",
            "check the month (01-12) and the day of that month",
        ) from None


def _parse_tag(cur: _Cursor) -> str:
    word, s, e = cur.word("a tag", "tags are lower case: letters, digits, `/`, `_` and `-`, like area/q4")
    return _tag_of(word, s, e)


def _tag_of(word: str, s: int, e: int) -> str:
    if _TAG.fullmatch(word):
        return word
    if word.lower() != word and _TAG.fullmatch(word.lower()):
        raise _Fail(
            s, e, "bad-tag", f"the tag {_show(word)} has capital letters", f"write it as `{word.lower()}`"
        )
    raise _Fail(
        s,
        e,
        "bad-tag",
        f"{_show(word)} is not a tag",
        "a tag starts with a lower-case letter and holds lower-case letters, digits, `/`, `_` and `-`",
    )


def _parse_name(cur: _Cursor, what: str, example: str = "claude-code") -> str:
    word, s, e = cur.word(what, f"write it in lower case: letters, digits and `-`, like {example}")
    if _NAME.fullmatch(word):
        return word
    if word.lower() != word and _NAME.fullmatch(word.lower()):
        raise _Fail(
            s, e, "bad-name", f"{what} {_show(word)} has capital letters", f"write it as `{word.lower()}`"
        )
    raise _Fail(
        s,
        e,
        "bad-name",
        f"{_show(word)} is not valid as {what}",
        "start with a lower-case letter, then lower-case letters, digits and `-`",
    )


def _parse_label(cur: _Cursor, what: str = "a label", example: str = "Doc") -> str:
    word, s, e = cur.word(what, f"write {what} as the schema spells it, like {example}")
    if IDENT.fullmatch(word):
        return word
    raise _Fail(
        s,
        e,
        "bad-label",
        f"{_show(word)} is not a name from the schema",
        "labels, link types and properties are letters, digits and `_`, starting with a letter",
    )


def _parse_ident(cur: _Cursor, what: str) -> str:
    word, s, e = cur.word(what, f"write {what} as the schema spells it")
    if IDENT.fullmatch(word):
        return word
    m = _OP_STUCK.fullmatch(word)
    if m and what == "a property":
        raise _Fail(
            s,
            e,
            "bad-property",
            f"{_show(word)} runs the property into the operator",
            f"write `where {m.group(1)} {m.group(2)} VALUE`, with a space on each side of `{m.group(2)}`",
        )
    raise _Fail(
        s,
        e,
        "bad-label",
        f"{_show(word)} is not valid as {what}",
        "names are letters, digits and `_`, starting with a letter, as the schema spells them",
    )


def _parse_item_id(cur: _Cursor, what: str = "an item id") -> ItemId:
    """An id: ``Label:key`` or ``key``, as a bare word, or in quotes when it holds a space or ``#``."""
    cur.skip()
    if not cur.at_end() and cur.text[cur.pos] == '"':
        text, s, e = cur.string(what)
    else:
        text, s, e = cur.word(
            what, "write it like Doc:runbooks/export.md; put it in quotes if it has a space"
        )
    if len(text) > MAX_ID_CHARS:
        raise _Fail(s, e, "too-long", f"an id may hold at most {MAX_ID_CHARS} characters", "use a shorter id")
    m = _LABELED.fullmatch(text)
    if m and not m.group(2):
        raise _Fail(
            s,
            e,
            "bad-id",
            f"{_show(text)} has a label and no key",
            f"write {text}<key>, like {text}runbooks/export.md",
        )
    if not text:
        raise _Fail(s, e, "bad-id", "an id cannot be empty", "write it like Doc:runbooks/export.md")
    return ItemId.of(text)


def _parse_key(cur: _Cursor, what: str) -> str:
    cur.skip()
    if not cur.at_end() and cur.text[cur.pos] == '"':
        text, s, e = cur.string(what)
    else:
        text, s, e = cur.word(what, f"write {what} as the store spells it")
    if not text or len(text) > MAX_ID_CHARS:
        raise _Fail(
            s, e, "bad-id", f"{what} cannot be empty or longer than {MAX_ID_CHARS} characters", "write a key"
        )
    return text


def _parse_int(cur: _Cursor, what: str) -> int:
    word, s, e = cur.word(what, "write a whole number, like 8")
    if not _INT.fullmatch(word) or len(word) > MAX_INT_DIGITS:
        raise _Fail(
            s, e, "bad-number", f"expected {what}, found {_show(word)}", "write a whole number, like 8"
        )
    return int(word)


def _parse_value_atom(cur: _Cursor) -> StrValue | NumValue | DateValue:
    cur.skip()
    start = cur.pos
    if cur.at_end():
        raise _Fail(
            start,
            start + 1,
            "expected-value",
            "the line ends where a value should be",
            'write a quoted string, a number or a date, like "closed", 3 or 2026-01-31',
        )
    if cur.text[cur.pos] == '"':
        text, s, e = cur.string("a value")
        return StrValue(text, span=Span(0, s + 1, e + 1))
    word, s, e = cur.word("a value", extra=",]")
    if _DATE.fullmatch(word):
        return DateValue(_date_of(word, s, e), span=Span(0, s + 1, e + 1))
    if _NUMBER.fullmatch(word) and len(word) <= MAX_NUMBER_CHARS:
        return NumValue(word, span=Span(0, s + 1, e + 1))
    raise _Fail(
        s,
        e,
        "bad-value",
        f"{_show(word)} is not a value: values are quoted strings, numbers or dates",
        f'put text in quotes: "{word}"',
    )


def _parse_value(cur: _Cursor) -> Value:
    cur.skip()
    if cur.at_end() or cur.text[cur.pos] != "[":
        return _parse_value_atom(cur)
    start = cur.pos
    cur.pos += 1
    items: list[StrValue | NumValue | DateValue] = []
    cur.skip()
    if cur.pos < len(cur.text) and cur.text[cur.pos] == "]":
        cur.pos += 1
        cur.last_end = cur.pos
        return ListValue((), span=Span(0, start + 1, cur.pos + 1))
    while True:
        items.append(_parse_value_atom(cur))
        cur.skip()
        if cur.pos >= len(cur.text) or cur.text[cur.pos] == "#":
            raise _Fail(start, len(cur.text), "unterminated-list", "the list has no closing `]`", "add `]`")
        ch = cur.text[cur.pos]
        cur.pos += 1
        if ch == "]":
            cur.last_end = cur.pos
            return ListValue(tuple(items), span=Span(0, start + 1, cur.pos + 1))
        if ch != ",":
            raise _Fail(
                cur.pos - 1,
                cur.pos,
                "bad-list",
                f"expected `,` or `]`, found `{ch}`",
                "separate values with commas",
            )
        cur.skip()
        if cur.pos < len(cur.text) and cur.text[cur.pos] == "]":
            raise _Fail(
                cur.pos, cur.pos + 1, "bad-list", "a list cannot end with a comma", "delete the last comma"
            )


def _span(line: int, start: int, cur: _Cursor) -> Span:
    return Span(line, start + 1, max(cur.last_end, start + 1) + 1)


def _parse_selector(cur: _Cursor, line: int) -> Selector:
    cur.skip()
    word, s, e = cur.word("a selector", f"selectors are: {_SELECTOR_FORMS}")
    sp = Span(0, s + 1, e + 1)
    sel: Selector
    if word == "all":
        sel = SelAll(span=sp)
    elif word == "folder":
        glob, _, _ = cur.string("a folder pattern", 'write the pattern in quotes, like folder "Work/**"')
        sel = SelFolder(glob, span=sp)
    elif word == "tag":
        sel = SelTag(_parse_tag(cur), span=sp)
    elif word == "project":
        sel = SelProject(_parse_key(cur, "a project key"), span=sp)
    elif word == "label":
        sel = SelLabel(_parse_label(cur), span=sp)
    elif word == "badge":
        b, bs, be = cur.word("a badge", "the badges are truth, verified, draft and decision")
        if b not in BADGES:
            near = _near(b, BADGES)
            raise _Fail(
                bs,
                be,
                "unknown-badge",
                f"{_show(b)} is not a badge",
                f"use {', '.join(BADGES)}" + (f" (did you mean `{near}`?)" if near else ""),
            )
        sel = SelBadge(b, span=sp)
    elif word == "id":
        sel = SelId(_parse_item_id(cur), span=sp)
    elif word == "ids":
        cur.keyword("from", 'and a file name: ids from "file"')
        sel = SelIdsFrom(
            cur.string("a file name", 'write the file in quotes, like ids from "stale.txt"')[0], span=sp
        )
    elif word == "import":
        b, bs, be = cur.word(
            "a batch id", "write the batch id the importer printed, like 2026-11-30T09-12-44Z"
        )
        if not _BATCH.fullmatch(b) or not _batch_real(b):
            raise _Fail(
                bs,
                be,
                "bad-batch",
                f"{_show(b)} is not a batch id",
                "a batch id looks like 2026-11-30T09-12-44Z, as the importer prints it",
            )
        sel = SelImport(b, span=sp)
    elif word in DATE_KEYS:
        kw, ks, ke = cur.word(
            "`before`, `after` or `from`",
            f"write `{word} before DATE`, `{word} after DATE` or `{word} from DATE to DATE`",
        )
        if kw in ("before", "after"):
            sel = SelDate(word, "before" if kw == "before" else "after", _parse_date(cur))
        elif kw == "from":
            start = _parse_date(cur)
            cur.keyword("to", f"and a second date: {word} from DATE to DATE")
            sel = SelDate(word, "range", start, _parse_date(cur))
        else:
            raise _Fail(
                ks,
                ke,
                "expected",
                f"expected `before`, `after` or `from` after `{word}`, found {_show(kw)}",
                f"write `{word} before DATE`, `{word} after DATE` or `{word} from DATE to DATE`",
            )
        sel = _with_span(sel, sp)
    elif word == "where":
        prop = _parse_ident(cur, "a property")
        ow, os_, oe = cur.word("an operator", f"the operators are {', '.join(OPS)}")
        if ow not in OPS:
            raise _Fail(
                os_,
                oe,
                "bad-operator",
                f"{_show(ow)} is not an operator",
                f"use one of {', '.join(OPS)}, with a space on each side",
            )
        sel = SelWhere(prop, ow, _parse_value(cur), span=sp)
    else:
        near = _near(word, SELECTOR_WORDS)
        hint = f"did you mean `{near}`? " if near else ""
        if word == "not":
            hint = "a selector expression starts with a positive selector, then `and not ...`; "
        raise _Fail(
            s,
            e,
            "unknown-selector",
            f"{_show(word)} is not a selector",
            f"{hint}the selectors are: {_SELECTOR_FORMS}",
        )
    return _finish(sel, line, s, cur)


def _with_span(sel: Selector, sp: Span) -> Selector:
    return SelDate(sel.key, sel.kind, sel.start, sel.end, span=sp) if isinstance(sel, SelDate) else sel


def _finish(sel: Selector, line: int, start: int, cur: _Cursor) -> Selector:
    sp = _span(line, start, cur)
    match sel:
        case SelAll():
            return SelAll(span=sp)
        case SelFolder(g):
            return SelFolder(g, span=sp)
        case SelTag(t):
            return SelTag(t, span=sp)
        case SelProject(k):
            return SelProject(k, span=sp)
        case SelLabel(lb):
            return SelLabel(lb, span=sp)
        case SelBadge(b):
            return SelBadge(b, span=sp)
        case SelId(i):
            return SelId(i, span=sp)
        case SelIdsFrom(f):
            return SelIdsFrom(f, span=sp)
        case SelImport(b):
            return SelImport(b, span=sp)
        case SelDate(k, kind, a, z):
            return SelDate(k, kind, a, z, span=sp)
        case SelWhere(p, o, v):
            return SelWhere(p, o, v, span=sp)
    raise AssertionError("unreachable")  # pragma: no cover


def _batch_real(batch: str) -> bool:
    m = _BATCH.fullmatch(batch)
    if not m:
        return False
    try:
        a, b, c, d, e, f = (int(g) for g in m.groups())
        dt.datetime(a, b, c, d, e, f)
    except ValueError:
        return False
    return True


def _parse_expr(cur: _Cursor, line: int) -> SelExpr:
    cur.skip()
    start = cur.pos
    first = _parse_selector(cur, line)
    rest: list[Term] = []
    while cur.peek() == "and":
        _, ts, _ = cur.word("and")
        negated = cur.take_if("not")
        rest.append(Term(negated, _parse_selector(cur, line), span=Span(line, ts + 1, cur.last_end + 1)))
    return SelExpr(first, tuple(rest), span=_span(line, start, cur))


def _parse_single(cur: _Cursor, line: int, head: str) -> Selector:
    sel = _parse_selector(cur, line)
    if cur.peek() == "and":
        _, s, e = cur.word("and")
        raise _Fail(
            s,
            e,
            "one-selector",
            f"`{head}` takes one selector, not an expression",
            f"write one `{head}` line per selector: two lines are a union",
        )
    return sel


def _parse_on(cur: _Cursor) -> dt.date | None:
    if cur.take_if("on"):
        return _parse_date(cur)
    return None


def _parse_statement(cur: _Cursor, line: int) -> Statement:
    start = cur.pos
    head, hs, he = cur.word("a statement", f"a line starts with one of: {', '.join(STATEMENT_WORDS)}")
    stmt: Statement
    match head:
        case "exclude":
            sel = _parse_single(cur, line, head)
            stmt = Exclude(sel, cur.take_if("floor"))
        case "private":
            stmt = Private(_parse_single(cur, line, head))
        case "kind":
            sel = _parse_single(cur, line, head)
            cur.keyword("is", 'and a label: kind folder "notes/**" is Doc')
            stmt = Kind(sel, _parse_label(cur))
        case "agent":
            stmt = _parse_agent(cur, line)
        case "outdated":
            expr = _parse_expr(cur, line)
            repl = None
            if cur.take_if("replaced-by"):
                repl = _parse_item_id(cur, "the item that replaces them")
            stmt = Outdated(expr, repl, _parse_on(cur))
        case "redirect":
            if cur.take_if("along"):
                stmt = RedirectAlong(_parse_label(cur, "a link type", "SUPERSEDES"))
            else:
                src = _parse_item_id(cur, "the item to redirect")
                cur.keyword("to", "and the item it points to: redirect A to B")
                dst = _parse_item_id(cur, "the item to redirect to")
                stmt = Redirect(src, dst, _parse_on(cur))
        case "expires":
            expr = _parse_expr(cur, line)
            cur.keyword("on", "and a date: expires tag q3-plan on 2026-10-01")
            stmt = Expires(expr, _parse_date(cur))
        case "keep":
            stmt = Keep(_parse_expr(cur, line))
        case "badge" | "unbadge":
            b, bs, be = cur.word("a badge", "the badges are truth, verified, draft and decision")
            if b not in BADGES:
                near = _near(b, BADGES)
                raise _Fail(
                    bs,
                    be,
                    "unknown-badge",
                    f"{_show(b)} is not a badge",
                    f"use {', '.join(BADGES)}" + (f" (did you mean `{near}`?)" if near else ""),
                )
            expr = _parse_expr(cur, line)
            stmt = SetBadge(b, expr) if head == "badge" else ClearBadge(b, expr)
        case "tag" | "untag":
            tag = _parse_tag(cur)
            expr = _parse_expr(cur, line)
            stmt = SetTag(tag, expr) if head == "tag" else ClearTag(tag, expr)
        case "alias":
            name = cur.string("a name", 'write the name in quotes: alias "Bob" is Person:rchen')[0]
            cur.keyword("is", 'and an item: alias "Bob" is Person:rchen')
            stmt = Alias(name, _parse_item_id(cur, "the item the name stands for"))
        case "same":
            first = _parse_item_id(cur, "the first item")
            cur.keyword("as", "and the item it is the same as: same A as B")
            stmt = Same(first, _parse_item_id(cur, "the second item"))
        case "pin":
            item = _parse_item_id(cur, "the item to pin")
            cur.keyword("for", 'and the topic words in quotes: pin Doc:a for "csv export"')
            stmt = Pin(
                item, cur.string("the topic words", 'write the topic in quotes: pin X for "csv export"')[0]
            )
        case "lens":
            name = _parse_name(cur, "a lens name", "decisions")
            stmt = Lens(name, _parse_expr(cur, line))
        case "conflict":
            first = _parse_item_id(cur, "the first item")
            cur.keyword("and", "and the second item: conflict A and B")
            stmt = Conflict(first, _parse_item_id(cur, "the second item"))
        case "shortcut":
            stmt = _parse_shortcut(cur, line)
        case _:
            near = _near(head, STATEMENT_WORDS)
            hint = f"did you mean `{near}`? " if near else ""
            raise _Fail(
                hs,
                he,
                "unknown-statement",
                f"{_show(head)} does not start a rules statement",
                f"{hint}a line starts with one of: {', '.join(STATEMENT_WORDS)}; a comment starts with #",
            )
    cur.end()
    return _respan(stmt, _span(line, start, cur))


def _parse_agent(cur: _Cursor, line: int) -> Statement:
    agent = _parse_name(cur, "an agent name")
    verb, vs, ve = cur.word(
        "`sees`, `limits`, `lens` or `memory`",
        f"write `agent {agent} sees ...`, `limits ...`, `lens NAME` or `memory on|off`",
    )
    if verb == "sees":
        private = cur.take_if("private")
        expr = _parse_expr(cur, line)
        exc = _parse_expr(cur, line) if cur.take_if("except") else None
        return AgentSees(agent, private, expr, exc)
    if verb == "limits":
        limits: list[Limit] = []
        while True:
            if cur.at_end():
                break
            w, ws, we = cur.word("a limit", f"the limits are {', '.join(LIMITS)}")
            if w not in LIMITS:
                near = _near(w, LIMITS)
                raise _Fail(
                    ws,
                    we,
                    "unknown-limit",
                    f"{_show(w)} is not a limit",
                    f"use {', '.join(LIMITS)}" + (f" (did you mean `{near}`?)" if near else ""),
                )
            limits.append(
                Limit(w, _parse_int(cur, f"a number after `{w}`"), span=Span(line, ws + 1, cur.last_end + 1))
            )
        if not limits:
            raise _Fail(
                len(cur.text.rstrip()),
                len(cur.text.rstrip()) + 1,
                "expected",
                "`limits` needs at least one limit",
                f"write `agent {agent} limits hops 8 items 25`",
            )
        return AgentLimits(agent, tuple(limits))
    if verb == "lens":
        return AgentLens(agent, _parse_name(cur, "a lens name", "decisions"))
    if verb == "memory":
        w, ws, we = cur.word("`on` or `off`", f"write `agent {agent} memory on` or `memory off`")
        if w not in ("on", "off"):
            raise _Fail(
                ws,
                we,
                "expected",
                f"expected `on` or `off`, found {_show(w)}",
                f"write `agent {agent} memory on` or `off`",
            )
        return AgentMemory(agent, w == "on")
    near = _near(verb, AGENT_VERBS)
    raise _Fail(
        vs,
        ve,
        "unknown-agent-verb",
        f"{_show(verb)} is not something an agent line can say",
        (f"did you mean `{near}`? " if near else "")
        + "write `sees`, `limits`, `lens NAME` or `memory on|off`",
    )


_ARROW_OUT = re.compile(r"-([A-Za-z][A-Za-z0-9_]{0,62})->")
_ARROW_IN = re.compile(r"<-([A-Za-z][A-Za-z0-9_]{0,62})-")


def _parse_shortcut(cur: _Cursor, line: int) -> Shortcut:
    name = _parse_name(cur, "a shortcut name", "person-tickets")
    start = _parse_label(cur, "the label the path starts at")
    steps: list[Step] = []
    while not cur.at_end() or not steps:
        w, ws, we = cur.word(
            "a step", "a step is -TYPE-> (follow a link out) or <-TYPE- (follow one in), then a label"
        )
        if _ARROW_OUT.fullmatch(w):
            direction: Literal["out", "in"] = "out"
            typ = w[1:-2]
        elif _ARROW_IN.fullmatch(w):
            direction = "in"
            typ = w[2:-1]
        elif w == "-":
            typ = _parse_ident(cur, "a link type")
            cur.keyword("->", "after the link type: - TYPE ->")
            direction = "out"
        elif w == "<-":
            typ = _parse_ident(cur, "a link type")
            cur.keyword("-", "after the link type: <- TYPE -")
            direction = "in"
        else:
            raise _Fail(
                ws,
                we,
                "bad-step",
                f"{_show(w)} is not a step",
                "write -TYPE-> to follow a link out or <-TYPE- to follow one in: Person -MEMBER_OF-> Project",
            )
        label = _parse_label(cur, "the label the step reaches")
        steps.append(Step(direction, typ, label, span=Span(line, ws + 1, cur.last_end + 1)))
    return Shortcut(name, start, tuple(steps))


def _respan(stmt: Statement, sp: Span) -> Statement:
    """The same statement with its span set (the nodes are frozen, so build a copy)."""
    match stmt:
        case Exclude(a, b):
            return Exclude(a, b, span=sp)
        case Private(a):
            return Private(a, span=sp)
        case Kind(a, b):
            return Kind(a, b, span=sp)
        case AgentSees(a, b, c, d):
            return AgentSees(a, b, c, d, span=sp)
        case AgentLimits(a, b):
            return AgentLimits(a, b, span=sp)
        case Outdated(a, b, c):
            return Outdated(a, b, c, span=sp)
        case Redirect(a, b, c):
            return Redirect(a, b, c, span=sp)
        case RedirectAlong(a):
            return RedirectAlong(a, span=sp)
        case Expires(a, b):
            return Expires(a, b, span=sp)
        case Keep(a):
            return Keep(a, span=sp)
        case SetBadge(a, b):
            return SetBadge(a, b, span=sp)
        case ClearBadge(a, b):
            return ClearBadge(a, b, span=sp)
        case SetTag(a, b):
            return SetTag(a, b, span=sp)
        case ClearTag(a, b):
            return ClearTag(a, b, span=sp)
        case Alias(a, b):
            return Alias(a, b, span=sp)
        case Same(a, b):
            return Same(a, b, span=sp)
        case Pin(a, b):
            return Pin(a, b, span=sp)
        case Lens(a, b):
            return Lens(a, b, span=sp)
        case AgentLens(a, b):
            return AgentLens(a, b, span=sp)
        case AgentMemory(a, b):
            return AgentMemory(a, b, span=sp)
        case Conflict(a, b):
            return Conflict(a, b, span=sp)
        case Shortcut(a, b, c):
            return Shortcut(a, b, c, span=sp)
    raise AssertionError("unreachable")  # pragma: no cover


def _parse_line(text: str, number: int) -> tuple[Statement | None, str | None]:
    cur = _Cursor(text)
    stmt: Statement | None = None
    if not cur.at_end():
        stmt = _parse_statement(cur, number)
    comment: str | None = None
    if cur.at_end() and cur.pos < len(text) and text[cur.pos] == "#":
        body = text[cur.pos + 1 :]
        for i, ch in enumerate(body):
            bad = None if ch == "\t" else _bad_char(ch, in_string=True)
            if bad:
                col = cur.pos + 1 + i
                raise _Fail(
                    col,
                    col + 1,
                    "hidden-character",
                    f"the character {bad} is not allowed in a comment",
                    "delete it",
                )
        comment = body.strip()
    return stmt, comment


def decode_source(data: bytes) -> str:
    """The text of a rules file read as bytes: UTF-8, with a byte order mark tolerated. Raises
    ``RulesError`` (naming the line and column of the first bad byte) when it is not UTF-8."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        head = data[: e.start]
        line = head.count(b"\n") + 1
        col = len(head.rsplit(b"\n", 1)[-1].decode("utf-8", "replace")) + 1
        raise RulesError(
            [
                Diagnostic(
                    "error",
                    "bad-encoding",
                    line,
                    col,
                    col + 1,
                    "the file is not valid UTF-8",
                    "save the rules file as UTF-8 text",
                )
            ]
        ) from None


def parse_partial(text: str) -> ParseResult:
    """Parse ``text``, keeping every line that is right and listing the problems of the rest. Never raises on
    any text (a file over the size limits, hidden characters and binary noise all come back as problems)."""
    if not isinstance(text, str):
        raise TypeError("the rules text must be a str; decode bytes with decode_source()")
    if len(text) > MAX_SOURCE_CHARS:
        return ParseResult(
            Program(),
            (
                Diagnostic(
                    "error",
                    "too-long",
                    0,
                    0,
                    0,
                    f"the file has {len(text):,} characters; the limit is {MAX_SOURCE_CHARS:,}",
                    "split it: a folder's edgewise.rules and the home file each hold what they need",
                ),
            ),
        )
    if text.startswith(_BOM):
        text = text[1:]
    pieces = _NEWLINE.split(text)
    if pieces and pieces[-1] == "":
        pieces.pop()
    problems: list[Diagnostic] = []
    lines: list[Line] = []
    for number, raw in enumerate(pieces, 1):
        if len(problems) >= MAX_DIAGNOSTICS:
            problems.append(
                Diagnostic(
                    "error",
                    "too-many",
                    number,
                    1,
                    2,
                    f"{MAX_DIAGNOSTICS} problems found; the rest of the file is not read",
                    "fix the ones above first, then check again",
                )
            )
            break
        if number > MAX_LINES:
            problems.append(
                Diagnostic(
                    "error",
                    "too-long",
                    number,
                    1,
                    2,
                    f"the file has more than {MAX_LINES:,} lines",
                    "split the file",
                )
            )
            break
        if len(raw) > MAX_LINE_CHARS:
            problems.append(
                Diagnostic(
                    "error",
                    "too-long",
                    number,
                    MAX_LINE_CHARS + 1,
                    MAX_LINE_CHARS + 2,
                    f"the line has {len(raw):,} characters; the limit is {MAX_LINE_CHARS:,}",
                    "split it into several lines: two lines with the same head are a union",
                )
            )
            lines.append(Line(number))
            continue
        try:
            stmt, comment = _parse_line(raw, number)
        except _Fail as f:
            problems.append(Diagnostic("error", f.code, number, f.start + 1, f.end + 1, f.message, f.fix))
            lines.append(Line(number))
            continue
        except ValueError as e:  # a node refused what the scanner let through: a bug, reported as a problem
            problems.append(Diagnostic("error", "invalid-node", number, 1, 2, str(e), "report this line"))
            lines.append(Line(number))
            continue
        lines.append(Line(number, stmt, comment))
    return ParseResult(Program(tuple(lines)), tuple(problems))


def parse(text: str) -> Program:
    """The program in ``text``. Raises ``RulesError`` listing every problem when any line is wrong."""
    result = parse_partial(text)
    if result.diagnostics:
        raise RulesError(result.diagnostics)
    return result.program


# The canonical printer ----------------------------------------------------------------------------


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _word_or_quoted(text: str) -> str:
    return text if _bare_ok(text) else _quote(text)


def print_id(item: ItemId) -> str:
    return _word_or_quoted(str(item))


def print_value(value: Value) -> str:
    match value:
        case StrValue(text):
            return _quote(text)
        case NumValue(text):
            return text
        case DateValue(date):
            return date.isoformat()
        case ListValue(items):
            return "[" + ", ".join(print_value(v) for v in items) + "]"
    raise AssertionError("unreachable")  # pragma: no cover


def print_selector(sel: Selector) -> str:
    match sel:
        case SelAll():
            return "all"
        case SelFolder(glob):
            return f"folder {_quote(glob)}"
        case SelTag(tag):
            return f"tag {tag}"
        case SelProject(key):
            return f"project {_word_or_quoted(key)}"
        case SelLabel(label):
            return f"label {label}"
        case SelBadge(badge):
            return f"badge {badge}"
        case SelId(item):
            return f"id {print_id(item)}"
        case SelIdsFrom(file):
            return f"ids from {_quote(file)}"
        case SelImport(batch):
            return f"import {batch}"
        case SelDate(key, "before", start):
            return f"{key} before {start.isoformat()}"
        case SelDate(key, "after", start):
            return f"{key} after {start.isoformat()}"
        case SelDate(key, _, start, end):
            return f"{key} from {start.isoformat()} to {end.isoformat() if end else ''}".rstrip()
        case SelWhere(prop, op, value):
            return f"where {prop} {op} {print_value(value)}"
    raise AssertionError("unreachable")  # pragma: no cover


def print_expr(expr: SelExpr) -> str:
    parts = [print_selector(expr.first)]
    for term in expr.rest:
        parts.append(("and not " if term.negated else "and ") + print_selector(term.selector))
    return " ".join(parts)


def _on(date: dt.date | None) -> str:
    return f" on {date.isoformat()}" if date else ""


def print_statement(stmt: Statement) -> str:
    """The canonical text of one statement (no comment): single spaces, strings in double quotes, dates as
    YYYY-MM-DD, ids bare unless they hold a space, ``#`` or a quote."""
    match stmt:
        case Exclude(sel, floor):
            return f"exclude {print_selector(sel)}" + (" floor" if floor else "")
        case Private(sel):
            return f"private {print_selector(sel)}"
        case Kind(sel, label):
            return f"kind {print_selector(sel)} is {label}"
        case AgentSees(agent, private, expr, exc):
            text = f"agent {agent} sees " + ("private " if private else "") + print_expr(expr)
            return text + (f" except {print_expr(exc)}" if exc else "")
        case AgentLimits(agent, limits):
            return f"agent {agent} limits " + " ".join(f"{lim.name} {lim.value}" for lim in limits)
        case Outdated(expr, repl, on):
            return (
                f"outdated {print_expr(expr)}" + (f" replaced-by {print_id(repl)}" if repl else "") + _on(on)
            )
        case Redirect(src, dst, on):
            # `redirect along TYPE` is a different statement: an item named "along" is written in quotes
            head = _quote(str(src)) if str(src) == "along" else print_id(src)
            return f"redirect {head} to {print_id(dst)}" + _on(on)
        case RedirectAlong(typ):
            return f"redirect along {typ}"
        case Expires(expr, on):
            return f"expires {print_expr(expr)} on {on.isoformat()}"
        case Keep(expr):
            return f"keep {print_expr(expr)}"
        case SetBadge(badge, expr):
            return f"badge {badge} {print_expr(expr)}"
        case ClearBadge(badge, expr):
            return f"unbadge {badge} {print_expr(expr)}"
        case SetTag(tag, expr):
            return f"tag {tag} {print_expr(expr)}"
        case ClearTag(tag, expr):
            return f"untag {tag} {print_expr(expr)}"
        case Alias(name, target):
            return f"alias {_quote(name)} is {print_id(target)}"
        case Same(first, second):
            return f"same {print_id(first)} as {print_id(second)}"
        case Pin(item, topic):
            return f"pin {print_id(item)} for {_quote(topic)}"
        case Lens(name, expr):
            return f"lens {name} {print_expr(expr)}"
        case AgentLens(agent, lens):
            return f"agent {agent} lens {lens}"
        case AgentMemory(agent, on):
            return f"agent {agent} memory {'on' if on else 'off'}"
        case Conflict(first, second):
            return f"conflict {print_id(first)} and {print_id(second)}"
        case Shortcut(name, start, steps):
            path = " ".join(
                (f"-{s.type}-> {s.label}" if s.direction == "out" else f"<-{s.type}- {s.label}")
                for s in steps
            )
            return f"shortcut {name} {start} {path}"
    raise AssertionError("unreachable")  # pragma: no cover


def print_line(line: Line) -> str:
    """One line of canonical text: the statement, two spaces, the comment."""
    stmt = print_statement(line.statement) if line.statement else ""
    if line.comment is None:
        return stmt
    tail = f"# {line.comment}" if line.comment else "#"
    return f"{stmt}  {tail}" if stmt else tail


def format_program(program: Program) -> str:
    """The canonical text of ``program``: one output line per line (blank and comment lines stay where they
    are, so line numbers in receipts and errors never move), each ending in a newline."""
    return "".join(print_line(ln) + "\n" for ln in program.lines)


# The checker --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CheckOptions:
    """What the checker knows besides the text. Everything is optional: a check with none of it still finds
    every problem the text alone shows.

    * ``origin``: ``home`` (the owner's file) or ``folder`` (a folder's own ``edgewise.rules``, whose lines
      that widen or raise rank are reported as ``held`` until the owner adopts them, 3.1 and 13.4).
    * ``schema``: the store schema, so labels, link types, properties and value kinds are checked.
    * ``known_tags``: the tags the store has (front matter and owner tags), so an unknown tag is an error.
    * ``known_agents``: the agent names the home has (``edgewise client add``).
    * ``known_lenses``: lens names defined elsewhere (the other rules file).
    * ``previous``: the program in force. With it, the checker reports what this one widens (3.6) and
      ``widen=True`` is the owner's ``--widen``. ``lift`` are the floor folders the owner lifts, one at a
      time (``rules apply --lift``).
    """

    origin: Origin = "home"
    schema: Schema | None = None
    known_tags: Collection[str] | None = None
    known_agents: Collection[str] | None = None
    known_lenses: Collection[str] = ()
    previous: Program | None = None
    widen: bool = False
    lift: Collection[str] = ()


@dataclass(frozen=True, slots=True)
class CheckResult:
    diagnostics: tuple[Diagnostic, ...]

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == "error")

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == "warning")

    @property
    def held(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == "held")

    @property
    def ok(self) -> bool:
        """True when nothing stops the file from being applied (warnings and held lines do not)."""
        return not self.errors

    def format(self) -> str:
        return "\n".join(f"{d.severity}: {d}" for d in self.diagnostics)


def is_narrowing(stmt: Statement) -> bool:
    """May this statement take effect from a folder's own file before the owner adopts it? (3.1, 13.4)
    Only lines that can take access or rank away, or add words, can: exclude, private, outdated, redirects,
    expires, the ``draft`` and ``decision`` badges, tags, aliases, ``same`` and conflicts."""
    match stmt:
        case Exclude() | Private() | Outdated() | Redirect() | RedirectAlong() | Expires():
            return True
        case SetTag() | Alias() | Same() | Conflict():
            return True
        case SetBadge(badge=badge):
            return badge in ("draft", "decision")
        case _:
            return False


class _Checker:
    def __init__(self, program: Program, opts: CheckOptions) -> None:
        self.program = program
        self.opts = opts
        self.schema = opts.schema
        self.out: list[Diagnostic] = []
        self.dropped = 0
        self.repeated: set[int] = set()  # lines that repeat an earlier line
        self.current = Span(0, 0, 0)  # the statement being checked: where a node without a position reports
        self.number = 0
        self._spans: dict[int, Span] | None = None
        self._tag_first: dict[str, int] | None = None
        self._known_closure: set[str] | None = None

    # Reporting -----------------------------------------------------------------------------------

    def add(self, severity: Severity, code: str, node: Node | Span, message: str, fix: str) -> None:
        if len(self.out) >= MAX_DIAGNOSTICS:
            self.dropped += 1
            return
        sp = node if isinstance(node, Span) else node.span
        if not sp.line:
            sp = self.current
        self.out.append(Diagnostic(severity, code, sp.line, sp.col, sp.end_col, message, fix))

    def error(self, code: str, node: Node | Span, message: str, fix: str) -> None:
        self.add("error", code, node, message, fix)

    def warn(self, code: str, node: Node | Span, message: str, fix: str) -> None:
        self.add("warning", code, node, message, fix)

    def at(self, number: int) -> Span:
        """A whole line, for a problem found across lines."""
        if self._spans is None:
            self._spans = {
                ln.number: ln.statement.span for ln in self.program.lines if ln.statement is not None
            }
        sp = self._spans.get(number)
        return sp if sp is not None and sp.line else Span(number, 1, 2)

    # Driver --------------------------------------------------------------------------------------

    def run(self) -> CheckResult:
        stmts = list(self.program.numbered())
        for number, stmt, comment in stmts:
            sp = stmt.span if stmt.span.line else Span(number, 1, 2)
            stmt = _located(stmt, sp)
            self.current, self.number = sp, number
            self.statement(stmt, comment)
        self.current = Span(0, 0, 0)
        self.duplicates(stmts)
        self.cycles(stmts)
        self.lenses(stmts)
        self.shortcuts(stmts)
        self.privates(stmts)
        if self.opts.origin == "folder":
            self.held(stmts)
        if self.opts.previous is not None:
            self.widening_problems()
        self.out.sort(key=lambda d: (d.line, d.col, d.severity != "error", d.code))
        if self.dropped:
            self.out.append(
                Diagnostic(
                    "error" if any(d.severity == "error" for d in self.out) else "warning",
                    "too-many",
                    0,
                    0,
                    0,
                    f"{self.dropped:,} more problems are not shown",
                    "fix the ones above first, then check again",
                )
            )
        return CheckResult(tuple(self.out))

    # One statement -------------------------------------------------------------------------------

    def statement(self, stmt: Statement, comment: str | None) -> None:
        match stmt:
            case Exclude(sel) | Private(sel):
                self.selector(sel)
                self.guard_all([sel], stmt, comment)
            case Kind(sel, label):
                self.selector(sel)
                self.label(label, stmt)
            case AgentSees(agent, _, expr, exc):
                self.agent(agent, stmt)
                self.expr(expr)
                if exc:
                    self.expr(exc)
            case AgentLimits(agent, limits):
                self.agent(agent, stmt)
                self.limits(limits)
            case Outdated(expr, repl, _):
                self.expr(expr)
                self.guard_all(expr.positives, stmt, comment)
                self.self_replacement(expr, repl, stmt)
            case Redirect(src, dst, _):
                self.item(src)
                self.item(dst)
                if src == dst:
                    self.error(
                        "self-reference",
                        stmt,
                        f"`{src}` is redirected to itself",
                        "point it at the item that replaces it, or delete the line",
                    )
            case RedirectAlong(typ):
                self.link_type(typ, stmt)
            case Expires(expr, _):
                self.expr(expr)
                self.guard_all(expr.positives, stmt, comment)
            case Keep(expr) | SetBadge(_, expr) | ClearBadge(_, expr) | Lens(_, expr):
                self.expr(expr)
            case SetTag(tag, expr) | ClearTag(tag, expr):
                self.tag_name(tag, stmt)
                self.expr(expr)
            case Alias(name, target):
                self.blank(name, stmt, "an alias")
                self.item(target)
            case Same(first, second):
                self.item(first)
                self.item(second)
                if first == second:
                    self.error(
                        "self-reference",
                        stmt,
                        f"`{first}` is declared the same as itself",
                        "name two different items, or delete the line",
                    )
            case Pin(item, topic):
                self.item(item)
                self.blank(topic, stmt, "a pin topic")
                if topic.startswith("tag:"):
                    t = topic[4:]
                    if not _TAG.fullmatch(t):
                        self.error(
                            "bad-tag",
                            stmt,
                            f"the pin topic `{topic}` names an invalid tag",
                            'write the topic as "tag:" and a tag like area/q4, in lower case',
                        )
            case Conflict(first, second):
                self.item(first)
                self.item(second)
                if first == second:
                    self.error(
                        "self-reference",
                        stmt,
                        f"`{first}` is in conflict with itself",
                        "name two different items, or delete the line",
                    )
            case AgentLens(agent, _):
                self.agent(agent, stmt)
            case AgentMemory(agent, _):
                self.agent(agent, stmt)
            case Shortcut():
                pass  # steps are checked together in shortcuts()

    # Names ---------------------------------------------------------------------------------------

    def label(self, label: str, node: Node) -> bool:
        if self.schema is None or label in self.schema.labels:
            return True
        self.error(
            "unknown-label",
            node,
            f"`{label}` is not a label in the store schema",
            _did_you_mean(label, self.schema.labels, "labels"),
        )
        return False

    def link_type(self, typ: str, node: Node) -> bool:
        if self.schema is None or typ in self.schema.relationships:
            return True
        self.error(
            "unknown-type",
            node,
            f"`{typ}` is not a link type in the store schema",
            _did_you_mean(typ, self.schema.relationships, "link types"),
        )
        return False

    def agent(self, agent: str, node: Node) -> None:
        known = self.opts.known_agents
        if known is not None and agent not in known:
            self.error(
                "unknown-agent",
                node,
                f"`{agent}` is not an agent this home knows",
                _did_you_mean(agent, known, "agents") + "; add it with `edgewise client add`",
            )

    def item(self, item: ItemId) -> None:
        if item.label is not None and self.schema is not None and item.label not in self.schema.labels:
            self.error(
                "unknown-label",
                item,
                f"`{item}` starts with `{item.label}`, which is not a label in the store schema",
                _did_you_mean(item.label, self.schema.labels, "labels"),
            )

    def blank(self, text: str, node: Node, what: str) -> None:
        if not text.strip():
            self.error(
                "empty-string", node, f"{what} cannot be empty", "write at least one word between the quotes"
            )

    def tag_name(self, tag: str, node: Node) -> None:
        if tag.endswith("/") or "//" in tag:
            self.error(
                "bad-tag",
                node,
                f"the tag `{tag}` has an empty part between slashes",
                "write nested tags like area/q4, with no trailing or doubled `/`",
            )

    def self_replacement(self, expr: SelExpr, repl: ItemId | None, node: Node) -> None:
        if repl is None:
            return
        self.item(repl)
        for sel in expr.positives:
            if isinstance(sel, SelId) and sel.id == repl:
                self.error(
                    "self-reference",
                    node,
                    f"`{repl}` is marked as replaced by itself",
                    "name the item that replaces it",
                )

    def limits(self, limits: tuple[Limit, ...]) -> None:
        seen: set[str] = set()
        for lim in limits:
            lo, hi = LIMIT_RANGES[lim.name]
            if lim.name in seen:
                self.error(
                    "limit-twice", lim, f"`{lim.name}` is set twice on one line", "set each limit once"
                )
            seen.add(lim.name)
            if not lo <= lim.value <= hi:
                self.error(
                    "limit-range",
                    lim,
                    f"`{lim.name} {lim.value}` is outside {lo} to {hi:,}",
                    f"use a value from {lo} to {hi:,}",
                )

    def guard_all(self, selectors: Iterable[Selector], stmt: Statement, comment: str | None) -> None:
        if comment == YES_ALL:
            return
        for sel in selectors:
            if isinstance(sel, SelAll):
                verb = print_statement(stmt).split(" ", 1)[0]
                self.error(
                    "all-needs-yes",
                    sel,
                    f"`{verb} all` would reach every item in the store, and a slip here is hard to undo",
                    f"if you mean it, end the line with `# {YES_ALL}`; otherwise name a folder, tag or label",
                )

    # Selectors -----------------------------------------------------------------------------------

    def expr(self, expr: SelExpr) -> None:
        labels = {s.label for s in expr.positives if isinstance(s, SelLabel)}
        for sel in expr.selectors:
            self.selector(sel, labels)

    def selector(self, sel: Selector, labels: Collection[str] = ()) -> None:
        match sel:
            case SelFolder(glob):
                self.glob(glob, sel)
            case SelTag(tag):
                self.tag_name(tag, sel)
                self.known_tag(tag, sel)
            case SelProject(key):
                if not key.strip():
                    self.error(
                        "empty-string",
                        sel,
                        "a project key cannot be blank",
                        "write the project key, like LDR",
                    )
            case SelLabel(label):
                self.label(label, sel)
            case SelId(item):
                self.item(item)
            case SelIdsFrom(file):
                self.relative_path(file, sel, "ids from")
            case SelDate(_, "range", start, end):
                if end is not None and end < start:
                    self.error(
                        "date-order",
                        sel,
                        f"the range runs backwards: {start.isoformat()} is after {end.isoformat()}",
                        f"swap them: from {end.isoformat()} to {start.isoformat()}",
                    )
            case SelWhere(prop, op, value):
                self.where(sel, prop, op, value, labels)
            case _:
                pass

    def glob(self, glob: str, node: Node) -> None:
        if not glob.strip():
            self.error(
                "empty-string",
                node,
                "a folder pattern cannot be empty",
                'write the folder, like folder "Work/**"',
            )
            return
        problem = _path_problem(glob)
        if problem:
            self.error(
                "bad-path",
                node,
                f"the folder pattern {_quote(glob)} {problem}",
                'write it relative to the vault root with `/` separators, like "Work/**"',
            )
            return
        if "*" not in glob and "?" not in glob and not glob.endswith("/"):
            self.warn(
                "folder-exact",
                node,
                f"{_quote(glob)} has no `*`, so it matches only an item with exactly that path",
                f"to match everything inside the folder write {_quote(glob.rstrip('/') + '/**')}",
            )

    def relative_path(self, path: str, node: Node, what: str) -> None:
        if not path.strip():
            self.error(
                "empty-string",
                node,
                f"the file name after `{what}` is empty",
                "name the file under the home's rules folder",
            )
            return
        problem = _path_problem(path)
        if problem:
            self.error(
                "bad-path",
                node,
                f"the file {_quote(path)} {problem}",
                "the file lives under the home's rules folder: write its name or a relative path inside it",
            )

    def tag_first(self) -> dict[str, int]:
        """The first line that sets each tag, and each tag's parents (``a/b`` sets ``a/b`` and ``a``)."""
        if self._tag_first is None:
            first: dict[str, int] = {}
            for number, stmt, _ in self.program.numbered():
                if isinstance(stmt, SetTag):
                    for prefix in _tag_prefixes(stmt.tag):
                        first.setdefault(prefix, number)
            self._tag_first = first
        return self._tag_first

    def known_tag(self, tag: str, node: Node) -> None:
        """A selector sees the tags the store has and the tags set by lines above it (3.5)."""
        known = self.opts.known_tags
        if not _TAG.fullmatch(tag):
            return
        if known is not None:
            if self._known_closure is None:
                self._known_closure = {p for k in known for p in _tag_prefixes(k)}
            if tag in self._known_closure:
                return
        first = self.tag_first().get(tag)
        if first is not None and first < self.number:
            return
        if first is not None:
            self.add(
                "error" if known is not None else "warning",
                "tag-order",
                node,
                f"`tag {tag}` is first set on line {first}, which is not above this line, so not seen here",
                f"move line {first} above this one"
                + ("" if known is not None else ", unless the store already has the tag"),
            )
        elif known is not None:
            self.error(
                "unknown-tag",
                node,
                f"no item has the tag `{tag}`, and no `tag {tag}` line sets it",
                _did_you_mean(tag, known, "tags") + "; check the spelling (tags are lower case)",
            )

    def where(self, node: SelWhere, prop: str, op: OpName, value: Value, labels: Collection[str]) -> None:
        is_list = isinstance(value, ListValue)
        if op == "in" and not is_list:
            self.error(
                "operator-type",
                node,
                "`in` needs a list on its right",
                f'write a list: where {prop} in ["a", "b"]',
            )
        elif op != "in" and is_list:
            self.error(
                "operator-type",
                node,
                f"a list can only be used with `in`, not `{op}`",
                f"write `where {prop} in [...]`, or compare with one value",
            )
        if isinstance(value, ListValue):
            kinds = {type(v) for v in value.items}
            if len(kinds) > 1:
                self.error(
                    "value-type",
                    node,
                    "the list mixes kinds of values",
                    "a list holds only strings, only numbers or only dates",
                )
            if not value.items:
                self.warn(
                    "empty-list",
                    node,
                    "an empty list matches nothing",
                    "list the values, or delete the line",
                )
            items: tuple[StrValue | NumValue | DateValue, ...] = value.items
        else:
            items = (value,) if not isinstance(value, ListValue) else ()
        if op == "contains" and any(not isinstance(v, StrValue) for v in items):
            self.error(
                "operator-type",
                node,
                "`contains` compares words, so its value must be a string",
                f'write it in quotes: where {prop} contains "word"',
            )
        if op in ("<", "<=", ">", ">=") and any(isinstance(v, StrValue) for v in items):
            self.error(
                "operator-type",
                node,
                f"`{op}` compares numbers and dates, not strings",
                "compare a number or a date, or use `=` or `contains` for text",
            )
        if self.schema is None:
            return
        kinds_by_label = self.prop_types(prop, labels)
        if kinds_by_label is None:
            where = f" on {', '.join(sorted(labels))}" if labels else ""
            pool = {
                p
                for lb in (labels or self.schema.labels)
                if lb in self.schema.labels
                for p in self.schema.labels[lb].properties
            }
            self.error(
                "unknown-property",
                node,
                f"`{prop}` is not a property{where} in the store schema",
                _did_you_mean(prop, pool, "properties"),
            )
            return
        types = set(kinds_by_label.values())
        for v in items:
            if all(not _value_fits(t, v, op) for t in types):
                self.error(
                    "value-type",
                    node,
                    f"`{prop}` is {_kind_phrase(types)}, so {print_value(v)} cannot be compared with it",
                    _kind_fix(types, prop),
                )
                break

    def prop_types(self, prop: str, labels: Collection[str]) -> Mapping[str, str] | None:
        assert self.schema is not None
        pool = [lb for lb in (labels or self.schema.labels) if lb in self.schema.labels]
        found = {
            lb: self.schema.labels[lb].properties[prop]
            for lb in pool
            if prop in self.schema.labels[lb].properties
        }
        return found or None

    # Across lines --------------------------------------------------------------------------------

    def duplicates(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        seen: dict[str, int] = {}
        sides: dict[tuple[str, ...], dict[str, int]] = {}
        for number, stmt, _ in stmts:
            text = print_statement(stmt)
            if text in seen:
                self.repeated.add(number)
                self.error(
                    "duplicate",
                    stmt,
                    f"this line repeats line {seen[text]}",
                    "delete one of them: two identical lines do what one does",
                )
                continue
            seen[text] = number
            for key, side, why in _contradictions(stmt):
                seen_sides = sides.setdefault(key, {})
                prior = next((n for sd, n in seen_sides.items() if sd != side), None)
                seen_sides.setdefault(side, number)
                if prior is not None:
                    self.error(
                        "conflicting",
                        stmt,
                        f"this line conflicts with line {prior}: {why}",
                        "keep the one you mean and delete the other",
                    )
        self.alias_ambiguity(stmts)
        self.limit_conflicts(stmts)

    def alias_ambiguity(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        names: dict[str, tuple[int, ItemId]] = {}
        pins: dict[str, tuple[int, ItemId]] = {}
        for number, stmt, _ in stmts:
            if isinstance(stmt, Alias):
                prior = names.get(stmt.name)
                if prior and prior[1] != stmt.target:
                    self.warn(
                        "alias-ambiguous",
                        stmt,
                        f'"{stmt.name}" is also an alias for `{prior[1]}` (line {prior[0]})',
                        "a name for two items makes both candidates; give each its own name if you mean one",
                    )
                names.setdefault(stmt.name, (number, stmt.target))
            elif isinstance(stmt, Pin):
                topic = " ".join(stmt.topic.lower().split())
                prior = pins.get(topic)
                if prior and prior[1] != stmt.item:
                    self.warn(
                        "pin-ambiguous",
                        stmt,
                        f'the topic "{stmt.topic}" is already pinned to `{prior[1]}` (line {prior[0]})',
                        "one pin applies per brief, and a tie goes to the smaller id; use other topic words",
                    )
                pins.setdefault(topic, (number, stmt.item))

    def limit_conflicts(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        seen: dict[tuple[str, str], tuple[int, int]] = {}
        for number, stmt, _ in stmts:
            if not isinstance(stmt, AgentLimits) or number in self.repeated:
                continue
            here: set[str] = set()
            for lim in stmt.limits:
                if lim.name in here:
                    continue  # set twice on one line: reported by the line's own check
                here.add(lim.name)
                key = (stmt.agent, lim.name)
                prior = seen.get(key)
                if prior is None:
                    seen[key] = (number, lim.value)
                elif prior[1] != lim.value:
                    self.error(
                        "conflicting",
                        lim,
                        f"`{lim.name}` for `{stmt.agent}` is already {prior[1]} on line {prior[0]}",
                        "set each limit once per agent",
                    )
                else:
                    self.error(
                        "duplicate",
                        lim,
                        f"`{lim.name} {lim.value}` for `{stmt.agent}` is already set on line {prior[0]}",
                        "delete the repeated limit",
                    )

    def cycles(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        for kind, edges in _edge_maps(stmts).items():
            done: set[ItemId] = set()
            for start in edges:
                if start in done:
                    continue
                path: list[ItemId] = []
                on_path: dict[ItemId, int] = {}
                cur: ItemId | None = start
                while cur is not None and cur not in done:
                    if cur in on_path:
                        loop = path[on_path[cur] :]
                        closing = max(edges[n][1] for n in loop)
                        names = " -> ".join(str(n) for n in [*loop, loop[0]])
                        self.error(
                            "cycle",
                            self.at(closing),
                            f"the {kind} lines form a loop: {names}",
                            "break the loop: an item cannot end up replaced by itself",
                        )
                        break
                    on_path[cur] = len(path)
                    path.append(cur)
                    nxt = edges.get(cur)
                    cur = nxt[0] if nxt else None
                done.update(path)
            if kind == "redirect":
                self.long_chains(edges)

    def long_chains(self, edges: dict[ItemId, tuple[ItemId, int]]) -> None:
        targets = {t for t, _ in edges.values()}
        for head in (s for s in edges if s not in targets):
            length, cur, seen = 0, head, {head}
            while cur in edges and length <= REDIRECT_CHAIN_CAP:
                cur = edges[cur][0]
                if cur in seen:
                    break
                seen.add(cur)
                length += 1
            if length > REDIRECT_CHAIN_CAP:
                self.warn(
                    "long-chain",
                    self.at(edges[head][1]),
                    f"the redirect chain from `{head}` is longer than {REDIRECT_CHAIN_CAP} steps",
                    "point the first items straight at the last one",
                )

    def lenses(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        defined = {s.name for _, s, _ in stmts if isinstance(s, Lens)} | set(self.opts.known_lenses)
        for _, stmt, _ in stmts:
            if isinstance(stmt, AgentLens) and stmt.lens not in defined:
                self.error(
                    "unknown-lens",
                    stmt,
                    f"no `lens {stmt.lens} ...` line defines the lens `{stmt.lens}`",
                    _did_you_mean(stmt.lens, defined, "lenses")
                    + f"; or add a line like `lens {stmt.lens} label Decision`",
                )

    def shortcuts(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        schema = self.schema
        for _, stmt, _ in stmts:
            if not isinstance(stmt, Shortcut):
                continue
            if schema is None:
                continue
            here = stmt.start
            ok = self.label(here, stmt)
            for step in stmt.steps:
                ok = self.label(step.label, step) and ok
                ok = self.link_type(step.type, step) and ok
                if not ok:
                    break
                rel = schema.relationships[step.type]
                src, dst = (here, step.label) if step.direction == "out" else (step.label, here)
                if src not in rel.from_ or dst not in rel.to:
                    arrow = f"-{step.type}->" if step.direction == "out" else f"<-{step.type}-"
                    want = " or ".join(rel.from_), " or ".join(rel.to)
                    self.error(
                        "shortcut-step",
                        step,
                        f"`{here} {arrow} {step.label}` is not a link the schema allows: "
                        f"{step.type} goes from {want[0]} to {want[1]}",
                        "turn the arrow around or pick the labels the link joins",
                    )
                    break
                here = step.label

    def privates(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        private_text = {print_selector(s.selector) for _, s, _ in stmts if isinstance(s, Private)}
        excluded_text = {print_selector(s.selector) for _, s, _ in stmts if isinstance(s, Exclude)}
        private_text |= excluded_text
        for _, stmt, _ in stmts:
            if isinstance(stmt, AgentSees) and stmt.private:
                texts = {print_selector(s) for s in stmt.expr.positives} | {print_expr(stmt.expr)}
                if not texts & private_text:
                    self.warn(
                        "sees-private-nothing",
                        stmt,
                        "`sees private` names a selector no `private` line here uses, so it adds nothing",
                        "use the same selector text as the `private` line it should see through",
                    )
            if isinstance(stmt, Private) and print_selector(stmt.selector) in excluded_text:
                self.warn(
                    "private-subsumed",
                    stmt,
                    "an `exclude` line with the same selector already keeps these items out entirely",
                    "delete the `private` line",
                )

    # Folder files: lines that wait -----------------------------------------------------------------

    def held(self, stmts: list[tuple[int, Statement, str | None]]) -> None:
        for _, stmt, _ in stmts:
            if not is_narrowing(stmt):
                self.add(
                    "held",
                    "held",
                    stmt,
                    f"`{_head_words(stmt)} ...` in a folder's own file waits for the owner: it can widen "
                    "what an agent sees or raise rank, so it does nothing until adopted",
                    "the owner reads it in `rules preview` and adopts it with `edgewise rules adopt`",
                )

    def widening_problems(self) -> None:
        assert self.opts.previous is not None
        if self.opts.widen:
            return
        lift = {s.rstrip("/") for s in self.opts.lift} | set(self.opts.lift)
        for w in widening(self.opts.previous, self.program):
            if w.kind == "floor-removed" and (w.subject in lift or w.subject.removesuffix("/**") in lift):
                continue
            sp = self.at(w.line) if not w.removed else Span(0, 0, 0)
            if w.kind == "floor-removed":
                self.error(
                    "floor-removed",
                    sp,
                    w.reason,
                    'a floor line is lifted one folder at a time: `edgewise rules apply --lift "<folder>"`',
                )
            else:
                self.error(
                    "widens",
                    sp,
                    w.reason,
                    "read the per-region counts in `rules preview`, then apply with `--widen`",
                )


# Helpers for the checker --------------------------------------------------------------------------


def _tag_prefixes(tag: str) -> Iterator[str]:
    """``a/b/c``, ``a/b``, ``a``: the tags an item with ``tag`` also matches in a ``tag`` selector."""
    yield tag
    while "/" in tag:
        tag = tag.rsplit("/", 1)[0]
        if tag:
            yield tag


def _head_words(stmt: Statement) -> str:
    """The words that name what a statement does: ``agent claude sees``, ``badge truth``, ``pin``."""
    words = print_statement(stmt).split(" ")
    return " ".join(words[: 3 if words[0] == "agent" else 2 if words[0] in ("badge", "unbadge") else 1])


def _located(stmt: Statement, sp: Span) -> Statement:
    return stmt if stmt.span.line else _respan(stmt, sp)


def _did_you_mean(word: str, choices: Iterable[str], plural: str) -> str:
    pool = sorted(set(choices))
    near = _near(word, pool)
    listing = ", ".join(pool[:12]) + (", ..." if len(pool) > 12 else "")
    hint = f"did you mean `{near}`? " if near else ""
    return f"{hint}the {plural} are: {listing}" if pool else f"there are no {plural} to choose from"


def _path_problem(path: str) -> str | None:
    if path.startswith("/") or re.match(r"[A-Za-z]:[\\/]", path):
        return "starts at the root of the disk"
    if "\\" in path:
        return "has a backslash"
    if ".." in path.split("/"):
        return "climbs out of its folder with `..`"
    if path.startswith("~"):
        return "starts with `~`"
    return None


def _selectors_of(stmt: Statement) -> tuple[Selector, ...]:
    match stmt:
        case Exclude(sel) | Private(sel) | Kind(sel, _):
            return (sel,)
        case AgentSees(_, _, expr, exc):
            return expr.selectors + (exc.selectors if exc else ())
        case Outdated(expr) | Expires(expr) | Keep(expr) | SetBadge(_, expr) | ClearBadge(_, expr):
            return expr.selectors
        case SetTag(_, expr) | ClearTag(_, expr) | Lens(_, expr):
            return expr.selectors
        case _:
            return ()


def _value_fits(kind: str, value: StrValue | NumValue | DateValue, op: str) -> bool:
    if kind in ("string", "text"):
        return isinstance(value, StrValue) and op in ("=", "!=", "contains", "in")
    if kind in ("int", "float"):
        return isinstance(value, NumValue) and (kind == "float" or "." not in value.text)
    if kind == "datetime":
        return isinstance(value, DateValue)
    return False  # bool: a rules line has no way to write true or false


def _kind_phrase(types: set[str]) -> str:
    names = {
        "string": "text",
        "text": "text",
        "int": "a whole number",
        "float": "a number",
        "datetime": "a date",
        "bool": "true or false",
    }
    return " or ".join(sorted({names.get(t, t) for t in types}))


def _kind_fix(types: set[str], prop: str) -> str:
    if types <= {"bool"}:
        return f"`{prop}` is true or false, which a rules line cannot compare; select on another property"
    if types <= {"string", "text"}:
        return f'compare text in quotes: where {prop} = "value" or where {prop} contains "word"'
    if types <= {"int", "float"}:
        return f"compare a number: where {prop} > 3"
    if types <= {"datetime"}:
        return f"compare a date: where {prop} < 2026-01-31"
    return "compare a value of the property's kind"


_LIFE_MSG = "`keep` and `outdated` on the same items: the later line wins, so the earlier one does nothing"


def _contradictions(stmt: Statement) -> list[tuple[tuple[str, ...], str, str]]:
    """``(key, side, why)`` for each way ``stmt`` can contradict another line: two lines with one ``key`` and
    different ``side`` conflict, and ``why`` words it. The same side twice is a union, not a conflict."""
    text = print_statement(stmt)
    match stmt:
        case Outdated(expr):
            return [(("life", print_expr(expr)), "outdated", _LIFE_MSG)]
        case Keep(expr):
            return [(("life", print_expr(expr)), "keep", _LIFE_MSG)]
        case SetBadge(badge, expr):
            found: list[tuple[tuple[str, ...], str, str]] = [
                (("badge", badge, print_expr(expr)), "set", f"`unbadge {badge}` undoes `badge {badge}`")
            ]
            if badge in TIER_BADGES:
                found.append(
                    (
                        ("tier", print_expr(expr)),
                        badge,
                        "truth, verified and draft are one field: the later line would silently win",
                    )
                )
            return found
        case ClearBadge(badge, expr):
            return [
                (("badge", badge, print_expr(expr)), "clear", f"`unbadge {badge}` undoes `badge {badge}`")
            ]
        case SetTag(tag, expr):
            return [(("tag", tag, print_expr(expr)), "set", f"`untag {tag}` undoes `tag {tag}`")]
        case ClearTag(tag, expr):
            return [(("tag", tag, print_expr(expr)), "clear", f"`untag {tag}` undoes `tag {tag}`")]
        case Redirect(src):
            return [(("redirect", str(src)), text, f"`{src}` is redirected to two places")]
        case Same(first):
            return [(("same", str(first)), text, f"`{first}` is declared the same as two items")]
        case Conflict(first, second):
            pair = tuple(sorted((str(first), str(second))))
            return [(("conflict", *pair), text, "the same pair is declared in conflict twice")]
        case Kind(sel):
            return [(("kind", print_selector(sel)), text, "the same selector is given two kinds")]
        case AgentLens(agent):
            return [(("agent-lens", agent), text, f"`{agent}` is given two lenses")]
        case AgentMemory(agent):
            return [(("agent-memory", agent), text, f"`{agent}` memory is set both ways")]
        case Shortcut(name):
            return [(("shortcut", name), text, f"the shortcut `{name}` is defined twice")]
        case Exclude(sel, floor):
            return [
                (
                    ("exclude", print_selector(sel)),
                    "floor" if floor else "plain",
                    "the same selector is both a floor line and not",
                )
            ]
        case _:
            return []


def _edge_maps(stmts: list[tuple[int, Statement, str | None]]) -> dict[str, dict[ItemId, tuple[ItemId, int]]]:
    redirects: dict[ItemId, tuple[ItemId, int]] = {}
    same: dict[ItemId, tuple[ItemId, int]] = {}
    for number, stmt, _ in stmts:
        if isinstance(stmt, Redirect) and stmt.source != stmt.target:
            redirects.setdefault(stmt.source, (stmt.target, number))
        elif isinstance(stmt, Outdated) and stmt.replaced_by is not None:
            for sel in stmt.expr.positives:
                if isinstance(sel, SelId) and sel.id != stmt.replaced_by:
                    redirects.setdefault(sel.id, (stmt.replaced_by, number))
        elif isinstance(stmt, Same) and stmt.first != stmt.second:
            same.setdefault(stmt.first, (stmt.second, number))
    return {"redirect": redirects, "same": same}


def check(program: Program, options: CheckOptions | None = None) -> CheckResult:
    """Everything wrong with ``program`` that the grammar cannot say. See ``CheckOptions``."""
    return _Checker(program, options or CheckOptions()).run()


def check_text(text: str, options: CheckOptions | None = None) -> CheckResult:
    """Parse and check in one step: the syntax problems of the bad lines and the checker's problems with the
    good ones, in line order (what ``edgewise rules check`` prints)."""
    parsed = parse_partial(text)
    problems = list(parsed.diagnostics)
    problems.extend(check(parsed.program, options).diagnostics)
    problems.sort(key=lambda d: (d.line, d.col, d.severity != "error", d.code))
    return CheckResult(tuple(problems))


# Widening (3.6) -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Widening:
    """One line a rules apply widens with: ``kind`` is ``sees-added``, ``private-removed``,
    ``exclude-removed``, ``floor-removed``, ``deny-tag-removed`` or ``limits-raised``. ``line`` is a line of
    the new file, or (``removed``) of the previous one. ``subject`` is the folder glob for floor and exclude
    lines,
    else the line's text."""

    kind: str
    line: int
    removed: bool
    subject: str
    reason: str


def _covered(new: AgentSees, old: AgentSees) -> bool:
    """Is ``new`` no broader than ``old``? Only a syntactic proof counts: the same agent, no more private
    access, every selector of ``old`` still required, every negated one still subtracted, and an ``except``
    that subtracts at least what ``old``'s did (an ``except`` with fewer ``and`` terms subtracts more)."""
    if new.agent != old.agent or (new.private and not old.private):
        return False
    if not {print_selector(s) for s in old.expr.positives} <= {print_selector(s) for s in new.expr.positives}:
        return False
    if not {print_selector(s) for s in old.expr.negatives} <= {print_selector(s) for s in new.expr.negatives}:
        return False
    if old.except_ is None:
        return True
    if new.except_ is None:
        return False
    return {print_selector(s) for s in new.except_.positives} <= {
        print_selector(s) for s in old.except_.positives
    }


COVER_CANDIDATES: Final = 64  # candidates compared per line; more is "not covered" (the safe answer)


def _sees_index(program: Program) -> dict[tuple[str, str], list[AgentSees]]:
    """``sees`` lines by agent and by their rarest required selector: a line can only cover another that still
    requires that selector, so a new line looks only among the old lines that share one of its selectors."""
    lines = [st for st in program.statements if isinstance(st, AgentSees)]
    weight: dict[str, int] = {}
    for st in lines:
        for sel in st.expr.positives:
            text = print_selector(sel)
            weight[text] = weight.get(text, 0) + 1
    index: dict[tuple[str, str], list[AgentSees]] = {}
    for st in lines:
        anchor = min((weight[print_selector(sel)], print_selector(sel)) for sel in st.expr.positives)[1]
        index.setdefault((st.agent, anchor), []).append(st)
    return index


def _covered_by_any(new: AgentSees, index: dict[tuple[str, str], list[AgentSees]]) -> bool:
    for sel in new.expr.positives:
        for old in index.get((new.agent, print_selector(sel)), ())[:COVER_CANDIDATES]:
            if _covered(new, old):
                return True
    return False


def _deny_tags(program: Program) -> set[str]:
    tags: set[str] = set()
    for stmt in program.statements:
        match stmt:
            case Private(sel) | Exclude(sel):
                tags |= {s.tag for s in [sel] if isinstance(s, SelTag)}
            case AgentSees(_, _, expr, exc):
                tags |= {s.tag for s in expr.negatives if isinstance(s, SelTag)}
                if exc:
                    tags |= {s.tag for s in exc.positives if isinstance(s, SelTag)}
    return tags


def _effective_limits(program: Program) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for stmt in program.statements:
        if isinstance(stmt, AgentLimits):
            for lim in stmt.limits:
                out[(stmt.agent, lim.name)] = lim.value
    return out


def widening(previous: Program | None, current: Program) -> tuple[Widening, ...]:
    """What applying ``current`` over ``previous`` widens (3.6): a new or broader ``sees`` line, a removed
    ``private`` or ``exclude`` line (a floor line has its own kind: only ``--lift`` removes it), a removed
    deny tag, a raised limit. ``previous`` None is an empty file, so the first ``sees`` line is new.
    Narrowing never appears here. Syntactic only: a line judged "broader" may be narrower in effect, and the
    owner then passes ``--widen`` and sees the per-region diff; a line judged "not broader" always is."""
    old = previous or Program()
    out: list[Widening] = []
    old_text = {print_statement(s): (n, s) for n, s, _ in old.numbered()}
    new_text = {print_statement(s): (n, s) for n, s, _ in current.numbered()}
    old_sees = _sees_index(old)
    for text, (n, st) in new_text.items():
        if isinstance(st, AgentSees) and text not in old_text and not _covered_by_any(st, old_sees):
            out.append(
                Widening(
                    "sees-added",
                    n,
                    False,
                    text,
                    f"this line lets `{st.agent}` see more than before",
                )
            )
    for text, (n, st) in old_text.items():
        if text in new_text:
            continue
        if isinstance(st, Private):
            out.append(
                Widening(
                    "private-removed",
                    n,
                    True,
                    text,
                    f"previous line {n} (`{text}`) made items private, and the new file no longer does",
                )
            )
        elif isinstance(st, Exclude):
            glob = st.selector.glob if isinstance(st.selector, SelFolder) else text
            if st.floor:
                out.append(
                    Widening(
                        "floor-removed",
                        n,
                        True,
                        glob,
                        f"previous line {n} (`{text}`) was a floor line, and the new file no longer has it",
                    )
                )
            else:
                out.append(
                    Widening(
                        "exclude-removed",
                        n,
                        True,
                        glob,
                        f"previous line {n} (`{text}`) kept files out of the store; the new file does not",
                    )
                )
    deny = _deny_tags(old) | _deny_tags(current)
    for text, (n, st) in old_text.items():
        if text not in new_text and isinstance(st, SetTag) and _denies(deny, st.tag):
            out.append(
                Widening(
                    "deny-tag-removed",
                    n,
                    True,
                    text,
                    f"previous line {n} (`{text}`) set `{st.tag}`, which a rule denies by",
                )
            )
    for text, (n, st) in new_text.items():
        if text not in old_text and isinstance(st, ClearTag) and _denies(deny, st.tag):
            out.append(
                Widening(
                    "deny-tag-removed",
                    n,
                    False,
                    text,
                    f"this line removes the tag `{st.tag}`, which a rule denies by",
                )
            )
    before, after = _effective_limits(old), _effective_limits(current)
    for (agent, name), value in after.items():
        prior = before.get((agent, name), LIMIT_DEFAULTS[name])  # type: ignore[index]
        if value > prior:
            line = next(
                (
                    n
                    for n, s, _ in current.numbered()
                    if isinstance(s, AgentLimits)
                    and s.agent == agent
                    and any(lim.name == name for lim in s.limits)
                ),
                1,
            )
            out.append(
                Widening(
                    "limits-raised",
                    line,
                    False,
                    f"{agent} {name} {value}",
                    f"this line raises `{name}` for `{agent}` from {prior} to {value}",
                )
            )
    out.sort(key=lambda w: (w.removed, w.line, w.kind))
    return tuple(out)


def _denies(deny: set[str], tag: str) -> bool:
    return any(tag == d or tag.startswith(d + "/") for d in deny)


# Evaluation: the interface part 2 builds on -------------------------------------------------------


class Selectable(Protocol):
    """What the evaluator of part 2 gives ``select``: the items of one region (members only, and only what the
    region's scope shows, 3.5 and 13.2) that one selector matches. ``universe`` is every member."""

    @property
    def universe(self) -> frozenset[str]: ...

    def match(self, selector: Selector) -> frozenset[str]:
        """Ids of the members ``selector`` matches. Items a selector cannot see (a hidden property, a project
        that is not a member) are simply not in the answer."""
        ...


def select(expr: SelExpr, source: Selectable) -> frozenset[str]:
    """The members ``expr`` selects: the intersection of its positive selectors, minus the union of its
    negated ones."""
    chosen = source.match(expr.first)
    for term in expr.rest:
        if not term.negated:
            chosen = chosen & source.match(term.selector)
    for term in expr.rest:
        if term.negated:
            chosen = chosen - source.match(term.selector)
    return chosen


@dataclass(frozen=True, slots=True)
class RunLine:
    """One statement in run order (3.5): folder files first, then the home file, each in line order."""

    seq: int
    file: str
    origin: Origin
    number: int
    statement: Statement
    comment: str | None


# An applied rules text may carry, beside its rules files, the text of each ``ids from`` file the lines
# use, snapshotted when the rules were applied (``ids:<name>``): the ids a line means are then part of the
# applied digest, so changing the file changes nothing until the owner applies again.
IDS_PREFIX: Final = "ids:"


def rules_files(files: Mapping[str, str]) -> list[tuple[str, str]]:
    """The rules files of an applied text, in run order (its ``ids:`` snapshots left out)."""
    return [(name, text) for name, text in files.items() if not name.startswith(IDS_PREFIX)]


def ids_files(files: Mapping[str, str]) -> dict[str, str]:
    """The ``ids from`` snapshots of an applied text: file name to text."""
    return {
        name.removeprefix(IDS_PREFIX): text for name, text in files.items() if name.startswith(IDS_PREFIX)
    }


def run_order(files: Mapping[str, str]) -> Iterator[RunLine]:
    """Parse every file of an applied rules text (``AppliedRules.files``: ``folder:<path>`` entries, then
    ``home``) and yield its statements in the order they run. Raises ``RulesError`` on a file that does not
    parse (an applied file always did)."""
    seq = 0
    for name, text in rules_files(files):
        origin: Origin = "home" if name == "home" else "folder"
        for number, stmt, comment in parse(text).numbered():
            seq += 1
            yield RunLine(seq, name, origin, number, stmt, comment)


# Evaluation (part 2): what the lifecycle lines say about one region's members -------------------------

LIFECYCLE_STATEMENTS: Final = (
    Outdated,
    Redirect,
    RedirectAlong,
    Expires,
    Keep,
    SetBadge,
    ClearBadge,
    SetTag,
    ClearTag,
    Alias,
    Same,
    Pin,
    Lens,
    Conflict,
    Shortcut,
)


def is_lifecycle(stmt: Statement) -> bool:
    """Whether a statement is evaluated per region (3.5): lifecycle, names, views and shortcuts. Import and
    access lines (and per-agent settings) are the owner's policy over the whole store instead."""
    return isinstance(stmt, LIFECYCLE_STATEMENTS)


def takes_effect(run: RunLine) -> bool:
    """Whether a line runs at all: every home line, and a folder file's narrowing lines (3.1); a folder
    line that would widen or raise rank waits for the owner (``held``)."""
    return run.origin == "home" or is_narrowing(run.statement)


_PLANS: dict[str, tuple[RunLine, ...]] = {}
_PLAN_CACHE: Final = 16


def lifecycle_lines(files: Mapping[str, str], digest: str | None = None) -> tuple[RunLine, ...]:
    """The lines of an applied text that ``evaluate`` runs, in run order: lifecycle lines that take
    effect. Parsed once per applied digest."""
    if digest is not None and digest in _PLANS:
        return _PLANS[digest]
    lines = tuple(r for r in run_order(files) if is_lifecycle(r.statement) and takes_effect(r))
    if digest is not None:
        if len(_PLANS) >= _PLAN_CACHE:
            _PLANS.pop(next(iter(_PLANS)))
        _PLANS[digest] = lines
    return lines


def shortcut_pattern(stmt: Shortcut) -> str:
    """A shortcut's pattern as its ``shortcut`` fact carries it: ``Person -MEMBER_OF-> Project <-IN_PROJECT-
    Ticket``."""
    steps = " ".join(
        (f"-{s.type}-> {s.label}" if s.direction == "out" else f"<-{s.type}- {s.label}") for s in stmt.steps
    )
    return f"{stmt.start} {steps}"


class _Emitter:
    """Builds one line's rule facts (resolve.py's contract): source ``rule``, ``seq`` the line's place in
    run order, actor ``<rules digest>:<line>``, origin ``home`` or ``folder:<path>``; values normalized as
    facts store them. A fact that would not be well formed (an alias longer than a fact holds) is left out,
    as the resolver would drop it."""

    def __init__(self, digest: str, run: RunLine) -> None:
        from .facts import HOME_RULES

        self.run = run
        self.actor = f"{digest}:{run.number}"
        self.origin = HOME_RULES if run.origin == "home" else run.file
        self.facts: list[Fact] = []

    def __call__(self, subject: str, field: str, op: str, value: str = "", on: dt.date | None = None) -> None:
        from .facts import Fact, FactError, fact_problem, normalize_at, normalize_value

        try:
            v = normalize_value(field, value) if value else ""
            at = normalize_at(on.isoformat()) if on is not None else ""
        except FactError:
            return
        f = Fact(
            seq=self.run.seq,
            source="rule",
            actor=self.actor,
            subject=subject,
            field=field,
            op=op,  # type: ignore[arg-type]
            value=v,
            at=at,
            origin=self.origin,
        )
        if fact_problem(f) is None:
            self.facts.append(f)


def run_lifecycle(
    lines: Iterable[RunLine],
    selection: Selection,
    digest: str,
    *,
    matched: dict[int, int] | None = None,
) -> list[Fact]:
    """Run lifecycle lines over one selection, in order, and return the rule facts they give. Each line's
    facts are added to the selection's fact book before the next line runs, so a ``tag`` or ``badge``
    selector sees the lines above it and never the lines below (3.5: no cycles). ``matched`` (optional)
    receives, per line ``seq``, how many items the line touched."""
    out: list[Fact] = []
    for run in lines:
        emit = _Emitter(digest, run)
        touched = _run_line(run.statement, selection, emit)
        emit.facts.sort(key=lambda f: (f.subject, f.field, f.value))
        selection.book.add(emit.facts)
        out.extend(emit.facts)
        if matched is not None:
            matched[run.seq] = touched
    return out


def _target(selection: Selection, item: ItemId) -> str:
    """A replacement's target: the member it names, else the id as written (which the resolver reads as
    a target outside the region: the same words as no target at all, 7.3)."""
    found = selection.resolve(item)
    return found if found is not None else str(item)


def _run_line(stmt: Statement, sel: Selection, emit: _Emitter) -> int:
    chosen: frozenset[str]
    m: str | None
    match stmt:
        case Outdated(expr, replaced_by, on):
            target = _target(sel, replaced_by) if replaced_by is not None else None
            chosen = select(expr, sel) - {target or ""}  # a replacement does not replace itself
            for m in sorted(chosen):
                emit(m, "status", "set", "outdated", on)
                if target is not None:
                    emit(m, "replaced_by", "set", target, on)
            return len(chosen)
        case Redirect(source, to_item, on):
            m = sel.resolve(source)
            to = _target(sel, to_item)
            if m is None or to == m:
                return 0
            emit(m, "replaced_by", "set", to, on)
            return 1
        case RedirectAlong(rel):
            newer: dict[str, str] = {}
            for a, b in sel.links(rel):  # for a -TYPE-> b, b is replaced by a; sorted, so the least a wins
                if a != b:
                    newer.setdefault(b, a)
            for b, a in sorted(newer.items()):
                emit(b, "replaced_by", "set", a)
            return len(newer)
        case Expires(expr, on):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                emit(m, "expires", "set", on.isoformat())
            return len(chosen)
        case Keep(expr):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                emit(m, "status", "set", "live")
            return len(chosen)
        case SetBadge(badge, expr):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                if badge == "decision":
                    emit(m, "decision", "set", "yes")
                else:
                    emit(m, "tier", "set", badge)
            return len(chosen)
        case ClearBadge(badge, expr):
            chosen = select(expr, sel)
            if badge == "decision":
                for m in sorted(chosen):
                    emit(m, "decision", "set", "no")
                return len(chosen)
            # A tier has no "none": the rules withdraw their word where the badge is this one, and what a
            # lower source says shows through (the owner's ``unmark`` is the same step, 2.3).
            holders = sorted(h for h in chosen if sel.book.tier(h) == badge)
            for h in holders:
                emit(h, "tier", "clear")
            return len(holders)
        case SetTag(tag, expr):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                emit(m, "tag", "add", tag)
            return len(chosen)
        case ClearTag(tag, expr):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                emit(m, "tag", "remove", tag)
            return len(chosen)
        case Alias(name, named):
            m = sel.resolve(named)
            if m is None:
                return 0
            emit(m, "alias", "add", name)
            return 1
        case Same(first, second):
            x, y = sel.resolve(first), sel.resolve(second)
            if x is None or y is None or x == y:
                return 0
            emit(x, "same_as", "set", y)
            return 1
        case Pin(item, topic):
            m = sel.resolve(item)
            if m is None:
                return 0
            emit(m, "pin", "set", topic)
            return 1
        case Lens(name, expr):
            chosen = select(expr, sel)
            for m in sorted(chosen):
                emit(m, "lens", "add", name)
            return len(chosen)
        case Conflict(first, second):
            x, y = sel.resolve(first), sel.resolve(second)
            if x is None or y is None or x == y:
                return 0
            emit(x, "conflict", "add", y)
            return 1
        case Shortcut(name, _, _):
            from .facts import shortcut_subject

            emit(shortcut_subject(name), "shortcut", "set", shortcut_pattern(stmt))
            return 1
    return 0


def evaluate(
    applied: AppliedRules,
    region: RegionContext,
    facts: Mapping[str, tuple[Fact, ...]],
    as_of: str,
) -> Sequence[Fact]:
    """The rule facts the applied rules give one region (the ``resolve.Evaluate`` contract).

    Only lifecycle lines run here (3.5), over ``region``'s members and what its scope shows
    (``select.for_region``); ``facts`` is what ``tag``, ``badge`` and ``import`` read, at ``as_of``, and
    nothing else depends on ``as_of``. A folder file's lines that would widen or raise rank do not run.
    Every fact is about a member (or a shortcut pattern). An applied text that no longer parses fails
    closed: the resolver raises, it never guesses."""
    from . import select as S
    from .log import LifecycleError

    try:
        lines = lifecycle_lines(applied.files, applied.digest)
    except RulesError as e:
        raise LifecycleError(
            "The rules in force no longer parse, so no view can be computed: run `edgewise rules check`, "
            f"then apply again. {e}"
        ) from e
    if not lines:
        return ()
    selection = S.for_region(
        region.store,
        region.scope,
        region.id,
        region.members,
        facts,
        as_of,
        ids_files=ids_files(applied.files),
    )
    return run_lifecycle(lines, selection, applied.digest)


__all__ = [
    "ALL_GUARDED",
    "BADGES",
    "DATE_KEYS",
    "IDS_PREFIX",
    "LIFECYCLE_STATEMENTS",
    "LIMITS",
    "NOSPAN",
    "OPS",
    "AgentLens",
    "AgentLimits",
    "AgentMemory",
    "AgentSees",
    "Alias",
    "CheckOptions",
    "CheckResult",
    "ClearBadge",
    "ClearTag",
    "Conflict",
    "DateValue",
    "Diagnostic",
    "Exclude",
    "Expires",
    "ItemId",
    "Keep",
    "Kind",
    "Lens",
    "Limit",
    "Line",
    "ListValue",
    "NumValue",
    "Outdated",
    "ParseResult",
    "Pin",
    "Private",
    "Program",
    "Redirect",
    "RedirectAlong",
    "RulesError",
    "RunLine",
    "Same",
    "SelAll",
    "SelBadge",
    "SelDate",
    "SelExpr",
    "SelFolder",
    "SelId",
    "SelIdsFrom",
    "SelImport",
    "SelLabel",
    "SelProject",
    "SelTag",
    "SelWhere",
    "Selectable",
    "SetBadge",
    "SetTag",
    "Shortcut",
    "Span",
    "Step",
    "StrValue",
    "Term",
    "Widening",
    "check",
    "check_text",
    "decode_source",
    "evaluate",
    "format_program",
    "ids_files",
    "is_lifecycle",
    "is_narrowing",
    "lifecycle_lines",
    "parse",
    "parse_partial",
    "print_expr",
    "print_id",
    "print_line",
    "print_selector",
    "print_statement",
    "print_value",
    "rules_files",
    "run_lifecycle",
    "run_order",
    "select",
    "shortcut_pattern",
    "takes_effect",
    "widening",
]
