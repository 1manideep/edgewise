"""A fake Messages API for the race tests: the real SDK client over a mock HTTP transport.

The client is the real ``anthropic.AsyncAnthropic``; only the network is replaced. A request is answered
with a streamed body in the API's own server-sent-event shapes (message_start, content blocks with
thinking, text and tool-use deltas, message_delta with usage, message_stop, ping, and error events), so
the race code is tested through the SDK's own stream parser. Which script answers a request depends on
whether the request carries tools: the folder side does, the Edgewise side does not.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import anthropic
import httpx2 as httpx

MODEL = "claude-sonnet-5-5"


@dataclass
class FakeTurn:
    """One scripted reply."""

    text: str = ""
    tools: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    thinking: bool = False
    stop_reason: str | None = None  # default: tool_use if tools else end_turn
    input_tokens: int = 100
    cache_write: int = 0
    cache_read: int = 0
    output_tokens: int = 40
    chunk_delay: float = 0.0  # pause between SSE chunks
    first_delay: float = 0.0  # pause before the first byte
    http_status: int | None = None  # answer with this error status instead of a stream
    error_after_chunks: int | None = None  # an SSE error event after this many events
    hang_after_chunks: int | None = None  # stop sending after this many events and never finish
    truncated_tool_json: bool = False  # cut a tool's input short (a max_tokens stop)


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def _message_events(turn: FakeTurn, n: int) -> list[bytes]:
    out: list[bytes] = []
    reason = turn.stop_reason or ("tool_use" if turn.tools else "end_turn")
    usage = {
        "input_tokens": turn.input_tokens,
        "cache_creation_input_tokens": turn.cache_write,
        "cache_read_input_tokens": turn.cache_read,
        "output_tokens": 1,
    }
    out.append(
        _sse(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": f"msg_fake{n:04d}",
                    "type": "message",
                    "role": "assistant",
                    "model": MODEL,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": usage,
                },
            },
        )
    )
    out.append(_sse("ping", {"type": "ping"}))
    index = 0
    if turn.thinking:
        out.append(
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "thinking", "thinking": "", "signature": ""},
                },
            )
        )
        out.append(
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "signature_delta", "signature": "sig-abc123"},
                },
            )
        )
        out.append(_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
        index += 1
    if turn.text:
        out.append(
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "text", "text": ""},
                },
            )
        )
        words = turn.text.split(" ")
        for i, word in enumerate(words):
            piece = word if i == len(words) - 1 else word + " "
            out.append(
                _sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "text_delta", "text": piece},
                    },
                )
            )
        out.append(_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
        index += 1
    for k, (name, args) in enumerate(turn.tools):
        out.append(
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "tool_use", "id": f"toolu_{n}_{k}", "name": name, "input": {}},
                },
            )
        )
        raw = json.dumps(args)
        if turn.truncated_tool_json:
            raw = raw[: max(1, len(raw) // 2)]
        mid = max(1, len(raw) // 2)
        for part in (raw[:mid], raw[mid:]):
            if part:
                out.append(
                    _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "input_json_delta", "partial_json": part},
                        },
                    )
                )
        out.append(_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
        index += 1
    out.append(
        _sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": reason, "stop_sequence": None},
                "usage": {"output_tokens": turn.output_tokens},
            },
        )
    )
    out.append(_sse("message_stop", {"type": "message_stop"}))
    return out


class _Stream(httpx.AsyncByteStream):
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk


@dataclass
class Recorded:
    at: float  # time.monotonic() when the request arrived
    body: dict[str, Any]
    headers: dict[str, str]

    @property
    def has_tools(self) -> bool:
        return bool(self.body.get("tools"))


class FakeApi:
    """Scripts per side, and a record of every request received."""

    def __init__(
        self,
        folder: list[FakeTurn] | None = None,
        edgewise: list[FakeTurn] | None = None,
        *,
        on_request: Callable[[Recorded], None] | None = None,
    ) -> None:
        self.scripts = {"folder": list(folder or []), "edgewise": list(edgewise or [])}
        self.requests: list[Recorded] = []
        self.on_request = on_request
        self._served = {"folder": 0, "edgewise": 0}
        self._n = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        rec = Recorded(time.monotonic(), body, dict(request.headers))
        self.requests.append(rec)
        if self.on_request:
            self.on_request(rec)
        side = "folder" if rec.has_tools else "edgewise"
        script = self.scripts[side]
        i = self._served[side]
        self._served[side] += 1
        self._n += 1
        n = self._n
        if i >= len(script):
            return httpx.Response(
                500, json={"type": "error", "error": {"type": "api_error", "message": "script exhausted"}}
            )
        turn = script[i]
        if turn.http_status is not None:
            kind = {
                429: "rate_limit_error",
                401: "authentication_error",
                529: "overloaded_error",
                400: "invalid_request_error",
            }.get(turn.http_status, "api_error")
            return httpx.Response(
                turn.http_status,
                json={"type": "error", "error": {"type": kind, "message": "fake upstream says no"}},
                headers={"request-id": f"req_fake{n}"},
            )
        events = _message_events(turn, n)

        async def chunks() -> AsyncIterator[bytes]:
            if turn.first_delay:
                await asyncio.sleep(turn.first_delay)
            for sent, chunk in enumerate(events):
                if turn.error_after_chunks is not None and sent == turn.error_after_chunks:
                    yield _sse(
                        "error",
                        {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
                    )
                    return
                if turn.hang_after_chunks is not None and sent == turn.hang_after_chunks:
                    await asyncio.sleep(3600)
                if turn.chunk_delay:
                    await asyncio.sleep(turn.chunk_delay)
                yield chunk

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "request-id": f"req_fake{n}"},
            stream=_Stream(chunks()),
        )

    def client(self) -> anthropic.AsyncAnthropic:
        transport = httpx.MockTransport(self.handler)
        return anthropic.AsyncAnthropic(
            api_key="sk-ant-test-not-a-real-key",
            http_client=httpx.AsyncClient(transport=transport),
            max_retries=0,
        )
