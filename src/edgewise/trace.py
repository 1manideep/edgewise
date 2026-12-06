"""The question trace: how one tool call travelled through a region, as data only (spec section 12.3).

The engine holds a recorder for the length of a call and tells it what happened: the parents scored and
chosen at each level, the anchors and how each was found, the redirects followed, the shortcuts used, the
tiles opened, the items kept. When the call is done, ``finish`` hands everything through one redaction pass
and returns a typed, frozen ``Trace`` that serializes to the JSON in ``docs/trace.md``. Nothing designs how
a trace looks; this is the data a later visual reads.

A trace is shown to people, so it is a leak surface and is built to say nothing the asker could not
already see:

- Every id in it is a member of the asker's region. The pass checks each one against the member set (the
  same test as the walker's second check, ``Edgewise._member``) and drops a failure: a hidden id never
  appears, not in a list, not in a count, not as a gap. A redirect into a hidden item is ``to: null``.
  Dropping is silent in the trace and loud elsewhere: ``finish`` reports how many ids it dropped, and the
  walker adds them to the call's ``REGION_GUARD`` alarm in the receipt.
- Lists are filtered first and capped after, so a hidden item that sneaks in can neither push a visible
  one out of a list nor shift its place: the output is byte for byte what the engine would have emitted
  had the item never existed.
- Counts are over members only: clamped to the region's size, and withheld (``null``) when the owner has
  switched the brief's skipped line off (``lifecycle.skipped_line``), because then the agent is not told.
- No free text. Strings are ids, labels from the region's own scope, digests cut to 12 hex characters,
  and words from fixed lists (tool names, ``via`` kinds, stage names). There is no field for a question,
  a rule, an alias, a pin or a tag, and a value that does not fit its field is dropped and counted as
  malformed, never copied.
- Timing is the call's own, and a link's view sees it rounded to a millisecond.

Tracing changes nothing the engine returns. Every hook only appends to a list; all checking happens in
one redaction pass that cannot raise (a failure there loses the trace, never the call). ``finish`` closes
the clock and freezes the call's events; the pass runs when the trace is first needed: when a caller reads
``trace``, ``dropped``, ``malformed`` or ``failed`` on what ``finish`` returned, when ``TraceLog.traces`` or
``sessions`` is read, or at once when a subscriber or a custom sink is waiting. A call nobody asks about is
never redacted, and nothing reachable through the public API shows an event the pass has not been over. With
tracing off the engine holds ``OFF``, whose hooks do nothing, and the one rule for hook sites is: build
nothing for a hook unless ``rec.on``.

This module imports nothing from the engine, so the engine can import it anywhere.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple

from .visible import escape_id, visible

SCHEMA_VERSION = 1

TOOLS = ("brief", "find", "walk", "path", "why", "answer", "remember", "propose")
STAGES = ("plan", "parents", "search", "engine", "fields", "render")
VIA = ("key", "title", "alias", "search", "pin", "redirect")

Audience = Literal["owner", "link"]

# Caps (spec 12.3). The first is the default of ``trace.parents_per_level``.
PARENTS_PER_LEVEL = 8
MAX_PARENTS_PER_LEVEL = 32
MAX_LEVELS = 8
MAX_ANCHORS = 32
MAX_REDIRECTS = 32
MAX_SHORTCUTS = 32
MAX_SHORTCUT_VIA = 4
MAX_TILES = 64
MAX_SHOWN = 64
DIGEST_CHARS = 12
RAW_LIMIT = 1024  # events of one kind a recorder keeps; the caps above apply after filtering

MAX_ID_CHARS = 512
MAX_COUNT = 2**40
_WRITTEN_MAX = 8192
_MS_STEP = {"owner": 0.1, "link": 1.0}

_PARENT = re.compile(r"P:([0-9]{1,9})")
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
_SESSION = re.compile(r"[0-9A-Za-z_-]{1,64}")
_AGENT = re.compile(r"[\w.@+:-]{1,64}")
_REGION = re.compile(r"[\w.@+:-]{1,96}")
_DIGEST = re.compile(r"[0-9a-f]{8,128}")
_ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,63}:\S.*$"


# The JSON Schema of a trace (draft 2020-12). ``docs/trace.md`` prints it; a test keeps the two equal. ---

_ID_REF = {"type": "string", "pattern": _ID_PATTERN, "maxLength": MAX_ID_CHARS}
_COUNT_SCHEMA = {"type": "integer", "minimum": 0, "maximum": MAX_COUNT}

TRACE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://edgewise.dev/schemas/trace-v1.json",
    "title": "Edgewise question trace",
    "type": "object",
    "additionalProperties": False,
    "required": ["v", "session", "call", "tool", "agent", "region", "ms"],
    "properties": {
        "v": {"const": SCHEMA_VERSION},
        "session": {"type": "string", "pattern": "^[0-9A-Za-z_-]{1,64}$"},
        "call": {"type": "integer", "minimum": 1, "maximum": 1_000_000},
        "tool": {"enum": list(TOOLS)},
        "agent": {"type": "string", "pattern": r"^[\w.@+:-]{1,64}$"},
        "region": {"type": "string", "pattern": r"^[\w.@+:-]{1,96}$"},
        "tile_set": {"type": "string", "pattern": f"^[0-9a-f]{{8,{DIGEST_CHARS}}}$"},
        "life_digest": {"type": "string", "pattern": f"^[0-9a-f]{{8,{DIGEST_CHARS}}}$"},
        "ms": {
            "type": "object",
            "additionalProperties": False,
            "required": ["total", *STAGES],
            "properties": {k: {"type": "number", "minimum": 0} for k in ("total", *STAGES)},
        },
        "levels": {
            "type": "array",
            "maxItems": MAX_LEVELS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["depth", "scored", "chosen"],
                "properties": {
                    "depth": {"type": "integer", "minimum": 0, "maximum": MAX_LEVELS - 1},
                    "scored": {
                        "type": "array",
                        "maxItems": MAX_PARENTS_PER_LEVEL,
                        "items": {
                            "type": "array",
                            "prefixItems": [_ID_REF, {"type": "number"}],
                            "items": False,
                            "minItems": 2,
                            "maxItems": 2,
                        },
                    },
                    "chosen": {"type": "array", "maxItems": MAX_PARENTS_PER_LEVEL, "items": _ID_REF},
                },
            },
        },
        "anchors": {
            "type": "array",
            "maxItems": MAX_ANCHORS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "via"],
                "properties": {"id": _ID_REF, "via": {"enum": list(VIA)}},
            },
        },
        "redirects": {
            "type": "array",
            "maxItems": MAX_REDIRECTS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to"],
                "properties": {"from": _ID_REF, "to": {"anyOf": [_ID_REF, {"type": "null"}]}},
            },
        },
        "skipped_outdated": {"anyOf": [_COUNT_SCHEMA, {"type": "null"}]},
        "lens_masked": _COUNT_SCHEMA,
        "shortcuts": {
            "type": "array",
            "maxItems": MAX_SHORTCUTS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "from", "to", "via"],
                "properties": {
                    "name": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,47}$"},
                    "from": _ID_REF,
                    "to": _ID_REF,
                    "via": {"type": "array", "maxItems": MAX_SHORTCUT_VIA, "items": _ID_REF},
                },
            },
        },
        "tiles": {
            "type": "array",
            "maxItems": MAX_TILES,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["tile", "opened", "bytes"],
                "properties": {
                    "tile": {"type": "integer", "minimum": 0, "maximum": 2**31 - 1},
                    "opened": {"type": "boolean"},
                    "bytes": _COUNT_SCHEMA,
                },
            },
        },
        "csr": {
            "type": "object",
            "additionalProperties": False,
            "required": ["rows", "bytes"],
            "properties": {"rows": _COUNT_SCHEMA, "bytes": _COUNT_SCHEMA},
        },
        "memory_votes": _COUNT_SCHEMA,
        "shown": {"type": "array", "maxItems": MAX_SHOWN, "items": _ID_REF},
    },
}


# The typed trace ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Level:
    depth: int
    scored: tuple[tuple[str, float], ...]
    chosen: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Anchor:
    id: str
    via: str


@dataclass(frozen=True, slots=True)
class Redirect:
    from_: str
    to: str | None


@dataclass(frozen=True, slots=True)
class ShortcutUse:
    name: str
    from_: str
    to: str
    via: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TileRead:
    tile: int
    opened: bool
    bytes: int


@dataclass(frozen=True, slots=True)
class CsrRead:
    rows: int
    bytes: int


@dataclass(frozen=True, slots=True)
class Trace:
    """One redacted trace. Only ``finish`` and ``redact`` make one. Fields a call did not use are None
    (absent in the JSON): ``levels`` when no hierarchy ran; the lifecycle fields (``life_digest``,
    ``redirects``, ``skipped_outdated``, ``lens_masked``, ``shortcuts``) when no lifecycle hook was
    called; ``tile_set``, ``csr`` and ``memory_votes`` when their layer was not involved."""

    session: str
    call: int
    tool: str
    agent: str
    region: str
    ms: Mapping[str, float]
    shown: tuple[str, ...] = ()
    tile_set: str | None = None
    life_digest: str | None = None
    levels: tuple[Level, ...] | None = None
    anchors: tuple[Anchor, ...] | None = None
    redirects: tuple[Redirect, ...] | None = None
    skipped_outdated: int | None = None
    skipped_withheld: bool = False  # the count exists but may not be shown: ``skipped_outdated`` is null
    lens_masked: int | None = None
    shortcuts: tuple[ShortcutUse, ...] | None = None
    tiles: tuple[TileRead, ...] | None = None
    csr: CsrRead | None = None
    memory_votes: int | None = None
    v: int = SCHEMA_VERSION

    def to_dict(self, audience: Audience = "owner") -> dict[str, Any]:
        """The JSON shape of ``TRACE_SCHEMA``, keys in the order of spec 12.3. A link's view gets the
        stage times rounded to a millisecond; nothing else differs (rounding only removes detail)."""
        step = _MS_STEP[audience]
        d: dict[str, Any] = {
            "v": self.v,
            "session": self.session,
            "call": self.call,
            "tool": self.tool,
            "agent": self.agent,
            "region": self.region,
        }
        if self.tile_set is not None:
            d["tile_set"] = self.tile_set
        if self.life_digest is not None:
            d["life_digest"] = self.life_digest
        d["ms"] = {k: _round_ms(v, step) for k, v in self.ms.items()}
        if self.levels is not None:
            d["levels"] = [
                {"depth": lv.depth, "scored": [[i, s] for i, s in lv.scored], "chosen": list(lv.chosen)}
                for lv in self.levels
            ]
        if self.anchors is not None:
            d["anchors"] = [{"id": a.id, "via": a.via} for a in self.anchors]
        if self.redirects is not None:
            d["redirects"] = [{"from": r.from_, "to": r.to} for r in self.redirects]
        if self.skipped_outdated is not None or self.skipped_withheld:
            d["skipped_outdated"] = self.skipped_outdated
        if self.lens_masked is not None:
            d["lens_masked"] = self.lens_masked
        if self.shortcuts is not None:
            d["shortcuts"] = [
                {"name": s.name, "from": s.from_, "to": s.to, "via": list(s.via)} for s in self.shortcuts
            ]
        if self.tiles is not None:
            d["tiles"] = [{"tile": t.tile, "opened": t.opened, "bytes": t.bytes} for t in self.tiles]
        if self.csr is not None:
            d["csr"] = {"rows": self.csr.rows, "bytes": self.csr.bytes}
        if self.memory_votes is not None:
            d["memory_votes"] = self.memory_votes
        d["shown"] = list(self.shown)
        return d

    def to_json(self, audience: Audience = "owner") -> str:
        """Canonical JSON: fixed key order, no spaces, ASCII only. The same trace is the same bytes."""
        return json.dumps(self.to_dict(audience), separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _round_ms(value: float, step: float) -> float:
    return round(value, 1) if step < 1 else float(round(value))


# What the redaction pass knows about the asker ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class RegionView:
    """The asker's region, as far as the pass needs it. Build one per walker, once: it holds references,
    not copies. ``members`` is the walker's own member set (any container of ids will do).

    ``labels``: the labels the scope shows; an id with another label is dropped (None: not checked).
    ``parent_count``: how many parents the region's hierarchy holds, so ``P:<n>`` is valid for n below it.
    None means the region has no hierarchy and no ``P:`` id is accepted (fail closed).
    ``tile_count``: how many tiles the region's tile set holds (None: not checked).
    ``shortcut_names``: the names of the shortcut patterns built for the region (None: any name of the
    plain shape ``[a-z0-9_-]`` is accepted).
    """

    members: Container[str]
    size: int
    labels: frozenset[str] | None = None
    parent_count: int | None = None
    tile_count: int | None = None
    shortcut_names: frozenset[str] | None = None
    # How member ids are written, kept across calls: the member set does not change under a view, so an id
    # is checked for shape once. Emptied when it grows past ``_WRITTEN_MAX``.
    written: dict[str, str | None] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Policy:
    """Owner settings the pass obeys. ``parents_per_level`` is ``trace.parents_per_level``; ``show_counts``
    is ``lifecycle.skipped_line`` (off: the outdated count is withheld, as the agent is not told it)."""

    parents_per_level: int = PARENTS_PER_LEVEL
    show_counts: bool = True
    digest_chars: int = DIGEST_CHARS

    def __post_init__(self) -> None:
        if not 1 <= self.parents_per_level <= MAX_PARENTS_PER_LEVEL:
            raise ValueError(f"trace.parents_per_level must be 1 to {MAX_PARENTS_PER_LEVEL}.")
        if not 8 <= self.digest_chars <= 64:
            raise ValueError("digest_chars must be 8 to 64.")


# Raw events: what the hooks append. Never serialized; ``redact`` is the only way out. -------------


class RawLevel(NamedTuple):
    depth: int
    scored: tuple[tuple[str, float], ...]
    chosen: tuple[str, ...]


class RawAnchor(NamedTuple):
    id: str
    via: str


class RawRedirect(NamedTuple):
    src: str
    dst: str | None


class RawShortcut(NamedTuple):
    name: str
    src: str
    dst: str
    via: tuple[str, ...]


class RawTile(NamedTuple):
    tile: int
    nbytes: int
    opened: bool


class RawTrace:
    """What the hooks of one call appended, unchecked: plain tuples and lists. Only ``redact`` reads it."""

    __slots__ = (
        "agent",
        "anchors",
        "call",
        "csr",
        "lens",
        "lens_ids",
        "levels",
        "life",
        "life_digest",
        "memory_votes",
        "ms",
        "redirects",
        "region",
        "session",
        "shortcuts",
        "shown",
        "skipped",
        "skipped_ids",
        "tile_set",
        "tiles",
        "tool",
    )

    def __init__(
        self,
        tool: str,
        agent: str,
        region: str,
        session: str = "",
        call: int = 0,
        ms: dict[str, int] | None = None,  # nanoseconds, by stage; "total" included
        tile_set: str | None = None,
        life: bool = False,  # a lifecycle hook was called
        life_digest: str | None = None,
        levels: list[RawLevel] | None = None,
        anchors: list[RawAnchor] | None = None,
        redirects: list[RawRedirect] | None = None,
        skipped: list[Any] | None = None,  # counts as the engine gave them
        skipped_ids: list[str] | None = None,
        lens: list[Any] | None = None,
        lens_ids: list[str] | None = None,
        shortcuts: list[RawShortcut] | None = None,
        tiles: list[RawTile] | None = None,
        csr: list[tuple[Any, Any]] | None = None,
        memory_votes: list[Any] | None = None,
        shown: Sequence[str] = (),
    ) -> None:
        self.tool = tool
        self.agent = agent
        self.region = region
        self.session = session
        self.call = call
        self.ms = {} if ms is None else ms
        self.tile_set = tile_set
        self.life = life
        self.life_digest = life_digest
        self.levels = [] if levels is None else levels
        self.anchors = [] if anchors is None else anchors
        self.redirects = [] if redirects is None else redirects
        self.skipped = [] if skipped is None else skipped
        self.skipped_ids = skipped_ids
        self.lens = [] if lens is None else lens
        self.lens_ids = lens_ids
        self.shortcuts = [] if shortcuts is None else shortcuts
        self.tiles = [] if tiles is None else tiles
        self.csr = [] if csr is None else csr
        self.memory_votes = [] if memory_votes is None else memory_votes
        self.shown = shown


_RESOLVE = (
    threading.Lock()
)  # one redaction at a time: a pending result is settled once, by whoever asks first
_new = object.__new__


class Finished:
    """What ``finish`` returns: ``trace``, ``dropped``, ``malformed``, ``failed``, in that order.

    ``trace`` is None when tracing was off, or when the raw trace could not be made into a valid one (then
    ``malformed`` or ``failed`` says why). ``dropped`` is the number of ids the member check removed: the
    caller adds it to the call's ``REGION_GUARD`` alarm. It is never part of the trace, so a trace shows no
    sign that anything was dropped.

    The redaction pass runs the first time any of the four is read, or when the log is read, or at once when
    a subscriber or a custom sink is waiting for the trace; until then the call holds only its raw events,
    which nothing can reach. It runs exactly once and every way out goes through it: the four fields here,
    ``TraceLog.traces`` and ``TraceLog.sessions``, and the subscribers.
    """

    __slots__ = ("_dropped", "_failed", "_malformed", "_src", "_trace")
    _src: tuple[Any, ...] | None

    def __init__(
        self, trace: Trace | None = None, dropped: int = 0, malformed: int = 0, failed: bool = False
    ) -> None:
        self._trace = trace
        self._dropped = dropped
        self._malformed = malformed
        self._failed = failed
        self._src = None

    def _settle(self) -> None:
        with _RESOLVE:
            src = self._src
            if src is None:
                return
            try:
                done = _redact_pending(src)
            except Exception:  # a trace is never worth the call it describes
                done = Finished(None, failed=True)
            self._trace, self._dropped, self._malformed, self._failed = (
                done._trace,
                done._dropped,
                done._malformed,
                done._failed,
            )
            self._src = None

    @property
    def trace(self) -> Trace | None:
        if self._src is not None:
            self._settle()
        return self._trace

    @property
    def dropped(self) -> int:
        if self._src is not None:
            self._settle()
        return self._dropped

    @property
    def malformed(self) -> int:
        if self._src is not None:
            self._settle()
        return self._malformed

    @property
    def failed(self) -> bool:
        if self._src is not None:
            self._settle()
        return self._failed

    def __iter__(self) -> Iterator[Any]:
        yield self.trace
        yield self._dropped
        yield self._malformed
        yield self._failed

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Finished) and tuple(self) == tuple(other)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return (
            f"Finished(trace={self.trace!r}, dropped={self._dropped!r}, "
            f"malformed={self._malformed!r}, failed={self._failed!r})"
        )


NOT_TRACED = Finished(None)


# The redaction pass -------------------------------------------------------------------------------


class _Pass:
    def __init__(self, view: RegionView, policy: Policy) -> None:
        self.view = view
        self.policy = policy
        self.dropped = 0
        self.malformed = 0
        self._ok = view.written

    def member(self, x: object) -> str | None:
        """``x`` as it should be written, if it is a well-formed id of a member; else None, counted as a
        drop (a string that is not a member) or as malformed (not a string, or not shaped like an id)."""
        if not isinstance(x, str):
            self.malformed += 1
            return None
        if x not in self.view.members:
            self.dropped += 1
            return None
        done = self._ok.get(x)
        if done is None:
            if len(self._ok) >= _WRITTEN_MAX:
                self._ok.clear()
            done = self._ok[x] = self._check(x)
        if done == "":
            self.malformed += 1  # shaped wrong
            return None
        if done is None:
            self.dropped += 1  # a label the scope does not show
            return None
        return done

    def _check(self, x: str) -> str | None:
        """The written form of member ``x``, "" when it is shaped wrong, None when its label is hidden."""
        label, colon, key = x.partition(":")
        if (
            not colon
            or len(x) > MAX_ID_CHARS
            or not label.isascii()
            or not label.isidentifier()
            or not label[0].isalpha()
            or len(label) > 64
            or not key
            or key[0].isspace()
        ):
            return ""
        if self.view.labels is not None and label not in self.view.labels:
            return None
        return x if x.isascii() and x.isprintable() and "|" not in x else escape_id(x)

    def parent(self, x: object) -> str | None:
        """A parent id: ``P:<n>`` of this region's hierarchy, or a member (a natural group's own id)."""
        if isinstance(x, str) and x not in self.view.members and (m := _PARENT.fullmatch(x)):
            count = self.view.parent_count
            if count is not None and int(m.group(1)) < count:
                return x
            self.dropped += 1
            return None
        return self.member(x)

    def total(self, values: Iterable[object], *, limit: int) -> int:
        """The sum of the whole-number counts in ``values`` (others are malformed), at most ``limit``."""
        n = 0
        for x in values:
            if isinstance(x, bool) or not isinstance(x, int) or x < 0:
                self.malformed += 1
            else:
                n += x
        return min(n, limit, MAX_COUNT)

    def members_in(self, ids: Iterable[str]) -> int:
        """How many distinct members ``ids`` holds; the rest are dropped and counted."""
        seen: set[str] = set()
        for i in ids:
            if isinstance(i, str) and i in self.view.members:
                seen.add(i)
            elif isinstance(i, str):
                self.dropped += 1
            else:
                self.malformed += 1
        return len(seen)


def _plain(x: str) -> str:
    return x if x.isascii() and x.isprintable() else visible(x)


def _digest(x: object, chars: int) -> str | None:
    if isinstance(x, str) and _DIGEST.fullmatch(x):
        return x[:chars]
    return None


def _score(x: object) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return round(float(x), 6)


def redact(raw: RawTrace, view: RegionView, policy: Policy | None = None) -> Finished:
    """The one pass between the engine's events and anything that leaves the process. Filter first (every id
    a member, every value well-formed), then order, then cap. See the module notes."""
    policy = policy or Policy()
    p = _Pass(view, policy)
    ppl = policy.parents_per_level

    if raw.tool not in TOOLS:
        return Finished(None, malformed=1)
    session, agent, region = (_plain(x) for x in (raw.session, raw.agent, raw.region))
    if (
        not _SESSION.fullmatch(session)
        or not _AGENT.fullmatch(agent)
        or not _REGION.fullmatch(region)
        or not 1 <= raw.call <= 1_000_000
    ):
        return Finished(None, malformed=1)

    ms = {name: round(raw.ms.get(name, 0) / 1e6, 3) for name in ("total", *STAGES)}

    levels: list[Level] | None = None
    if raw.levels:
        levels = []
        for depth, lv_scored, lv_chosen in raw.levels:
            if len(levels) >= MAX_LEVELS:
                break
            if not isinstance(depth, int) or isinstance(depth, bool) or not 0 <= depth < MAX_LEVELS:
                p.malformed += 1
                continue
            scored: list[tuple[str, float]] = []
            seen: set[str] = set()
            for item in lv_scored:
                try:
                    pid, sc = item
                except (TypeError, ValueError):
                    p.malformed += 1
                    continue
                pid2, sc2 = p.parent(pid), _score(sc)
                if pid2 is None or pid2 in seen:
                    continue
                if sc2 is None:
                    p.malformed += 1
                    continue
                seen.add(pid2)
                scored.append((pid2, sc2))
            chosen = [c for c in dict.fromkeys(p.parent(c) for c in lv_chosen) if c is not None]
            if lv_scored and not scored:
                continue  # a level that held only ids the asker may not see is no level
            scored.sort(key=lambda t: (-t[1], t[0]))
            levels.append(Level(depth, tuple(scored[:ppl]), tuple(chosen[:ppl])))
        levels = levels or None

    anchors: list[Anchor] | None = None
    if raw.anchors:
        got: dict[str, str] = {}
        for a_id, a_via in raw.anchors:
            if a_via not in VIA:
                p.malformed += 1
                continue
            aid = p.member(a_id)
            if aid is not None and aid not in got:
                got[aid] = a_via
        anchors = [Anchor(i, v) for i, v in list(got.items())[:MAX_ANCHORS]] or None

    # What a call used is decided by the engine's own calls and by events that survived the filter, never by
    # events that were dropped: a hidden-only list must leave the trace as if nothing had been recorded.
    rs: dict[str, str | None] = {}
    for r_src, r_dst in raw.redirects:
        src = p.member(r_src)
        if src is None or src in rs:
            continue
        rs[src] = None if r_dst is None else p.member(r_dst)  # a hidden target reads as no successor
    redirects = [Redirect(a, b) for a, b in list(rs.items())[:MAX_REDIRECTS]]

    shortcuts: list[ShortcutUse] = []
    for s_name, s_src, s_dst, s_via in raw.shortcuts:
        name_ok = isinstance(s_name, str) and _NAME.fullmatch(s_name) is not None
        if name_ok and view.shortcut_names is not None:
            name_ok = s_name in view.shortcut_names
        src, dst = p.member(s_src), p.member(s_dst)
        mids = [p.member(m) for m in s_via]
        if not name_ok or len(mids) > MAX_SHORTCUT_VIA:
            p.malformed += 1
        elif src is not None and dst is not None and None not in mids:
            shortcuts.append(ShortcutUse(s_name, src, dst, tuple(m for m in mids if m is not None)))
    shortcuts = shortcuts[:MAX_SHORTCUTS]

    ids_out = p.members_in(raw.skipped_ids) if raw.skipped_ids is not None else 0
    ids_lens = p.members_in(raw.lens_ids) if raw.lens_ids is not None else 0
    n_out = min(p.total(raw.skipped, limit=view.size) + ids_out, view.size)
    n_lens = min(p.total(raw.lens, limit=view.size) + ids_lens, view.size)
    lifecycle = bool(raw.life or rs or shortcuts or raw.skipped or raw.lens or ids_out or ids_lens)

    tiles: list[TileRead] | None = None
    if raw.tiles:
        t_seen: dict[int, TileRead] = {}
        for tile, t_bytes, t_opened in raw.tiles:
            if isinstance(tile, bool) or not isinstance(tile, int) or not 0 <= tile < 2**31:
                p.malformed += 1
            elif view.tile_count is not None and tile >= view.tile_count:
                p.dropped += 1
            elif tile not in t_seen:
                before = p.malformed
                nbytes = p.total([t_bytes], limit=MAX_COUNT)
                if p.malformed == before:
                    t_seen[tile] = TileRead(tile, bool(t_opened), nbytes)
        tiles = list(t_seen.values())[:MAX_TILES] or None

    csr: CsrRead | None = None
    if raw.csr:
        csr = CsrRead(
            p.total([r for r, _ in raw.csr], limit=view.size),
            p.total([b for _, b in raw.csr], limit=MAX_COUNT),
        )

    votes = p.total(raw.memory_votes, limit=view.size) if raw.memory_votes else None

    shown: list[str] = []
    for i in dict.fromkeys(x for x in raw.shown if isinstance(x, str)):
        got_id = p.member(i)
        if got_id is not None:
            shown.append(got_id)
    shown = shown[:MAX_SHOWN]

    trace = Trace(
        session=session,
        call=raw.call,
        tool=raw.tool,
        agent=agent,
        region=region,
        ms=ms,
        shown=tuple(shown),
        tile_set=_digest(raw.tile_set, policy.digest_chars) if raw.tile_set is not None else None,
        life_digest=_digest(raw.life_digest, policy.digest_chars) if lifecycle else None,
        levels=tuple(levels) if levels is not None else None,
        anchors=tuple(anchors) if anchors is not None else None,
        redirects=tuple(redirects) if lifecycle else None,
        skipped_outdated=n_out if lifecycle and policy.show_counts else None,
        skipped_withheld=lifecycle and not policy.show_counts,
        lens_masked=n_lens if lifecycle else None,
        shortcuts=tuple(shortcuts) if lifecycle else None,
        tiles=tuple(tiles) if tiles is not None else None,
        csr=csr,
        memory_votes=votes,
    )
    return Finished(trace, dropped=p.dropped, malformed=p.malformed)


# The recorder -------------------------------------------------------------------------------------


class Recorder:
    """The recorder the engine holds when tracing is off, and the shape of every recorder. Every hook does
    nothing and returns at once. ``on`` is False: a hook site that must build something for a hook (a list
    of scored parents) does so only under ``if rec.on:``.

    ``OFF`` is the one shared instance. Hooks take values the engine already holds; they never read the
    store and never raise.
    """

    on = False
    __slots__ = ()

    def bind(self, session: str, call: int) -> None:
        """Name the call: its session id and its 1-based number in that session."""

    def stage(self, name: str) -> None:
        """Close the stage running and begin ``name`` (one of ``STAGES``)."""

    def tile_set(self, digest: str) -> None:
        """The digest of the tile set serving this call."""

    def life(self, digest: str | None = None) -> None:
        """Lifecycle is in force for this call; ``digest`` is the region's life digest."""

    def level(self, depth: int, scored: Iterable[tuple[str, float]], chosen: Iterable[str]) -> None:
        """One hierarchy level: the parents scored as ``(id, score)`` and the ids chosen."""

    def anchor(self, node_id: str, via: str) -> None:
        """An anchor and how it was found (one of ``VIA``)."""

    def redirect(self, src: str, dst: str | None) -> None:
        """An outdated item followed to its successor; ``dst`` None when none is in view."""

    def skipped(self, outdated: int) -> None:
        """A count of outdated members left out (members only: the caller's contract)."""

    def skipped_members(self, outdated_ids: Iterable[str]) -> None:
        """The same by ids; only members are counted, so it is safe by construction."""

    def lens_masked(self, n: int) -> None:
        """A count of members the lens left out."""

    def lens_masked_members(self, ids: Iterable[str]) -> None:
        """The same by ids."""

    def shortcut(self, name: str, src: str, dst: str, via: Sequence[str]) -> None:
        """A shortcut used, with the middle ids it stands for."""

    def tile(self, tile: int, nbytes: int, *, opened: bool = True) -> None:
        """A region-local tile number and the bytes read from it."""

    def csr(self, rows: int, nbytes: int) -> None:
        """Link rows read and their bytes (added up over the call)."""

    def memory_votes(self, n: int) -> None:
        """How many results path memory reordered (added up over the call)."""

    def finish(self, shown: Sequence[str] = ()) -> Finished:
        """End the call: redact, and return the trace (None here)."""
        return NOT_TRACED


