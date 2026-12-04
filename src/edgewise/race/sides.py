"""The two sides of a race: one streamed request after another for the folder side (a manual tool
loop), a brief and one streamed request for the Edgewise side.

Both sides go through ``stream_turn`` (the same request code, the same usage accounting), so the only
differences between them are the ones the race is about: the tools, and the brief.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anthropic
from anthropic.types import Message

from .backend import RaceBackend, RaceSpec
from .budget import SideAccount
from .config import RaceConfig
from .events import (
    EDGEWISE,
    FOLDER,
    Brief,
    CostEvent,
    Done,
    ErrorEvent,
    Event,
    Text,
    Thinking,
    ToolCall,
    ToolResult,
    Turn,
    UsageEvent,
)
from .folder_tools import FolderTools, api_tools
from .prices import Usage, cost_of, usage_from_api
from .prompts import SYSTEM_PROMPT, brief_user_message, folder_system

log = logging.getLogger("edgewise.race")

Emit = Callable[[Event], None]
Clock = Callable[[], float]

INPUT_TRUNCATE = 400  # characters of one tool-input value sent in a ``tool_call`` event


@dataclass
class SideResult:
    side: str
    status: str
    answer: str
    account: SideAccount
    elapsed: float


@dataclass
class RaceContext:
    spec: RaceSpec
    config: RaceConfig
    client: Any  # anthropic.AsyncAnthropic (or anything with the same ``messages.stream``)
    backend: RaceBackend
    emit: Emit
    clock: Clock
    folder_tools: FolderTools | None = None


# Turning failures into words the page can show --------------------------------------------------------


def describe_error(exc: BaseException) -> tuple[str, str, bool]:
    """(code, message for the visitor, retryable). The message never repeats the service's own text."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "upstream_auth", "The model service did not accept this server's credentials.", False
    if isinstance(exc, anthropic.RateLimitError):
        return "upstream_rate_limit", "The model service is limiting this server. Try again shortly.", True
    if isinstance(exc, anthropic.APITimeoutError):
        return "upstream_timeout", "The model service took too long to answer.", True
    if isinstance(exc, anthropic.APIConnectionError):
        return "upstream_unreachable", "The model service could not be reached.", True
    if isinstance(exc, anthropic.BadRequestError):
        return "upstream_bad_request", "The model service rejected the request.", False
    if isinstance(exc, anthropic.APIStatusError):
        busy = exc.status_code in (429, 500, 502, 503, 504, 529)
        return (
            ("upstream_overloaded" if busy else "upstream_error"),
            "The model service is having trouble.",
            busy,
        )
    if isinstance(exc, anthropic.APIError):  # an error event inside a stream
        return "upstream_error", "The model service reported an error mid-answer.", True
    return "internal_error", "The race hit an unexpected problem.", False


def log_failure(side: str, exc: BaseException) -> None:
    """One log line: the kind of failure and the service's request id. Never the question, the answer,
    the message text or any header."""
    status = getattr(exc, "status_code", None)
    request_id = getattr(exc, "request_id", None)
    if isinstance(exc, anthropic.APIError):
        log.warning(
            "race %s side failed: %s status=%s request_id=%s", side, type(exc).__name__, status, request_id
        )
    else:
        log.error("race %s side failed: %s", side, type(exc).__name__, exc_info=exc)


# One streamed request -------------------------------------------------------------------------------


@dataclass
class TurnResult:
    message: Message
    usage: Usage
    text: str


def _short(value: Any) -> Any:
    if isinstance(value, str) and len(value) > INPUT_TRUNCATE:
        return value[:INPUT_TRUNCATE] + "..."
    return value


