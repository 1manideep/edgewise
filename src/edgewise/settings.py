"""The settings: one file, flags, and the environment, with the source of every value kept.

Everything the owner can tune lives in one typed, versioned schema (``OPTIONS``, spec section 15 plus the
options the commands already take). A value comes from the first of these that sets it:

    flags  >  environment  >  the settings file (``<home>/edgewise.toml``)  >  the built-in default

(the bench runner's forced values sit above all four). ``load`` returns a ``Settings`` that remembers which
layer each value came from, so ``edgewise settings show`` can say so.

Three rules are enforced here and nowhere else needs to repeat them:

- **Strict.** A value the schema does not allow, a key it does not know (with a did-you-mean), a file with
  a newer version than this program understands: all refused, every problem listed at once, each naming the
  key, the allowed values and (for the file) the line.
- **No secrets.** A key that looks like a secret, or a value that looks like one, is refused in the file, in
  the environment and in flags. Keys and tokens stay where they are today (the home's secret files, the
  provider's own environment variable).
- **Widening needs the owner step.** A value that widens anyone's access (``tags.show_to_agents = on``,
  ``rules.folder_file = trusted``, a lifted deny floor, ``import.redact_private_links = off``, dropping an
  agent's lens) is refused unless the owner took the explicit step: ``change(..., widen=True)`` for the file
  (it writes a keyed acknowledgement beside the value that only this home can verify, so a widened file
  pasted in from elsewhere or edited by hand is refused until the owner re-applies it) and ``widen=True``
  for one run when the value comes from the environment or a flag. Nothing here reads a settings change
  from an agent, a rules file or a note.

Defaults reproduce today's behaviour: with no file, no environment and no flags, every existing option has
the value the commands use now.
"""

from __future__ import annotations

import contextlib
import datetime
import difflib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shlex
import tempfile
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

__all__ = [
    "AGENT_OPTIONS",
    "FILE_NAME",
    "OPTIONS",
    "SETTINGS_VERSION",
    "AgentView",
    "Change",
    "ChangeResult",
    "CheckReport",
    "Issue",
    "Option",
    "Row",
    "Settings",
    "SettingsError",
    "Source",
    "Value",
    "WideningRefused",
    "bench_forced",
    "change",
    "check",
    "load",
    "parse_assignments",
    "settings_path",
]

SETTINGS_VERSION: Final = 1
FILE_NAME: Final = "edgewise.toml"
ACK_KEY_NAME: Final = "settings.key"
ACK_PREFIX: Final = "hmac-sha256:"
ENV_PREFIX: Final = "EDGEWISE_"
# The same rule as ``grants.AGENT_NAME`` (a test keeps the two equal); copied so this module stays light.
AGENT_NAME: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
# Folders the owner's vault denies unless the owner lifts them (spec 15, ``rules.deny_floor``).
VAULT_DENY_FLOOR: Final = ("Personal", "Finances", "H1B")

Layer = Literal["default", "file", "env", "flag", "bench"]


# Errors ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    """One problem: which key, what is wrong and what is allowed, and where the value came from."""

    key: str
    message: str
    origin: str = ""

    @property
    def text(self) -> str:
        head = f"{self.origin}: " if self.origin else ""
        return f"{head}{self.key}: {self.message}" if self.key else f"{head}{self.message}"


class SettingsError(ValueError):
    """The settings are invalid. ``issues`` lists every problem found, not only the first."""

    def __init__(self, issues: Sequence[Issue]) -> None:
        self.issues = tuple(issues)
        super().__init__("\n".join(i.text for i in self.issues))


class WideningRefused(SettingsError):
    """A value widens someone's access and the owner step was not taken. The message says what to run."""


class _Bad(ValueError):
    """A value the option does not allow; the message completes ``<key>: ...``."""


# Value types -------------------------------------------------------------------------------------------

_BOOL_TRUE: Final = frozenset({"on", "true", "yes", "1"})
_BOOL_FALSE: Final = frozenset({"off", "false", "no", "0"})
_INT_TEXT: Final = re.compile(r"[+-]?[0-9]+")
_FLOAT_TEXT: Final = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DATE_TEXT: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _got(raw: object) -> str:
    text = repr(raw)
    return text if len(text) <= 60 else text[:57] + "..."


def _clean_text(raw: object, what: str, *, max_len: int) -> str:
    if not isinstance(raw, str):
        raise _Bad(f"must be {what}, got {_got(raw)}")
    if raw != raw.strip() or not raw:
        raise _Bad(f"must be {what} with no spaces at either end, got {_got(raw)}")
    if len(raw) > max_len:
        raise _Bad(f"must be {what} of at most {max_len} characters, got {len(raw)}")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise _Bad(f"must be {what} without control characters, got {_got(raw)}")
    return raw


class Spec:
    """What a value may be. ``parse`` turns a raw value (from the file or from text) into the stored one."""

    def parse(self, raw: object, *, text: bool) -> Any:
        raise NotImplementedError

    def allowed(self) -> str:
        raise NotImplementedError

    def render(self, value: Any) -> str:
        """The value as a person reads it (``on``, ``0.5``, ``a, b``)."""
        return str(value)

    def toml(self, value: Any) -> str:
        """The value as one TOML right-hand side."""
        return json.dumps(value, ensure_ascii=False)

    def jsonable(self, value: Any) -> Any:
        return value


@dataclass(frozen=True)
class BoolSpec(Spec):
    def parse(self, raw: object, *, text: bool) -> bool:
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            word = raw.strip().lower() if text else raw
            if word == "on" or (text and word in _BOOL_TRUE):
                return True
            if word == "off" or (text and word in _BOOL_FALSE):
                return False
        raise _Bad(f"must be on or off, got {_got(raw)}")

    def allowed(self) -> str:
        return "on, off"

    def render(self, value: Any) -> str:
        return "on" if value else "off"

    def toml(self, value: Any) -> str:
        return "true" if value else "false"


@dataclass(frozen=True)
class IntSpec(Spec):
    low: int
    high: int

    def parse(self, raw: object, *, text: bool) -> int:
        value: int | None = None
        if isinstance(raw, int) and not isinstance(raw, bool):
            value = raw
        elif text and isinstance(raw, str) and _INT_TEXT.fullmatch(raw.strip()):
            value = int(raw.strip())
        if value is None:
            raise _Bad(f"must be a whole number from {self.low:,} to {self.high:,}, got {_got(raw)}")
        if not self.low <= value <= self.high:
            raise _Bad(f"must be a whole number from {self.low:,} to {self.high:,}, got {value:,}")
        return value

    def allowed(self) -> str:
        return f"a whole number from {self.low:,} to {self.high:,}"

    def toml(self, value: Any) -> str:
        return str(value)


