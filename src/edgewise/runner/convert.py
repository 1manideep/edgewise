"""One side's stream-json, turned into the steps the page plays, as the events arrive.

Claude Code's ``--output-format stream-json --verbose --include-partial-messages`` writes one JSON object
per line:

  system/init       the session's tools and MCP servers (and whether each connected)
  stream_event      the raw model stream: message_start (input usage), message_delta (the final output
                    usage), message_stop
  assistant         a model message's content blocks (text, tool_use), several events per message
  user              tool results (tool_use_id, content, is_error)
  rate_limit_event  the subscription's state: allowed, or rejected (a usage limit)
  result            the end: subtype, result text, usage totals, is_error

Steps, in the shape tools/export_compare.py writes (notes-compare.md):

  model  {kind, turn, tokens_in, tokens_out, calls, ms}     one model message
  tool   {kind, name, pre, input, result, items, private, ms}  one tool call and its result

Time is measured here, on receipt, with a monotonic clock, from the moment the session reported itself
ready (system/init: Claude Code has started, and on the side without Edgewise connected its MCP server).
Starting the process and the server is reported apart, as ``startup_ms``, and is not the question's
work on either side. The steps partition the run: a step's ``ms`` runs from the end of the step before it
to its own end (a model message ends at its message_stop, a tool call when its result arrives), so the
steps add up to the side's total, which runs to the result event. Tokens in are everything the message
read (input, cache writes and cache reads); tokens out are the final count from message_delta. A message
whose final count never arrived carries ``estimated: true``.

The side with Edgewise starts with one step that is already done: its brief (``pre``), found and
attached before Claude Code started (attach.py). Its ``ms`` comes first on the side's clock, so the
side's total is the brief's time plus the session's; its items are the brief's. Opening Edgewise for
the brief is startup, like starting a server, and is added to ``startup_ms``. It is not a tool call of
Claude's, so ``tool_calls`` leaves it out, as the example runs do.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Final

from .catalog import Catalog, short_input, short_result
from .config import is_sonnet
from .launch import LINK, SERVER, Side

AUTH_WORDS: Final = (
    "invalid api key",
    "oauth",
    "authentication",
    "unauthorized",
    "401",
    "/login",
    "not logged in",
)
LIMIT_WORDS: Final = ("usage limit", "rate limit", "429", "limit reached")
# A server Claude Code could not start. "pending" is not here: a server still connecting is not a failure.
SERVER_DOWN: Final = frozenset({"failed", "needs-auth", "disabled", "missing"})


class SideFailure(Exception):
    """Why a side did not finish: a code the page can act on and one plain sentence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class _Turn:
    id: str
    turn: int
    usage: dict[str, int] = field(default_factory=dict)
    final_out: int | None = None
    calls: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    end: float = 0.0
    stopped: bool = False

    def tokens_in(self) -> int:
        u = self.usage
        return (
            u.get("input_tokens", 0)
            + u.get("cache_creation_input_tokens", 0)
            + u.get("cache_read_input_tokens", 0)
        )


def _usage(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    return {k: int(raw[k]) for k in keys if isinstance(raw.get(k), int)}


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text"
        )
    return ""


