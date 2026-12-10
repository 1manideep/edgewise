"""``edgewise compare``: one question through the scoped link and the open one, side by side.

Each side is what its link hands an agent for the question: the brief the Claude Code hook attaches
(``prebrief.brief_once``, the same walker call and the same text), under a grant for the link's scope.
No model runs and no key is needed. The two walkers share one read-only open of the store (Relate takes
about 0.6 s to open world v2's); each brief passes its grant's gate and leaves its receipt in the home's
audit log, as any brief does, in a question of the client ``edgewise compare``.

What the comparison adds is one fact per item of the open side: whether the scoped grant's region holds
it (``region.visible_members``, the one meaning of "who is in the region"). An item it does not hold is
marked private, with the rule that keeps it out (``region.why_not``). The scoped side is printed as its
walker returned it: nothing is inserted where the private items would be, because nothing is missing
from the agent's point of view.

The sides by default (``edgewise demo``'s two links, ``demo/worlds.py``):

* world v2 (and v1): the demo agents ``demo-scoped`` and ``demo`` on their scope files, each with a grant
  issued for this run only (``brief`` allowed, not saved, so the demo's own link grants stay as they are);
* ``--world relate``: one role of Relate's own repository (``scopes/relate/``) against the same rule
  without its exclude, the control the leak sweep runs (``relate_world.leaks.careless_toml``). That
  region is stored in the store on first use, as ``edgewise grant issue`` stores any new region.

``--scoped`` and ``--open`` take grant files instead; each must allow ``brief`` (``grant issue --brief``).
"""

from __future__ import annotations

import os
import re
import shutil
import time
import unicodedata
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TextIO

from .grants import Grant, GrantError, Home

if TYPE_CHECKING:
    from .results import BriefResult
    from .scope import CompiledScope, Scope
    from .store import Store
    from .walker import Edgewise

CLIENT: Final = "edgewise compare"
GRANT_TTL_SECONDS: Final = 600.0  # a run's own grants: never saved, so they only need to outlast the run
CHARS_PER_TOKEN: Final = 4  # brief.BUDGET_CHARS: 1,400 characters, "about 350 tokens"
WORLDS: Final = ("v2", "v1", "relate")
TWO_COLUMNS_AT: Final = 120  # terminal columns from which the sides stand side by side
MAX_COLUMN: Final = 78  # one side's widest column, however wide the terminal
MAX_STACKED: Final = 100  # the widest stacked layout
MIN_WIDTH: Final = 60
GAP: Final = 4
KEY_CELLS: Final = 22  # a longer key (a file path, say) is cut in the middle
MAX_REASONS: Final = 2  # private items whose why-not sentence is printed under the sides
REASON_LINES: Final = 3  # the most lines one why-not sentence takes
MIN_TITLE: Final = 20  # side by side only while every item keeps this many columns for its title
PRIVATE_TAG: Final = "PRIVATE"
PLANTED_MARK: Final = "[PLANTED]"  # how a planted item's title starts (data/relate-repo/PLANTED.md)
PLANTED_TAG: Final = "PLANTED"

_ARROW = re.compile(r"<-[A-Z][A-Z0-9_]*-|-[A-Z][A-Z0-9_]*->")  # a chain line of a brief (render.py)
_BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F))


class CompareError(Exception):
    """A comparison that cannot run. The message says what to do."""


# What a comparison holds --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    """One item a brief names, in the brief's order."""

    id: str
    label: str
    title: str
    private: bool = False  # on the open side: the scoped grant's region does not hold it
    planted: bool = False  # in the relate world: one of the planted private items (PLANTED.md)
    why: str | None = None  # for a private item: the first rule that keeps it from the scoped grant
    mark: str | None = None  # for a private item: the tag a rendering prints in place of PRIVATE

    @property
    def key(self) -> str:
        """The id without its label, as a brief writes it: ``Ticket:QRY-49`` is ``QRY-49``."""
        return self.id.split(":", 1)[1] if ":" in self.id else self.id

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "key": self.key, "label": self.label, "title": self.title}
        out["private"] = self.private
        if self.planted:
            out["planted"] = True
        if self.why is not None:
            out["why_not"] = self.why
        return out