@dataclass(frozen=True)
class FloatSpec(Spec):
    low: float
    high: float

    def parse(self, raw: object, *, text: bool) -> float:
        value: float | None = None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = float(raw)
        elif text and isinstance(raw, str) and _FLOAT_TEXT.fullmatch(raw.strip()):
            value = float(raw.strip())
        if value is None or not math.isfinite(value):
            raise _Bad(f"must be a number from {self.low:g} to {self.high:g}, got {_got(raw)}")
        if not self.low <= value <= self.high:
            raise _Bad(f"must be a number from {self.low:g} to {self.high:g}, got {value:g}")
        return value

    def allowed(self) -> str:
        return f"a number from {self.low:g} to {self.high:g}"

    def render(self, value: Any) -> str:
        return f"{value:g}"

    def toml(self, value: Any) -> str:
        return repr(float(value))


@dataclass(frozen=True)
class EnumSpec(Spec):
    choices: tuple[str, ...]

    def parse(self, raw: object, *, text: bool) -> str:
        word = raw.strip() if text and isinstance(raw, str) else raw
        if isinstance(word, str) and word in self.choices:
            return word
        raise _Bad(f"must be one of {', '.join(self.choices)}, got {_got(raw)}")

    def allowed(self) -> str:
        return ", ".join(self.choices)


@dataclass(frozen=True)
class AsOfSpec(Spec):
    """``now`` or a calendar date (``2026-12-01``)."""

    def parse(self, raw: object, *, text: bool) -> str:
        if isinstance(raw, datetime.date) and not isinstance(raw, datetime.datetime):
            return raw.isoformat()
        word = raw.strip() if text and isinstance(raw, str) else raw
        if word == "now":
            return "now"
        if isinstance(word, str) and _DATE_TEXT.fullmatch(word):
            with contextlib.suppress(ValueError):
                return datetime.date.fromisoformat(word).isoformat()
        raise _Bad(f"must be now or a date like 2026-12-01, got {_got(raw)}")

    def allowed(self) -> str:
        return "now, or a date like 2026-12-01"


@dataclass(frozen=True)
class TextSpec(Spec):
    what: str
    pattern: re.Pattern[str] | None = None
    max_len: int = 200

    def parse(self, raw: object, *, text: bool) -> str:
        value = _clean_text(raw, self.what, max_len=self.max_len)
        if self.pattern is not None and not self.pattern.fullmatch(value):
            raise _Bad(f"must be {self.what}, got {_got(raw)}")
        return value

    def allowed(self) -> str:
        return self.what


@dataclass(frozen=True)
class ListSpec(Spec):
    item: TextSpec
    max_items: int = 64

    def parse(self, raw: object, *, text: bool) -> tuple[str, ...]:
        items: Sequence[object]
        if isinstance(raw, (list, tuple)):
            items = raw
        elif text and isinstance(raw, str):
            items = [part.strip() for part in raw.split(",")] if raw.strip() else []
        else:
            raise _Bad(f"must be a list of {self.item.what}, got {_got(raw)}")
        if len(items) > self.max_items:
            raise _Bad(f"must have at most {self.max_items} entries, got {len(items)}")
        out = tuple(self.item.parse(i, text=False) for i in items)
        if len(set(out)) != len(out):
            raise _Bad("must not list the same entry twice")
        return out

    def allowed(self) -> str:
        return f"a list of {self.item.what}"

    def render(self, value: Any) -> str:
        return ", ".join(value) if value else "(none)"

    def toml(self, value: Any) -> str:
        return "[" + ", ".join(json.dumps(v, ensure_ascii=False) for v in value) + "]"

    def jsonable(self, value: Any) -> Any:
        return list(value)


@dataclass(frozen=True)
class DenyFloorSpec(Spec):
    """``auto`` (the vault's own floor) or the exact list of folder names to deny."""

    items: ListSpec

    def parse(self, raw: object, *, text: bool) -> str | tuple[str, ...]:
        if raw == "auto" or (text and isinstance(raw, str) and raw.strip() == "auto"):
            return "auto"
        return self.items.parse(raw, text=text)

    def allowed(self) -> str:
        return "auto, or a list of folder names"

    def render(self, value: Any) -> str:
        return "auto" if value == "auto" else self.items.render(value)

    def toml(self, value: Any) -> str:
        return '"auto"' if value == "auto" else self.items.toml(value)

    def jsonable(self, value: Any) -> Any:
        return value if value == "auto" else list(value)


@dataclass(frozen=True)
class LensSpec(Spec):
    """A lens name, or ``none`` (which is the same as having none)."""

    pattern: re.Pattern[str] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,40}")

    def parse(self, raw: object, *, text: bool) -> str | None:
        if raw is None or (isinstance(raw, str) and raw.strip().lower() == "none"):
            return None
        if isinstance(raw, str) and self.pattern.fullmatch(raw.strip() if text else raw):
            return raw.strip() if text else raw
        raise _Bad(f"must be a lens name (letters, digits, - and _) or none, got {_got(raw)}")

    def allowed(self) -> str:
        return "a lens name, or none"

    def render(self, value: Any) -> str:
        return "none" if value is None else str(value)

    def toml(self, value: Any) -> str:
        return json.dumps("none" if value is None else value)


# Options -----------------------------------------------------------------------------------------------

Access = Literal["neutral", "narrows", "widens"]


def _no_widening(old: Any, new: Any) -> bool:
    return False


@dataclass(frozen=True)
class Option:
    """One setting. ``widens(old, new)`` says whether moving from ``old`` to ``new`` gives anyone more access;
    ``effect(value)`` says in words what the widening value would do."""

    key: str
    spec: Spec
    default: Any
    doc: str
    access: Access = "neutral"
    widens: Callable[[Any, Any], bool] = _no_widening
    effect: Callable[[Any], str] = str
    env: tuple[str, ...] = ()
    file_ok: bool = True
    default_factory: Callable[[], Any] | None = None
    note: str = ""

    @property
    def area(self) -> str:
        return self.key.split(".", 1)[0] if "." in self.key else "general"

    def default_value(self) -> Any:
        return self.default_factory() if self.default_factory is not None else self.default

    def env_names(self) -> tuple[str, ...]:
        return (ENV_PREFIX + self.key.upper().replace(".", "_"), *self.env)


