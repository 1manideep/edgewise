"""``edgewise serve --tiles DIR``: ``brief`` answered from a tile set, every other tool by the walker.

At a million items a region's brief is served from tiles (``tiles.py``): working it out on the store
would build the whole region's graph in memory. A link served with ``--tiles`` keeps its walker, and with
it the grant's gate, its questions, budgets and receipts, and find, walk, path, answer and why, unchanged.
One part of ``brief`` is swapped: the engine that works the evidence out runs on the tile set through
``TileServer`` (``TiledEdgewise``). Everything around that engine is still the walker's, so a revoked,
expired or re-pointed grant, a tool the grant does not allow, a question's budget and its receipt behave
exactly as on the walker's own path, and every item a brief names is read back through the walker's two
region checks before it is charged.

**The set must belong to the grant.** A set is served only when what it was cut for is what the grant's
region is now (``Tiles._open``):

* the scope, its rules, its region id and the store's id (the map's binding);
* the region's members. A plain set holds the stored region exactly, so their digests must be equal. A set
  cut under a lifecycle view holds the region less what the view and the kept-out items took (its life
  section names the outdated and folded members, and its binding the digest of what was kept out), so the
  region is worked out again from them, exactly when no lens took members out, and as "every member of
  the set is a member of the region" when one did. A set cut for a wider region is never served;
* the store's generation. A store rebuilt since the set was cut (a sync swap writes a new file) holds
  other content, so a set not cut after the store was created is refused. The map's binding names no store
  generation of its own, so the second the set was cut decides (``_built_at``), against the store's
  creation second; the same second is refused. This is weaker than comparing an identity the build
  recorded: a set cut from an older store after a newer one was created would pass it;
* the lifecycle and what is kept out now: the set must be servable under the walker's view, with every
  fenced item and withdrawn note kept out (``tiles_life.open_life``).

Anything else is refused with one sentence that names what differs and the command that builds the set
again (``REBUILD``). ``serve`` refuses to start on it; a link opened later in a running server serves its
other tools and refuses ``brief`` with it.

**Never stale.** Before every brief the set takes the membership mark (``membership``): a stamp on every
brief (one stat and three small reads), and when the stamp moved, what the store says, read from the
walker's own open store (a second open of a store this size would cost its memory again). Then:

* the region's digest or the store's identity moved (a region refresh, a sync swap): the tiles no longer
  describe the region. The brief is refused with the sentence that says how to build the set again, and
  nothing falls back to the walker's own engine;
* fences, lifted fences, withdrawn notes, lifecycle marks (and an expiry the walker's view passed): the
  set is served under the walker's current view and what is kept out now (``TileServer.refresh``), or
  refused when it cannot be (a member of the set is kept out now);
* a new set built into ``DIR`` (the build swaps ``DIR/current``) is checked as at start and served from
  the next brief on, so a running server never needs a restart once the owner builds the set again.

The set also reads the sync's withdrawn list itself before each brief (``TiledBriefs._withdrawn_since``,
through the ``KeptOut`` it is given), so a note withdrawn between two looks is still refused.

What an agent reads for any refusal here is one fixed sentence (``mcp_server.UNAVAILABLE["tiles"]``): it
names no item, so a hidden item and a missing one read the same. The owner's sentence, with the paths and
the command, is in the call's receipt and on the server's log.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import brief as briefing
from . import brief_args, membership, tiles
from .grants import BRIEF_TOOL, Grant, Home
from .settings import Settings
from .walker import Edgewise, EdgewiseUnavailable

if TYPE_CHECKING:
    from .lifecycle.view import LifeView
    from .tiles_life import LifeOptions

log = logging.getLogger("edgewise.tiles")

# ``EdgewiseUnavailable.kind`` of every refusal here: an agent reads ``mcp_server.UNAVAILABLE["tiles"]``.
KIND = "tiles"

# The command that cuts a grant's tile set again, under the store's current view and with what is kept out
# now (``build``): what every refusal tells the owner to run.
REBUILD = "edgewise tiles build --home {home} --store {store} --grant {grant} --tiles {root}"

# A set the build swapped in is named ``<16 hex of its tile set digest>-<unix seconds it was cut>``.
_SET_NAME = re.compile(r"^[0-9a-f]{16}-(\d+)$")


class TilesRefused(EdgewiseUnavailable):
    """The tile set cannot answer this grant's brief now. The message is the owner's sentence (it names
    paths and the command that fixes it); an agent is told ``mcp_server.UNAVAILABLE["tiles"]``."""

    def __init__(self, message: str) -> None:
        super().__init__(message, KIND)


def _life_options(settings: Settings) -> LifeOptions:
    """The settings that shape a brief's lifecycle lines, read as the walker reads them."""
    from .tiles_life import LifeOptions

    return LifeOptions(
        date_format=settings.get_str("lifecycle.date_format"),
        skipped_line=settings.get_bool("lifecycle.skipped_line"),
        badges=settings.get_bool("badges.show_in_brief"),
        badge_words={
            name: settings.get_str(f"badges.words.{name}")
            for name in ("truth", "verified", "draft", "decision", "outdated")
        },
    )


