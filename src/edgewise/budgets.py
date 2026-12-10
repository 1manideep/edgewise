"""Budgets: how often a role may call each tool, at which hours, and how much its model may spend.

A grant can carry a budget (``Budget``) beside its scope's read limits. ``tools`` names Edgewise tools and,
for each, a number of calls in a sliding window (``calls`` per ``per``: at most 10 calls in any hour), a
window of UTC hours (``hours``, which may wrap midnight), or both. ``model`` names the model the role runs
on and its pool: every role whose grant names the same pool shares one budget of calls and characters in
a sliding window. The budget is pinned in the signed token like the scope (grants.py): the token carries
its digest as an argument constraint, so a grant file whose budget was edited, added or taken away does
not verify.

The guard (``BudgetGuard``) is the policy check before dispatch. It holds a Relate graph in memory, built
from the verified grant and nothing else, in the shape of the crew org chart (crew.py):

    (:Role {agent, scope})-[:MAY_USE_TOOL {calls, per, start, end}]->(:Tool {name})
    (:Role)-[:USES_MODEL {calls, chars, per}]->(:Model {name, pool})
    (:Token {id})-[:HELD_BY]->(:Role)            each token of the grant's chain
    (:Token {id})-[:SHARES]->(:Model)            each token of a grant in the same pool
    (:Call {at, chars, tool})-[:UNDER]->(:Token)  the calls that count, read from the audit log

``check`` runs one Cypher statement on that graph and either returns what the call may spend or raises
``OverBudget`` with one sentence for the agent. The calls come from the home's ``audit.jsonl``, read on
from where the last check stopped: every server of the home appends to that one chain, so calls made by
other processes count too. A call counts when its RESULT receipt is under a token of the grant's chain
(tool budgets) or of any verified grant in the home whose budget names the same pool (the model budget),
whatever its reason, except the budget refusal itself (``OVER_BUDGET``). A call Ratchet denied never ran
and leaves no RESULT. Calls older than the longest window are pruned.

Times are the audit entries' own (``time.time`` when each was written), and the guard reads the same
clock unless it is given one. A log that cannot be read refuses the call: the budget could not be
checked, so it is not spent.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any

import relate
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    from .grants import Grant, Home

OVER_BUDGET = "OVER_BUDGET"  # the receipt reason of a call the budget refused
KINDS = ("calls", "hours", "model_calls", "model_chars", "unchecked")
SPAN = re.compile(r"(\d{1,4})([dhm])")  # as ratchet.parse_since reads a span: 90m, 24h, 7d
UNIT_SECONDS = {"m": 60, "h": 3600, "d": 86400}
MIN_SPAN = 60
MAX_SPAN = 31 * 86400
HOURS = re.compile(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)")
MAX_CALLS = 1_000_000
MAX_CHARS = 1_000_000_000
UNCHECKED = "This role's budget could not be checked, so the call was refused; try again in a moment."
PRUNE_EVERY = 60.0  # seconds of the clock between prunes of calls that left every window

Calls = Annotated[int, Field(strict=True, ge=1, le=MAX_CALLS)]
Chars = Annotated[int, Field(strict=True, ge=1, le=MAX_CHARS)]


def span_seconds(text: str) -> int:
    """``90m``, ``24h`` or ``7d`` in seconds, from 1 minute to 31 days."""
    m = SPAN.fullmatch(text) if isinstance(text, str) else None
    if m is None or int(m.group(1)) == 0:
        raise ValueError(f"{text!r} is not a time span like 90m, 24h or 7d")
    seconds = int(m.group(1)) * UNIT_SECONDS[m.group(2)]
    if not MIN_SPAN <= seconds <= MAX_SPAN:
        raise ValueError(f"{text!r} is not between 1 minute and 31 days")
    return seconds


def hours_minutes(text: str) -> tuple[int, int]:
    """``09:00-17:00`` as the minutes of the UTC day it starts and ends at."""
    m = HOURS.fullmatch(text) if isinstance(text, str) else None
    if m is None:
        raise ValueError(f"{text!r} is not a window of UTC hours like 09:00-17:00")
    start = int(m.group(1)) * 60 + int(m.group(2))
    end = int(m.group(3)) * 60 + int(m.group(4))
    if start == end:
        raise ValueError(f"{text!r} starts and ends at the same minute")
    return start, end


class ToolBudget(BaseModel):
    """One tool's budget: ``calls`` per ``per`` (a sliding window), UTC ``hours``, or both."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    calls: Calls | None = None
    per: str | None = None
    hours: str | None = None

    @field_validator("per")
    @classmethod
    def _per(cls, value: str | None) -> str | None:
        if value is not None:
            span_seconds(value)
        return value

    @field_validator("hours")
    @classmethod
    def _hours(cls, value: str | None) -> str | None:
        if value is not None:
            hours_minutes(value)
        return value

    @model_validator(mode="after")
    def _whole(self) -> ToolBudget:
        if self.calls is None and self.hours is None:
            raise ValueError("a tool budget needs calls, hours or both")
        if (self.calls is None) != (self.per is None):
            raise ValueError("calls and per come together")
        return self