_ON_OFF = BoolSpec()
_FOLDER = TextSpec("a folder name", max_len=255)
_HOSTNAME = TextSpec("a host name or address", re.compile(r"[A-Za-z0-9.:\[\]_-]{1,253}"))
_ALLOWED_HOST = TextSpec(
    "a host name like edgewise.example.com or 192.168.1.20:7480", re.compile(r"[A-Za-z0-9.:\[\]_-]{1,260}")
)
_WORD = TextSpec("a short word or phrase", max_len=24)


def _effective_floor(value: Any) -> frozenset[str]:
    return frozenset(VAULT_DENY_FLOOR) if value == "auto" else frozenset(value)


_FOLDER_FILE_RANK: Final = {"narrow": 0, "ignore": 1, "trusted": 2}


def _home_default() -> str:
    return str(Path.cwd() / ".edgewise")


def _model_cache_default() -> str:
    return str(Path.home() / ".cache" / "edgewise" / "fastembed")


def _build_options() -> dict[str, Option]:
    o: list[Option] = [
        # Where things are, and how the servers are reached: the options the commands take today.
        Option(
            "home",
            TextSpec("a folder path", max_len=4096),
            "",
            "The state folder: grants, agents, receipts, this file.",
            env=(),
            file_ok=False,
            default_factory=_home_default,
            note="Set by --home or $EDGEWISE_HOME only; the settings file lives inside it.",
        ),
        Option(
            "model_cache",
            TextSpec("a folder path", max_len=4096),
            "",
            "Where the embedding model is cached.",
            default_factory=_model_cache_default,
        ),
        Option(
            "index.dir",
            TextSpec("a folder path, or off", max_len=4096),
            "",
            "Where saved keyword postings go, for every home of the process; off saves none.",
            file_ok=False,
            note="Set by $EDGEWISE_INDEX_DIR only; unset, each home keeps its own in <home>/index.",
        ),
        Option(
            "index.max_mb",
            IntSpec(0, 1_048_576),
            4096,
            "The cap on one folder's saved keyword postings, in MB.",
            file_ok=False,
            note="Set by $EDGEWISE_INDEX_MAX_MB only.",
        ),
        Option(
            "text",
            EnumSpec(("relate", "postings")),
            "relate",
            "Which engine reads keyword search: Relate's own full-text index, or Edgewise's postings.",
            file_ok=False,
            note="Set by $EDGEWISE_TEXT only; both give the same rows.",
        ),
        Option(
            "bench.model",
            TextSpec("a model id", max_len=100),
            "claude-sonnet-5-5",
            "The model the bench runs use.",
            env=("BENCH_MODEL",),
        ),
        Option("serve.host", _HOSTNAME, "127.0.0.1", "Address `edgewise serve --http` binds."),
        Option("serve.port", IntSpec(0, 65535), 7480, "Port `edgewise serve --http` binds."),
        Option(
            "serve.allowed_host",
            ListSpec(_ALLOWED_HOST),
            (),
            "Names the HTTP server answers to besides the loopback names.",
        ),
        Option(
            "ui.host",
            _HOSTNAME,
            "127.0.0.1",
            "Address `edgewise ui` binds (loopback only; the command enforces it).",
        ),
        Option("ui.port", IntSpec(0, 65535), 7470, "Port `edgewise ui` binds."),
        # Lifecycle.
        Option(
            "lifecycle.enabled",
            EnumSpec(("auto", "on", "off")),
            "auto",
            "Lifecycle marks: on when any fact exists (auto).",
        ),
        Option(
            "lifecycle.note_marks",
            EnumSpec(("all", "descriptive", "none")),
            "all",
            "Which marks a note's front matter may set (ranking only).",
        ),
        Option(
            "lifecycle.history_param",
            EnumSpec(("auto", "on", "off")),
            "auto",
            "Publish the `history` parameter (auto: when the store has facts).",
        ),
        Option(
            "lifecycle.as_of",
            AsOfSpec(),
            "now",
            "The date the lifecycle is read at (the bench sets the run's date).",
        ),
        Option("lifecycle.redirect_max_steps", IntSpec(1, 64), 16, "Longest redirect chain followed."),
        Option("lifecycle.skipped_line", _ON_OFF, True, "Say in the brief when outdated items were skipped."),
        Option(
            "lifecycle.date_format", EnumSpec(("Nov 3", "2026-11-03")), "Nov 3", "How dates read in a brief."
        ),
        # Badges.
        Option("badges.weight", FloatSpec(0.0, 1.0), 0.5, "How much a badge counts in ranking."),
        Option("badges.show_in_brief", _ON_OFF, True, "Show badges in the brief."),
        *[
            Option(f"badges.words.{name}", _WORD, name, f"The word the brief uses for the {name} badge.")
            for name in ("truth", "verified", "draft", "decision", "outdated")
        ],
        # Tags.
        Option(
            "tags.show_to_agents",
            _ON_OFF,
            False,
            "Show tags to agents.",
            "widens",
            widens=lambda old, new: bool(new) and not old,
            effect=lambda v: "agents would be shown the owner's tags",
        ),
        Option("tags.inline", _ON_OFF, False, "Write tags inline in the brief."),
        Option("aliases.same_as", _ON_OFF, True, "Treat `same_as` links as one item."),
        Option("pins.enabled", _ON_OFF, True, "Use pins."),
        Option("conflicts.enabled", _ON_OFF, True, "Show conflict flags."),
        Option("shortcuts.enabled", _ON_OFF, True, "Use shortcuts."),
        Option(
            "shortcuts.max_fanout", IntSpec(1, 1000), 64, "Most links a shortcut may stand for at one step."
        ),
        Option("shortcuts.max_steps", IntSpec(2, 4), 4, "Longest shortcut, in steps."),
        # Memory.
        Option("memory.enabled", _ON_OFF, True, "Path memory (the bench forces it off)."),
        Option(
            "memory.share",
            EnumSpec(("agent",)),
            "agent",
            "Whose memory one agent learns from (agent only; region sharing is not offered).",
        ),
        Option("memory.weight", FloatSpec(0.0, 1.0), 0.25, "How much memory counts in ranking."),
        Option("memory.half_life_days", IntSpec(1, 365), 14, "Days until a remembered path counts half."),
        Option("memory.max_items", IntSpec(32, 10000), 512, "Most paths remembered per agent."),
        Option(
            "memory.promote",
            EnumSpec(("own", "propose", "off")),
            "own",
            "What happens to a path used again and again.",
        ),
        Option("memory.promote_uses", IntSpec(2, 100), 5, "Uses before a path may be promoted."),
        Option(
            "memory.promote_questions",
            IntSpec(2, 100),
            3,
            "Different questions before a path may be promoted.",
        ),
        # Proposals.
        Option("proposals.enabled", _ON_OFF, True, "Agent proposals (only on grants issued with --propose)."),
        Option("proposals.per_question", IntSpec(1, 100), 10, "Most proposals one question may carry."),
        Option("proposals.per_hour", IntSpec(1, 100), 30, "Most proposals one agent may make in an hour."),
        # Rules.
        Option(
            "rules.folder_file",
            EnumSpec(("narrow", "ignore", "trusted")),
            "narrow",
            "How a folder's own rules file counts: narrowing only, ignored, or trusted in full.",
            "widens",
            widens=lambda old, new: _FOLDER_FILE_RANK[new] > _FOLDER_FILE_RANK[old],
            effect=lambda v: (
                "a folder's own rules file would be trusted in full"
                if v == "trusted"
                else "a folder's own rules file would be ignored, so its private lines would not apply"
            ),
            note="`trusted` widens (spec); `ignore` also counts here: it drops a folder's narrowing lines.",
        ),
        Option(
            "rules.deny_floor",
            DenyFloorSpec(ListSpec(_FOLDER)),
            "auto",
            "Folders no rule may open: auto is Personal, Finances, H1B on the owner's vault, none elsewhere.",
            "widens",
            widens=lambda old, new: bool(_effective_floor(old) - _effective_floor(new)),
            effect=lambda v: (
                "these folders would no longer be denied: "
                + (", ".join(sorted(frozenset(VAULT_DENY_FLOOR) - _effective_floor(v))) or "(none)")
            ),
            note="Any list that leaves out Personal, Finances or H1B lifts that folder.",
        ),
        # Import.
        Option(
            "import.front_matter_in_body",
            EnumSpec(("keep", "strip")),
            "keep",
            "Keep a note's front matter in the stored body.",
        ),
        Option(
            "import.redact_private_links",
            _ON_OFF,
            True,
            "Hide links to private notes in visible notes.",
            "widens",
            widens=lambda old, new: bool(old) and not new,
            effect=lambda v: "links to private notes would show in the text of visible notes",
        ),
        Option("import.batch_ids", _ON_OFF, False, "Tag each imported item with its import batch."),
        # Tiles and trace.
        Option(
            "tiles.overlay_max", IntSpec(0, 100000), 1000, "Most items in the overlay beside the built tiles."
        ),
        Option("trace.enabled", _ON_OFF, True, "Keep the question trace."),
        Option("trace.parents_per_level", IntSpec(1, 32), 8, "Parents shown per level in the trace."),
    ]
    return {opt.key: opt for opt in o}