async def stream_turn(
    ctx: RaceContext,
    side: str,
    account: SideAccount,
    *,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: int,
) -> TurnResult:
    """One request, streamed. Emits turn, thinking, text, tool_call, usage and cost events as they
    happen, and returns the final message with its usage (the API's, read from the stream's last event)."""
    cfg, emit = ctx.config, ctx.emit
    turn = account.turns + 1
    emit(Turn(side=side, turn=turn))
    kwargs: dict[str, Any] = {
        "model": cfg.model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": messages,
        "output_config": {"effort": cfg.effort},
    }
    if tools:
        kwargs["tools"] = tools
    if cfg.cache:
        kwargs["cache_control"] = {"type": "ephemeral"}

    def meters(usage: Usage, final: bool, raw: dict[str, Any]) -> None:
        total = account.usage + usage
        emit(
            UsageEvent(
                side=side, turn=turn, final=final, usage=usage.as_json(), total=total.as_json(), raw=raw
            )
        )
        emit(
            CostEvent(
                side=side,
                turn=turn,
                final=final,
                turn_usd=cost_of(usage, cfg.model),
                total_usd=round(account.cost_usd + cost_of(usage, cfg.model), 6),
            )
        )

    account.begin(max_tokens)
    thinking_blocks: set[int] = set()
    chars = 0
    seen_output = -1
    async with ctx.client.messages.stream(**kwargs) as stream:
        async for event in stream:
            kind = event.type
            if kind == "text":
                chars += len(event.text)
                emit(Text(side=side, turn=turn, delta=event.text, chars=chars))
            elif kind == "message_start":
                usage = usage_from_api(event.message.usage)
                account.seen(usage)
                meters(usage, False, event.message.usage.model_dump(mode="json"))
            elif kind == "message_delta":
                usage = usage_from_api(event.usage)
                start = account.inflight or Usage()
                # message_delta carries the running output count (and, on some models, input fields too)
                merged = Usage(
                    usage.input_tokens or start.input_tokens,
                    usage.cache_write_tokens or start.cache_write_tokens,
                    usage.cache_read_tokens or start.cache_read_tokens,
                    usage.output_tokens,
                )
                account.seen(merged)
                if merged.output_tokens != seen_output:
                    seen_output = merged.output_tokens
                    meters(merged, False, event.usage.model_dump(mode="json"))
            elif kind == "content_block_start":
                if event.content_block.type in ("thinking", "redacted_thinking"):
                    thinking_blocks.add(event.index)
                    emit(Thinking(side=side, turn=turn, phase="start"))
            elif kind == "content_block_stop":
                block = event.content_block
                if block.type in ("thinking", "redacted_thinking"):
                    emit(Thinking(side=side, turn=turn, phase="stop"))
                elif block.type == "tool_use":
                    given = block.input if isinstance(block.input, dict) else {}
                    emit(
                        ToolCall(
                            side=side,
                            turn=turn,
                            call_id=block.id,
                            tool=block.name,
                            input={k: _short(v) for k, v in given.items()},
                        )
                    )
        message = await stream.get_final_message()
    usage = usage_from_api(message.usage)
    return TurnResult(message, usage, "".join(b.text for b in message.content if b.type == "text"))


def finish(
    ctx: RaceContext,
    side: str,
    account: SideAccount,
    status: str,
    *,
    reason: str = "",
    stop_reason: str | None = None,
    answer: str = "",
    tool_calls: int = 0,
) -> SideResult:
    elapsed = round(ctx.clock(), 3)
    ctx.emit(
        Done(
            side=side,
            status=status,
            reason=reason,
            stop_reason=stop_reason,
            elapsed=elapsed,
            turns=account.turns,
            tool_calls=tool_calls,
            usage=account.usage.as_json(),
            cost_usd=account.cost_usd,
            model=ctx.config.model,
            answer=answer,
        )
    )
    return SideResult(side, status, answer, account, elapsed)


