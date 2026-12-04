"""Path memory: which items, chain patterns and tiles an agent's recent questions used, kept per agent
and region, as ids and counts only (docs/path-memory.md; spec sections 9 and 11).

What it buys is ranking and learned shortcuts. It buys no speed (a Relate connection belongs to the thread
that opened it, so nothing can be fetched ahead), and nothing here claims otherwise.

    <home>/pathmem/<agent>/<region id>.json     one file per agent and region, mode 0600, sealed by an HMAC

A file holds what it was recorded against (the region's members digest and the lifecycle digest), the
items used (id to decayed count and last day), the chain patterns used (typed pattern to count, last day
and the questions it was used in) and the tiles used. It never holds a question, nor a hash of one: a
question is told apart from another only by an opaque token the caller makes up per question (the
walker's own question or session id, never anything derived from the text), and that token is stored only
after an HMAC under the memory key, cut to 12 hex digits.

The isolation rules, each held in the code and checked by tests:

* One file per agent and region. Nothing here reads another agent's file, except ``proposals``, which is
  the owner's call and never reachable from an agent's tools.
* Every id this module hands back is checked against the region's live members at the moment of the call.
  A file that names an item outside the region (a region that shrank, a hand-edited file) says nothing
  about it. Recording drops ids that are not live members, so a file is built from members only.
* The HMAC covers the agent and the region, so a file copied to another agent or region is rejected, and
  a file that fails its HMAC is reset and never trusted.
* A region whose members digest changed starts again from nothing.

With no memory, or none that says anything about the candidates, every ranking call returns the neutral
answer (``vote`` hands back the very list it was given, ``order`` the ids in the order given, ``chain_key``
0.0), so the ranking it is added to stays byte-identical.

Writes are crash safe (``durable.replace``: the old file or the new one, never a mix) and serialized
across processes by one lock per agent folder.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from . import durable
from .agent_text import derive

VERSION = 1
# The use of a store's secret that seals path memory (see agent_text.derive).
LABEL = b"edgewise path memory v1"
DIR_NAME = "pathmem"

# Reciprocal rank fusion's constant: the same as walker.RRF_K (a test holds them equal). It is repeated
# here so that this module imports nothing from the walker.
RRF_K = 60

DROP_BELOW = 0.5  # an entry whose decayed count falls under this is forgotten
PATTERN_CAP = 32
TILE_CAP = 64
MAX_STEPS = 4  # longest chain pattern; a shortcut is 2 to 4 steps
MAX_QUESTION_TOKENS = 100  # the most distinct questions kept per pattern (the setting's own ceiling)
MAX_DEFERRED = 256  # deferred records held before the next one writes
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_ID_CHARS = 512
TOKEN_CHARS = 12

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_AGENT = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
_REGION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,127}")
_TILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]{0,99}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TOKEN = re.compile(rf"[0-9a-f]{{{TOKEN_CHARS}}}")
_FORWARD = re.compile(r"-([A-Za-z_][A-Za-z0-9_]{0,63})->")
_BACKWARD = re.compile(r"<-([A-Za-z_][A-Za-z0-9_]{0,63})-")

PromoteMode = Literal["own", "propose", "off"]
EdgeOk = Callable[[str, str, str, str], bool]
"""The scope's walking rule, as ``RegionGraph.build`` takes it: ``(link type, "out" or "in", label here,
label there)``."""


class PathMemoryError(ValueError):
    """A setting, name or pattern path memory cannot accept."""


# Settings -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MemorySettings:
    """The ``memory.*`` options of spec section 15 (and ``shortcuts.max_steps``). Out-of-range values are
    refused here, so a bad file is caught where it is read."""

    enabled: bool = True
    weight: float = 0.25  # the fusion vote's weight, 0 to 1
    half_life_days: float = 14.0  # counts halve this often, 1 to 365
    max_items: int = 512  # 32 to 10,000
    promote: PromoteMode = "own"  # own: a shortcut for this agent and a proposal; propose: proposal only
    promote_uses: int = 5  # results a pattern must appear in, 2 to 100
    promote_questions: int = 3  # distinct questions it must appear in, 2 to 100
    shortcut_max_steps: int = 4  # shortcuts.max_steps, 2 to 4

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise PathMemoryError("memory.enabled must be true or false")
        _within("memory.weight", self.weight, 0.0, 1.0)
        _within("memory.half_life_days", self.half_life_days, 1.0, 365.0)
        _within("memory.max_items", self.max_items, 32, 10_000, whole=True)
        if self.promote not in ("own", "propose", "off"):
            raise PathMemoryError("memory.promote must be own, propose or off")
        _within("memory.promote_uses", self.promote_uses, 2, 100, whole=True)
        _within("memory.promote_questions", self.promote_questions, 2, 100, whole=True)
        _within("shortcuts.max_steps", self.shortcut_max_steps, 2, MAX_STEPS, whole=True)


def _within(name: str, value: Any, low: float, high: float, *, whole: bool = False) -> None:
    kind = int if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kind) or not low <= value <= high:
        want = "a whole number" if whole else "a number"
        raise PathMemoryError(f"{name} must be {want} from {low:g} to {high:g}")


# Patterns -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class Pattern:
    """A typed chain pattern: node labels with the link between each pair, and the way each link is
    walked. Written like a shortcut in the rules file: ``Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket``
    (``-T->`` walks a link as stored, ``<-T-`` against it). 1 to 4 steps."""

    labels: tuple[str, ...]
    steps: tuple[tuple[str, bool], ...]  # (link type, True when walked as stored)

    def __post_init__(self) -> None:
        if not 1 <= len(self.steps) <= MAX_STEPS or len(self.labels) != len(self.steps) + 1:
            raise PathMemoryError(f"a pattern has 1 to {MAX_STEPS} steps and one more label than steps")
        for name in (*self.labels, *(t for t, _ in self.steps)):
            if not isinstance(name, str) or not _NAME.fullmatch(name):
                raise PathMemoryError(f"{name!r} is not a label or link type name")

    def __str__(self) -> str:
        parts = [self.labels[0]]
        for (link, forward), label in zip(self.steps, self.labels[1:], strict=True):
            parts += [f"-{link}->" if forward else f"<-{link}-", label]
        return " ".join(parts)

    @classmethod
    def parse(cls, text: str) -> Pattern:
        words = text.split()
        if len(words) < 3 or len(words) % 2 == 0:
            raise PathMemoryError(f"{text!r} is not a pattern")
        steps: list[tuple[str, bool]] = []
        for word in words[1::2]:
            if (m := _FORWARD.fullmatch(word)) is not None:
                steps.append((m.group(1), True))
            elif (m := _BACKWARD.fullmatch(word)) is not None:
                steps.append((m.group(1), False))
            else:
                raise PathMemoryError(f"{word!r} is not a link in a pattern")
        return cls(tuple(words[0::2]), tuple(steps))

    def walkable(self, edge_ok: EdgeOk, shows: Callable[[str], bool] | None = None) -> bool:
        """True when the scope shows every label and allows every step in the direction written."""
        if shows is not None and not all(shows(label) for label in self.labels):
            return False
        return all(
            edge_ok(link, "out" if forward else "in", here, there)
            for (link, forward), here, there in zip(
                self.steps, self.labels[:-1], self.labels[1:], strict=True
            )
        )


@dataclass(frozen=True)
class Learned:
    """A pattern used often enough, in enough questions, to become a shortcut for the agent."""

    pattern: Pattern
    uses: float  # decayed count of results
    questions: int  # distinct questions

    @property
    def name(self) -> str:
        """A stable shortcut name, so ``~learned-1a2b3c4d`` is the same shortcut on every run."""
        return "learned-" + hashlib.sha256(str(self.pattern).encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Proposal:
    """A pattern some agents learned, for the owner to adopt as a region-wide shortcut."""

    pattern: Pattern
    agents: tuple[str, ...]
    uses: float  # the largest decayed count among those agents
    questions: int  # the largest number of distinct questions among those agents


class Alive:
    """The live members of a region as a container for ``live``: the members that no lifecycle fact has
    outdated. ``outdated`` is a function from id to bool (``LifeView.is_outdated``)."""

    def __init__(self, members: Container[str], outdated: Callable[[str], bool] | None = None) -> None:
        self._members = members
        self._outdated = outdated

    def __contains__(self, item: object) -> bool:
        if item not in self._members:
            return False
        return self._outdated is None or not self._outdated(str(item))


# The file ------------------------------------------------------------------------------------------------

_Dated = tuple[float, int]  # decayed count as of the day, and that day's ordinal
_Pat = tuple[float, int, tuple[str, ...]]  # the same, and the question tokens


@dataclass
class _State:
    members_digest: str
    life_digest: str
    items: dict[str, _Dated]
    patterns: dict[Pattern, _Pat]
    tiles: dict[str, _Dated]

    @classmethod
    def fresh(cls, members_digest: str, life_digest: str) -> _State:
        return cls(members_digest, life_digest, {}, {}, {})

    @property
    def is_empty(self) -> bool:
        return not (self.items or self.patterns or self.tiles)


def derive_key(secret: bytes) -> bytes:
    """The key that seals path memory, from a store's secret (``Home.store_secret``)."""
    return derive(secret, LABEL)