OPTIONS: Final[dict[str, Option]] = _build_options()

AGENT_OPTIONS: Final[dict[str, Option]] = {
    "lens": Option(
        "lens",
        LensSpec(),
        None,
        "A lens that narrows what this agent is shown.",
        "narrows",
        widens=lambda old, new: old is not None and new is None,
        effect=lambda v: "the agent's lens would be dropped, so it would see everything its region allows",
    ),
    "memory": Option("memory", _ON_OFF, True, "Path memory for this agent (overrides memory.enabled)."),
}

_SECTIONS: Final = frozenset(k.split(".", 1)[0] for k in OPTIONS if "." in k) | {"agents", "widened"}
_TOP_KEYS: Final = frozenset({"version"}) | {k for k in OPTIONS if "." not in k and OPTIONS[k].file_ok}


def bench_forced(as_of: str | None = None) -> dict[str, Any]:
    """The values the bench runner forces (spec 15): memory off, and the run's date when it has one."""
    forced: dict[str, Any] = {"memory.enabled": False}
    if as_of is not None:
        forced["lifecycle.as_of"] = as_of
    return forced


def _agent_option(key: str) -> tuple[str, Option] | None:
    """``agents.<name>.<lens|memory>`` as (name, option); ``None`` for any other key."""
    parts = key.split(".")
    if (
        len(parts) == 3
        and parts[0] == "agents"
        and AGENT_NAME.fullmatch(parts[1])
        and parts[2] in AGENT_OPTIONS
    ):
        return parts[1], AGENT_OPTIONS[parts[2]]
    return None


def _find(key: str) -> Option | None:
    if key in OPTIONS:
        return OPTIONS[key]
    hit = _agent_option(key)
    return hit[1] if hit else None


def _suggest(key: str, extra: Iterable[str] = ()) -> str:
    pool = [*OPTIONS, *(f"agents.<name>.{k}" for k in AGENT_OPTIONS), *extra]
    close = difflib.get_close_matches(key, pool, n=1, cutoff=0.6)
    if close:
        return f' (did you mean "{close[0]}"?)'
    return "; `edgewise settings keys` lists every setting"


# Secrets -----------------------------------------------------------------------------------------------

_SECRET_WORDS: Final = frozenset({"auth", "pwd", "hmac"})
_SECRET_STEMS: Final = (
    "secret", "passw", "token", "apikey", "credential", "bearer", "authoriz", "cookie", "privatekey",
    "accesskey", "signingkey", "sessionid", "passphrase",
)  # fmt: skip