def fail(ctx: RaceContext, side: str, account: SideAccount, exc: BaseException, **kw: Any) -> SideResult:
    """A side that ends on an exception: the error event, then the done event."""
    code, message, retryable = describe_error(exc)
    log_failure(side, exc)
    if account.inflight is not None:  # what the stream had reported is billed even if the request failed
        account.add_partial()
    ctx.emit(ErrorEvent(side=side, code=code, message=message, retryable=retryable, fatal=True))
    return finish(ctx, side, account, "error", reason=message, **kw)


def _declined(message: Message) -> str:
    """A sentence for a reply the model declined, naming the category when the API gave one."""
    details = getattr(message, "stop_details", None)
    category = getattr(details, "category", None)
    return f"the model declined to answer ({category})" if category else "the model declined to answer"


def _stop_status(message: Message, cap: int, config: RaceConfig) -> tuple[str, str]:
    """Why a reply that stopped on ``max_tokens`` stopped: our cap (a budget) or the model's own."""
    if cap < config.max_output_tokens:
        return "budget_dollars", "the reply was cut by the side's remaining budget"
    return "max_output", f"the reply reached the {config.max_output_tokens:,}-token output limit"


# The folder side ------------------------------------------------------------------------------------


async def run_folder_side(ctx: RaceContext, account: SideAccount) -> SideResult:
    side, cfg = FOLDER, ctx.config
    assert ctx.folder_tools is not None
    tools = api_tools(eager_input_streaming=cfg.eager_input_streaming)
    system = folder_system()
    messages: list[dict[str, Any]] = [{"role": "user", "content": ctx.spec.question}]
    account.add_pending(len(system) + len(ctx.spec.question) + len(json.dumps(tools)))
    tool_calls = 0
    answer = ""
    while True:
        permit = account.permit(ctx.clock())
        if permit.stop:
            return finish(
                ctx, side, account, permit.stop, reason=permit.reason, answer=answer, tool_calls=tool_calls
            )
        try:
            async with asyncio.timeout(account.seconds_left(ctx.clock())):
                turn = await stream_turn(
                    ctx,
                    side,
                    account,
                    system=system,
                    messages=messages,
                    tools=tools,
                    max_tokens=permit.max_tokens,
                )
                account.add(turn.usage)
                _meters_final(ctx, side, account, turn)
                message = turn.message
                answer = turn.text
                reason = message.stop_reason
                messages.append({"role": "assistant", "content": message.content})
                if reason == "tool_use":
                    uses = [b for b in message.content if b.type == "tool_use"]
                    tool_calls += len(uses)
                    results = await asyncio.gather(*(_run_tool(ctx, side, account.turns, b) for b in uses))
                    messages.append({"role": "user", "content": results})
                    account.add_pending(sum(len(str(r["content"])) for r in results))
                    continue
        except TimeoutError:
            account.add_partial()
            return finish(
                ctx,
                side,
                account,
                "budget_seconds",
                reason=f"the {cfg.budget.max_seconds:g}-second limit was reached",
                answer=answer,
                tool_calls=tool_calls,
            )
        except anthropic.AnthropicError as e:
            return fail(ctx, side, account, e, answer=answer, tool_calls=tool_calls)
        # A reply that is not asking for tools ends the side.
        if reason in ("end_turn", "stop_sequence"):
            return finish(
                ctx, side, account, "answered", stop_reason=reason, answer=answer, tool_calls=tool_calls
            )
        if reason == "refusal":
            return finish(
                ctx,
                side,
                account,
                "refused",
                reason=_declined(message),
                stop_reason=reason,
                answer=answer,
                tool_calls=tool_calls,
            )
        if reason == "max_tokens":
            status, why = _stop_status(message, permit.max_tokens, cfg)
            return finish(
                ctx,
                side,
                account,
                status,
                reason=why,
                stop_reason=reason,
                answer=answer,
                tool_calls=tool_calls,
            )
        ctx.emit(
            ErrorEvent(
                side=side,
                code="unexpected_stop",
                message="The model stopped in a way this race does not handle.",
                fatal=True,
            )
        )
        return finish(
            ctx,
            side,
            account,
            "error",
            reason=f"stop reason {reason}",
            stop_reason=reason,
            answer=answer,
            tool_calls=tool_calls,
        )


