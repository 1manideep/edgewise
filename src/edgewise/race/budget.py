"""The hard limits of one side of one race: turns, tokens, dollars, seconds.

The check runs before every request. It stops the side at the first limit it would cross, and it caps
the request's ``max_tokens`` so that even a reply that runs to the cap cannot take the side past its
dollar or token limit. The next request's input is estimated on the high side (the last request's
input and output, plus the new tool results at two characters a token, at the dearer of the uncached
and cache-write prices), so the limits hold with the cache cold. An estimate only ever makes a side
stop early; the cost shown is always read from the API's usage.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Final

from .config import SideBudget
from .prices import Usage, cost_of, prices_for

MIN_REPLY_TOKENS: Final = 512  # a request that could not even start an answer is not sent
CHARS_PER_TOKEN_HIGH: Final = 2.0  # deliberately low: more tokens than text usually has
MARGIN_TOKENS: Final = 400
TOKENS_PER_SECOND_HIGH: Final = 150  # a high guess at how fast a model writes, for an interrupted request


def estimate_tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN_HIGH) + 1


@dataclass(frozen=True)
class TurnPermit:
    """Leave to send one request, and the largest ``max_tokens`` it may carry. ``stop`` is the status
    of a side that may not send one."""

    stop: str | None
    max_tokens: int = 0
    reason: str = ""


class SideAccount:
    """What one side has used so far, and what it may still use."""

    def __init__(self, budget: SideBudget, model: str, *, max_output_tokens: int) -> None:
        self.budget = budget
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.usage = Usage()
        self.cost_usd = 0.0
        self.turns = 0
        self.last_request_tokens = 0  # input and output of the latest finished request
        self.pending_chars = 0  # text added since (tool results, the first prompt)
        self.inflight: Usage | None = None  # the latest usage seen of a request that has not finished
        self.inflight_cap = 0
        self._inflight_since = 0.0
        self._dear = max(prices_for(model)["input"], prices_for(model)["cache_write"])
        self._out = prices_for(model)["output"]

    def begin(self, cap: int) -> None:
        """A request with ``max_tokens`` ``cap`` is about to leave."""
        self.inflight, self.inflight_cap, self._inflight_since = Usage(), cap, time.monotonic()

    def seen(self, usage: Usage) -> None:
        self.inflight = usage

    def interrupted_usd(self) -> float:
        """What a request that was cut off (the visitor left, a limit hit, a failure) may have cost, for
        the day's ledger only: the input and output the stream had reported, and, as the API reports
        output only at the end, as many output tokens as the time since the request left could have
        produced, up to its cap. Never shown as a cost."""
        if self.inflight is None:
            return 0.0
        waited = max(0.0, time.monotonic() - self._inflight_since)
        guess = min(self.inflight_cap, int(waited * TOKENS_PER_SECOND_HIGH))
        seen = self.inflight
        if seen.input_total == 0:  # cut off before the API reported any input: the estimate stands in
            seen = Usage(input_tokens=self.next_input_estimate(), output_tokens=seen.output_tokens)
        worst = Usage(
            seen.input_tokens, seen.cache_write_tokens, seen.cache_read_tokens, max(seen.output_tokens, guess)
        )
        return cost_of(worst, self.model)

    def add_partial(self) -> None:
        """A request that ended without a final message (a failure, a timeout): the usage its stream had
        reported is counted, as the API bills what it generated."""
        if self.inflight is not None:
            self.cost_usd = round(self.cost_usd + cost_of(self.inflight, self.model), 6)
            self.usage += self.inflight
            self.inflight = None

    def add(self, usage: Usage) -> float:
        """Count a finished request; returns its cost."""
        self.inflight = None
        turn_cost = cost_of(usage, self.model)
        self.usage += usage
        self.cost_usd = round(self.cost_usd + turn_cost, 6)
        self.turns += 1
        self.last_request_tokens = usage.input_total + usage.output_tokens
        self.pending_chars = 0
        return turn_cost

    def add_pending(self, chars: int) -> None:
        self.pending_chars += chars

    def next_input_estimate(self) -> int:
        return self.last_request_tokens + estimate_tokens(self.pending_chars) + MARGIN_TOKENS

    def permit(self, elapsed: float) -> TurnPermit:
        b = self.budget
        if self.turns >= b.max_turns:
            return TurnPermit("max_turns", reason=f"the {b.max_turns}-turn limit was reached")
        if elapsed >= b.max_seconds:
            return TurnPermit("budget_seconds", reason=f"the {b.max_seconds:g}-second limit was reached")
        est = self.next_input_estimate()
        room_tokens = b.max_tokens - self.usage.total - est
        room_usd = b.max_dollars - self.cost_usd - est * self._dear / 1_000_000
        room_out_usd = int(room_usd * 1_000_000 / self._out) if room_usd > 0 else 0
        allowed = min(self.max_output_tokens, room_tokens, room_out_usd)
        if allowed < MIN_REPLY_TOKENS:
            if room_out_usd <= room_tokens:
                return TurnPermit("budget_dollars", reason=f"the ${b.max_dollars:.2f} limit would be crossed")
            return TurnPermit("budget_tokens", reason=f"the {b.max_tokens:,}-token limit would be crossed")
        return TurnPermit(None, max_tokens=allowed)

    def seconds_left(self, elapsed: float) -> float:
        return max(0.0, self.budget.max_seconds - elapsed)