_SECRET_VALUE: Final = re.compile(
    r"(?:sk[-][A-Za-z0-9_-]{16}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8}|gh[pousr]_[A-Za-z0-9]{20}"
    r"|github_pat_[A-Za-z0-9_]{20}|xox[abprs][-][A-Za-z0-9-]{8}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|Bearer\s+\S{8}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
_OPAQUE_VALUE: Final = re.compile(r"[A-Za-z0-9_=+-]{40,}")


def _secret_key(key: str) -> bool:
    words = [w for w in re.split(r"[^a-z0-9]+", key.lower()) if w]
    joined = "".join(words)
    return any(w in _SECRET_WORDS for w in words) or any(stem in joined for stem in _SECRET_STEMS)


def _secret_value(value: object) -> bool:
    if isinstance(value, str):
        return bool(_SECRET_VALUE.match(value) or _OPAQUE_VALUE.fullmatch(value))
    if isinstance(value, (list, tuple)):
        return any(_secret_value(v) for v in value)
    return False


# Values and sources ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """Where a value came from: its layer, and the detail that finds it (a file line, a variable, a flag)."""

    layer: Layer
    detail: str = ""

    def __str__(self) -> str:
        names = {
            "default": "default",
            "file": "settings file",
            "env": "environment",
            "flag": "flag",
            "bench": "forced by the bench",
        }
        return f"{names[self.layer]} {self.detail}".strip()


DEFAULT_SOURCE: Final = Source("default")


@dataclass(frozen=True)
class Value:
    value: Any
    source: Source


@dataclass(frozen=True)
class Row:
    key: str
    shown: str
    source: str
    layer: Layer
    access: Access
    is_default: bool


@dataclass(frozen=True)
class AgentView:
    """What one agent gets: its lens and its path-memory switch, each with the source that decided it."""

    name: str
    lens: str | None
    lens_source: Source
    memory: bool
    memory_source: Source


def settings_path(home: str | Path | None = None, *, env: Mapping[str, str] | None = None) -> Path:
    """``<home>/edgewise.toml`` for the home the same way ``Home`` finds it."""
    return _home_root(home, os.environ if env is None else env)[0] / FILE_NAME


def _home_root(flag: str | Path | None, env: Mapping[str, str]) -> tuple[Path, Source]:
    if flag is not None:
        return Path(flag), Source("flag", "--home")
    if env.get("EDGEWISE_HOME"):
        return Path(env["EDGEWISE_HOME"]), Source("env", "$EDGEWISE_HOME")
    return Path.cwd() / ".edgewise", DEFAULT_SOURCE


@dataclass(frozen=True)
class Settings:
    """The resolved settings. Read a value with ``get`` and its source with ``source``."""

    home: Path
    path: Path
    file_found: bool
    values: Mapping[str, Value]
    agents: Mapping[str, Mapping[str, Value]]
    warnings: tuple[str, ...] = ()

    def get(self, key: str) -> Any:
        try:
            return self.values[key].value
        except KeyError:
            raise KeyError(f"unknown setting {key!r}{_suggest(key)}") from None

    __getitem__ = get

    def get_bool(self, key: str) -> bool:
        return bool(self.get(key))

    def get_int(self, key: str) -> int:
        return int(self.get(key))

    def get_float(self, key: str) -> float:
        return float(self.get(key))

    def get_str(self, key: str) -> str:
        return str(self.get(key))

    def source(self, key: str) -> Source:
        self.get(key)
        return self.values[key].source

    def for_agent(self, name: str) -> AgentView:
        """The agent's lens and memory: its own ``[agents.<name>]`` entry, else the global value. The bench's
        forced ``memory.enabled`` beats an agent's own switch."""
        if not AGENT_NAME.fullmatch(name):
            raise ValueError(f"{name!r} is not an agent name (lowercase letters, digits and -)")
        own = self.agents.get(name, {})
        lens = own.get("lens", Value(None, DEFAULT_SOURCE))
        memory = self.values["memory.enabled"]
        if "memory" in own and memory.source.layer != "bench":
            memory = own["memory"]
        return AgentView(name, lens.value, lens.source, bool(memory.value), memory.source)

    def rows(self, agent: str | None = None) -> list[Row]:
        """Every setting with its value and source, in schema order, then (with ``agent``) that agent's."""
        out = [
            Row(
                k,
                OPTIONS[k].spec.render(v.value),
                str(v.source),
                v.source.layer,
                OPTIONS[k].access,
                v.source.layer == "default",
            )
            for k, v in self.values.items()
        ]
        if agent is not None:
            view = self.for_agent(agent)
            out.append(
                Row(
                    f"agents.{agent}.lens",
                    view.lens or "none",
                    str(view.lens_source),
                    view.lens_source.layer,
                    "narrows",
                    view.lens_source.layer == "default",
                )
            )
            out.append(
                Row(
                    f"agents.{agent}.memory",
                    "on" if view.memory else "off",
                    str(view.memory_source),
                    view.memory_source.layer,
                    "neutral",
                    view.memory_source.layer == "default",
                )
            )
        return out

    def format(self, agent: str | None = None) -> str:
        """The table `edgewise settings show` prints: key, value, where it came from."""
        rows = self.rows(agent)
        kw = max(len(r.key) for r in rows)
        vw = max(len(r.shown) for r in rows)
        lines = [f"{r.key.ljust(kw)}  {r.shown.ljust(vw)}  {r.source}" for r in rows]
        lines += [f"warning: {w}" for w in self.warnings]
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        """Plain values, for JSON: ``{key: value}`` plus ``agents``."""
        out: dict[str, Any] = {k: OPTIONS[k].spec.jsonable(v.value) for k, v in self.values.items()}
        out["agents"] = {
            a: {k: AGENT_OPTIONS[k].spec.jsonable(v.value) for k, v in sorted(vals.items())}
            for a, vals in sorted(self.agents.items())
        }
        return out

    def digest(self) -> str:
        """A hash of the effective values (not their sources), for a receipt that says which settings ran."""
        blob = json.dumps({"v": SETTINGS_VERSION, **self.as_dict()}, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()


# Reading the file --------------------------------------------------------------------------------------

_HEADER: Final = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?$")
_KEYLINE: Final = re.compile(
    r"""^\s*((?:"[^"]*"|'[^']*'|[A-Za-z0-9_-]+)(?:\s*\.\s*(?:"[^"]*"|'[^']*'|[A-Za-z0-9_-]+))*)\s*="""
)
_PART: Final = re.compile(r"""\"[^\"]*\"|'[^']*'|[^.\s]+""")
_QUOTED: Final = re.compile(r"""\"[^\"]*\"|'[^']*'""")


def _parts(dotted: str) -> list[str]:
    return [p.strip("\"'") for p in _PART.findall(dotted)]


def _locate(text: str) -> dict[str, int]:
    """Line numbers of keys (``tags.inline`` to 7) by scanning the text; only used to point at a line."""
    lines: dict[str, int] = {}
    table: list[str] = []
    depth = 0
    for no, raw in enumerate(text.splitlines(), start=1):
        if depth > 0:
            bare = _QUOTED.sub("", raw).split("#", 1)[0]
            depth += bare.count("[") - bare.count("]")
            continue
        header = _HEADER.match(raw)
        if header:
            table = _parts(header.group(1))
            lines.setdefault(".".join(table), no)
            continue
        key = _KEYLINE.match(raw)
        if key:
            lines.setdefault(".".join([*table, *_parts(key.group(1))]), no)
            rest = _QUOTED.sub("", raw[key.end() :]).split("#", 1)[0]
            depth = max(0, rest.count("[") - rest.count("]"))
    return lines


@dataclass
class _FileData:
    path: Path
    entries: dict[str, tuple[Any, int | None]]
    acks: dict[str, str]
    issues: list[Issue]
    found: bool
    version: int = SETTINGS_VERSION

    def origin(self, line: int | None) -> str:
        return f"{self.path.name}:{line}" if line else self.path.name


def _scan_secret_keys(raw: Mapping[str, Any], prefix: str, found: list[str]) -> None:
    for k, v in raw.items():
        path = f"{prefix}{k}"
        if _secret_key(str(k)):
            found.append(path)
        elif isinstance(v, dict):
            _scan_secret_keys(v, path + ".", found)


def _read_file(path: Path) -> _FileData:
    data = _FileData(path, {}, {}, [], found=path.is_file())
    if not data.found:
        return data
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        data.issues.append(Issue("", f"cannot read the settings file: {e}", path.name))
        return data
    return _parse_text(text, path)


def _parse_text(text: str, path: Path) -> _FileData:
    data = _FileData(path, {}, {}, [], found=True)
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        data.issues.append(Issue("", f"not valid TOML: {e}", path.name))
        return data
    lines = _locate(text)

    def issue(key: str, message: str) -> None:
        data.issues.append(Issue(key, message, data.origin(lines.get(key))))

    secrets_found: list[str] = []
    _scan_secret_keys(raw, "", secrets_found)
    for key in secrets_found:
        issue(
            key,
            "looks like a secret, and secrets are never kept in the settings file "
            "(keys and tokens stay in the home's secret files and the provider's own variable)",
        )
    secret_paths = set(secrets_found)

    version = raw.get("version", SETTINGS_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        issue("version", f"must be a whole number, got {_got(version)}")
    elif version != SETTINGS_VERSION:
        issue(
            "version",
            f"is {version}, but this program reads version {SETTINGS_VERSION}"
            + (" (upgrade Edgewise to read a newer file)" if version > SETTINGS_VERSION else ""),
        )
    else:
        data.version = version

    def leaf(key: str, value: Any, opt: Option) -> None:
        if not opt.file_ok:
            issue(
                key, "cannot be set in the settings file (the file lives in it); use --home or $EDGEWISE_HOME"
            )
            return
        try:
            if _secret_value(value):
                raise _Bad("looks like a secret, and secrets are never kept in the settings file")
            data.entries[key] = (opt.spec.parse(value, text=False), lines.get(key))
        except _Bad as e:
            issue(key, f"{e}")

    def walk(table: Mapping[str, Any], prefix: str) -> None:
        for name, value in table.items():
            key = f"{prefix}{name}"
            if key in secret_paths or (prefix == "" and name in {"version", "widened", "agents"}):
                continue
            if key in OPTIONS:
                leaf(key, value, OPTIONS[key])
            elif isinstance(value, dict):
                if any(k.startswith(key + ".") for k in OPTIONS):
                    walk(value, key + ".")
                elif any(sp.startswith(key + ".") for sp in secret_paths):
                    continue
                else:
                    issue(key, f"unknown section{_suggest(key, _SECTIONS)}")
            else:
                issue(key, f"unknown key{_suggest(key)}")

    walk(raw, "")

    agents = raw.get("agents", {})
    if not isinstance(agents, dict):
        issue("agents", "must be a table of [agents.<name>] tables")
    else:
        for agent, table in agents.items():
            if not AGENT_NAME.fullmatch(str(agent)):
                issue(
                    f"agents.{agent}",
                    "is not an agent name (lowercase letters, digits and -, at most 41 characters)",
                )
            elif not isinstance(table, dict):
                issue(f"agents.{agent}", f"must be a table such as [agents.{agent}]")
            else:
                for k, v in table.items():
                    key = f"agents.{agent}.{k}"
                    if key in secret_paths:
                        continue
                    if k in AGENT_OPTIONS:
                        leaf(key, v, AGENT_OPTIONS[k])
                    else:
                        close = difflib.get_close_matches(str(k), list(AGENT_OPTIONS), n=1, cutoff=0.6)
                        hint = (
                            f' (did you mean "{close[0]}"?)'
                            if close
                            else f" (an agent takes {' and '.join(AGENT_OPTIONS)})"
                        )
                        issue(key, f"unknown key{hint}")

    acks = raw.get("widened", {})
    if not isinstance(acks, dict):
        issue("widened", "must be a table written by `edgewise settings set ... --widen`")
    else:
        for k, v in acks.items():
            if _find(str(k)) is None:
                issue(f"widened.{k}", f"unknown key{_suggest(str(k))}")
            elif not (isinstance(v, str) and re.fullmatch(re.escape(ACK_PREFIX) + "[0-9a-f]{64}", v)):
                issue(
                    f"widened.{k}",
                    "is not an owner acknowledgement; delete it and re-apply the value with --widen",
                )
            else:
                data.acks[str(k)] = v
    return data


# The owner step ----------------------------------------------------------------------------------------


def _ack_key_path(root: Path) -> Path:
    return root / ACK_KEY_NAME


def _read_ack_key(root: Path) -> bytes | None:
    try:
        key = _ack_key_path(root).read_bytes()
    except OSError:
        return None
    return key if len(key) == 32 else None


def _ensure_ack_key(root: Path) -> bytes:
    existing = _read_ack_key(root)
    if existing is not None:
        return existing
    path = _ack_key_path(root)
    if path.exists():
        raise SettingsError(
            [
                Issue(
                    "",
                    f"{path} is not a 32-byte key; move it away "
                    "(widened values must then be applied again with --widen)",
                )
            ]
        )
    root.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


def _canonical(key: str, value: Any) -> bytes:
    opt = _find(key)
    shown = opt.spec.jsonable(value) if opt else value
    return json.dumps([key, shown], sort_keys=True, separators=(",", ":")).encode()


def _ack(key_bytes: bytes, key: str, value: Any) -> str:
    return ACK_PREFIX + hmac.new(key_bytes, _canonical(key, value), hashlib.sha256).hexdigest()


def _mark(root: Path, key: str, value: Any, dry_run: bool) -> str:
    """The owner's acknowledgement for this value (a placeholder in a dry run, which writes no key)."""
    return ACK_PREFIX + "0" * 64 if dry_run else _ack(_ensure_ack_key(root), key, value)


def _acked(root: Path, acks: Mapping[str, str], key: str, value: Any) -> bool:
    secret = _read_ack_key(root)
    given = acks.get(key)
    return secret is not None and given is not None and hmac.compare_digest(given, _ack(secret, key, value))


def _cli_text(value: Any) -> str:
    if isinstance(value, (tuple, list)):
        return ",".join(value)
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def _widening_message(key: str, value: Any, opt: Option, source: Source | None) -> str:
    """Why a value is refused and the exact owner step. ``source`` is ``None`` for a change being made now."""
    shown = opt.spec.render(value)
    head = f"{key} = {shown}"
    if source is None:
        return f"{head} widens access: {opt.effect(value)}. Owner step: repeat the change with --widen."
    if source.layer == "file":
        fix = f"edgewise settings set {key} {shlex.quote(_cli_text(value))} --widen"
        how = "the file holds it without this home's acknowledgement (edited by hand, or copied in)"
    else:
        fix = "add --widen to this command"
        how = "it needs the owner step for this run"
    return f"{head} ({source}) widens access: {opt.effect(value)}. {how}. Owner step: {fix}."


# Loading -----------------------------------------------------------------------------------------------


def parse_assignments(items: Iterable[str]) -> dict[str, str]:
    """``["tags.inline=on", "serve.port=9000"]`` to a flags mapping; no ``=`` or a repeat is an error."""
    out: dict[str, str] = {}
    issues: list[Issue] = []
    for item in items:
        key, eq, value = item.partition("=")
        key = key.strip()
        if not eq or not key:
            issues.append(Issue(item, "expected KEY=VALUE, like tags.inline=on", "--set"))
        elif key in out:
            issues.append(Issue(key, "is given twice", "--set"))
        else:
            out[key] = value
    if issues:
        raise SettingsError(issues)
    return out


def load(
    *,
    home: str | Path | None = None,
    file: str | Path | None = None,
    flags: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    forced: Mapping[str, Any] | None = None,
    widen: bool = False,
) -> Settings:
    """Resolve every setting: forced > flags > environment > file > default, each value with its source.

    ``flags`` maps a key (``tags.inline``, ``agents.product.memory``, or ``home``) to the value given for this
    run. ``widen`` is the owner step for this run: it lets a widening value from a flag or the environment
    through (a widening value in the file needs the acknowledgement ``change`` writes, never this).
    Raises ``SettingsError`` listing every problem, or ``WideningRefused``.
    """
    env_map: Mapping[str, str] = os.environ if env is None else env
    flag_map = dict(flags or {})
    issues: list[Issue] = []

    home_flag = flag_map.pop("home", None)
    root, home_source = _home_root(home_flag if home_flag is not None else home, env_map)
    path = Path(file) if file is not None else root / FILE_NAME

    values: dict[str, Value] = {k: Value(o.default_value(), DEFAULT_SOURCE) for k, o in OPTIONS.items()}
    values["home"] = Value(str(root), home_source)
    agents: dict[str, dict[str, Value]] = {}
    warnings: list[str] = []

    def put(key: str, value: Any, source: Source) -> None:
        hit = _agent_option(key)
        if hit is None:
            values[key] = Value(value, source)
        else:
            agents.setdefault(hit[0], {})[hit[1].key] = Value(value, source)

    def apply(key: str, raw: Any, source: Source, origin: str) -> None:
        opt = _find(key)
        if _secret_key(key):
            issues.append(
                Issue(key, "looks like a secret, and secrets are never accepted as settings", origin)
            )
        elif opt is None:
            issues.append(Issue(key, f"unknown key{_suggest(key)}", origin))
        else:
            try:
                if _secret_value(raw):
                    raise _Bad("looks like a secret, and secrets are never accepted as settings")
                put(key, opt.spec.parse(raw, text=True), source)
            except _Bad as e:
                issues.append(Issue(key, f"{e}", origin))

    data = _read_file(path)
    issues += data.issues
    if not data.issues:
        for key, (value, line) in data.entries.items():
            put(key, value, Source("file", f"{path.name}:{line}" if line else path.name))

    for key, opt in OPTIONS.items():
        if key == "home":
            continue
        for name in opt.env_names():
            raw = env_map.get(name)
            if raw:
                apply(key, raw, Source("env", f"${name}"), f"${name}")
                break
    known_env = {n for o in OPTIONS.values() for n in o.env_names()}
    for name in sorted(env_map):
        if name.startswith(ENV_PREFIX) and name not in known_env and env_map[name]:
            close = difflib.get_close_matches(name, sorted(known_env), n=1, cutoff=0.8)
            if close:
                warnings.append(f"${name} is not a setting and was ignored (did you mean ${close[0]}?)")

    for key, raw in flag_map.items():
        apply(key, raw, Source("flag", "--set" if "." in key else f"--{key.replace('_', '-')}"), "--set")
    for key, raw in (forced or {}).items():
        apply(key, raw, Source("bench"), "bench")

    if issues:
        raise SettingsError(issues)

    refused = [
        _widening_message(key, v.value, OPTIONS[key], v.source)
        for key, v in values.items()
        if v.source.layer != "default"
        and OPTIONS[key].widens(OPTIONS[key].default_value(), v.value)
        and not (_acked(root, data.acks, key, v.value) if v.source.layer == "file" else widen)
    ]
    if refused:
        raise WideningRefused([Issue("", m) for m in refused])

    for key in data.acks:
        v = values.get(key)
        if (
            v is None
            or v.source.layer != "file"
            or not OPTIONS[key].widens(OPTIONS[key].default_value(), v.value)
        ):
            warnings.append(
                f"{path.name}: the acknowledgement for {key} is not needed any more "
                f"(`edgewise settings unset {key}` clears the value)"
            )
    return Settings(root, path, data.found, values, {a: dict(v) for a, v in agents.items()}, tuple(warnings))


# Checking a file without loading it --------------------------------------------------------------------


@dataclass(frozen=True)
class CheckReport:
    """What `edgewise settings check` prints. ``ok`` is true when there is nothing to fix."""

    path: Path
    found: bool
    issues: tuple[Issue, ...]
    widening: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.issues and not self.widening

    def format(self) -> str:
        if not self.found:
            return f"{self.path}: no settings file; every setting has its default."
        lines = [i.text for i in self.issues]
        lines += [f"widening: {w}" for w in self.widening]
        lines += [f"warning: {w}" for w in self.warnings]
        return "\n".join(lines) if lines else f"{self.path}: ok"


def check(
    *, home: str | Path | None = None, file: str | Path | None = None, env: Mapping[str, str] | None = None
) -> CheckReport:
    """Validate the settings file alone (not the environment or flags): every problem with its line, every
    value that widens access and lacks the owner's acknowledgement. Writes nothing."""
    env_map: Mapping[str, str] = os.environ if env is None else env
    root = _home_root(home, env_map)[0]
    path = Path(file) if file is not None else root / FILE_NAME
    data = _read_file(path)
    widening: list[str] = []
    warnings: list[str] = []
    if not data.issues:
        for key, (value, line) in data.entries.items():
            opt = _find(key)
            if (
                opt is not None
                and opt.widens(opt.default_value(), value)
                and not _acked(root, data.acks, key, value)
            ):
                widening.append(
                    _widening_message(
                        key, value, opt, Source("file", f"{path.name}:{line}" if line else path.name)
                    )
                )
        for key in data.acks:
            entry = data.entries.get(key)
            opt = _find(key)
            if entry is None or opt is None or not opt.widens(opt.default_value(), entry[0]):
                warnings.append(f"the acknowledgement for {key} is not needed any more")
    return CheckReport(path, data.found, tuple(data.issues), tuple(widening), tuple(warnings))


# Changing the file -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    key: str
    old: Any
    new: Any
    widens: bool

    def describe(self) -> str:
        opt = _find(self.key)
        spec = opt.spec if opt else TextSpec("text")
        old = spec.render(self.old)
        new = spec.render(self.new)
        return f"{self.key}: {old} -> {new}" + ("  (widens access)" if self.widens else "")


@dataclass(frozen=True)
class ChangeResult:
    path: Path
    changes: tuple[Change, ...]
    text: str


def _render_file(entries: Mapping[str, Any], acks: Mapping[str, str]) -> str:
    out = [
        "# Edgewise settings. Written by `edgewise settings`; edit by hand if you like, then run",
        "# `edgewise settings check`. Anything left out has its default. Never put a key or token here.",
        f"version = {SETTINGS_VERSION}",
    ]
    tables: dict[str, list[tuple[str, str]]] = {}
    top: list[tuple[str, str]] = []
    for key in sorted(entries, key=_order):
        opt = _find(key)
        assert opt is not None
        table, _, leaf = key.rpartition(".")
        line = (leaf, opt.spec.toml(entries[key]))
        if table:
            tables.setdefault(table, []).append(line)
        else:
            top.append(line)
    out += [f"{k} = {v}" for k, v in top]
    for table, lines in tables.items():
        out += ["", f"[{table}]", *[f"{k} = {v}" for k, v in lines]]
    if acks:
        out += [
            "",
            "# The owner's acknowledgement of each value that widens access; only this home can check them.",
            "[widened]",
        ]
        out += [f'"{k}" = "{v}"' for k, v in sorted(acks.items())]
    return "\n".join(out) + "\n"


def _order(key: str) -> tuple[int, int, str]:
    if key in OPTIONS:
        return (0, list(OPTIONS).index(key), key)
    return (1, 0, key)


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".edgewise-settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def change(
    updates: Mapping[str, Any] | None = None,
    *,
    unset: Iterable[str] = (),
    home: str | Path | None = None,
    file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    widen: bool = False,
    dry_run: bool = False,
) -> ChangeResult:
    """Set and unset keys in the settings file, atomically, and return what changed.

    A change that widens anyone's access (relative to the old value) or leaves a value that widens relative
    to the default without the owner's acknowledgement is refused with ``WideningRefused`` unless
    ``widen=True`` (the owner step: ``--widen`` on the command, the confirm in the UI). Narrowing needs
    nothing. Writing rewrites the file in its standard form, so comments in it are not kept. With
    ``dry_run`` nothing is written.
    """
    env_map: Mapping[str, str] = os.environ if env is None else env
    root = _home_root(home, env_map)[0]
    path = Path(file) if file is not None else root / FILE_NAME
    data = _read_file(path)
    if data.issues:
        raise SettingsError(data.issues)

    entries = {k: v for k, (v, _line) in data.entries.items()}
    issues: list[Issue] = []
    new_entries = dict(entries)
    touched: set[str] = set()

    for key in unset:
        if _find(key) is None:
            issues.append(Issue(key, f"unknown key{_suggest(key)}", "unset"))
        elif key not in new_entries:
            continue
        else:
            del new_entries[key]
            touched.add(key)
    for key, raw in (updates or {}).items():
        opt = _find(key)
        if _secret_key(key):
            issues.append(Issue(key, "looks like a secret, and secrets are never kept in the settings file"))
        elif opt is None:
            issues.append(Issue(key, f"unknown key{_suggest(key)}"))
        elif not opt.file_ok:
            issues.append(Issue(key, "cannot be set in the settings file; use --home or $EDGEWISE_HOME"))
        else:
            try:
                if _secret_value(raw):
                    raise _Bad("looks like a secret, and secrets are never kept in the settings file")
                new_entries[key] = opt.spec.parse(raw, text=True)
                touched.add(key)
            except _Bad as e:
                issues.append(Issue(key, f"{e}"))
    if issues:
        raise SettingsError(issues)

    changes: list[Change] = []
    new_acks: dict[str, str] = {}
    refused: list[str] = []
    for key in sorted(new_entries, key=_order):
        opt = _find(key)
        assert opt is not None
        old_value = entries.get(key, opt.default_value())
        new_value = new_entries.get(key, opt.default_value())
        is_changed = key in touched and (key not in entries or old_value != new_value)
        wider_than_old = opt.widens(old_value, new_value)
        wide_vs_default = opt.widens(opt.default_value(), new_value)
        had_ack = key in entries and _acked(root, data.acks, key, old_value)
        if is_changed:
            changes.append(Change(key, old_value, new_value, wider_than_old))
        if key not in touched:
            # Untouched: it stays as it is, and a widening value must already carry the owner's mark.
            if wide_vs_default and had_ack:
                new_acks[key] = data.acks[key]
            elif wide_vs_default:
                refused.append(_widening_message(key, new_value, opt, Source("file", path.name)))
            continue
        # Touched: free when it is no wider than what the owner already approved (or than the default).
        if not (widen or (not wider_than_old and (had_ack or not wide_vs_default))):
            refused.append(_widening_message(key, new_value, opt, None))
        elif wide_vs_default and not is_changed:
            new_acks[key] = data.acks[key] if had_ack else _mark(root, key, new_value, dry_run)
        elif wide_vs_default:
            new_acks[key] = _mark(root, key, new_value, dry_run)
    # A lens dropped by unset: widening relative to the old value, with nothing left to acknowledge.
    for key in touched - set(new_entries):
        opt = _find(key)
        assert opt is not None
        if opt.widens(entries[key], opt.default_value()):
            changes.append(Change(key, entries[key], opt.default_value(), True))
            if not widen:
                refused.append(_widening_message(key, opt.default_value(), opt, None))
        else:
            changes.append(Change(key, entries[key], opt.default_value(), False))
    if refused:
        raise WideningRefused([Issue("", m) for m in refused])

    text = _render_file(new_entries, new_acks)
    verify = _parse_text(text, path)
    if verify.issues:  # pragma: no cover - a bug here must never reach the disk
        raise SettingsError(
            [
                Issue(
                    "",
                    "internal error: the rewritten file does not validate: "
                    + "; ".join(i.text for i in verify.issues),
                )
            ]
        )
    if not dry_run and (new_entries != entries or new_acks != data.acks):
        _write_atomic(path, text)
    return ChangeResult(path, tuple(changes), text)