def _built_at(folder: Path) -> float:
    """When the set in ``folder`` was cut: the time in its name when the build named it, else its map's
    modification time (a set copied without its times reads as cut when it was copied)."""
    found = _SET_NAME.match(folder.name)
    if found:
        return float(found.group(1))
    return (folder / tiles.MAP_NAME).stat().st_mtime


def _created_at(text: str) -> float:
    """A store's ``created_at`` (ISO 8601, whole seconds, UTC) as unix seconds."""
    return datetime.fromisoformat(text).timestamp()


def _region_entry(found: Any) -> tuple[str, int, str] | None:
    return None if found is None else (found.rule_digest, found.members, found.members_digest)


class Tiles:
    """One grant's tile set behind its walker: the set checked against the grant's region, the mark taken
    before every brief, and the ``TileServer`` refreshed or refused as the mark says. Used on the walker's
    own thread (every Relate read of the store happens there); the tiles run on their server's thread."""

    def __init__(
        self,
        root: Path,
        home: Home,
        settings: Settings,
        *,
        store: Path,
        grant: Path,
        budget_mb: float = tiles.DEFAULT_BUDGET_MB,
    ) -> None:
        self.root = root
        self.home = home
        self.settings = settings
        self.budget_mb = budget_mb
        self.rebuild = REBUILD.format(home=home.root, store=store, grant=grant, root=root)
        self._life_on = settings.get_str("lifecycle.enabled") != "off"
        self._options = _life_options(settings)
        self._overlay_max = settings.get_int("tiles.overlay_max")
        self.server: tiles.TileServer | None = None
        self.folder: Path | None = None  # the set being served (or the last one tried)
        self._tried: Path | None = None
        self._stamp: membership.Stamp | None = None
        self._identity = ""  # the store's identity when the set was opened
        self._region: tuple[str, int, str] | None = None  # the stored region's entry then
        self._view: Any = None  # the walker's view the set was last served under (an object, compared by is)
        self._applied: tuple[str, frozenset[str]] | None = None  # (view digest, kept out) the set serves
        self._refused: TilesRefused | None = None
        self._said: str | None = None
        self.last: tiles.QuestionStats | None = None  # what the last brief cost on tiles
        self.refreshes = 0  # ``TileServer.refresh`` calls, for tests and measurements
        self.reads = 0  # store states read (the stamp moved), for tests and measurements

    # The set ----------------------------------------------------------------------------------------

    def _refuse(self, why: str) -> TilesRefused:
        """The refusal for ``why`` (what differs), with the command that builds the set again, said once on
        the server's log. It is kept: every brief is refused with it until a look finds the set servable."""
        where = self.folder or self.root
        e = TilesRefused(
            f"The tile set in {where} {why}, so brief is not served from it. Rebuild it: {self.rebuild}"
        )
        self._refused = e
        if str(e) != self._said:
            self._said = str(e)
            log.warning("%s", e)
        return e

    def _view_of(self, ew: Edgewise, life: dict[str, Any] | None) -> LifeView | None:
        """The view the set is served under: the walker's own (``LifeView.EMPTY`` when it says nothing).
        With the lifecycle off the walker reads no view: a plain set is served with none, and a set cut under
        the empty view (it took withdrawn notes out) with the empty one."""
        lv = ew.life_view
        if lv is not None:
            return lv
        from .lifecycle.view import LifeView

        if self._life_on:
            return LifeView.EMPTY
        if life is not None and life.get("life_digest") == LifeView.EMPTY.life_digest:
            return LifeView.EMPTY
        return None

    def _open(self, ew: Edgewise, folder: Path) -> None:
        """Check the set in ``folder`` against the grant's region as the store holds it now, and serve it.
        On any difference, the refusal is kept and raised; a set that was serving keeps nothing."""
        from . import tiles_life

        self._tried = folder
        old, self.server = self.server, None
        if old is not None:
            old.close()
        self.folder = folder
        self._applied = None
        try:
            header = tiles.read_header(folder / tiles.MAP_NAME)
            b = dict(header["binding"])
        except (OSError, tiles.TileError, KeyError, TypeError, ValueError):
            raise self._refuse("holds no tile set this version can serve") from None
        scope, store = ew.scope, ew.store
        if b.get("scope_id") != scope.id:
            raise self._refuse(
                f"was cut for the scope {b.get('scope_id')!r}, not for this grant's {scope.id!r}"
            )
        if b.get("rule_digest") != scope.rule_digest or b.get("region_id") != scope.region_id:
            raise self._refuse(f"was cut under other rules of the scope {scope.id!r} than this grant's")
        if b.get("store_id") != store.meta.store_id:
            raise self._refuse(f"was cut from the store {b.get('store_id')!r}, not {store.meta.store_id!r}")
        stamp = membership.stamp(store.path, self.home, store.meta.store_id)
        state = membership.store_state(store, stamp.file)
        self.reads += 1
        region = state.regions.get(scope.region_id)
        if region is None or region.rule_digest != scope.rule_digest:
            raise self._refuse("has no region of this grant's scope in the store to be checked against")
        # Whole seconds on both sides: a store created in the second the set was cut may be the newer one,
        # so that second is refused too.
        if int(_created_at(store.meta.created_at)) >= int(_built_at(folder)):
            raise self._refuse(
                f"was cut before the store was rebuilt (the store was created {store.meta.created_at})"
            )
        life = header.get("life")
        if life is None and (b.get("members"), b.get("members_digest")) != (
            region.members,
            region.members_digest,
        ):
            raise self._refuse(
                f"was cut for a region of {b.get('members')} members, and the grant's region holds "
                f"{region.members} with other members now (a region refresh since)"
            )
        view = self._view_of(ew, life)
        if life is not None and view is None:
            raise self._refuse("was cut under a lifecycle view, and the lifecycle is off here")
        fenced = tiles_life.kept_out(store, self.home, scope)
        try:
            server = tiles.TileServer(
                folder,
                scope,
                budget_mb=self.budget_mb,
                store_id=store.meta.store_id,
                embedder=ew.embedder,
                view=view,
                fenced=fenced,
                overlay_max=self._overlay_max,
                life_options=self._options,
            )
        except tiles.TileError as e:
            raise self._refuse(_life_why(str(e))) from None
        try:
            if life is not None:
                self._check_life_members(ew, server.map, life, b)
        except BaseException:
            server.close()
            raise
        self.server = server
        self._stamp, self._identity, self._region = stamp, state.identity, _region_entry(region)
        self._view, self._applied = ew.life_view, (_digest_of(view), frozenset(fenced))
        self._refused = None

    def _check_life_members(
        self, ew: Edgewise, m: tiles.TileMap, life: dict[str, Any], b: dict[str, str]
    ) -> None:
        """A set cut under a view: the region it was cut from, worked out from what it names, must be the
        grant's region (see the module)."""
        from . import region as regions
        from . import tiles_life

        raw = m.section(tiles_life.LIFE_SECTION)
        payload = tiles_life.Payload.from_bytes(bytes(raw)) if isinstance(raw, bytes | bytearray) else None
        named = set(m.ids)
        if payload is not None:
            named.update(payload.redirects)
            named.update(payload.merged)
        region = frozenset(regions.members(ew.store, ew.scope.region_id))
        if not named <= region:
            raise self._refuse("holds members the grant's region does not hold now (a region refresh since)")
        if int(life.get("lens_out", 0)):
            return  # a lens took members out: what it took is not named, so containment is what is checked
        rest = region - named
        if tiles_life._digest_ids(rest) != (b.get("fenced_digest") or tiles_life._digest_ids(())):
            raise self._refuse("was cut for a region with other members than the grant's holds now")

    # Every brief ------------------------------------------------------------------------------------

    def check(self, ew: Edgewise) -> tiles.TileServer:
        """The server to ask, after taking the mark: refreshed when what the grant may see moved, refused
        (``TilesRefused``) when the tiles no longer describe the region. On the walker's thread, inside
        its call, after the walker brought itself up to date (its view, the withdrawn list, a swap)."""
        folder = tiles.resolve_set(self.root)
        if folder != self._tried or (self.server is None and self._moved_since_refusal(ew)):
            self._open(ew, folder)
        server = self.server
        if server is None:
            assert self._refused is not None
            raise self._refused
        store = ew.store
        stamp = membership.stamp(store.path, self.home, store.meta.store_id)
        lv = ew.life_view
        if stamp == self._stamp and not stamp.racy and lv is self._view and self._refused is None:
            return server  # a quiet brief: nothing that decides membership moved
        state = membership.store_state(store, stamp.file)
        self.reads += 1
        self._stamp = stamp
        if state.identity != self._identity:
            raise self._refuse("was opened on a store that has been swapped or rebuilt since")
        if _region_entry(state.regions.get(ew.scope.region_id)) != self._region:
            raise self._refuse("no longer describes the grant's region, which was refreshed since")
        from . import tiles_life

        view = self._view_of(ew, server.map.life_header)
        fenced = tiles_life.kept_out(store, self.home, ew.scope)
        key = (_digest_of(view), frozenset(fenced))
        if key != self._applied:
            self._applied = None
            self.refreshes += 1
            try:
                server.refresh(view, fenced)
            except tiles.TileError as e:
                raise self._refuse(_life_why(str(e))) from None
            self._applied = key
        self._view = lv
        self._refused = None
        return server

    def _moved_since_refusal(self, ew: Edgewise) -> bool:
        """Whether a set refused at open should be looked at again: the stamp moved since (a fence, a
        refresh or a withdrawal can make the same set servable again)."""
        store = ew.store
        stamp = membership.stamp(store.path, self.home, store.meta.store_id)
        moved = stamp != self._stamp or stamp.racy
        self._stamp = stamp
        return moved

    def brief(
        self,
        ew: Edgewise,
        question: str,
        *,
        keys: Sequence[str],
        types: Sequence[str],
        history: bool,
        announce: bool,
        told: brief_args.Reading | None = None,
    ) -> briefing.Brief:
        server = self.check(ew)
        try:
            b, self.last = server.brief(
                question,
                keys=keys,
                types=types,
                history=history,
                announce=announce,
                told=told,
            )
        except tiles.TileError as e:  # the set's own look (a withdrawal between two looks, history)
            self._applied = None
            raise self._refuse(_life_why(str(e))) from None
        return b

    def close(self) -> None:
        server, self.server = self.server, None
        if server is not None:
            server.close()