OFF = Recorder()


class _Null:
    """What a recorder points at once its call is finished: late hooks land here and change nothing."""

    __slots__ = ()

    def __len__(self) -> int:
        return RAW_LIMIT * 64  # every cap in the hooks reads it as full

    def append(self, _: object) -> None:
        pass

    def extend(self, _: object) -> None:
        pass


_NULL = _Null()


class _Dead:
    """The raw trace a finished recorder points at: every list is full, every write is ignored."""

    __slots__ = ()

    def __getattr__(self, _: str) -> _Null:
        return _NULL

    def __setattr__(self, _: str, __: object) -> None:
        pass


_DEAD = _Dead()
LAZY_MAX = 512  # a call with more ids than this in one list is redacted at once, not held until it is read


def _redact_pending(src: tuple[Any, ...]) -> Finished:
    """The one place a finished call's events become a trace: close the stage clock, then redact."""
    raw, view, policy, marks, t0, now, shown = src
    acc: dict[str, int] = {}
    cur: str | None = None
    since = 0
    for name, at in marks:
        if cur is not None:
            acc[cur] = acc.get(cur, 0) + at - since
        cur, since = name, at
    if cur is not None:
        acc[cur] = acc.get(cur, 0) + now - since
    raw.ms = {**acc, "total": now - t0}
    raw.shown = shown
    return redact(raw, view, policy)