class ModelBudget(BaseModel):
    """The model a role runs on, and the budget its pool shares: ``calls``, ``chars`` or both, per ``per``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[str, Field(strict=True, min_length=1, max_length=200)]
    pool: Annotated[str, Field(strict=True, min_length=1, max_length=200)]
    chars: Chars | None = None
    calls: Calls | None = None
    per: str

    @field_validator("per")
    @classmethod
    def _per(cls, value: str) -> str:
        span_seconds(value)
        return value

    @model_validator(mode="after")
    def _whole(self) -> ModelBudget:
        if self.chars is None and self.calls is None:
            raise ValueError("a model budget needs chars, calls or both")
        return self


class Budget(BaseModel):
    """What a grant may spend beyond its scope's read limits. Pinned in the token by ``digest``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tools: dict[str, ToolBudget] = {}
    model: ModelBudget | None = None

    @field_validator("tools")
    @classmethod
    def _tools(cls, value: dict[str, ToolBudget]) -> dict[str, ToolBudget]:
        from .grants import KNOWN_TOOLS  # here, not at import: grants.py imports this module

        unknown = sorted(t for t in value if t not in KNOWN_TOOLS)
        if unknown:
            raise ValueError(f"{', '.join(unknown)} is not an Edgewise tool")
        return value

    @model_validator(mode="after")
    def _whole(self) -> Budget:
        if not self.tools and self.model is None:
            raise ValueError("a budget names at least one tool or a model")
        return self

    def canonical(self) -> str:
        """Sorted, compact JSON, with unset fields left out: what the digest is taken over."""
        return json.dumps(
            self.model_dump(mode="json", exclude_none=True), sort_keys=True, separators=(",", ":")
        )

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()

    @property
    def longest(self) -> int:
        """The longest sliding window, in seconds: older calls never count. 0 when none has one."""
        spans = [span_seconds(t.per) for t in self.tools.values() if t.per is not None]
        if self.model is not None:
            spans.append(span_seconds(self.model.per))
        return max(spans, default=0)


class OverBudget(Exception):
    """The budget refuses this call. ``kind`` is one of ``KINDS``; the message is the agent's sentence."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(message)


@dataclass(frozen=True)
class Allowance:
    """What a call the budget let through may spend: the characters left in the model pool, if it has a
    character budget."""

    chars_left: int | None = None


def _wall() -> float:
    return time.time()  # looked up on each call, so the guard reads the clock the audit entries carry


def _count(n: int | None, word: str) -> str:
    """``1 call``, ``10 calls``."""
    return f"{n} {word}{'' if n == 1 else 's'}"


# How each refusal's sentence starts. A receipt keeps the sentence, not the kind, so these tell the kinds
# apart when the receipts are read back (crew.py counts a tool's refusals and a pool's with them).
SAID_CALLS = "This role's budget for {tool} is "  # kind calls
SAID_HOURS = "This role may call {tool} only between "  # kind hours
SAID_MODEL = "This role's budget for its model "  # kinds model_calls and model_chars


def _used(head: str, limit: str, per: str | None, at: float, now: float) -> str:
    """The sentence for a used-up window: which budget, and when the next call is allowed."""
    return f"{head}{limit} per {per} and all are used; the next call is allowed after {when(at, now)}."


def when(at: float, now: float) -> str:
    """``14:05 UTC``, or ``2026-12-10 14:05 UTC`` on another day than ``now``: the minute at or after
    ``at``."""
    moment = datetime.fromtimestamp(math.ceil(at / 60) * 60, UTC)
    if moment.date() == datetime.fromtimestamp(now, UTC).date():
        return f"{moment:%H:%M} UTC"
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def next_start(start: int, now: float) -> float:
    """When the window of hours starting at minute ``start`` of the UTC day next opens after ``now``."""
    day = math.floor(now / 86400) * 86400
    at = day + start * 60
    return at if at > now else at + 86400


# One statement per check: the role's budget for the tool, its model's, and the calls in each window.
CHECK = """
MATCH (r:Role)
OPTIONAL MATCH (r)-[u:MAY_USE_TOOL]->(:Tool {name: $tool})
OPTIONAL MATCH (r)-[m:USES_MODEL]->(model:Model)
CALL {
  WITH r, u
  OPTIONAL MATCH (r)<-[:HELD_BY]-(:Token)<-[:UNDER]-(c:Call {tool: $tool})
  WHERE u IS NOT NULL AND u.per IS NOT NULL AND c.at > $now - u.per
  WITH c ORDER BY c.at
  RETURN collect(c.at) AS tool_calls
}
CALL {
  WITH model, m
  OPTIONAL MATCH (model)<-[:SHARES]-(:Token)<-[:UNDER]-(c:Call)
  WHERE m IS NOT NULL AND c.at > $now - m.per
  WITH c ORDER BY c.at
  RETURN collect(CASE WHEN c IS NULL THEN null ELSE [c.at, c.chars] END) AS model_calls
}
WITH u, m, tool_calls, model_calls,
     reduce(spent = 0, x IN model_calls | spent + x[1]) AS chars_spent
