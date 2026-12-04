"""Everything a race server is told: limits, prices' model, and where its state lives.

Built from the environment (``RaceConfig.from_env``) or in code. The API key is not here: it is read
from ``ANTHROPIC_API_KEY`` by the SDK when the first race starts, and nothing in this package logs it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from .prices import prices_for

DEFAULT_MODEL: Final = "claude-sonnet-5-5"  # bench.score_v2.PRIMARY_MODEL; a test keeps them equal
EFFORTS: Final = ("low", "medium", "high", "xhigh", "max")


class ConfigError(ValueError):
    """A setting that cannot be used (a bad number, an unknown effort, a model with no price)."""


@dataclass(frozen=True)
class SideBudget:
    """The hard limits one side of one race runs under. A side stops at the first one it would cross."""

    max_turns: int = 25
    max_tokens: int = 1_500_000  # every token the side sent or received, cached or not
    max_dollars: float = 0.60
    max_seconds: float = 180.0

    def __post_init__(self) -> None:
        if self.max_turns < 1 or self.max_tokens < 1 or self.max_dollars <= 0 or self.max_seconds <= 0:
            raise ConfigError("every budget limit must be above zero")


@dataclass(frozen=True)
class RaceConfig:
    model: str = DEFAULT_MODEL
    effort: str = "medium"
    max_output_tokens: int = 16_000  # per request, equal on both sides
    cache: bool = True  # prompt caching on for both sides or off for both
    eager_input_streaming: bool = True  # tool inputs stream as they are generated (folder side)
    budget: SideBudget = field(default_factory=SideBudget)
    # Admission
    daily_usd: float = 10.0  # the global cap on one UTC day's spend, in-flight races reserved
    per_ip_per_day: int = 3
    max_concurrent: int = 2
    passcode: str | None = None  # lifts the per-address limit, never the dollar cap
    trust_forwarded: bool = False  # read the last X-Forwarded-For entry (one trusted proxy in front)
    max_question_chars: int = 2000
    min_question_chars: int = 3
    # Tools
    tool_timeout_seconds: float = 60.0
    tool_workers: int = 4
    # State on disk, all optional (a server without them keeps its counters in memory only)
    ledger_path: Path | None = None
    record_dir: Path | None = None
    records_kept: int = 50  # receipts kept in memory
    keepalive_seconds: float = 15.0

    def __post_init__(self) -> None:
        prices_for(self.model)  # raises UnknownModelError for a model with no pinned price
        if self.effort not in EFFORTS:
            raise ConfigError(f"effort is one of {', '.join(EFFORTS)}")
        if self.max_output_tokens < 256:
            raise ConfigError("max_output_tokens must be at least 256")
        if self.daily_usd <= 0 or self.per_ip_per_day < 1 or self.max_concurrent < 1:
            raise ConfigError("the daily cap, per-address limit and concurrency must be above zero")

    @property
    def race_reserve_usd(self) -> float:
        """What one admitted race may spend at most: both sides at their dollar limit."""
        return round(2 * self.budget.max_dollars, 6)

    def with_(self, **changes: object) -> RaceConfig:
        return replace(self, **changes)  # type: ignore[arg-type]

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RaceConfig:
        """Read ``EDGEWISE_RACE_*`` settings; anything unset keeps its default."""

        def get(name: str) -> str | None:
            value = env.get(f"EDGEWISE_RACE_{name}")
            return value.strip() if value and value.strip() else None

        def num(name: str, kind: type[int] | type[float], default: float) -> float:
            raw = get(name)
            if raw is None:
                return default
            try:
                return kind(raw)
            except ValueError:
                raise ConfigError(f"EDGEWISE_RACE_{name} is not a number") from None

        base = cls()
        b = base.budget
        budget = SideBudget(
            max_turns=int(num("MAX_TURNS", int, b.max_turns)),
            max_tokens=int(num("MAX_TOKENS_SIDE", int, b.max_tokens)),
            max_dollars=float(num("MAX_USD_SIDE", float, b.max_dollars)),
            max_seconds=float(num("MAX_SECONDS", float, b.max_seconds)),
        )
        ledger, records = get("LEDGER"), get("RECORDS")
        return cls(
            model=get("MODEL") or base.model,
            effort=get("EFFORT") or base.effort,
            max_output_tokens=int(num("MAX_OUTPUT_TOKENS", int, base.max_output_tokens)),
            cache=(get("CACHE") or "1") not in ("0", "false", "off", "no"),
            eager_input_streaming=(get("EAGER_INPUT_STREAMING") or "1") not in ("0", "false", "off", "no"),
            budget=budget,
            daily_usd=float(num("DAILY_USD", float, base.daily_usd)),
            per_ip_per_day=int(num("PER_IP_PER_DAY", int, base.per_ip_per_day)),
            max_concurrent=int(num("MAX_CONCURRENT", int, base.max_concurrent)),
            passcode=get("PASSCODE"),
            trust_forwarded=(get("TRUST_FORWARDED") or "0") in ("1", "true", "yes", "on"),
            ledger_path=Path(ledger) if ledger else None,
            record_dir=Path(records) if records else None,
        )