def _canonical(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _mac(key: bytes, body: dict[str, Any]) -> str:
    return hmac.new(key, _canonical(body), hashlib.sha256).hexdigest()


def _day(ordinal: int) -> str:
    return date.fromordinal(ordinal).isoformat()


def _to_json(state: _State, agent: str, region: str, key: bytes) -> bytes:
    body: dict[str, Any] = {
        "v": VERSION,
        "agent": agent,
        "region": region,
        "members_digest": state.members_digest,
        "life_digest": state.life_digest,
        "items": {i: [c, _day(d)] for i, (c, d) in state.items.items()},
        "patterns": {str(p): [c, _day(d), list(q)] for p, (c, d, q) in state.patterns.items()},
        "tiles": {t: [c, _day(d)] for t, (c, d) in state.tiles.items()},
    }
    return _canonical({**body, "mac": _mac(key, body)})


def _entry(value: Any) -> _Dated:
    if not isinstance(value, list) or len(value) < 2:
        raise ValueError("an entry is [count, day]")
    count, day = value[0], value[1]
    if isinstance(count, bool) or not isinstance(count, int | float) or not 0.0 < count < 1e9:
        raise ValueError("a count is a positive number")
    if not isinstance(day, str) or not _DAY.fullmatch(day):
        raise ValueError("a day is YYYY-MM-DD")
    return float(count), date.fromisoformat(day).toordinal()


def _from_json(data: bytes, agent: str, region: str, key: bytes) -> _State:
    """The state a file holds. Raises ValueError for anything that is not a sound file of this agent and
    this region: a bad seal, a different owner, a wrong shape."""
    try:
        body = json.loads(data)
    except (ValueError, RecursionError) as e:
        raise ValueError("not JSON") from e
    if not isinstance(body, dict):
        raise ValueError("not an object")
    mac = body.pop("mac", None)
    if not isinstance(mac, str) or not hmac.compare_digest(mac, _mac(key, body)):
        raise ValueError("bad seal")
    if body.get("v") != VERSION or body.get("agent") != agent or body.get("region") != region:
        raise ValueError("not this agent's file for this region")
    members_digest, life_digest = body.get("members_digest"), body.get("life_digest")
    items, patterns, tiles = body.get("items"), body.get("patterns"), body.get("tiles")
    if not (isinstance(members_digest, str) and isinstance(life_digest, str)):
        raise ValueError("digests are text")
    if not (isinstance(items, dict) and isinstance(patterns, dict) and isinstance(tiles, dict)):
        raise ValueError("items, patterns and tiles are objects")
    state = _State.fresh(members_digest, life_digest)
    for item_id, value in items.items():
        if not item_id or len(item_id) > MAX_ID_CHARS:
            raise ValueError("an item id is 1 to 512 characters")
        state.items[item_id] = _entry(value)
    for tile_id, value in tiles.items():
        if not _TILE.fullmatch(tile_id):
            raise ValueError("a tile id is a plain name")
        state.tiles[tile_id] = _entry(value)
    for text, value in patterns.items():
        count, day = _entry(value)
        tokens = value[2] if len(value) > 2 else None
        if not isinstance(tokens, list) or len(tokens) > MAX_QUESTION_TOKENS:
            raise ValueError("a pattern keeps a short list of question tokens")
        if not all(isinstance(t, str) and _TOKEN.fullmatch(t) for t in tokens):
            raise ValueError(f"a question token is {TOKEN_CHARS} hex digits")
        try:
            state.patterns[Pattern.parse(text)] = (count, day, tuple(tokens))
        except PathMemoryError as e:
            raise ValueError(str(e)) from e
    return state


def _check_names(agent: str, region: str) -> None:
    if not isinstance(agent, str) or not _AGENT.fullmatch(agent):
        raise PathMemoryError(f"agent name {agent!r} is not valid: use lowercase letters, digits and hyphens")
    if not isinstance(region, str) or not _REGION.fullmatch(region):
        raise PathMemoryError(f"region id {region!r} is not valid")


def _check_key(key: bytes) -> None:
    if not isinstance(key, bytes) or len(key) < 16:
        raise PathMemoryError("the memory key is at least 16 bytes (derive_key of the store's secret)")


def _read(
    path: Path, agent: str, region: str, key: bytes
) -> tuple[Literal["ok", "missing", "bad", "error"], _State | None]:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return "bad", None
        data = path.read_bytes()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "error", None
    try:
        return "ok", _from_json(data, agent, region, key)
    except ValueError:
        return "bad", None


def _folder(root: Path | str) -> Path:
    return Path(root) / DIR_NAME


def _effective(entry: _Dated | _Pat, today: int, half_life: float) -> float:
    age = max(0, today - entry[1])
    return float(entry[0] * 0.5 ** (age / half_life))


def _keep(
    entries: dict[Any, Any], cap: int, today: int, half_life: float, fresh: Container[Any] = ()
) -> dict[Any, Any]:
    """The entries still worth keeping: those whose decayed count is at least 0.5, and when more than
    ``cap`` remain, the strongest ``cap``. Ties go to the more recent day, then to the keys this very
    record touched (``fresh``, so what a result just used is not the first thing to go), then to the
    smaller key, so the choice is exact."""
    alive = {k: v for k, v in entries.items() if _effective(v, today, half_life) >= DROP_BELOW}
    if len(alive) <= cap:
        return alive

    def rank(k: Any) -> tuple[float, int, int, str]:
        return (-_effective(alive[k], today, half_life), -alive[k][1], 0 if k in fresh else 1, str(k))

    return {k: alive[k] for k in sorted(alive, key=rank)[:cap]}


# The handle ----------------------------------------------------------------------------------------------


class PathMemory:
    """One agent's path memory for one region. Open it with ``PathMemory.open`` (or use ``NO_MEMORY``).

    A handle is safe to share between threads. Reads use the state the handle holds (the file as of the
    last open, record or sync, and this handle's own records); every record is a locked read, change and
    atomic write of the file, so two processes recording at once lose nothing."""

    def __init__(
        self,
        *,
        path: Path | None,
        agent: str,
        region: str,
        key: bytes,
        members_digest: str,
        life_digest: str,
        live: Container[str],
        known_tiles: Container[str] | None,
        settings: MemorySettings,
        today: int,
    ) -> None:
        self._path = path
        self._agent, self._region, self._key = agent, region, key
        self._members_digest, self._life_digest = members_digest, life_digest
        self._live, self._known_tiles = live, known_tiles
        self.settings = settings
        self._today = today
        self._mu = threading.RLock()
        self._state = _State.fresh(members_digest, life_digest)
        self._pending: list[Callable[[_State], None]] = []
        self.last_error: str | None = None
        """The last file error a record or open met (a read-only home, a full disk), or None. Memory is a
        ranking hint, so an error here never stops a question: the handle keeps working in memory."""

    # -- opening ---------------------------------------------------------------------------------------

    @classmethod
    def open(
        cls,
        root: Path | str,
        agent: str,
        region_id: str,
        *,
        key: bytes,
        members_digest: str,
        live: Container[str],
        life_digest: str = "",
        known_tiles: Container[str] | None = None,
        settings: MemorySettings | None = None,
        today: date | None = None,
    ) -> PathMemory:
        """The memory of ``agent`` in region ``region_id``, as of today.

        ``root`` is the home folder; ``key`` is ``derive_key(secret)``; ``members_digest`` is the region's
        (``Region.members_digest``); ``live`` holds the members no lifecycle fact has outdated (``in`` is
        all it needs; ``Alive`` builds one); ``life_digest`` is the lifecycle view's digest; ``known_tiles``
        (optional) holds the region's tile ids. A disabled setting returns ``NO_MEMORY`` without touching
        the disk. Opening reads the file, resets it when it fails its seal or the region's members
        changed, drops what is no longer live, and writes only if that changed anything. It creates
        nothing when there is no file."""
        settings = settings or MemorySettings()
        if not settings.enabled:
            return NO_MEMORY
        _check_names(agent, region_id)
        _check_key(key)
        mem = cls(
            path=_folder(root) / agent / f"{region_id}.json",
            agent=agent,
            region=region_id,
            key=key,
            members_digest=members_digest,
            life_digest=life_digest,
            live=live,
            known_tiles=known_tiles,
            settings=settings,
            today=(today or date.today()).toordinal(),
        )
        mem._open()
        return mem

    def _open(self) -> None:
        assert self._path is not None
        status, disk = _read(self._path, self._agent, self._region, self._key)
        if status == "error":
            self.last_error = f"cannot read {self._path.name}"
        elif status != "missing":
            state, changed = self._normalize(disk)
            self._state = state
            if changed:
                self._transact(None)

    # -- reading ---------------------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._path is not None

    @property
    def path(self) -> Path | None:
        return self._path

    def count(self, item_id: str) -> float:
        """The decayed count of an item, 0.0 when it is not remembered, not live, or decayed away."""
        if self._path is None:
            return 0.0
        entry = self._state.items.get(item_id)
        if entry is None or item_id not in self._live:
            return 0.0
        value = _effective(entry, self._today, self.settings.half_life_days)
        return value if value >= DROP_BELOW else 0.0

    def order(self, ids: Iterable[str]) -> list[str]:
        """``ids`` with the better remembered first. A stable sort on the count, so ids with equal counts
        keep the order given: for the brief's anchors that share a name. Nothing remembered: the same ids
        in the same order."""
        out = list(ids)
        if self._path is None or not self._state.items:
            return out
        counts = {i: self.count(i) for i in out}
        if not any(counts.values()):
            return out
        return sorted(out, key=lambda i: -counts[i])

    def chain_key(self, ids: Iterable[str], pattern: Pattern | None = None) -> float:
        """A sort key for chains of equal rank: smaller is more usual. It is minus the sum of the chain's
        items' counts (each item once), plus the pattern's count when given. 0.0 when nothing is
        remembered about the chain, so adding it to a sort key changes no order."""
        if self._path is None:
            return 0.0
        strength = sum(self.count(i) for i in dict.fromkeys(ids))
        if pattern is not None and (entry := self._state.patterns.get(pattern)) is not None:
            value = _effective(entry, self._today, self.settings.half_life_days)
            strength += value if value >= DROP_BELOW else 0.0
        strength = round(strength, 6)
        return -strength if strength else 0.0

    def vote(self, fused: Sequence[tuple[str, float]], k: int = RRF_K) -> Sequence[tuple[str, float]]:
        """Add memory's small vote to a fused ranking: ``find``'s fourth fusion list.

        ``fused`` is the ``(id, score)`` list ``find`` has fused, best first. The remembered candidates,
        ordered by count (ties by id), each add ``weight / (k + rank)`` to their score, and the list is
        sorted again by score, ties by id. It only reorders: the same ids come back. When nothing is
        remembered about the candidates, or the weight is 0, the list given is returned itself."""
        weight = self.settings.weight
        if self._path is None or weight == 0.0 or not self._state.items:
            return fused
        counts = {i: c for i, _ in fused if (c := self.count(i)) > 0.0}
        if not counts:
            return fused
        remembered = sorted(counts, key=lambda i: (-counts[i], i))
        bonus = {i: weight / (k + rank) for rank, i in enumerate(remembered, start=1)}
        return sorted(((i, s + bonus.get(i, 0.0)) for i, s in fused), key=lambda t: (-t[1], t[0]))

    def top_items(self, n: int = 10) -> list[tuple[str, float]]:
        """The ``n`` most used live items with their counts, for ``memory show`` and the UI."""
        if self._path is None:
            return []
        counts = ((i, self.count(i)) for i in self._state.items)
        return sorted(((i, c) for i, c in counts if c > 0.0), key=lambda t: (-t[1], t[0]))[:n]

    def hot_tiles(self, n: int = 8) -> list[str]:
        """The ``n`` most used tile ids, most used first (ties by id)."""
        if self._path is None:
            return []
        half = self.settings.half_life_days
        counts = {t: _effective(e, self._today, half) for t, e in self._state.tiles.items()}
        ranked = sorted((t for t, c in counts.items() if c >= DROP_BELOW), key=lambda t: (-counts[t], t))
        return ranked[:n]

    def learned(
        self, edge_ok: EdgeOk | None = None, shows: Callable[[str], bool] | None = None
    ) -> list[Learned]:
        """The patterns this agent has learned as shortcuts, strongest first: used in at least
        ``promote_uses`` results (decayed) across at least ``promote_questions`` questions, 2 to
        ``shortcut_max_steps`` steps, and, when ``edge_ok`` is given, walkable in the region's scope
        (``shows`` says which labels the scope shows). Empty unless ``promote`` is ``own``.

        These are candidates. The shortcut builder (spec section 9.2) still builds only the chains whose
        every node is live and every step allowed, and applies ``shortcuts.max_fanout``."""
        if self._path is None or self.settings.promote != "own":
            return []
        return _promotable(self._state.patterns, self.settings, self._today, edge_ok, shows)

    def stats(self) -> dict[str, int]:
        """How much is remembered, for ``memory show``: live items, patterns, tiles."""
        if self._path is None:
            return {"items": 0, "patterns": 0, "tiles": 0}
        return {
            "items": sum(1 for i in self._state.items if self.count(i) > 0.0),
            "patterns": len(self._state.patterns),
            "tiles": len(self._state.tiles),
        }

    # -- recording -------------------------------------------------------------------------------------

    def record(
        self,
        question: str,
        *,
        items: Iterable[str] = (),
        patterns: Iterable[Pattern] = (),
        tiles: Iterable[str] = (),
        defer: bool = False,
    ) -> None:
        """Remember one result: the ids it returned, the chain patterns it walked, the tiles it read.

        Call it after each ``brief``, ``find``, ``walk`` and ``path`` result. ``question`` is an opaque
        token that is the same for every result of one question and different for the next: the
        walker's question or session id. It must not be derived from the question's text (not the text,
        not a hash of it); it is kept only as a keyed 12-digit digest, to count distinct questions per
        pattern. Each item and pattern counts once per result. Items that are not live members are
        dropped here, so a file is built from members only. Does nothing when memory is off.

        A record writes the file before it returns (about 2.5 ms for a full file, measured). With
        ``defer=True`` it only updates the handle, and the write waits for ``flush`` (or for the next
        record that does not defer, or until 256 are waiting): record after the answer has gone out, then
        flush at the end of the question. A process that dies with records waiting loses only those."""
        if self._path is None:
            return
        if not isinstance(question, str) or not question:
            raise PathMemoryError("record needs a question token")
        token = hmac.new(self._key, b"question\0" + question.encode("utf-8"), hashlib.sha256).hexdigest()
        token = token[:TOKEN_CHARS]
        cap = self.settings.max_items
        kept_items = [
            i
            for i in dict.fromkeys(items)
            if isinstance(i, str) and 0 < len(i) <= MAX_ID_CHARS and i in self._live
        ][:cap]
        kept_patterns = list(dict.fromkeys(patterns))[:PATTERN_CAP]
        kept_tiles = [
            t
            for t in dict.fromkeys(tiles)
            if isinstance(t, str)
            and _TILE.fullmatch(t)
            and (self._known_tiles is None or t in self._known_tiles)
        ][:TILE_CAP]
        if not (kept_items or kept_patterns or kept_tiles):
            return
        today, half = self._today, self.settings.half_life_days

        def apply(state: _State) -> None:
            for i in kept_items:
                prior = state.items.get(i)
                state.items[i] = (round((_effective(prior, today, half) if prior else 0.0) + 1.0, 6), today)
            for t in kept_tiles:
                prior = state.tiles.get(t)
                state.tiles[t] = (round((_effective(prior, today, half) if prior else 0.0) + 1.0, 6), today)
            for p in kept_patterns:
                prior_pat = state.patterns.get(p)
                base = _effective(prior_pat, today, half) if prior_pat else 0.0
                tokens = prior_pat[2] if prior_pat else ()
                if token not in tokens and len(tokens) < MAX_QUESTION_TOKENS:
                    tokens = (*tokens, token)
                state.patterns[p] = (round(base + 1.0, 6), today, tokens)
            state.items = _keep(state.items, cap, today, half, kept_items)
            state.tiles = _keep(state.tiles, TILE_CAP, today, half, kept_tiles)
            state.patterns = _keep(state.patterns, PATTERN_CAP, today, half, kept_patterns)

        if defer and len(self._pending) < MAX_DEFERRED:
            with self._mu:
                self._state = _copy(self._state)
                apply(self._state)
                self._pending.append(apply)
            return
        self._transact(apply)

    def flush(self) -> None:
        """Write the records that were deferred."""
        if self._path is not None and self._pending:
            self._transact(None)

    # -- keeping it true -------------------------------------------------------------------------------

    def sync(
        self,
        *,
        live: Container[str] | None = None,
        life_digest: str | None = None,
        members_digest: str | None = None,
    ) -> None:
        """Bring a long-lived handle up to date: call it when the lifecycle log's head moves (items went
        outdated or were replaced: pass the new ``live`` and ``life_digest``) or when the region was
        refreshed (pass the new ``members_digest``, which resets everything). Entries for items that are
        no longer live are dropped, nothing moves to a successor, and the file is rewritten if it changed."""
        if self._path is None:
            return
        with self._mu:
            if live is not None:
                self._live = live
            if life_digest is not None:
                self._life_digest = life_digest
            if members_digest is not None:
                self._members_digest = members_digest
            state, changed = self._normalize(self._state)
            self._state = state
            if changed and (self._path.exists() or not state.is_empty):
                self._transact(None)

    def clear(self) -> None:
        """Forget everything this agent remembers in this region (``edgewise memory clear``)."""
        if self._path is None:
            return
        with self._mu:
            self._state = _State.fresh(self._members_digest, self._life_digest)
            try:
                with durable.locked(self._path.parent / "_"):
                    self._path.unlink(missing_ok=True)
            except OSError as e:
                self.last_error = f"cannot clear {self._path.name}: {e.strerror or e}"

    # -- inside ----------------------------------------------------------------------------------------

    def _normalize(self, disk: _State | None) -> tuple[_State, bool]:
        """``disk`` made true for now: reset when it is missing, unsound or from another region state;
        else decayed entries and entries of items that are not live dropped, caps applied, digests set.
        The second value is whether the file has to change."""
        if disk is None or disk.members_digest != self._members_digest:
            return _State.fresh(self._members_digest, self._life_digest), True
        half, today = self.settings.half_life_days, self._today
        live, known = self._live, self._known_tiles
        items = _keep(
            {i: e for i, e in disk.items.items() if i in live}, self.settings.max_items, today, half
        )
        tiles = _keep(
            {t: e for t, e in disk.tiles.items() if known is None or t in known}, TILE_CAP, today, half
        )
        patterns = _keep(disk.patterns, PATTERN_CAP, today, half)
        state = _State(self._members_digest, self._life_digest, items, patterns, tiles)
        changed = (
            disk.life_digest != self._life_digest
            or items != disk.items
            or tiles != disk.tiles
            or patterns != disk.patterns
        )
        return state, changed

    def _transact(self, mutate: Callable[[_State], None] | None) -> None:
        """Lock the agent's folder, read the file afresh, make it true, apply ``mutate``, write it
        atomically. An empty result removes the file. A file error is kept in ``last_error``."""
        assert self._path is not None
        with self._mu:
            applied = False
            try:
                folder = self._path.parent
                _folder_of(folder)
                with durable.locked(folder / "_"):
                    for stale in folder.glob(".*.tmp"):  # a writer killed mid-write; we hold the lock
                        stale.unlink(missing_ok=True)
                    status, disk = _read(self._path, self._agent, self._region, self._key)
                    if status == "error":
                        raise OSError(f"cannot read {self._path.name}")
                    state, changed = self._normalize(disk)
                    if status == "bad":
                        changed = True
                    waiting = self._pending
                    for later in (*waiting, *([mutate] if mutate is not None else [])):
                        later(state)
                        changed = True
                    self._state = state
                    applied = True
                    if not changed:
                        return
                    if state.is_empty:
                        self._path.unlink(missing_ok=True)
                    else:
                        durable.replace(
                            self._path, _to_json(state, self._agent, self._region, self._key), full=False
                        )
                    self._pending = []
                self.last_error = None
            except OSError as e:
                self.last_error = f"cannot write {self._path.name}: {e.strerror or e}"
                if mutate is not None and not applied:
                    # The file is out of reach; the handle still learns, in memory, until it is not.
                    state = _copy(self._state)
                    mutate(state)
                    self._state = state


def _copy(held: _State) -> _State:
    return _State(
        held.members_digest, held.life_digest, dict(held.items), dict(held.patterns), dict(held.tiles)
    )


def _folder_of(folder: Path) -> None:
    """Make ``<home>/pathmem`` and the agent's folder, both private."""
    folder.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.mkdir(exist_ok=True, mode=0o700)


def _promotable(
    patterns: dict[Pattern, _Pat],
    settings: MemorySettings,
    today: int,
    edge_ok: EdgeOk | None,
    shows: Callable[[str], bool] | None,
) -> list[Learned]:
    found = []
    for pattern, entry in patterns.items():
        uses = _effective(entry, today, settings.half_life_days)
        if (
            uses < settings.promote_uses
            or len(entry[2]) < settings.promote_questions
            or not 2 <= len(pattern.steps) <= settings.shortcut_max_steps
        ):
            continue
        if edge_ok is not None and not pattern.walkable(edge_ok, shows):
            continue
        found.append(Learned(pattern, round(uses, 6), len(entry[2])))
    return sorted(found, key=lambda m: (-m.uses, str(m.pattern)))


class _NoMemory(PathMemory):
    """Memory that is off: every call returns the neutral answer and nothing touches the disk."""

    def __init__(self) -> None:
        super().__init__(
            path=None,
            agent="",
            region="",
            key=b"",
            members_digest="",
            life_digest="",
            live=(),
            known_tiles=None,
            settings=MemorySettings(enabled=False),
            today=0,
        )


NO_MEMORY: PathMemory = _NoMemory()
"""Path memory that is off. Pass it wherever a memory is wanted and none is: every ranking call is neutral."""


# Owner side ----------------------------------------------------------------------------------------------
# Everything below is for the owner's tools (the CLI, the UI). None of it is reachable from an agent's
# tools; it reads or removes files of agents other than the caller.


def clear_agent(root: Path | str, agent: str) -> int:
    """Remove everything ``agent`` remembers, in every region (``edgewise memory clear <agent>``, and a
    revoked or changed grant). Returns how many region files were removed."""
    _check_names(agent, "r")
    folder = _folder(root) / agent
    if not folder.is_dir():
        return 0
    return _remove(folder, lambda _p: True)


def clear_region(root: Path | str, region_id: str) -> int:
    """Remove what every agent remembers about one region (a region refresh or removal). Returns how many
    region files were removed."""
    _check_names("a", region_id)
    base = _folder(root)
    if not base.is_dir():
        return 0
    return sum(
        _remove(f, lambda p: p.name == f"{region_id}.json") for f in sorted(base.iterdir()) if f.is_dir()
    )


def retain_regions(root: Path | str, agent: str, held: Container[str]) -> int:
    """After a grant change: remove the agent's memory of every region it no longer holds. ``held`` is
    the set of region ids the agent's grants name now (an empty set after a revoke). Returns how many
    region files were removed."""
    _check_names(agent, "r")
    folder = _folder(root) / agent
    if not folder.is_dir():
        return 0
    return _remove(folder, lambda p: p.suffix == ".json" and p.stem not in held)


def _remove(folder: Path, wanted: Callable[[Path], bool]) -> int:
    removed = 0
    with durable.locked(folder / "_"):
        for entry in sorted(folder.iterdir()):
            if entry.name.endswith(".json") and wanted(entry):
                entry.unlink(missing_ok=True)
                removed += 1
            elif entry.name.startswith(".") and entry.name.endswith(".tmp"):
                entry.unlink(missing_ok=True)
    return removed


def proposals(
    root: Path | str,
    region_id: str,
    *,
    key: bytes,
    members_digest: str,
    settings_of: Callable[[str], MemorySettings] | MemorySettings | None = None,
    edge_ok: EdgeOk | None = None,
    shows: Callable[[str], bool] | None = None,
    today: date | None = None,
) -> list[Proposal]:
    """Patterns that agents learned in a region, as region-wide shortcuts for the owner to adopt
    (``edgewise proposals``). Owner side only: it reads every agent's file for the region. An agent never
    sees it, and nothing here changes any agent's results; a proposal is inert until the owner writes it
    into the rules. Files that fail their seal or were recorded against other members are skipped.
    ``settings_of`` gives each agent's settings (an agent with memory off, or ``promote = off``, adds
    nothing)."""
    _check_names("a", region_id)
    _check_key(key)
    base = _folder(root)
    if not base.is_dir():
        return []
    day = (today or date.today()).toordinal()
    found: dict[Pattern, list[tuple[str, float, int]]] = {}
    for agent_dir in sorted(base.iterdir()):
        agent = agent_dir.name
        if not agent_dir.is_dir() or not _AGENT.fullmatch(agent):
            continue
        settings = settings_of(agent) if callable(settings_of) else settings_of or MemorySettings()
        if not settings.enabled or settings.promote == "off":
            continue
        status, state = _read(agent_dir / f"{region_id}.json", agent, region_id, key)
        if status != "ok" or state is None or state.members_digest != members_digest:
            continue
        for learned in _promotable(state.patterns, settings, day, edge_ok, shows):
            found.setdefault(learned.pattern, []).append((agent, learned.uses, learned.questions))
    out = [
        Proposal(
            p, tuple(sorted(a for a, _, _ in rows)), max(u for _, u, _ in rows), max(q for _, _, q in rows)
        )
        for p, rows in found.items()
    ]
    return sorted(out, key=lambda m: (-len(m.agents), -m.uses, str(m.pattern)))


__all__ = [
    "DIR_NAME",
    "NO_MEMORY",
    "RRF_K",
    "Alive",
    "Learned",
    "MemorySettings",
    "PathMemory",
    "PathMemoryError",
    "Pattern",
    "Proposal",
    "clear_agent",
    "clear_region",
    "derive_key",
    "proposals",
    "retain_regions",
]
