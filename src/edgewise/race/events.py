"""The race's server-sent events, one typed class per event (documented in docs/race-events.md).

Every event carries ``race`` (the race id), ``side`` (``"folder"``, ``"edgewise"`` or ``null`` for the
race itself), ``seq`` (a counter over the whole race, from 1) and ``t`` (seconds on the server's
monotonic clock since the race's start instant, the same zero for both sides). ``t`` is stamped where
the event happens, not where it is read, so a slow reader cannot skew a clock.

On the wire an event is ``id: <seq>``, ``event: <name>`` and ``data: <json of the fields>``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from typing import Any, ClassVar, Final

FOLDER: Final = "folder"
EDGEWISE: Final = "edgewise"
SIDES: Final = (FOLDER, EDGEWISE)

# How a side ended: the ``status`` of its ``done`` event.
STATUSES: Final = (
    "answered",  # the model finished its answer
    "max_turns",  # the turn limit was reached before an answer
    "budget_tokens",
    "budget_dollars",
    "budget_seconds",
    "max_output",  # the model's reply was cut at the output limit
    "refused",  # the model declined (a safety stop)
    "error",  # a failure on the way (see the side's ``error`` event)
    "cancelled",  # the visitor left; only in the record, never sent
)


@dataclass(frozen=True)
class Event:
    name: ClassVar[str] = ""
    race: str = ""
    side: str | None = None
    seq: int = 0
    t: float = 0.0

    def data(self) -> dict[str, Any]:
        return asdict(self)

    def wire(self) -> str:
        body = json.dumps(self.data(), ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.seq}\nevent: {self.name}\ndata: {body}\n\n"


@dataclass(frozen=True)
class Start(Event):
    """First event: what is about to run, and the limits and prices it runs under."""

    name: ClassVar[str] = "start"
    question: str = ""
    mode: str = "fair"
    model: str = ""
    effort: str = ""
    cache: bool = True
    budget: dict[str, Any] = field(default_factory=dict)
    prices: dict[str, Any] = field(default_factory=dict)
    sides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Turn(Event):
    """A request to the model leaves (turn 1 is the first)."""

    name: ClassVar[str] = "turn"
    turn: int = 1


@dataclass(frozen=True)
class Thinking(Event):
    """The model's hidden reasoning starts or stops (its text is never sent; its tokens are billed)."""

    name: ClassVar[str] = "thinking"
    turn: int = 1
    phase: str = "start"  # "start" or "stop"


@dataclass(frozen=True)
class Brief(Event):
    """The Edgewise side's brief was built: its own segment of the clock, before the model call."""

    name: ClassVar[str] = "brief"
    ms: float = 0.0
    chars: int = 0
    items: int = 0
    text: str = ""


@dataclass(frozen=True)
class ToolCall(Event):
    name: ClassVar[str] = "tool_call"
    turn: int = 1
    call_id: str = ""
    tool: str = ""
    input: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult(Event):
    """A tool finished. Only sizes are sent: what the model read stays on the server."""

    name: ClassVar[str] = "tool_result"
    turn: int = 1
    call_id: str = ""
    tool: str = ""
    ok: bool = True
    bytes: int = 0
    chars: int = 0
    items: int = 0  # files named or shown
    ms: float = 0.0


@dataclass(frozen=True)
class Text(Event):
    """A piece of the model's reply. ``chars`` is the length of this turn's reply so far."""

    name: ClassVar[str] = "text"
    turn: int = 1
    delta: str = ""
    chars: int = 0


@dataclass(frozen=True)
class UsageEvent(Event):
    """Token counts from the API. ``final`` is false for the part known at the start of a request (the
    input, with output 0) and true once the request's output is counted."""

    name: ClassVar[str] = "usage"
    turn: int = 1
    final: bool = False
    usage: dict[str, int] = field(default_factory=dict)  # this request
    total: dict[str, int] = field(default_factory=dict)  # this side so far, this request included
    raw: dict[str, Any] = field(default_factory=dict)  # the API's usage object, as received


@dataclass(frozen=True)
class CostEvent(Event):
    """Dollars: usage times the pinned price table. Sent with every usage event."""

    name: ClassVar[str] = "cost"
    turn: int = 1
    final: bool = False
    turn_usd: float = 0.0
    total_usd: float = 0.0


@dataclass(frozen=True)
class Done(Event):
    """A side is finished (for any reason)."""

    name: ClassVar[str] = "done"
    status: str = "answered"
    reason: str = ""
    stop_reason: str | None = None
    elapsed: float = 0.0
    turns: int = 0
    tool_calls: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    model: str = ""
    answer: str = ""


@dataclass(frozen=True)
class ErrorEvent(Event):
    """Something failed. ``side`` is null for a failure of the whole race. ``fatal`` means the side (or
    race) ended; a fatal error is followed by a ``done`` for the side."""

    name: ClassVar[str] = "error"
    code: str = ""
    message: str = ""
    retryable: bool = False
    fatal: bool = True


@dataclass(frozen=True)
class RaceDone(Event):
    """Last event: both sides are finished."""

    name: ClassVar[str] = "race_done"
    elapsed: float = 0.0
    statuses: dict[str, str] = field(default_factory=dict)
    cost_usd: dict[str, float] = field(default_factory=dict)
    tokens: dict[str, int] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)
    ratios: dict[str, float] | None = None  # folder / edgewise, only when both sides answered
    receipt: str = ""


EVENT_TYPES: Final[tuple[type[Event], ...]] = (
    Start,
    Turn,
    Thinking,
    Brief,
    ToolCall,
    ToolResult,
    Text,
    UsageEvent,
    CostEvent,
    Done,
    ErrorEvent,
    RaceDone,
)
EVENT_NAMES: Final = tuple(e.name for e in EVENT_TYPES)


def own_fields(kind: type[Event]) -> list[str]:
    """The fields of ``kind`` beyond the five every event has."""
    common = {f.name for f in fields(Event)}
    return [f.name for f in fields(kind) if f.name not in common]


def keepalive() -> str:
    """A comment line: keeps proxies from closing a quiet stream, and is ignored by readers."""
    return ": still here\n\n"