def _digest_of(view: LifeView | None) -> str:
    return "" if view is None else view.life_digest


def _life_why(text: str) -> str:
    """What a ``TileError`` from the set's own checks says, as the middle of a refusal sentence."""
    from . import tiles_life

    known = {
        tiles_life.FENCED_NOW: "holds an item a fence or the sync keeps out of the region now",
        tiles_life.NEEDS_VIEW: "was cut under a lifecycle view it cannot be served without",
        tiles_life.OTHER_LENS: "was cut for another lens than this agent's",
        tiles_life.OTHER_REGION: "was cut for another region than the lifecycle view's",
        tiles_life.NO_HISTORY: "was cut without the history that history=true asks for",
        tiles_life.HISTORY_BEHIND: "has moved under the lifecycle since it was cut, and has no history",
        tiles_life.HISTORY_CHANGED: "has a history that is not the one it was cut with",
    }
    if text in known:
        return known[text]
    return "does not check out (" + text.rstrip(".") + ")"


class _Engine:
    """What the walker's ``brief`` asks its engine (``Briefer.brief``'s signature), answered by the tiles.
    The walker's own field reader and search are not used: the tiles read fields from their tiles and find
    an item a question does not name by its key, else by vector (``TiledBriefs._search``)."""

    life = None

    def __init__(self, ew: TiledEdgewise, history: bool) -> None:
        self.ew = ew
        self.history = history

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] = (),
        types: Sequence[str] = (),
        fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
        search: Callable[[str], str | briefing.Hit | None] | None = None,
        announce: bool = False,
        told: brief_args.Reading | None = None,
        **_: Any,
    ) -> briefing.Brief:
        t = self.ew.tiles
        assert t is not None
        return t.brief(
            self.ew,
            question,
            keys=keys,
            types=types,
            history=self.history,
            announce=announce,
            told=told,
        )