def _meters_final(ctx: RaceContext, side: str, account: SideAccount, turn: TurnResult) -> None:
    ctx.emit(
        UsageEvent(
            side=side,
            turn=account.turns,
            final=True,
            usage=turn.usage.as_json(),
            total=account.usage.as_json(),
            raw=turn.message.usage.model_dump(mode="json"),
        )
    )
    ctx.emit(
        CostEvent(
            side=side,
            turn=account.turns,
            final=True,
            turn_usd=cost_of(turn.usage, ctx.config.model),
            total_usd=account.cost_usd,
        )
    )


async def _run_tool(ctx: RaceContext, side: str, turn: int, block: Any) -> dict[str, Any]:
    """One tool_use block to one tool_result block (the whole round goes back in a single user message)."""
    assert ctx.folder_tools is not None
    out = await ctx.folder_tools.run(block.name, block.input)
    ctx.emit(
        ToolResult(
            side=side,
            turn=turn,
            call_id=block.id,
            tool=block.name,
            ok=out.ok,
            bytes=out.size_bytes,
            chars=out.chars,
            items=out.items,
            ms=out.ms,
        )
    )
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": block.id, "content": out.text}
    if not out.ok:
        result["is_error"] = True
    return result


# The Edgewise side ---------------------------------------------------------------------------------


async def run_edgewise_side(ctx: RaceContext, account: SideAccount) -> SideResult:
    side, cfg = EDGEWISE, ctx.config
    try:
        async with asyncio.timeout(account.seconds_left(ctx.clock())):
            began = ctx.clock()
            outcome = await ctx.backend.build_brief(ctx.spec)
            ctx.emit(
                Brief(
                    side=side,
                    ms=round((ctx.clock() - began) * 1000, 1),
                    chars=len(outcome.text),
                    items=outcome.items,
                    text=outcome.text,
                )
            )
    except TimeoutError:
        return finish(ctx, side, account, "budget_seconds", reason="the brief was not ready in time")
    except Exception as e:
        return fail(ctx, side, account, e)
    message = brief_user_message(ctx.spec.question, outcome.text)
    account.add_pending(len(SYSTEM_PROMPT) + len(message))
    permit = account.permit(ctx.clock())
    if permit.stop:
        return finish(ctx, side, account, permit.stop, reason=permit.reason)
    try:
        async with asyncio.timeout(account.seconds_left(ctx.clock())):
            turn = await stream_turn(
                ctx,
                side,
                account,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": message}],
                tools=None,
                max_tokens=permit.max_tokens,
            )
            account.add(turn.usage)
            _meters_final(ctx, side, account, turn)
    except TimeoutError:
        account.add_partial()
        return finish(
            ctx,
            side,
            account,
            "budget_seconds",
            reason=f"the {cfg.budget.max_seconds:g}-second limit was reached",
        )
    except anthropic.AnthropicError as e:
        return fail(ctx, side, account, e)
    reason = turn.message.stop_reason
    answer = turn.text
    if reason in ("end_turn", "stop_sequence"):
        return finish(ctx, side, account, "answered", stop_reason=reason, answer=answer)
    if reason == "refusal":
        return finish(
            ctx, side, account, "refused", reason=_declined(turn.message), stop_reason=reason, answer=answer
        )
    if reason == "max_tokens":
        status, why = _stop_status(turn.message, permit.max_tokens, cfg)
        return finish(ctx, side, account, status, reason=why, stop_reason=reason, answer=answer)
    ctx.emit(
        ErrorEvent(
            side=side,
            code="unexpected_stop",
            message="The model stopped in a way this race does not handle.",
            fatal=True,
        )
    )
    return finish(
        ctx, side, account, "error", reason=f"stop reason {reason}", stop_reason=reason, answer=answer
    )