@dataclass(frozen=True)
class Side:
    """What one link hands an agent for the question."""

    name: str  # "scoped" or "open"
    link: str | None  # the demo's MCP link it stands for, or None for a grant file
    note: str  # what the side is, in a few words, for its heading
    grant_file: Path | None
    agent: str
    scope_id: str
    region_id: str
    region_items: int
    shape: str
    text: str  # the brief's lines
    attached: bool  # whether the Claude Code hook attaches it (prebrief.names_an_item)
    items: tuple[Item, ...]
    links: tuple[tuple[str, str, str], ...]

    @property
    def block(self) -> str:
        """The text as the hook attaches it after the prompt."""
        from .prebrief import block

        return block(self.text)

    @property
    def chars(self) -> int:
        return len(self.block)

    @property
    def tokens(self) -> int:
        """An estimate, at four characters a token (brief.BUDGET_CHARS); no tokenizer runs here."""
        return -(-self.chars // CHARS_PER_TOKEN)

    @property
    def private(self) -> tuple[Item, ...]:
        return tuple(i for i in self.items if i.private)

    def to_json(self) -> dict[str, Any]:
        return {
            "link": self.link,
            "grant_file": str(self.grant_file) if self.grant_file is not None else None,
            "agent": self.agent,
            "scope": self.scope_id,
            "region": self.region_id,
            "region_items": self.region_items,
            "shape": self.shape,
            "hook_attaches": self.attached,
            "brief": self.block,
            "items": [i.to_json() for i in self.items],
            "links": [list(link) for link in self.links],
            "counts": {
                "items": len(self.items),
                "private": len(self.private),
                "chars": self.chars,
                "tokens_estimate": self.tokens,
            },
        }


@dataclass(frozen=True)
class Comparison:
    question: str
    world: str | None
    store: Path
    scoped: Side
    open: Side
    seconds: float

    def to_json(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "world": self.world,
            "store": str(self.store),
            "sides": {"scoped": self.scoped.to_json(), "open": self.open.to_json()},
            "private_means": "on the open side, an item the scoped grant's region does not hold",
            "tokens_estimate": f"characters of the attached brief / {CHARS_PER_TOKEN}, rounded up",
            "seconds": round(self.seconds, 3),
        }


# Where the two sides come from --------------------------------------------------------------------------


@dataclass(frozen=True)
class SideSpec:
    """One side to run: a grant file, or an agent and a scope to issue a grant of this run for."""

    name: str
    link: str | None = None
    note: str = ""
    grant_file: Path | None = None
    agent: str | None = None
    scope_text: str | None = None
    scope_file: Path | None = None  # where the scope text came from, for messages


@dataclass(frozen=True)
class Plan:
    world: str | None
    store: Path
    scoped: SideSpec
    open: SideSpec
    planted: frozenset[str] = field(default_factory=frozenset)


def plan(
    *,
    world: str = "v2",
    role: str | None = None,
    store: Path | None = None,
    scoped: Path | None = None,
    open_: Path | None = None,
) -> Plan:
    """The store and the two sides for ``world``, with ``scoped`` and ``open_`` grant files in place of
    the world's own sides where given. Raises CompareError for a world or role that does not exist."""
    if world not in WORLDS:
        raise CompareError(f"Unknown world {world!r}; the worlds are {', '.join(WORLDS)}.")
    if world == "relate":
        path, s, o, planted_ids = _relate(role or "contributor", store)
    else:
        if role is not None:
            raise CompareError("--role picks a role of Relate's repository; use it with --world relate.")
        path, s, o, planted_ids = _demo_world(world, store)
    if scoped is not None:
        s = SideSpec("scoped", grant_file=scoped)
    if open_ is not None:
        o = SideSpec("open", grant_file=open_)
    return Plan(world, path, s, o, planted_ids)


def _demo_world(name: str, store: Path | None) -> tuple[Path, SideSpec, SideSpec, frozenset[str]]:
    from .demo.worlds import WORLDS as DEMO_WORLDS
    from .demo.worlds import store_path
    from .resources import shipped

    w = DEMO_WORLDS[name]
    sides = []
    for side in ("scoped", "open"):
        agent = w.links[side]
        scope_file = shipped(w.agents[agent])
        sides.append(
            SideSpec(side, f"/mcp/{side}", agent=agent, scope_text=_read(scope_file), scope_file=scope_file)
        )
    return store_path(w, store), sides[0], sides[1], frozenset()


def _relate(role: str, store: Path | None) -> tuple[Path, SideSpec, SideSpec, frozenset[str]]:
    from .relate_world import planted
    from .relate_world.build import SCOPES_DIR, STORE_FILE

    if role not in planted.ROLES:
        raise CompareError(f"Unknown role {role!r}; the roles are {', '.join(planted.ROLES)}.")
    scope_file = SCOPES_DIR / f"{role}.toml"
    text = _read(scope_file)
    agent = f"{role}-agent"
    local = Path("data/relate-repo.rl")
    path = store
    if path is None:  # the working folder's, as the README runs it; else the checkout's
        path = local if local.is_file() or not STORE_FILE.is_file() else STORE_FILE
    if not path.is_file():
        raise CompareError(
            f"There is no relate world store at {path}. Build it once (public reads only, then offline): "
            "edgewise world relate-fetch, then edgewise world relate. Then run this again."
        )
    scoped = SideSpec("scoped", note=f"role {role}", agent=agent, scope_text=text, scope_file=scope_file)
    bare = unfenced(text)
    opened = SideSpec("open", note=f"role {role}, its fence taken out", agent=agent, scope_text=bare)
    return path, scoped, opened, frozenset(p.id for p in planted.ITEMS)


def unfenced(text: str) -> str:
    """A scope file's rule without its exclude, under its own id (``<id>-unfenced``), so its region never
    passes for the fenced one's: what a grant would reach if nobody had fenced the private work."""
    from .relate_world.leaks import careless_toml
    from .scope import Scope, ScopeError

    try:
        bare = careless_toml(text)
        fenced = Scope.from_toml(text)
    except (ScopeError, ValueError) as e:
        raise CompareError(f"The scope cannot be read without its exclude: {e}") from e
    if Scope.from_toml(bare) == fenced:
        raise CompareError(f"The scope {fenced.id} has no exclude, so it has no unfenced side to compare.")
    new_id = f"{fenced.id}-unfenced"
    renamed, n = re.subn(r'(?m)^id\s*=\s*"[^"\n]*"', f'id = "{new_id}"', bare, count=1)
    about = f"{fenced.id}'s rule without its exclude: what a careless grant would reach."
    renamed, m = re.subn(r'(?m)^description\s*=\s*"[^"\n]*"', f'description = "{about}"', renamed, count=1)
    if n != 1 or m != 1 or Scope.from_toml(renamed).id != new_id:
        raise CompareError(f"The scope {fenced.id} could not be renamed for its unfenced side.")
    return renamed


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise CompareError(f"Cannot read the scope file {path}: {e.strerror or e}.") from e


# Running it ---------------------------------------------------------------------------------------------


def run(question: str, p: Plan, home: Home, *, say: Callable[[str], None] | None = None) -> Comparison:
    """Ask both sides ``question`` and mark the open side's items the scoped grant's region lacks."""
    from .region import RegionError, ensure, load, visible_members, why_not
    from .scope import Scope, ScopeError, compile_scope
    from .store import Store, StoreError
    from .walker import EdgewiseError

    started = time.perf_counter()
    if not question.strip():
        raise CompareError("Give the question, as an agent would ask it.")
    if not p.store.is_file():
        raise CompareError(_no_store(p))
    grants = {s.name: _load_grant(s, home, p.store) for s in (p.scoped, p.open) if s.grant_file is not None}
    minted = [s for s in (p.scoped, p.open) if s.grant_file is None]
    try:
        scopes = {s.name: Scope.from_toml(s.scope_text or "") for s in minted}
        st = Store.open(p.store, read_only=True)
        try:
            compiled = {name: compile_scope(scope, st.schema) for name, scope in scopes.items()}
            due = [c for c in compiled.values() if _unstored(st, c, load)]
        except BaseException:
            st.close()
            raise
        if due:  # a write needs the store to itself: it is closed first, and opened again after
            st.close()
            for c in due:
                _store_region(p.store, c, home, ensure)
                if say is not None:
                    say(
                        f"Stored the region of {c.id} in {p.store}, for this and later runs (first run only)."
                    )
            st = Store.open(p.store, read_only=True)
    except (StoreError, ScopeError, RegionError, OSError) as e:
        raise CompareError(_store_failed(p.store, e)) from e
    with ExitStack() as stack:
        stack.callback(st.close)
        store_id = str(st.meta.store_id)
        for s in minted:
            grants[s.name] = _issue(home, s, scopes[s.name], store_id)
        for name, g in grants.items():
            if g.store_id != store_id:
                raise CompareError(
                    f"The {name} grant was issued for the store {g.store_id}, not {p.store} ({store_id})."
                )
        walkers = {name: stack.enter_context(_Walker(st, home, grants[name])) for name in ("scoped", "open")}
        try:
            results = {name: _brief(ew, question) for name, ew in walkers.items()}
        except EdgewiseError as e:
            raise CompareError(str(e)) from e
        scoped_ew = walkers["scoped"]
        try:
            holds = frozenset(visible_members(st, home, scoped_ew.region))
        except Exception as e:  # SyncError and friends: the region cannot be read as served
            raise CompareError(f"The scoped region {scoped_ew.region.id} cannot be read: {e}") from e

        def side(spec: SideSpec, ew: Edgewise, r: BriefResult, mark: bool) -> Side:
            items = []
            for v in r.nodes:
                private = mark and v.id not in holds
                reason = why_not(st, scoped_ew.scope, v.id, home=home) if private else None
                items.append(Item(v.id, v.label, v.title, private, v.id in p.planted, reason))
            return _side(spec, grants[spec.name], ew, r, tuple(items))

        sides = {
            "scoped": side(p.scoped, walkers["scoped"], results["scoped"], False),
            "open": side(p.open, walkers["open"], results["open"], True),
        }
    return Comparison(
        question.strip(), p.world, p.store, sides["scoped"], sides["open"], time.perf_counter() - started
    )


def _side(spec: SideSpec, grant: Grant, ew: Edgewise, r: BriefResult, items: tuple[Item, ...]) -> Side:
    from .prebrief import names_an_item

    return Side(
        name=spec.name,
        link=spec.link,
        note=spec.note or spec.link or (str(spec.grant_file) if spec.grant_file is not None else ""),
        grant_file=spec.grant_file,
        agent=grant.agent,
        scope_id=grant.scope_id,
        region_id=ew.region.id,
        region_items=int(ew.region.members),
        shape=r.shape,
        text=r.text,
        attached=names_an_item(r),
        items=items,
        links=tuple((a, t, b) for a, t, b in r.edges),
    )


def _brief(ew: Edgewise, question: str) -> BriefResult:
    from .prebrief import brief_once

    return brief_once(ew, question, client=CLIENT)


class _Walker:
    """A walker on a store the caller opened and closes: ``Edgewise.close`` closes its indexes, then the
    store, which Relate makes a no-op the second time."""

    def __init__(self, st: Store, home: Home, grant: Grant) -> None:
        self.st, self.home, self.grant = st, home, grant

    def __enter__(self) -> Edgewise:
        from .grants import Gate, load_agent
        from .walker import Edgewise, EdgewiseError

        try:
            identity = load_agent(self.home, self.grant.agent)
            self.ew = Edgewise(self.st, Gate(self.home, self.grant, identity, str(self.st.meta.store_id)))
        except (EdgewiseError, GrantError) as e:
            raise CompareError(
                f"The grant of {self.grant.agent} on {self.grant.scope_id} cannot walk: {e}"
            ) from e
        return self.ew

    def __exit__(self, *exc: object) -> None:
        self.ew.close()


def _unstored(st: Store, c: CompiledScope, load: Callable[[Store, str], Any]) -> bool:
    found = load(st, c.region_id)
    return found is None or found.rule_digest != c.rule_digest


def _store_region(path: Path, c: CompiledScope, home: Home, ensure: Callable[..., Any]) -> None:
    from .store import StoreError

    try:
        ensure(path, c, home=home)
    except StoreError as e:
        if _locked(e):
            raise CompareError(
                f"A running Edgewise server (edgewise demo, serve, host or ui) has {path} open, and the "
                f"first comparison must store the region of {c.id} in it, which needs the store to itself: "
                "stop that server (Ctrl+C), run this command again, then start the server again."
            ) from e
        raise


def _locked(error: BaseException) -> bool:
    seen: BaseException | None = error
    while seen is not None:
        if "storage locked" in str(seen):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _issue(home: Home, spec: SideSpec, scope: Scope, store_id: str) -> Grant:
    """A grant of this run for the side's agent and scope, with ``brief``: never saved, so it replaces
    and revokes nothing. The agent is created when the home has none of that name, as the demo would."""
    from .grants import issue_grant, new_agent

    assert spec.agent is not None
    assert spec.scope_text is not None
    if not home.agent_path(spec.agent).exists():
        new_agent(home, spec.agent)
    return issue_grant(
        home,
        store_id=store_id,
        agent=spec.agent,
        scope=scope,
        scope_toml=spec.scope_text,
        ttl_seconds=GRANT_TTL_SECONDS,
        brief=True,
    )


def _load_grant(spec: SideSpec, home: Home, store: Path) -> Grant:
    from .grants import grant_status

    assert spec.grant_file is not None
    issue = f"edgewise grant issue --agent <agent> --scope <scope file> --store {store} --brief"
    try:
        g = Grant.load(spec.grant_file)
    except (GrantError, OSError) as e:
        raise CompareError(f"The {spec.name} grant {spec.grant_file} cannot be read: {e}") from e
    if "brief" not in g.tools:
        raise CompareError(
            f"The {spec.name} grant {spec.grant_file} does not allow brief, which is what the hook attaches. "
            f"Issue it with --brief: {issue}"
        )
    status = grant_status(home, g)
    if status != "active":
        raise CompareError(
            f"The {spec.name} grant {spec.grant_file} is {status} in this home. Issue one: {issue}"
        )
    return g


def _no_store(p: Plan) -> str:
    if p.world in ("v2", "v1"):
        return (
            f"There is no store at {p.store}. Run edgewise demo once (it builds world {p.world} on first "
            "use), or pass --store with the path of one."
        )
    return f"There is no store at {p.store}."


def _store_failed(store: Path, e: BaseException) -> str:
    text = str(e).strip() or type(e).__name__
    return f"Cannot read {store}: {text}"


# Text: cells, cuts and colour ---------------------------------------------------------------------------


def clean(text: str) -> str:
    """``text`` safe for one terminal line: control characters (escape sequences included) and line
    breaks become spaces, direction overrides go, and runs of spaces close up."""
    out = []
    for ch in text:
        if ch in _BIDI:
            continue
        cat = unicodedata.category(ch)
        out.append(" " if cat in ("Cc", "Zl", "Zp") else ch)
    return " ".join("".join(out).split())


def _cell(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def cells(text: str) -> int:
    """How many terminal columns ``text`` takes."""
    return sum(_cell(ch) for ch in text)


def clip(text: str, width: int) -> str:
    """``text`` cut to ``width`` columns, with an ellipsis when cut."""
    if cells(text) <= width:
        return text
    if width <= 0:
        return ""
    out, used = [], 0
    for ch in text:
        w = _cell(ch)
        if used + w > width - 1:
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + "…"


def clip_middle(text: str, width: int) -> str:
    """``text`` cut in the middle to ``width`` columns, so a path keeps its file name."""
    if cells(text) <= width:
        return text
    if width <= 3:
        return clip(text, width)
    tail_w = (width - 1) // 2
    head = clip(text, width - tail_w)[:-1]
    tail, used = [], 0
    for ch in reversed(text):
        w = _cell(ch)
        if used + w > tail_w:
            break
        tail.append(ch)
        used += w
    return head + "…" + "".join(reversed(tail))


_SHA = re.compile(r"[0-9a-f]{12,64}")


def short_key(key: str, width: int) -> str:
    """A key in at most ``width`` columns: a commit sha as its first ten characters, as git shortens it;
    a path cut in the middle, so its file name stays; anything else cut at the end."""
    if _SHA.fullmatch(key):
        return key[: min(10, width)]
    return clip_middle(key, width) if "/" in key else clip(key, width)


def wrap(text: str, width: int, indent: int = 2) -> list[str]:
    """``text`` in lines of at most ``width`` columns; lines after the first are indented."""
    lines: list[str] = []
    line = ""
    for word in text.split():
        room = width - (indent if lines else 0)
        candidate = f"{line} {word}" if line else word
        if cells(candidate) <= room:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = clip(word, width - indent) if cells(word) > width - indent else word
    if line or not lines:
        lines.append(line)
    return [lines[0], *(" " * indent + rest for rest in lines[1:])]


def joined(parts: Sequence[str], width: int, sep: str = " · ") -> list[str]:
    """``parts`` joined by ``sep`` in lines of at most ``width`` columns, broken between parts only
    (a part wider than a line is cut)."""
    lines: list[str] = []
    line = ""
    for part in (clip(p, width) for p in parts):
        candidate = f"{line}{sep}{part}" if line else part
        if line and cells(candidate) > width:
            lines.append(line)
            line = part
        else:
            line = candidate
    return [*lines, line] if line else lines


Segment = tuple[str, str]  # text, and the SGR codes it is painted with ("" for none)
Line = list[Segment]

BOLD, DIM, RED, GREEN = "1", "2", "31", "32"


def width_of(line: Line) -> int:
    return sum(cells(text) for text, _ in line)


def paint(line: Line, color: bool) -> str:
    if not color:
        return "".join(text for text, _ in line).rstrip()
    out = "".join(f"\x1b[{sgr}m{text}\x1b[0m" if sgr and text else text for text, sgr in line)
    return out.rstrip()


def use_color(stream: TextIO) -> bool:
    """Colour on a terminal only: never with ``NO_COLOR`` set (no-color.org), always with
    ``FORCE_COLOR`` set (to record a terminal), else when ``stream`` is a terminal that is not dumb."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR", "") not in ("", "0"):
        return True
    try:
        tty = stream.isatty()
    except (AttributeError, ValueError):
        return False
    return tty and os.environ.get("TERM") != "dumb"


def terminal_width() -> int:
    return shutil.get_terminal_size((80, 24)).columns


# The layout ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    item: Item
    depth: int
    lead: str  # the tree's lines before the link
    arrow: str  # the link from the row above it in the tree, as a brief writes it
    arrow_cells: int  # the widest arrow among its siblings, so their keys line up
    key_cells: int  # the widest key among its siblings


def tree(items: Sequence[Item], links: Sequence[tuple[str, str, str]], key_cap: int = KEY_CELLS) -> list[Row]:
    """The brief's items as a tree, in the brief's order: the first item it names is the root; each other
    item hangs from the nearest item linked to it, under the link as the brief writes it
    (``-BLOCKS->``: the item above links to it; ``<-BLOCKS-``: it links to the item above). An item
    linked to none of them starts a tree of its own."""
    order = {it.id: n for n, it in enumerate(items)}
    by_id = {it.id: it for it in items}
    near: dict[str, list[str]] = {it.id: [] for it in items}
    for a, _, b in links:
        if a in near and b in near and a != b:
            for x, y in ((a, b), (b, a)):
                if y not in near[x]:
                    near[x].append(y)
    kids: dict[str, list[str]] = {i: [] for i in near}
    roots: list[str] = []
    seen: set[str] = set()
    for it in items:
        if it.id in seen:
            continue
        roots.append(it.id)
        seen.add(it.id)
        queue = [it.id]
        while queue:
            here = queue.pop(0)
            for there in sorted(near[here], key=order.__getitem__):
                if there not in seen:
                    seen.add(there)
                    kids[here].append(there)
                    queue.append(there)

    def arrow(parent: str, child: str) -> str:
        for a, t, b in links:
            if (a, b) == (parent, child):
                return f"-{t}->"
            if (a, b) == (child, parent):
                return f"<-{t}-"
        return ""

    rows: list[Row] = []

    def emit(ids: list[str], parent: str | None, depth: int, trail: str) -> None:
        arrows = [arrow(parent, i) if parent is not None else "" for i in ids]
        aw = max((cells(a) for a in arrows), default=0)
        kw = min(max((cells(_shown_key(by_id[i].key)) for i in ids), default=0), key_cap)
        for n, (node, a) in enumerate(zip(ids, arrows, strict=True)):
            last = n == len(ids) - 1
            lead = "" if parent is None else trail + ("└─ " if last else "├─ ")
            rows.append(Row(by_id[node], depth, lead, a, aw, kw))
            below = "" if parent is None else trail + ("   " if last else "│  ")
            emit(kids[node], node, depth + 1, below)

    emit(roots, None, 0, "")
    return rows


def _shown_key(key: str) -> str:
    return short_key(clean(key), KEY_CELLS)


def key_cap(width: int) -> int:
    """The widest a key may be in a column ``width`` wide: a third of it, at most ``KEY_CELLS``."""
    return max(8, min(KEY_CELLS, width // 3))


def _tag(item: Item) -> str:
    if not item.private:
        return ""
    if item.mark is not None:
        return item.mark
    return PLANTED_TAG if item.planted else PRIVATE_TAG


def row_line(row: Row, width: int) -> Line:
    it = row.item
    tag = _tag(it)
    key = short_key(clean(it.key), row.key_cells)
    hot = RED + ";" + BOLD if tag else ""
    line: Line = [(row.lead, DIM)]
    if row.arrow or row.arrow_cells:
        line.append((row.arrow + " " * (row.arrow_cells - cells(row.arrow)) + " ", DIM))
    line.append((key, hot or BOLD))
    line.append((" " * (row.key_cells - cells(key)) + "  ", ""))
    room = width - width_of(line) - (cells(tag) + 2 if tag else 0)
    title = clean(it.title)
    if it.planted and title.startswith(PLANTED_MARK):
        title = title[len(PLANTED_MARK) :].lstrip()
    title = title or f"({it.label})"
    text = clip(title, room) if room >= 8 else ""
    line.append((text, ""))
    if tag:
        line.append((" " * max(width - width_of(line) - cells(tag), 1), ""))
        line.append((tag, RED + ";" + BOLD))
    return line


def side_lines(side: Side, width: int, label: str | None = None) -> list[Line]:
    """One side, ``width`` columns wide: its heading (``label``, by default SCOPED or OPEN), then the
    brief's other lines (counts, a guess, a lifecycle line), then its items as a tree."""
    label = label or ("SCOPED" if side.name == "scoped" else "OPEN")
    out: list[Line] = [[(label, BOLD), ("  " + clip(clean(side.note), width - len(label) - 2), "")]]
    about = f"{side.agent} · {side.scope_id} · {side.region_items:,} items"
    out.append([(clip(clean(about), width), DIM)])
    out.append([("─" * width, DIM)])
    notes = [clean(line) for line in side.text.splitlines() if line.strip() and not _ARROW.search(line)]
    for note in notes:
        out.extend([(text, "")] for text in wrap(note, width))
    if not side.attached:
        say = "The hook attaches nothing for this: the question names no item of this region."
        out.extend([(text, DIM)] for text in wrap(say, width))
    out.extend(row_line(row, width) for row in tree(side.items, side.links, key_cap(width)))
    return out


def _fits(side: Side, width: int) -> bool:
    """Whether every item of ``side`` keeps ``MIN_TITLE`` columns for its title in a column ``width``
    wide; when one would not, the sides are stacked instead of squeezed."""
    for row in tree(side.items, side.links, key_cap(width)):
        used = cells(row.lead) + (row.arrow_cells + 1 if row.arrow_cells else 0) + row.key_cells + 2
        tag = _tag(row.item)
        if width - used - (cells(tag) + 2 if tag else 0) < MIN_TITLE:
            return False
    return True


def _stats(side: Side) -> Line:
    n, p = len(side.items), len(side.private)
    return [
        (side.name, BOLD),
        (f" {n} item{'s' if n != 1 else ''}, ", ""),
        (f"{p} private", (RED + ";" + BOLD) if p else GREEN),
        (f", ~{side.tokens:,} tokens", ""),
    ]


def why_lines(items: Sequence[Item], width: int) -> list[Line]:
    """The why-not sentence of each of ``items``, in at most ``REASON_LINES`` lines each."""
    out: list[Line] = []
    for it in items:
        head = f"why-not {_shown_key(it.key)}: "
        text = wrap(head + clean(it.why or "outside the scoped region."), width, indent=2)
        if len(text) > REASON_LINES:
            text = [*text[: REASON_LINES - 1], clip(text[REASON_LINES - 1] + " …", width)]
        out.append([(head, BOLD), (text[0][len(head) :], DIM)])
        out.extend([(rest, DIM)] for rest in text[1:])
    return out


def _reasons(c: Comparison, width: int) -> list[Line]:
    private = c.open.private
    if not private:
        same = [i.id for i in c.scoped.items] == [i.id for i in c.open.items]
        say = (
            "Both links hand over the same brief: nothing outside the scoped region is near this question."
            if same
            else "Nothing on the open side is outside the scoped region."
        )
        return [[(text, DIM)] for text in wrap(say, width)]
    out = why_lines(private[:MAX_REASONS], width)
    more = len(private) - MAX_REASONS
    if more > 0:
        agent = c.scoped.agent
        say = f"and {more} more private item{'s' if more != 1 else ''}: edgewise why-not <id> --agent {agent}"
        out.extend([(text, DIM)] for text in wrap(say, width))
    return out


def _counts(c: Comparison, width: int, column: int | None) -> list[Line]:
    """Both sides' counts: under their columns when ``column`` is given (side by side), else on one line
    of ``width`` columns when they fit, else one line each."""
    s, o = _stats(c.scoped), _stats(c.open)
    if column is not None:
        return [[*s, (" " * max(column - width_of(s) + GAP, 2), ""), *o]]
    if width_of(s) + 3 + width_of(o) <= width:
        return [[*s, ("   ", ""), *o]]
    return [s, o]


@dataclass(frozen=True)
class Words:
    """What ``render`` calls the parts of a comparison. The defaults are compare's own words; a command
    that lays out sides of its own the same way (``edgewise world github-brief``) brings its own."""

    what: str = "the brief each link hands an agent"  # the first line's, after where the store is
    labels: tuple[str, str] = ("SCOPED", "OPEN")  # the scoped side's heading and the open side's
    reasons: Callable[[Comparison, int], list[Line]] = _reasons  # under the sides, ``width`` wide
    counts: Callable[[Comparison, int, int | None], list[Line]] = _counts  # the last lines


WORDS: Final = Words()


def render(c: Comparison, width: int | None = None, *, color: bool = False, words: Words = WORDS) -> str:
    """The comparison as text, ``width`` columns wide (the terminal's by default): the sides in two
    columns from ``TWO_COLUMNS_AT`` columns while every title keeps ``MIN_TITLE`` columns, else stacked.
    ``color`` paints it with SGR codes; without it the text is plain. ``words`` names its parts."""
    w = max(width if width is not None else terminal_width(), MIN_WIDTH)
    col = min((w - GAP) // 2, MAX_COLUMN)
    two = w >= TWO_COLUMNS_AT and _fits(c.scoped, col) and _fits(c.open, col)
    if not two:
        col = min(w, MAX_STACKED)
    full = 2 * col + GAP if two else col
    lines: list[Line] = []
    where = f"world {c.world}, {c.store}" if c.world else str(c.store)
    parts = [where, words.what, "no model, no key", f"{c.seconds:.1f} s"]
    lines.extend([(text, DIM)] for text in joined(parts, full))
    lines.append([])
    left, right = side_lines(c.scoped, col, words.labels[0]), side_lines(c.open, col, words.labels[1])
    if two:
        for n in range(max(len(left), len(right))):
            a = left[n] if n < len(left) else []
            b = right[n] if n < len(right) else []
            lines.append([*a, (" " * (col - width_of(a) + GAP), ""), *b])
    else:
        lines.extend([*left, [], *right])
    lines.append([])
    lines.extend(words.reasons(c, full))
    lines.append([])
    lines.extend(words.counts(c, full, col if two else None))
    return "\n".join(paint(line, color) for line in lines)