class TiledEdgewise(Edgewise):
    """A walker whose ``brief`` works its evidence out on a tile set (``Tiles``); everything else is the
    walker's own."""

    tiles: Tiles | None = None

    def _briefer_for(self, history: bool) -> briefing.Briefer:
        if self.tiles is None:
            return super()._briefer_for(history)
        return _Engine(self, history)  # type: ignore[return-value]  # the walker calls only .brief

    def close(self) -> None:
        try:
            if self.tiles is not None:
                self.tiles.close()
        finally:
            super().close()


def open_tiled(
    store: Path,
    grant: Grant,
    home: Home,
    root: Path,
    *,
    as_of: str | None = None,
    settings: Settings | None = None,
    trace_log: Any = None,
    strict: bool = False,
) -> TiledEdgewise:
    """The walker a link served with ``--tiles`` holds (``mcp_server.open_served``'s, with the brief's
    engine on the set in ``root``). ``strict`` (a server starting) raises the refusal when the set does
    not belong to the grant; otherwise (a link opened in a running server) the walker opens and its brief
    is refused until the set checks out."""
    from .settings import SettingsError, load

    try:
        cfg = settings if settings is not None else load(home=home.root)
    except SettingsError as e:
        raise EdgewiseUnavailable(f"The settings do not check out: {e}", "settings") from None
    ew = TiledEdgewise.open(
        store, grant=grant, home=home, follow_sync=True, as_of=as_of, settings=cfg, trace_log=trace_log
    )
    assert isinstance(ew, TiledEdgewise)
    try:
        path = home.grant_path(grant.agent, grant.scope_id, grant.store_id)
        if strict and BRIEF_TOOL not in grant.tools:
            raise TilesRefused(
                f"The grant {path} does not allow brief, so nothing would be served from the tile set in "
                f"{root}. Issue it again with --brief."
            )
        t = Tiles(
            root,
            home,
            cfg,
            store=store,
            grant=path,
        )
        ew.tiles = t
        try:
            t._open(ew, tiles.resolve_set(root))
        except TilesRefused:
            if strict:
                raise
    except BaseException:
        ew.close()
        raise
    return ew