class LiveRecorder(Recorder):
    """Records one call. Hooks append plain tuples to lists and cannot raise; ``finish`` closes the clock and
    hands the events on. The redaction pass runs when the trace is first needed (see ``Finished``)."""

    on = True
    __slots__ = ("_clock", "_done", "_log", "_marks", "_policy", "_raw", "_sink", "_t0", "_view")

    def __init__(
        self,
        tool: str,
        *,
        agent: str,
        region: str,
        view: RegionView,
        policy: Policy,
        clock: Callable[[], int],
        sink: Callable[[Trace], None] | None = None,
        log: TraceLog | None = None,
    ) -> None:
        self._raw: Any = RawTrace(tool, agent, region)
        self._view = view
        self._policy = policy
        self._clock = clock
        self._sink = sink
        self._log = log
        self._marks: Any = []
        self._done = False
        self._t0 = clock()

    def bind(self, session: str, call: int) -> None:
        raw = self._raw
        raw.session = session
        raw.call = call

    def stage(self, name: str) -> None:
        """Times of one name add up across visits, so a stage another one interrupts (search inside
        plan) is told: ``stage("search")``, then ``stage("plan")`` again. The call that begins a stage
        is the one that ends the one before. One clock read per call; the sums are made when needed."""
        self._marks.append((name, self._clock()))

    def tile_set(self, digest: str) -> None:
        self._raw.tile_set = digest

    def life(self, digest: str | None = None) -> None:
        raw = self._raw
        raw.life = True
        if digest is not None:
            raw.life_digest = digest

    def level(self, depth: int, scored: Iterable[tuple[str, float]], chosen: Iterable[str]) -> None:
        levels = self._raw.levels
        if len(levels) < RAW_LIMIT:
            levels.append((depth, tuple(scored)[:RAW_LIMIT], tuple(chosen)[:RAW_LIMIT]))

    def anchor(self, node_id: str, via: str) -> None:
        anchors = self._raw.anchors
        if len(anchors) < RAW_LIMIT:
            anchors.append((node_id, via))

    def redirect(self, src: str, dst: str | None) -> None:
        redirects = self._raw.redirects
        if len(redirects) < RAW_LIMIT:
            redirects.append((src, dst))

    def skipped(self, outdated: int) -> None:
        self._raw.skipped.append(outdated)

    def skipped_members(self, outdated_ids: Iterable[str]) -> None:
        raw = self._raw
        if raw.skipped_ids is None:
            raw.skipped_ids = []
        if len(raw.skipped_ids) < RAW_LIMIT * 64:
            raw.skipped_ids.extend(outdated_ids)

    def lens_masked(self, n: int) -> None:
        self._raw.lens.append(n)

    def lens_masked_members(self, ids: Iterable[str]) -> None:
        raw = self._raw
        if raw.lens_ids is None:
            raw.lens_ids = []
        if len(raw.lens_ids) < RAW_LIMIT * 64:
            raw.lens_ids.extend(ids)

    def shortcut(self, name: str, src: str, dst: str, via: Sequence[str]) -> None:
        shortcuts = self._raw.shortcuts
        if len(shortcuts) < RAW_LIMIT:
            shortcuts.append((name, src, dst, tuple(via)))

    def tile(self, tile: int, nbytes: int, *, opened: bool = True) -> None:
        tiles = self._raw.tiles
        if len(tiles) < RAW_LIMIT:
            tiles.append((tile, nbytes, opened))

    def csr(self, rows: int, nbytes: int) -> None:
        csr = self._raw.csr
        if len(csr) < RAW_LIMIT:
            csr.append((rows, nbytes))

    def memory_votes(self, n: int) -> None:
        votes = self._raw.memory_votes
        if len(votes) < RAW_LIMIT:
            votes.append(n)

    def finish(self, shown: Sequence[str] = ()) -> Finished:
        """Close the clock and freeze the call's events: later hooks change nothing. The trace is redacted
        and handed to the sink or the log when it is first needed, at once when a subscriber or a custom
        sink waits for it. Once only; never raises."""
        if self._done:
            return NOT_TRACED
        self._done = True
        sink, log = self._sink, self._log
        try:
            now = self._clock()
            raw, marks = self._raw, self._marks
            self._raw, self._marks = _DEAD, _NULL
            kept = tuple(shown)
            fin = _new(Finished)
            fin._src = (raw, self._view, self._policy, marks, self._t0, now, kept)
            if (
                sink is None
                and log is not None
                and len(kept) <= LAZY_MAX
                and (raw.skipped_ids is None or len(raw.skipped_ids) <= LAZY_MAX)
                and (raw.lens_ids is None or len(raw.lens_ids) <= LAZY_MAX)
                and log._offer(fin, raw.session)
            ):
                return fin
        except Exception:  # a trace is never worth the call it describes
            return Finished(None, failed=True)
        trace = fin.trace
        target = sink if sink is not None else (log.add if log is not None else None)
        if trace is not None and target is not None:
            try:
                target(trace)
            except Exception:  # the log is not the call's business either; the drop count still counts
                return Finished(trace, fin.dropped, fin.malformed, failed=True)
        return fin


