"""The pinned price table every race cost is read from.

Dollars per million tokens, from Anthropic's published prices on the date below. A cost shown on the
page is only ever ``usage`` (the counts the API returns) times these numbers, never an estimate. The
cache ratios are bench v2's (``bench.runner_v2.PRICE_RATIOS``); a test keeps the two tables equal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

PRICE_TABLE_VERSION: Final = "2026-12-03"
PRICES_PER_MILLION: Final[dict[str, dict[str, float]]] = {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_write": 2.5, "cache_read": 0.10},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_write": 5.0, "cache_read": 0.20},
    "claude-fable-5-2": {"input": 8.0, "output": 40.0, "cache_write": 10.0, "cache_read": 0.20},
}


class UnknownModelError(ValueError):
    """A model with no pinned price: a race on it would show a cost nobody can check."""


@dataclass(frozen=True)
class Usage:
    """One request's token counts, as the API reports them (input is the uncached part only)."""

    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0

    @property
    def input_total(self) -> int:
        """Every token the model read, cached or not."""
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens

    @property
    def total(self) -> int:
        return self.input_total + self.output_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.output_tokens + other.output_tokens,
        )

    def as_json(self) -> dict[str, int]:
        return {
            "input": self.input_tokens,
            "cache_write": self.cache_write_tokens,
            "cache_read": self.cache_read_tokens,
            "output": self.output_tokens,
            "input_total": self.input_total,
            "total": self.total,
        }


def usage_from_api(raw: Any) -> Usage:
    """A ``Usage`` from the SDK's usage object (or a mapping of the same fields). Missing fields are 0."""

    def field(name: str) -> int:
        value = raw.get(name) if isinstance(raw, dict) else getattr(raw, name, None)
        return int(value or 0)

    return Usage(
        input_tokens=field("input_tokens"),
        cache_write_tokens=field("cache_creation_input_tokens"),
        cache_read_tokens=field("cache_read_input_tokens"),
        output_tokens=field("output_tokens"),
    )


def prices_for(model: str) -> dict[str, float]:
    try:
        return dict(PRICES_PER_MILLION[model])
    except KeyError:
        raise UnknownModelError(f"no pinned price for model {model!r}") from None


def cost_of(usage: Usage, model: str) -> float:
    """Dollars for ``usage`` on ``model``, rounded to a millionth of a dollar."""
    p = prices_for(model)
    dollars = (
        usage.input_tokens * p["input"]
        + usage.cache_write_tokens * p["cache_write"]
        + usage.cache_read_tokens * p["cache_read"]
        + usage.output_tokens * p["output"]
    ) / 1_000_000
    return round(dollars, 6)


def price_table_record(model: str) -> dict[str, Any]:
    """What the page shows next to every meter, and what every record carries."""
    return {"model": model, "version": PRICE_TABLE_VERSION, "per_million_tokens_usd": prices_for(model)}
