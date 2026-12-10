"""Model providers for the bench (DESIGN.md section 12.4).

Every provider has the same interface: start a conversation with a system prompt and tools, send the
question, get back a turn (text, tool calls, stop reason, token counts), send tool results, repeat.

``anthropic`` (the default) uses the Messages API. Current Claude models reject sampling settings
(``temperature`` and the like), so every arm runs at the model's default sampling; the bench handles the
variance by repeating runs and reporting medians and ranges. Effort is fixed for all arms and recorded
in the manifest. Prompt caching is on (the system prompt and tools are a stable prefix); it changes the
price, not what the model reads, and the token counts add cached and uncached input together.

``scripted`` replays a fixed plan with no model at all, for tests.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from .arms import ToolSpec


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ToolResult:
    id: str
    text: str
    is_error: bool = False


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""


class Conversation(Protocol):
    def ask(self, question: str) -> Turn: ...

    def reply(self, results: Sequence[ToolResult]) -> Turn: ...


class Provider(Protocol):
    name: str
    model: str

    def conversation(self, system: str, tools: Sequence[ToolSpec]) -> Conversation: ...

    def settings(self) -> dict[str, Any]: ...


def load_env_file(path: str | Path) -> None:
    """Read KEY=value lines into the environment, without printing anything."""
    for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


# Anthropic -------------------------------------------------------------------------------------------


class RunStopped(RuntimeError):
    """No conversation can succeed now: the API refused the account (credit, billing, a spend limit, the
    key) or stayed unavailable after the client's own retries. A runner that sees this stops the set and
    records nothing for the conversation, so the same command resumes it; the message never holds the key."""


# The SDK's names for refusals of the account, and for an API that stayed unavailable after retries. Looked
# up by name, so an SDK without one of them still loads.
_ACCOUNT_ERRORS = (
    "AuthenticationError",
    "PermissionDeniedError",
    "PaymentRequiredError",
    "EnforcedSpendLimitReachedError",
    "ContractSpendLimitReachedError",
    "LinkedOrganizationSpendLimitReachedError",
    "LinkedOrganizationBillingUnavailableError",
    "OrganizationOnHoldError",
    "RampLimitExceededError",
    "CredentialsError",
)
_UNAVAILABLE_ERRORS = (
    "RateLimitError",
    "OverloadedError",
    "ServiceUnavailableError",
    "InternalServerError",
    "GatewayTimeoutError",
    "APIConnectionError",
)
_BILLING_WORDS = ("credit balance", "billing", "spend limit", "spending limit", "usage limit", "payment")


def stop_reason(error: BaseException) -> str | None:
    """Why ``error`` should stop a whole set, or None when it belongs to one conversation alone."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover - the SDK is a dependency
        return None
    for names, why in (
        (_ACCOUNT_ERRORS, "the API refused the account"),
        (_UNAVAILABLE_ERRORS, "the API stayed unavailable after the client's retries"),
    ):
        kinds = tuple(k for n in names if isinstance(k := getattr(anthropic, n, None), type))
        if isinstance(error, kinds):
            return f"{why} ({_describe(error)})"
    if isinstance(error, anthropic.APIStatusError):
        text = str(error).lower()
        if error.status_code == 402 or any(w in text for w in _BILLING_WORDS):
            return f"the API refused the account for billing ({_describe(error)})"
    return None


def _describe(error: BaseException) -> str:
    status = getattr(error, "status_code", None)
    return type(error).__name__ + (f", HTTP {status}" if status else "")


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        model: str | None = None,
        *,
        effort: str = "medium",
        max_tokens: int = 16000,
        stop_on_account_errors: bool = False,
    ) -> None:
        import anthropic

        if not os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            raise RuntimeError(
                "Set ANTHROPIC_API_KEY (or pass --env-file) to run the bench with the anthropic provider."
            )
        self.model = model or os.environ.get("BENCH_MODEL", "claude-sonnet-5-5")
        self.effort = effort
        self.max_tokens = max_tokens
        # With this, a call the API refuses for the account (credit, billing, spend limit, key) or cannot
        # serve after the client's retries raises RunStopped instead of failing one conversation.
        self.stop_on_account_errors = stop_on_account_errors
        self._client = anthropic.Anthropic(max_retries=6)

    def settings(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "model": self.model,
            "effort": self.effort,
            "max_tokens": self.max_tokens,
            "sampling": "model default (current models reject temperature)",
            "prompt_caching": True,
        }

    def conversation(self, system: str, tools: Sequence[ToolSpec]) -> AnthropicConversation:
        return AnthropicConversation(self, system, tools)

    def count_tokens(self, system: str, tools: Sequence[ToolSpec]) -> int:
        """Input tokens of a system prompt and tool list, with a one-character question (the endpoint
        needs a message). Token counting is free; it does not run the model."""
        counter = cast(Any, self._client.messages)
        try:
            result = counter.count_tokens(
                model=self.model,
                system=system,
                **(
                    {
                        "tools": [
                            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                            for t in tools
                        ]
                    }
                    if tools
                    else {}
                ),
                messages=[{"role": "user", "content": "?"}],
            )
        except Exception as e:
            # The first call a set makes (while it freezes, before any conversation): a refused account
            # stops here the same way it stops a conversation, with nothing written.
            why = stop_reason(e) if self.stop_on_account_errors else None
            if why is not None:
                raise RunStopped(why) from e
            raise
        return int(result.input_tokens)