# Settings, the factory, and the log ---------------------------------------------------------------


class TraceLog:
    """The last ``per_session`` traces of each session, in memory, like sessions (spec 12.3). Only redacted
    ``Trace`` objects come out of it: a finished call whose trace nobody has asked for yet is held as its raw
    events (reachable by nothing public) and goes through ``redact`` before ``traces`` or ``sessions`` can
    show it, or at once when a subscriber waits. The routes of lane G2 read it: the owner sees every session,
    a link's view only the sessions of its own grant (match ``trace.agent`` and the session, as sessions are
    matched). Subscribers get each new trace as it is added (the ``/api/events`` stream)."""

    def __init__(self, per_session: int = 64, max_sessions: int = 256) -> None:
        self._per = per_session
        self._max = max_sessions
        self._by: OrderedDict[str, deque[Any]] = OrderedDict()
        self._lock = threading.Lock()
        self._subs: list[Callable[[Trace], None]] = []

    def add(self, t: Trace) -> None:
        if not isinstance(t, Trace):
            raise TypeError("Only a redacted Trace goes in the log.")
        with self._lock:
            q = self._queue(t.session)
            q.append(t)
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(t)
            except Exception:  # noqa: S112  a broken listener never reaches the call
                continue

    def _queue(self, session: str) -> deque[Any]:
        """The session's queue, made if need be, and moved to the newest place. The lock is held."""
        q = self._by.get(session)
        if q is None:
            q = self._by[session] = deque(maxlen=self._per)
            while len(self._by) > self._max:
                self._by.popitem(last=False)
        else:
            self._by.move_to_end(session)
        return q

    def _offer(self, fin: Finished, session: object) -> bool:
        """Hold a finished call's place in its session until its trace is read, so a trace nobody reads is
        never redacted. False (nothing held) when someone is waiting for the trace now, or the session is
        not a string; the caller then redacts and ``add``s. The slot is the session the recorder was told:
        a trace redaction turns down (a session that is not valid) leaves the log when it is read."""
        if type(session) is not str or self._subs:
            return False
        with self._lock:
            if self._subs:
                return False
            self._queue(session).append(fin)
        return True

    @staticmethod
    def _settle(q: deque[Any]) -> None:
        """Redact the held calls of one queue in place, in order; the ones that make no trace leave. The
        lock is held. Redaction never takes the log's lock."""
        if any(type(x) is Finished for x in q):
            kept = [t for t in (x.trace if type(x) is Finished else x for x in q) if t is not None]
            q.clear()
            q.extend(kept)

    def traces(self, session: str) -> list[Trace]:
        with self._lock:
            q = self._by.get(session)
            if q is None:
                return []
            self._settle(q)
            if not q:
                del self._by[session]
            return list(q)

    def sessions(self) -> list[str]:
        with self._lock:
            for key in list(self._by):
                # Newest first, as far as the first real trace: the rest of the session stays held.
                if not any(type(x) is not Finished or x.trace is not None for x in reversed(self._by[key])):
                    del self._by[key]
            return list(self._by)

    def subscribe(self, fn: Callable[[Trace], None]) -> Callable[[], None]:
        """Call ``fn(trace)`` for each trace added; returns the function that stops it."""
        with self._lock:
            self._subs.append(fn)

        def stop() -> None:
            with self._lock:
                if fn in self._subs:
                    self._subs.remove(fn)

        return stop


