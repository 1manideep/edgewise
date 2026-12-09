"""Everything the runner is told, from ``EDGEWISE_RUNNER_*`` settings or in code.

The sign-in token is not here: it is read from ``CLAUDE_CODE_OAUTH_TOKEN`` in the service's own
environment (filled from Secret Manager at start, see deploy/gcp/vm/edgewise-runner.service.tmpl) and
handed to each Claude Code process, and to nothing else. Nothing in this package logs it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

DEFAULT_MODEL: Final = "claude-sonnet-5-5"  # bench.score_v2.PRIMARY_MODEL; a test keeps them equal
# The runner runs Sonnet and nothing else, so a visitor's question never spends Opus usage: a setting
# naming another model is refused here, and a side whose stream reports one is stopped (convert.py).
MODEL_FAMILY: Final = "claude-sonnet-"
EFFORTS: Final = ("low", "medium", "high")  # the two highest settings spend far more per question
PROMPT_MODES: Final = ("replace", "append")
# The site's own origin. A custom domain is added with EDGEWISE_RUNNER_ALLOWED_ORIGINS.
SITE_ORIGINS: Final = ("https://edgewise-relate.web.app",)
TOKEN_ENV: Final = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 - the variable's name, not a secret


class ConfigError(ValueError):
    """A setting that cannot be used."""


def is_sonnet(model: str) -> bool:
    """A full Sonnet model id such as claude-sonnet-5-5: no alias, no other family, nothing else."""
    rest = model.removeprefix(MODEL_FAMILY)
    return rest != model and rest[:1].isalnum() and rest.replace("-", "").replace(".", "").isalnum()


@dataclass(frozen=True)
class RunnerConfig:
    # Claude Code
    claude: Path = Path("/opt/claude-code/bin/claude")
    model: str = DEFAULT_MODEL
    effort: str | None = None  # None: Claude Code's own default for the model
    prompt_mode: str = (
        "replace"  # replace: the bench's prompt is the system prompt; append: added to Claude Code's
    )
    # Relate's server (the open side), the store copies, and the brief's embedding model (the scoped side)
    relate: Path = Path("/opt/relate/bin/relate")
    store: Path = Path("/var/lib/edgewise/stores/demo.rl")  # the public demo store, world v2 (a symlink)
    scope: Path | None = None  # None: the crew scope shipped with this package (scope-crew.toml)
    model_cache: Path = Path("/var/lib/edgewise/models")
    # State: the runner's store copies, the day's counts, the per-run folders
    state_dir: Path = Path("/var/lib/edgewise-runner")
    # Limits
    timeout_seconds: float = 90.0  # one question, both sides, start to finish
    max_turns: int = 12  # model turns per side; one more and the side is stopped
    max_concurrent: int = 1  # questions running at once, for everyone
    per_visitor_per_day: int = 5
    daily_runs: int = 60  # questions per UTC day, for everyone
    usage_stop: float = 0.85  # no new run while a subscription window is this full (0 to 1)
    min_question_chars: int = 3
    max_question_chars: int = 300
    parallel: bool = True  # both sides at once; False runs open, then scoped
    # HTTP
    host: str = "127.0.0.1"
    port: int = 8840
    trusted_proxies: int = 1  # Caddy appends the visitor's address to X-Forwarded-For
    allowed_origins: tuple[str, ...] = field(default=SITE_ORIGINS)
    keepalive_seconds: float = 10.0

    def __post_init__(self) -> None:
        if self.effort is not None and self.effort not in EFFORTS:
            raise ConfigError(f"effort is one of {', '.join(EFFORTS)}")
        if self.prompt_mode not in PROMPT_MODES:
            raise ConfigError(f"prompt mode is one of {', '.join(PROMPT_MODES)}")
        if not is_sonnet(self.model):
            raise ConfigError(f"the runner runs Sonnet only: a model id like {DEFAULT_MODEL}")
        if self.timeout_seconds <= 0 or self.keepalive_seconds <= 0:
            raise ConfigError("the timeout and the keepalive must be above zero")
        if min(self.max_turns, self.max_concurrent, self.per_visitor_per_day, self.daily_runs) < 1:
            raise ConfigError("the turn cap, concurrency and the daily caps must be at least 1")
        if not 0 < self.usage_stop <= 1:
            raise ConfigError("the usage stop is a share above 0 and at most 1, like 0.85")
        if not 1 <= self.min_question_chars <= self.max_question_chars <= 2000:
            raise ConfigError("question lengths must be 1 <= min <= max <= 2000")
        if self.trusted_proxies < 0:
            raise ConfigError("trusted proxies cannot be negative")
        for origin in self.allowed_origins:
            if not origin.startswith("https://") or origin.endswith("/") or origin.count("/") != 2:
                raise ConfigError(f"an allowed origin is https://host with no path, not {origin!r}")

    @property
    def scope_path(self) -> Path:
        return self.scope or Path(__file__).with_name("scope-crew.toml")

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / "runs"

    @property
    def stores_dir(self) -> Path:
        return self.state_dir / "stores"

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "day.json"

    @property
    def usage_path(self) -> Path:
        return self.state_dir / "usage.json"

    def with_(self, **changes: object) -> RunnerConfig:
        return replace(self, **changes)  # type: ignore[arg-type]

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RunnerConfig:
        """Read ``EDGEWISE_RUNNER_*`` settings; anything unset keeps its default."""

        def get(name: str) -> str | None:
            value = env.get(f"EDGEWISE_RUNNER_{name}")
            return value.strip() if value and value.strip() else None

        def num(name: str, kind: type[int] | type[float], default: float) -> float:
            raw = get(name)
            if raw is None:
                return default
            try:
                return kind(raw)
            except ValueError:
                raise ConfigError(f"EDGEWISE_RUNNER_{name} is not a number") from None

        def path(name: str, default: Path) -> Path:
            raw = get(name)
            return Path(raw) if raw else default

        def flag(name: str, default: bool) -> bool:
            raw = get(name)
            if raw is None:
                return default
            if raw.lower() in ("1", "true", "yes", "on"):
                return True
            if raw.lower() in ("0", "false", "no", "off"):
                return False
            raise ConfigError(f"EDGEWISE_RUNNER_{name} is on or off")

        base = cls()
        extra = tuple(o.strip().rstrip("/") for o in (get("ALLOWED_ORIGINS") or "").split(",") if o.strip())
        scope = get("SCOPE")
        return cls(
            claude=path("CLAUDE", base.claude),
            model=get("MODEL") or base.model,
            effort=get("EFFORT"),
            prompt_mode=get("PROMPT_MODE") or base.prompt_mode,
            relate=path("RELATE", base.relate),
            store=path("STORE", base.store),
            scope=Path(scope) if scope else None,
            model_cache=path("MODEL_CACHE", base.model_cache),
            state_dir=path("STATE_DIR", base.state_dir),
            timeout_seconds=float(num("TIMEOUT_SECONDS", float, base.timeout_seconds)),
            max_turns=int(num("MAX_TURNS", int, base.max_turns)),
            max_concurrent=int(num("MAX_CONCURRENT", int, base.max_concurrent)),
            per_visitor_per_day=int(num("PER_VISITOR_PER_DAY", int, base.per_visitor_per_day)),
            daily_runs=int(num("DAILY_RUNS", int, base.daily_runs)),
            usage_stop=float(num("USAGE_STOP", float, base.usage_stop)),
            max_question_chars=int(num("MAX_QUESTION_CHARS", int, base.max_question_chars)),
            parallel=flag("PARALLEL", base.parallel),
            host=get("HOST") or base.host,
            port=int(num("PORT", int, base.port)),
            trusted_proxies=int(num("TRUSTED_PROXIES", int, base.trusted_proxies)),
            allowed_origins=tuple(dict.fromkeys((*SITE_ORIGINS, *extra))),
        )