RETURN u IS NOT NULL AS budgeted, u.calls AS calls, u.per AS per, u.start AS start, u.end AS end,
       CASE
         WHEN u IS NULL OR u.start IS NULL THEN true
         WHEN u.start < u.end THEN $minute >= u.start AND $minute < u.end
         ELSE $minute >= u.start OR $minute < u.end
       END AS in_hours,
       u.calls IS NULL OR size(tool_calls) < u.calls AS calls_ok,
       tool_calls,
       m.calls AS model_calls_max, m.chars AS model_chars_max, m.per AS model_per,
       m.calls IS NULL OR size(model_calls) < m.calls AS model_calls_ok,
       CASE WHEN m.chars IS NULL THEN null ELSE m.chars - chars_spent END AS chars_left,
       model_calls
"""

APPEND = """
UNWIND $rows AS row
MERGE (t:Token {id: row.token})
CREATE (c:Call {at: row.at, chars: row.chars, tool: row.tool})-[:UNDER]->(t)
"""


class BudgetGuard:
    """The budget check before a call, on a private in-memory view of one grant's budget (see the module
    docstring). Not thread-safe: a walker calls it from its own thread."""

    def __init__(self, home: Home, grant: Grant, clock: Callable[[], float] | None = None) -> None:
        budget = grant.budget
        if budget is None:
            raise ValueError("This grant has no budget to guard.")
        self.home = home
        self.grant = grant
        self.budget = budget
        self._clock = clock if clock is not None else _wall
        self._longest = budget.longest
        self._log = home.audit_path
        self._offset = 0
        self._file: tuple[int, int] | None = None  # the log's (device, inode) when last read
        self._grants: object = None  # the grants folder's signature when last scanned
        self._pool: set[str] = set()
        self._pruned = -math.inf
        self._db = relate.connect(":memory:")
        self._build()

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> BudgetGuard:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return [dict(row) for row in self._db.execute(cypher, params or {})]

    def _build(self) -> None:
        g, b = self.grant, self.budget
        self._run("CREATE (:Role {agent: $agent, scope: $scope})", {"agent": g.agent, "scope": g.scope_id})
        rows = []
        for name, t in sorted(b.tools.items()):
            props: dict[str, Any] = {}
            if t.calls is not None and t.per is not None:
                props |= {"calls": t.calls, "per": span_seconds(t.per)}
            if t.hours is not None:
                props["start"], props["end"] = hours_minutes(t.hours)
            rows.append({"name": name, "props": props})
        if rows:
            self._run(
                "MATCH (r:Role) UNWIND $rows AS row CREATE (r)-[u:MAY_USE_TOOL]->(:Tool {name: row.name}) "
                "SET u = row.props",
                {"rows": rows},
            )
        if b.model is not None:
            m = b.model
            props = {"per": span_seconds(m.per)}
            props |= {k: v for k, v in (("calls", m.calls), ("chars", m.chars)) if v is not None}
            self._run(
                "MATCH (r:Role) CREATE (r)-[u:USES_MODEL]->(:Model {name: $name, pool: $pool}) "
                "SET u = $props",
                {"name": m.name, "pool": m.pool, "props": props},
            )
        self._run(
            "MATCH (r:Role) UNWIND $ids AS id MERGE (t:Token {id: id}) CREATE (t)-[:HELD_BY]->(r)",
            {"ids": list(g.token.chain)},
        )
        if b.model is not None:
            self._share(set(g.token.chain))

    def _share(self, ids: set[str]) -> None:
        """Count the calls under ``ids`` against the model pool from now on, and those already read."""
        new = sorted(ids - self._pool)
        if new:
            self._run(
                "MATCH (m:Model) UNWIND $ids AS id MERGE (t:Token {id: id}) MERGE (t)-[:SHARES]->(m)",
                {"ids": new},
            )
            self._pool.update(new)

    # Keeping the view current ---------------------------------------------------------------------------

    def _scan_pool(self) -> None:
        """Add the tokens of every verified grant in the home whose budget names this pool, when the grants
        folder changed since the last scan."""
        from .grants import scan_grants

        model = self.budget.model
        assert model is not None
        folder = self.home.root / "grants"
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name) if folder.is_dir() else []
            sig = tuple((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in entries)
        except FileNotFoundError:
            sig = ()
        if sig == self._grants:
            return
        good, _ = scan_grants(self.home)
        ids = {
            token_id
            for g in good
            if g.budget is not None and g.budget.model is not None and g.budget.model.pool == model.pool
            for token_id in g.token.chain
        }
        self._share(ids)
        self._grants = sig

    def _tail(self, now: float) -> None:
        """Read the log from where the last read stopped, and add the calls that count."""
        cutoff = now - self._longest
        keep_all = self.budget.model is not None  # a pool grant may be found after its calls were read
        mine = set(self.grant.token.chain)
        with self._log.open("rb") as fh:
            st = os.fstat(fh.fileno())
            ident = (st.st_dev, st.st_ino)
            if ident != self._file or st.st_size < self._offset:
                # A new or shortened log: read it again from the start.
                self._run("MATCH (c:Call) DETACH DELETE c")
                self._offset, self._file = 0, ident
            fh.seek(self._offset)
            data = fh.read()
        end = data.rfind(b"\n") + 1  # a line still being written is read next time
        rows: list[dict[str, Any]] = []
        for line in data[:end].splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("decision") != "RESULT" or rec.get("reason_code") == OVER_BUDGET:
                continue
            at = float(rec["timestamp"])
            token = str(rec["token_id"])
            if at <= cutoff or not (keep_all or token in mine):
                continue
            body = json.loads(rec["args_digest"])
            chars = body.get("chars", 0) if isinstance(body, dict) else 0
            rows.append({"token": token, "at": at, "chars": int(chars), "tool": str(rec["tool_name"])})
        if rows:
            self._run(APPEND, {"rows": rows})
        self._offset += end
        if now - self._pruned >= PRUNE_EVERY:
            self._run("MATCH (c:Call) WHERE c.at <= $cutoff DETACH DELETE c", {"cutoff": cutoff})
            self._pruned = now

    # The check ----------------------------------------------------------------------------------------

    def check(self, tool: str) -> Allowance:
        """The budget's verdict on a call to ``tool`` now: what it may spend, or ``OverBudget``."""
        now = float(self._clock())
        try:
            if self.budget.model is not None:
                self._scan_pool()
            if self._longest:
                self._tail(now)
            minute = int(now % 86400 // 60)
            row = self._run(CHECK, {"tool": tool, "now": now, "minute": minute})[0]
        except Exception as e:  # fail closed: a budget that cannot be read is not spent
            raise OverBudget("unchecked", UNCHECKED) from e
        return self._verdict(tool, row, now)

    def _verdict(self, tool: str, row: dict[str, Any], now: float) -> Allowance:
        spec = self.budget.tools.get(tool)
        if not row["in_hours"]:
            assert spec is not None
            assert spec.hours is not None
            start, end = hours_minutes(spec.hours)
            raise OverBudget(
                "hours",
                f"{SAID_HOURS.format(tool=tool)}{start // 60:02d}:{start % 60:02d} and "
                f"{end // 60:02d}:{end % 60:02d} UTC; the next call is allowed after "
                f"{when(next_start(start, now), now)}.",
            )
        if not row["calls_ok"]:
            assert spec is not None
            ats = [float(a) for a in row["tool_calls"]]
            at = ats[len(ats) - int(row["calls"])] + float(row["per"])
            raise OverBudget(
                "calls",
                _used(SAID_CALLS.format(tool=tool), _count(spec.calls, "call"), spec.per, at, now),
            )
        model = self.budget.model
        calls = [(float(a), int(c)) for a, c in (x for x in row["model_calls"] if x is not None)]
        if not row["model_calls_ok"]:
            assert model is not None
            at = calls[len(calls) - int(row["model_calls_max"])][0] + float(row["model_per"])
            raise OverBudget(
                "model_calls",
                _used(f"{SAID_MODEL}{model.name} is ", _count(model.calls, "call"), model.per, at, now),
            )
        left = row["chars_left"]
        if left is not None and int(left) <= 0:
            assert model is not None
            spent, at = sum(c for _, c in calls), now
            for a, c in calls:
                spent -= c
                if spent < int(row["model_chars_max"]):
                    at = a + float(row["model_per"])
                    break
            raise OverBudget(
                "model_chars",
                _used(f"{SAID_MODEL}{model.name} is ", _count(model.chars, "character"), model.per, at, now),
            )
        return Allowance(chars_left=None if left is None else int(left))


__all__ = [
    "KINDS",
    "OVER_BUDGET",
    "SAID_CALLS",
    "SAID_HOURS",
    "SAID_MODEL",
    "Allowance",
    "Budget",
    "BudgetGuard",
    "ModelBudget",
    "OverBudget",
    "ToolBudget",
    "span_seconds",
]