class Tracer:
    """One per walker. ``begin`` gives the call's recorder: ``OFF`` when ``trace.enabled`` is off."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        policy: Policy | None = None,
        log: TraceLog | None = None,
        clock: Callable[[], int] = time.perf_counter_ns,
    ) -> None:
        self.enabled = enabled
        self.policy = policy or Policy()
        self.log = log if log is not None else TraceLog()
        self._clock = clock

    @classmethod
    def from_settings(
        cls,
        settings: Mapping[str, Any] | None = None,
        *,
        skipped_line: bool = True,
        log: TraceLog | None = None,
        clock: Callable[[], int] = time.perf_counter_ns,
    ) -> Tracer:
        """``settings`` as ``edgewise.toml`` flattens them: ``trace.enabled`` ("on", "off" or a bool) and
        ``trace.parents_per_level``. ``skipped_line`` is ``lifecycle.skipped_line``."""
        s = settings or {}
        raw = s.get("trace.enabled", True)
        if raw in ("on", True):
            enabled = True
        elif raw in ("off", False):
            enabled = False
        else:
            raise ValueError("trace.enabled must be on or off.")
        ppl = s.get("trace.parents_per_level", PARENTS_PER_LEVEL)
        if isinstance(ppl, bool) or not isinstance(ppl, int):
            raise ValueError("trace.parents_per_level must be a whole number.")
        return cls(
            enabled=enabled,
            policy=Policy(parents_per_level=ppl, show_counts=skipped_line),
            log=log,
            clock=clock,
        )

    def begin(self, tool: str, *, agent: str, region: str, view: RegionView) -> Recorder:
        if not self.enabled:
            return OFF
        return LiveRecorder(
            tool,
            agent=agent,
            region=region,
            view=view,
            policy=self.policy,
            clock=self._clock,
            log=self.log,
        )


__all__ = [
    "NOT_TRACED",
    "OFF",
    "SCHEMA_VERSION",
    "STAGES",
    "TOOLS",
    "TRACE_SCHEMA",
    "VIA",
    "Anchor",
    "Audience",
    "CsrRead",
    "Finished",
    "Level",
    "LiveRecorder",
    "Policy",
    "RawTrace",
    "Recorder",
    "Redirect",
    "RegionView",
    "ShortcutUse",
    "TileRead",
    "Trace",
    "TraceLog",
    "Tracer",
    "redact",
]