def build(
    store: Path,
    grant: Grant,
    home: Home,
    root: Path,
    *,
    settings: Settings | None = None,
    say: Callable[[str], None] | None = None,
    compact: bool = True,
    **options: Any,
) -> Any:
    """Cut the tile set ``serve --tiles`` serves for ``grant``: its region, under the walker's current
    lifecycle view, with every fenced item and withdrawn note taken out (``tiles_life.build_with_life``),
    gated, and swapped in as ``root/current``. A server already serving ``root`` takes it at its next
    brief. Returns the build's report."""
    from . import tiles_build, tiles_life
    from .lifecycle.view import LifeView

    ew = Edgewise.open(store, grant=grant, home=home, settings=settings)
    try:
        src = tiles_build.StoreSource(ew.store, ew.scope)
        fenced = tiles_life.kept_out(ew.store, home, ew.scope)
        kw: dict[str, Any] = {"log": say or (lambda _m: None), **options}
        cli = tiles_build.relate_cli() if compact else None
        if cli is not None:
            kw["cli"] = cli
        return tiles_life.build_with_life(
            src,
            root,
            view=ew.life_view or LifeView.EMPTY,
            fenced=fenced,
            forbidden=src.excluded(),
            **kw,
        )
    finally:
        ew.close()


__all__ = ["KIND", "REBUILD", "TiledEdgewise", "Tiles", "TilesRefused", "build", "open_tiled"]