class AnthropicConversation:
    def __init__(self, provider: AnthropicProvider, system: str, tools: Sequence[ToolSpec]) -> None:
        self.p = provider
        self.system = system
        self.tools = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools
        ]
        self.messages: list[dict[str, Any]] = []

    def _send(self, content: Any) -> Turn:
        self.messages.append({"role": "user", "content": content})
        # The SDK's create() is heavily overloaded; these plain dicts are what it accepts on the wire.
        messages_api = cast(Any, self.p._client.messages)
        try:
            response = messages_api.create(
                model=self.p.model,
                max_tokens=self.p.max_tokens,
                system=self.system,
                **({"tools": self.tools} if self.tools else {}),
                messages=self.messages,
                cache_control={"type": "ephemeral"},
                output_config={"effort": self.p.effort},
            )
        except Exception as e:
            why = stop_reason(e) if self.p.stop_on_account_errors else None
            if why is not None:
                raise RunStopped(why) from e
            raise
        # The whole content goes back, thinking blocks included, unchanged.
        self.messages.append({"role": "assistant", "content": response.content})
        text = "".join(b.text for b in response.content if b.type == "text")
        calls = [
            ToolCall(id=b.id, name=b.name, input=dict(b.input))
            for b in response.content
            if b.type == "tool_use"
        ]
        u = response.usage
        usage = {
            "input_tokens": int(u.input_tokens or 0),
            "cache_read_input_tokens": int(u.cache_read_input_tokens or 0),
            "cache_creation_input_tokens": int(u.cache_creation_input_tokens or 0),
            "output_tokens": int(u.output_tokens or 0),
        }
        return Turn(
            text=text,
            tool_calls=calls,
            stop_reason=str(response.stop_reason),
            usage=usage,
            model=response.model,
        )

    def ask(self, question: str) -> Turn:
        return self._send(question)

    def reply(self, results: Sequence[ToolResult]) -> Turn:
        return self._send(
            [
                {"type": "tool_result", "tool_use_id": r.id, "content": r.text, "is_error": r.is_error}
                for r in results
            ]
        )


# Scripted (tests) ------------------------------------------------------------------------------------

# A plan sees the question and every tool result so far, and returns the next calls, or a final answer.
Plan = Callable[[str, list[tuple[ToolCall, ToolResult]]], "list[ToolCall] | str"]


class ScriptedProvider:
    name = "scripted"

    def __init__(
        self, plan_for: Callable[[str, Sequence[ToolSpec]], Plan], model: str = "scripted-plan"
    ) -> None:
        self.plan_for = plan_for
        self.model = model

    def settings(self) -> dict[str, Any]:
        return {"provider": self.name, "model": self.model}

    def conversation(self, system: str, tools: Sequence[ToolSpec]) -> ScriptedConversation:
        return ScriptedConversation(self, tools)


class ScriptedConversation:
    def __init__(self, provider: ScriptedProvider, tools: Sequence[ToolSpec]) -> None:
        self.provider = provider
        self.tools = tools
        self.history: list[tuple[ToolCall, ToolResult]] = []
        self.pending: list[ToolCall] = []
        self.plan: Plan | None = None
        self.question = ""

    def _next(self) -> Turn:
        assert self.plan is not None
        step = self.plan(self.question, self.history)
        usage = {
            "input_tokens": 100 + 10 * len(self.history),
            "output_tokens": 20,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }
        if isinstance(step, str):
            return Turn(
                text=step, tool_calls=[], stop_reason="end_turn", usage=usage, model=self.provider.model
            )
        self.pending = step
        return Turn(text="", tool_calls=step, stop_reason="tool_use", usage=usage, model=self.provider.model)

    def ask(self, question: str) -> Turn:
        self.question = question
        self.plan = self.provider.plan_for(question, self.tools)
        return self._next()

    def reply(self, results: Sequence[ToolResult]) -> Turn:
        self.history.extend(zip(self.pending, results, strict=True))
        return self._next()