class SideStream:
    """Reads one side's events in order. ``feed`` returns the steps that event finished."""

    def __init__(
        self,
        side: Side,
        catalog: Catalog,
        *,
        spawned_at: float,
        pre_steps: Iterable[dict[str, Any]] = (),
        before_ms: int = 0,
        max_turns: int = 12,
    ) -> None:
        self.side = side
        self.server = SERVER[side]
        self.catalog = catalog
        self.max_turns = max_turns
        self.spawned_at = spawned_at
        self.before_ms = before_ms  # startup done before the process was spawned (opening Edgewise)
        self.t0: float | None = None
        self.last_end = 0.0
        # Steps done before Claude Code started (the attached brief): first on the side's clock.
        self.pre_steps: list[dict[str, Any]] = [dict(s, pre=True) for s in pre_steps]
        self._pre_ms = sum(int(s["ms"]) for s in self.pre_steps)
        # The steps so far, in whole ms of the side's clock: each step is a difference of these.
        self._done_ms = self._pre_ms
        self.steps: list[dict[str, Any]] = list(self.pre_steps)
        self.model = ""
        self.tools: list[str] = []
        self.rate_limit: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None
        self.result_at: float | None = None
        self.failure: SideFailure | None = None
        self._turn: _Turn | None = None
        self._turns = 0
        self._tool_uses: dict[str, tuple[str, Any]] = {}
        self._last_text = ""

    # Reading -----------------------------------------------------------------------------------------

    @property
    def ready(self) -> bool:
        return self.t0 is not None

    @property
    def startup_ms(self) -> int | None:
        return None if self.t0 is None else self.before_ms + round((self.t0 - self.spawned_at) * 1000)

    def feed(self, event: dict[str, Any], now: float) -> list[dict[str, Any]]:
        kind = event.get("type")
        out: list[dict[str, Any]] = []
        if kind == "stream_event":
            inner = _obj(event.get("event"))
            if inner.get("type") == "message_start":  # a new message ends the one before it
                out += self._close_turn()
            self._stream_event(inner, now)
        elif kind == "assistant":
            message = _obj(event.get("message"))
            if self._turn is not None and self._turn.id != str(message.get("id", "")):
                out += self._close_turn()
            self._assistant(message, now)
        elif kind == "rate_limit_event":
            # Sent with a request's response headers: it can fall inside a message, and ends nothing.
            self._rate_limit(event)
        elif kind in ("system", "user", "result"):
            out += self._close_turn()
            if kind == "system" and event.get("subtype") == "init":
                self._init(event, now)
            elif kind == "user":
                out += self._tool_results(event, now)
            elif kind == "result":
                self.result, self.result_at = event, now
                self._result_failure(event)
        return out

    def _init(self, event: dict[str, Any], now: float) -> None:
        self.t0 = self.last_end = now
        self._saw_model(event.get("model"))
        self.tools = [str(t) for t in event.get("tools") or [] if isinstance(t, str)]
        servers = {
            str(s.get("name")): str(s.get("status"))
            for s in event.get("mcp_servers") or []
            if isinstance(s, dict)
        }
        if self.server is None:  # the side with Edgewise has no server: its brief came with the question
            return
        status = servers.get(self.server, "missing")
        if status in SERVER_DOWN:
            self.failure = SideFailure("tools_down", f"The {self.server} server did not start ({status}).")

    def _saw_model(self, name: Any) -> None:
        """Each model the stream names; anything but Sonnet stops the side before it spends more."""
        if not isinstance(name, str) or not name:
            return
        self.model = self.model or name
        if not is_sonnet(name) and self.failure is None:
            self.failure = SideFailure(
                "run_failed", f"Claude Code ran {name[:60]}; the runner runs Sonnet only."
            )

    def _ensure_turn(self, message_id: str) -> _Turn:
        if self._turn is None or self._turn.id != message_id:
            self._turns += 1
            self._turn = _Turn(message_id, self._turns)
            if self._turns > self.max_turns:
                self.failure = SideFailure("step_cap", f"Claude took more than {self.max_turns} turns.")
        return self._turn

    def _stream_event(self, inner: dict[str, Any], now: float) -> None:
        kind = inner.get("type")
        if kind == "message_start":
            message = _obj(inner.get("message"))
            turn = self._ensure_turn(str(message.get("id", "")))
            self._merge(turn, _usage(message.get("usage")))
            self._saw_model(message.get("model"))
        elif self._turn is not None and kind == "message_delta":
            usage = _usage(inner.get("usage"))
            self._merge(self._turn, usage)
            if "output_tokens" in usage:
                self._turn.final_out = usage["output_tokens"]
        elif self._turn is not None and kind == "message_stop":
            self._turn.end, self._turn.stopped = now, True

    def _assistant(self, message: dict[str, Any], now: float) -> None:
        turn = self._ensure_turn(str(message.get("id", "")))
        self._saw_model(message.get("model"))
        self._merge(turn, _usage(message.get("usage")))
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = self._short(str(block.get("name", "")))
                turn.calls.append(name)
                self._tool_uses[str(block.get("id", ""))] = (name, block.get("input"))
            elif block.get("type") == "text" and isinstance(block.get("text"), str):
                turn.text.append(block["text"])
        if not turn.stopped:
            turn.end = now

    @staticmethod
    def _merge(turn: _Turn, usage: dict[str, int]) -> None:
        for k, v in usage.items():
            turn.usage[k] = max(turn.usage.get(k, 0), v)

    def _short(self, name: str) -> str:
        return name.removeprefix(f"mcp__{self.server}__") if self.server else name

    def _close_turn(self) -> list[dict[str, Any]]:
        turn, self._turn = self._turn, None
        if turn is None:
            return []
        if turn.text:
            self._last_text = "".join(turn.text).strip()
        step: dict[str, Any] = {
            "kind": "model",
            "turn": turn.turn,
            "tokens_in": turn.tokens_in(),
            "tokens_out": turn.final_out
            if turn.final_out is not None
            else turn.usage.get("output_tokens", 0),
            "calls": list(turn.calls),
            "ms": self._ms(turn.end),
        }
        if turn.final_out is None:
            step["estimated"] = True
        self.steps.append(step)
        return [step]

    def _ms(self, end: float) -> int:
        # Rounded from t0, not step by step: the steps' ms then add up to the side's total exactly.
        end = max(end, self.last_end)
        base = self.t0 if self.t0 is not None else self.spawned_at
        done = self._pre_ms + round((end - base) * 1000)
        ms, self._done_ms, self.last_end = done - self._done_ms, done, end
        return ms

    def _tool_results(self, event: dict[str, Any], now: float) -> list[dict[str, Any]]:
        content = _obj(event.get("message")).get("content")
        out: list[dict[str, Any]] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            name, args = self._tool_uses.pop(str(block.get("tool_use_id", "")), ("unknown", None))
            text, is_error = _text_of(block.get("content")), bool(block.get("is_error"))
            ids = self.catalog.read_items(name, text, is_error)
            step: dict[str, Any] = {
                "kind": "tool",
                "name": name,
                "pre": False,
                "input": short_input(name, args),
                "result": short_result(name, text, is_error, self.catalog),
                "items": len(ids),
                "private": self.catalog.private_of(ids),
                "ms": self._ms(now),
            }
            if is_error:
                step["error"] = True
            self.steps.append(step)
            out.append(step)
        return out

    def _rate_limit(self, event: dict[str, Any]) -> None:
        info = event.get("rate_limit_info")
        if isinstance(info, dict):
            self.rate_limit = info
            if info.get("status") == "rejected":
                self.failure = SideFailure("usage_limit", "The subscription's usage limit is reached.")

    def _result_failure(self, event: dict[str, Any]) -> None:
        if not event.get("is_error") and event.get("subtype") == "success":
            return
        if self.failure is not None:
            return
        words = " ".join(str(event.get(k, "")) for k in ("result", "subtype", "error")).lower()
        if any(w in words for w in AUTH_WORDS):
            self.failure = SideFailure("not_signed_in", "Claude Code on the server is not signed in.")
        elif any(w in words for w in LIMIT_WORDS):
            self.failure = SideFailure("usage_limit", "The subscription's usage limit is reached.")
        else:
            self.failure = SideFailure(
                "run_failed", f"Claude Code ended with {event.get('subtype') or 'an error'}."
            )

    # The side ---------------------------------------------------------------------------------------

    def answer(self) -> str:
        """The result event's text, or the last text the model wrote. (Neither side has an ``answer``
        tool: the open side has Relate's tools, the side with Edgewise has none.)"""
        result = self.result.get("result") if self.result else None
        return result.strip() if isinstance(result, str) and result.strip() else self._last_text

    def finish(self, now: float) -> dict[str, Any]:
        """The side, in the example run's shape. Call once the process has ended."""
        self._close_turn()
        end = self.result_at if self.result_at is not None else now
        total = self._pre_ms + (round((end - self.t0) * 1000) if self.t0 is not None else 0)
        if self.steps:
            self.steps[-1]["ms"] += max(0, total - sum(s["ms"] for s in self.steps))
        private = sorted({p for s in self.steps if s["kind"] == "tool" for p in s["private"]})
        turns = [s for s in self.steps if s["kind"] == "model"]
        totals: dict[str, Any] = {
            "tokens_in": sum(s["tokens_in"] for s in turns),
            "tokens_out": sum(s["tokens_out"] for s in turns),
            "tool_calls": sum(1 for s in self.steps if s["kind"] == "tool" and not s["pre"]),
            "ms": total,
            "private": len(private),
            "private_ids": private,
        }
        reported = _usage(self.result.get("usage")) if self.result else {}
        if reported:
            totals["reported"] = {
                "tokens_in": reported.get("input_tokens", 0)
                + reported.get("cache_creation_input_tokens", 0)
                + reported.get("cache_read_input_tokens", 0),
                "tokens_out": reported.get("output_tokens", 0),
            }
        return {
            "model": self.model,
            "link": LINK[self.side],
            "steps": self.steps,
            "totals": totals,
            "answer": self.answer(),
            "source": "live",
            "startup_ms": self.startup_ms,
        }
