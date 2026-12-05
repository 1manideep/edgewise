"""Auto-sync: a notes folder kept live in an Edgewise store.

``Syncer`` watches a folder of markdown notes (read only: it never writes, renames or locks a note), and
keeps one ``.rl`` store equal to it. Two seconds after the last change it rebuilds the store in the
background, checks the result, and swaps it in with one atomic rename. Docs: ``docs/sync.md``.

What it promises, and what holds it to it:

* Readers never see a half state. The next store is built in a hidden file beside the served one and
  moved over it with ``os.replace``. A reader that has the old file open keeps reading the old data; a
  reader that opens after the move gets the new data. A crash at any point before the move leaves the
  served store as it was (and the next start deletes the leftovers).
* Grants keep working. A grant binds the store id and a region id (``<scope id>@<rule digest>``); the
  rebuild keeps the store id, and writes the region of every scope that a grant in the home (and every
  scope the caller names) holds, from the same rule, so each region id is the same and only its members
  have moved. A grant whose region could not be rebuilt fails closed with the region message.
* Removals do not wait. A note that vanishes, or lands in an excluded folder, goes onto a signed
  withdrawn list in the home the moment the watcher sees it (``read_withdrawn``); the swap then drops it
  from the store and clears the entry. New notes are in nobody's region until the swap.
* Every batch leaves a ``SYNC`` receipt in the home's audit chain, the same chain ``share add`` writes:
  counts, node ids (never text), the store digest and each region's members digest before and after,
  and the grants whose region moved.

Folder rules (``FolderRules``) decide which notes are kept out and what a kept note is joined to. Today's
behaviour is ``DefaultRules``: everything is a ``Doc`` joined to nothing, except folders the caller
excludes. Lane B's rule grammar fills the same interface.

A ``Syncer`` owns its store: the store is the folder's image and is replaced as a whole, so it must be
one made from a notes folder (``edgewise import markdown``, or by this module).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
import os
import shutil
import sys
import threading
import time
import uuid
from array import array
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from ratchet_core.audit import build_entry

from . import audit, durable, region
from .agent_text import derive
from .embed import Embedder, embedder_for
from .grants import Grant, GrantError, Home, list_grants
from .graphio import Workspace, dump_store, write_store
from .importers.markdown import _HEADING, _MD_LINK, _WIKI_LINK, MIRROR_INDEX, _front_matter
from .schema import Schema, SchemaError
from .scope import CompiledScope, Scope, ScopeError, compile_scope
from .store import Store, StoreError, embed_text
from .sync_watch import FileState, Quiet, Scan, folder_matcher, scan_folder

log = logging.getLogger("edgewise.sync")

SYNC_LABEL = "EwSync"  # the marker node every synced store carries: its sequence, digests, rules, scopes
TOOL = "sync"  # the audit entry's tool name
DECISION = "SYNC"  # and its decision
DEFAULT_DEBOUNCE = 2.0  # seconds from the last change to the rebuild
DEFAULT_POLL = 0.5  # seconds between looks at the folder
RECEIPT_IDS = 500  # node ids named per kind in one receipt; the count and a digest cover the rest
RETRY_AFTER = 10.0  # seconds before a failed batch is tried again
CACHE_ENTRIES = 50_000  # embeddings kept for unchanged text (about 1.5 KB each at 384 dimensions)
WITHDRAWN_LABEL = b"edgewise sync withdrawn v1"  # the use of a store secret that signs the withdrawn list
WITHDRAWN_VERSION = 1
LABEL = "Doc"  # a note is a Doc: path, title, body (the schema must have it, as the markdown importer needs)


class SyncError(RuntimeError):
    """The folder cannot be synced, or a batch failed. The served store is unchanged."""


# Folder rules ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Placement:
    """What a folder rule makes of one note it has read.

    ``include`` False drops the note after it was read (a rule that looks at front matter); it never
    enters the store and nothing links to it. ``edges`` are extra relationships from the note to nodes
    that exist: ``("IN_PROJECT", "Project:notes")`` puts the note in that project's region. The relation
    types must be ones the schema allows from a Doc, and the target must be a node the notes or the
    rules' ``anchors`` make; anything else fails the batch, not the served store.
    """

    include: bool = True
    edges: tuple[tuple[str, str], ...] = ()


class FolderRules(Protocol):
    """The interface a rule grammar fills. All three methods are pure: no I/O, the same answer for the
    same arguments."""

    @property
    def digest(self) -> str:
        """Changes whenever the rules change. A different digest forces a full rebuild, because a
        note's placement may have moved."""
        ...

    def excludes(self, rel_path: str) -> bool:
        """Whether this folder or note (path relative to the notes folder, with ``/``) is kept out.
        Asked from the path alone, before anything inside is listed, read or hashed; True for a folder
        keeps everything under it out."""
        ...

    def place(self, rel_path: str, front_matter: Mapping[str, str]) -> Placement:
        """What a note that was read becomes: kept or dropped, and what it is joined to."""
        ...

    def anchors(self) -> Iterable[tuple[str, Mapping[str, Any]]]:
        """Nodes the rules need to exist for ``Placement.edges`` to point at, as ``(label, properties)``
        (a ``Project`` per shared folder, say). Written into every build."""
        ...


class DefaultRules:
    """Today's behaviour: every note is a ``Doc`` joined to nothing, except the folders named in
    ``exclude`` (folder paths relative to the notes folder, or globs; case does not matter), which never
    enter the store."""

    def __init__(self, exclude: Sequence[str] = ()) -> None:
        self.exclude = tuple(exclude)
        self._excludes = folder_matcher(self.exclude)

    @property
    def digest(self) -> str:
        body = json.dumps({"rules": "default", "exclude": sorted(self.exclude)}, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()

    def excludes(self, rel_path: str) -> bool:
        return self._excludes(rel_path)

    def place(self, rel_path: str, front_matter: Mapping[str, str]) -> Placement:
        return Placement()

    def anchors(self) -> Iterable[tuple[str, Mapping[str, Any]]]:
        return ()


# Reading a note -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Note:
    """A note as the sync keeps it between batches: what the build needs, and the stat it was read at."""

    rel: str
    state: FileState  # stat taken before the read, so a write during the read shows in the next scan
    readable: bool
    mirror_index: bool = False
    title: str = ""
    body: str = ""
    links: frozenset[str] = frozenset()  # [text](other.md) targets, resolved against the note's folder
    wiki: tuple[str, ...] = ()  # [[names]]
    placement: Placement = Placement()

    @property
    def kept(self) -> bool:
        return self.readable and not self.mirror_index and self.placement.include

    @property
    def digest(self) -> str:
        return node_digest(self.rel, self.title, self.body)

    @property
    def content(self) -> str:
        return content_digest(self.title, self.body)


def node_digest(rel: str, title: str, body: str) -> str:
    """What makes a note's node what it is: its path, title and text."""
    return hashlib.sha256(json.dumps([rel, title, body], ensure_ascii=False).encode()).hexdigest()


def content_digest(title: str, body: str) -> str:
    """A note's title and text without its path: two notes that agree on it are the same note moved."""
    return hashlib.sha256(json.dumps([title, body], ensure_ascii=False).encode()).hexdigest()


def _resolve(here: PurePosixPath, target: str) -> str:
    parts: list[str] = []
    for part in (here / target).as_posix().split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def parse_note(rel: str, raw: bytes, state: FileState, rules: FolderRules) -> _Note:
    """Read one note's bytes the way ``edgewise import markdown`` reads a plain file."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _Note(rel, state, readable=False)
    if MIRROR_INDEX in text:
        return _Note(rel, state, readable=True, mirror_index=True)
    parsed = _front_matter(text)
    placement = rules.place(rel, parsed[0] if parsed else {})
    heading = _HEADING.search(text)
    title = heading.group(1).strip() if heading else Path(rel).stem.replace("-", " ")
    here = PurePosixPath(rel).parent
    return _Note(
        rel,
        state,
        readable=True,
        title=title,
        body=text.strip(),
        links=frozenset(_resolve(here, t) for t in _MD_LINK.findall(text)),
        wiki=tuple(_WIKI_LINK.findall(text)),
        placement=placement,
    )


def build_workspace(notes: Mapping[str, _Note], rules: FolderRules) -> Workspace:
    """The graph of the kept notes: a ``Doc`` each, ``REFERENCES`` between them as the importer makes
    them, then what the rules add. A link to a note that is not kept is not a link."""
    kept = {rel: n for rel, n in notes.items() if n.kept}
    ws = Workspace()
    order = sorted(kept, key=lambda r: PurePosixPath(r).parts)  # the importer's order, so a clash of names
    for rel in order:  # resolves to the same note it does there
        ws.add(LABEL, {"path": rel, "title": kept[rel].title, "body": kept[rel].body})
    by_stem = {Path(rel).stem.lower(): rel for rel in order}
    for label, props in rules.anchors():
        ws.add(label, dict(props))
    for rel in order:
        note = kept[rel]
        targets = set(note.links)
        for name in note.wiki:
            hit = by_stem.get(Path(name.strip()).stem.lower())
            if hit:
                targets.add(hit)
        for target in sorted(targets):
            if target in kept and target != rel:
                ws.link("REFERENCES", f"{LABEL}:{rel}", f"{LABEL}:{target}")
        for rel_type, target_id in note.placement.edges:
            ws.link(rel_type, f"{LABEL}:{rel}", target_id)
    return ws


# Embeddings kept for text that did not change --------------------------------------------------------------


class CachingEmbedder:
    """An embedder that remembers what it computed, by the hash of the text. A rebuild embeds only the
    notes that are new or changed; every other note gets back exactly the vector it had. The model takes
    about 12 s to load, so the process that syncs stays warm and keeps this."""

    def __init__(self, inner: Embedder, size: int = CACHE_ENTRIES) -> None:
        self._inner = inner
        self._size = size
        self._items: OrderedDict[str, array[float]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    @property
    def dimensions(self) -> int:
        return self._inner.dimensions

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def put(self, text: str, vector: Iterable[float]) -> None:
        key = self._key(text)
        self._items[key] = array("f", vector)
        self._items.move_to_end(key)
        while len(self._items) > self._size:
            self._items.popitem(last=False)

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        found: dict[int, list[float]] = {}
        missing: list[int] = []
        for i, text in enumerate(texts):
            held = self._items.get(self._key(text))
            if held is None:
                missing.append(i)
            else:
                found[i] = list(held)
                self._items.move_to_end(self._key(text))
        self.hits += len(found)
        self.misses += len(missing)
        if missing:
            fresh = self._inner.embed_passages([texts[i] for i in missing])
            for i, vector in zip(missing, fresh, strict=True):
                self.put(texts[i], vector)
                found[i] = list(vector)
        return [found[i] for i in range(len(texts))]

    def embed_query(self, text: str) -> list[float]:
        return self._inner.embed_query(text)

    def warm(self, store: Store) -> int:
        """Take the vectors the store already holds, so the first rebuild after a restart embeds only
        what changed while the sync was off. Returns how many vectors were taken."""
        taken = 0
        for label, spec in store.schema.labels.items():
            if not spec.embed:
                continue
            sources: list[str | None] = [None, *spec.embed] if len(spec.embed) > 1 else [None]
            for row in store.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p"):
                props = {k: v for k, v in dict(row["p"]).items() if not k.startswith("_")}
                for source in sources:
                    text = embed_text(spec, props, source)
                    held = dict(row["p"]).get("_embedding" if source is None else f"_emb_{source}")
                    if text and held is not None:
                        self.put(text, held.values)  # a Relate Vector holds its numbers in .values
                        taken += 1
        return taken


# The withdrawn list and the head ---------------------------------------------------------------------------


def sync_dir(home: Home) -> Path:
    return home.root / "sync"


def withdrawn_path(home: Home, store_id: str) -> Path:
    home.secret_path(store_id)  # checks the id is one
    return sync_dir(home) / f"{store_id}.withdrawn"


def head_path(home: Home, store_id: str) -> Path:
    home.secret_path(store_id)
    return sync_dir(home) / f"{store_id}.head"


def _withdrawn_mac(key: bytes, store_id: str, ids: Sequence[str]) -> str:
    body = json.dumps({"ids": list(ids), "store": store_id, "v": WITHDRAWN_VERSION}, sort_keys=True)
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def read_withdrawn(home: Home, store_id: str) -> frozenset[str]:
    """The node ids the sync has withdrawn and not yet removed: a gate drops these from every result.

    Raises ``SyncError`` for a list that is there but does not check out (unreadable, or its signature
    does not match): the caller must treat that as "refuse the call", never as "nothing withdrawn". A
    missing file is an empty list."""
    path = withdrawn_path(home, store_id)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return frozenset()
    try:
        body = json.loads(raw)
        ids, mac = body["ids"], body["mac"]
        key = derive(home.store_secret(store_id), WITHDRAWN_LABEL)
        ok = (
            body.get("v") == WITHDRAWN_VERSION
            and isinstance(ids, list)
            and all(isinstance(i, str) for i in ids)
            and isinstance(mac, str)
            and hmac.compare_digest(mac, _withdrawn_mac(key, store_id, ids))
        )
    except (ValueError, KeyError, TypeError, GrantError) as e:
        raise SyncError(f"{path} cannot be read ({e}): it was edited or damaged") from e
    if not ok:
        raise SyncError(f"{path} does not match its signature: it was edited or forged")
    return frozenset(ids)


def _write_withdrawn(home: Home, store_id: str, ids: Iterable[str]) -> None:
    ordered = sorted(set(ids))
    path = withdrawn_path(home, store_id)
    if not ordered:
        with durable.locked(path), contextlib.suppress(FileNotFoundError):
            path.unlink()
        return
    key = derive(home.store_secret(store_id, create=True), WITHDRAWN_LABEL)
    body = {"ids": ordered, "mac": _withdrawn_mac(key, store_id, ordered), "v": WITHDRAWN_VERSION}
    durable.replace(path, (json.dumps(body, sort_keys=True) + "\n").encode())


def read_head(home: Home, store_id: str) -> tuple[int, str] | None:
    """The sequence and graph digest of the store's last swap, from the home's head file, or None. A
    freshness hint (a reader reopens when it changes), like ``memory.head``: the truth is the ``EwSync``
    node inside the store, and the audit chain's receipt."""
    try:
        body = json.loads(head_path(home, store_id).read_text(encoding="utf-8"))
        return int(body["seq"]), str(body["digest"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


# The result of a batch -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SyncResult:
    """One batch, as the receipt records it."""

    seq: int
    reason: str  # changes, start, rules, scopes or forced
    added: tuple[str, ...]
    changed: tuple[str, ...]
    removed: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]  # (old id, new id): the same text under a new path
    withdrawn: tuple[str, ...]  # the removed ids that were on the withdrawn list before the swap
    store_before: str
    store_after: str
    regions: dict[str, dict[str, str | None]]  # region id -> members digest before and after
    regions_lost: tuple[str, ...]  # regions the old store had that no scope is known for
    regions_skipped: dict[str, str]  # scopes that could not be written, and why
    grants_changed: tuple[dict[str, str], ...]
    excluded: int  # entries a folder rule kept out, counted and never opened
    skipped: int  # links, oversize files and notes that are not UTF-8
    embedded: int  # texts the model embedded for this batch
    reused: int  # texts whose vector was kept
    seconds: float


def resource_of(store_id: str) -> str:
    """The audit resource a store's entries name (the one a grant's token is bound to)."""
    return f"edgewise://{store_id}"


def _digest_of(ids: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def _listed(ids: Sequence[str]) -> dict[str, Any]:
    """Ids for a receipt: the first ``RECEIPT_IDS`` and the count and digest of all of them."""
    return {"n": len(ids), "ids": list(ids[:RECEIPT_IDS]), "sha256": _digest_of(ids)}


# The syncer -----------------------------------------------------------------------------------------------


@dataclass
class _Old:
    """What the served store says about itself."""

    store_id: str
    schema: Schema
    seq: int
    digest: str  # of the graph, as the last swap recorded it ("" if never)
    rules: str
    scopes: str
    synced: bool  # carries the EwSync marker
    docs: dict[str, str]  # node id -> node digest
    contents: dict[str, str]  # node id -> content digest (title and text, no path)
    regions: dict[str, str]  # region id -> members digest
    foreign: int  # nodes of other labels than Doc and the rules' anchors


Signature = frozenset[tuple[str, int, int]]


class Syncer:
    """Keep ``store`` equal to ``folder``. See the module docstring.

    ``folder``    the notes, read only.
    ``store``     the ``.rl`` to serve, outside the folder. Made on the first batch if it does not exist
                  (``schema`` then names its schema; the default is ``edgewise.schema.toml``).
    ``home``      the Edgewise home: grants, store secret, audit chain, withdrawn list, head.
    ``rules``     ``FolderRules``; default ``DefaultRules(exclude=exclude)``.
    ``scopes``    scope files (or ``Scope`` objects) whose regions the store must hold besides those of
                  the grants in the home.
    ``background`` True (default): ``start()`` runs a watcher thread, and each rebuild runs on its own
                  worker thread so the watcher keeps looking. False: nothing runs by itself; ``tick()``
                  and ``sync_now()`` do the work in the caller's thread (tests, ``--once``).
    ``clock``     time source for the debounce; a test passes its own.
    ``on_phase``  called as ``on_phase(name, info)`` at ``scanned``, ``parsed``, ``written``,
                  ``staged``, ``verified`` and ``swapped``, from the thread doing the batch. It is for
                  tests and for watching a batch; an exception from it fails the batch.
    ``on_batch``  called with the ``SyncResult`` after each swap and its receipt.
    ``adopt``     allow the first batch to replace a store that was not made from a notes folder.
    """

    def __init__(
        self,
        folder: str | Path,
        store: str | Path,
        *,
        home: Home | str | Path | None = None,
        schema: Schema | None = None,
        embedder: Embedder | None = None,
        rules: FolderRules | None = None,
        exclude: Sequence[str] = (),
        scopes: Sequence[str | Path | Scope] = (),
        debounce: float = DEFAULT_DEBOUNCE,
        poll_interval: float = DEFAULT_POLL,
        background: bool = True,
        clock: Callable[[], float] = time.monotonic,
        human: str = "owner",
        on_phase: Callable[[str, Mapping[str, Any]], None] | None = None,
        on_batch: Callable[[SyncResult], None] | None = None,
        adopt: bool = False,
        cache_entries: int = CACHE_ENTRIES,
    ) -> None:
        self.folder = Path(folder).expanduser().resolve()
        if not self.folder.is_dir():
            raise SyncError(f"{self.folder} is not a folder")
        self.store_path = Path(store).expanduser().absolute()
        if self.store_path.suffix != ".rl":
            raise SyncError(f"{self.store_path}: a store is a single .rl file")
        if self.store_path.parent.resolve().is_relative_to(self.folder):
            raise SyncError("keep the store outside the notes folder")
        if rules is not None and exclude:
            raise SyncError("give rules or exclude, not both: put the exclusions in the rules")
        self.home = home if isinstance(home, Home) else Home(home)
        self.rules: FolderRules = rules or DefaultRules(exclude)
        self._schema = schema
        self._embedder = embedder
        self._extra_scopes = tuple(scopes)
        self.debounce = debounce
        self.poll_interval = poll_interval
        self.background = background
        self._clock = clock
        self.human = human
        self._on_phase = on_phase
        self._on_batch = on_batch
        self._adopt = adopt
        self._cache: CachingEmbedder | None = None
        self._cache_entries = cache_entries
        self._quiet = Quiet(debounce)
        self._notes: dict[str, _Note] = {}  # every note seen, parsed, keyed by path
        self._synced: Signature | None = None  # the snapshot the store matches
        self._prev: Signature | None = None  # the latest snapshot
        self._present: frozenset[str] = frozenset()  # note paths in the latest snapshot
        self._old: _Old | None = None  # what the store said at the last look
        self._old_key: tuple[int, int, int] | None = None  # the served file that look was of
        self._scope_cache: tuple[Any, tuple[list[CompiledScope], dict[str, str], str]] | None = None
        self._withdrawn: set[str] = set()
        self._withdrawn_lock = threading.Lock()
        self._owed: SyncResult | None = None  # a swapped batch whose receipt could not be written yet
        self._retry_at = 0.0
        self._lock_fd: int | None = None
        self._batch_lock = threading.Lock()
        self._busy = threading.Event()
        self._stop = threading.Event()
        self._poller: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self.builds = 0  # batches that built and swapped a store
        self.checks = 0  # batches that looked and found nothing to change
        self.last: SyncResult | None = None
        self.error: BaseException | None = None  # why the last batch failed, until one succeeds

    # Running ---------------------------------------------------------------------------------------------

    def start(self) -> Syncer:
        """Take the lease, clear what a killed rebuild left, repair a missing receipt, and (with a
        background syncer) start watching. The first batch catches the store up with the folder."""
        self._take_lease()
        try:
            self._clean_staging()
            if self.store_path.exists():
                self._inspect()  # a store that cannot be synced is refused here, not on every retry
            self._recover_receipt()
        except BaseException:
            self._release_lease()
            raise
        self._quiet.force()
        if self.background:
            self._stop.clear()
            self._poller = threading.Thread(target=self._watch, name="edgewise-sync", daemon=True)
            self._poller.start()
        return self

    def stop(self, *, wait: bool = True) -> None:
        """Stop watching; with ``wait``, let a rebuild in progress finish first."""
        self._stop.set()
        me = threading.current_thread()
        if self._poller is not None and self._poller is not me:
            self._poller.join()
        if wait and self._worker is not None and self._worker is not me:
            self._worker.join()
        self._release_lease()

    def __enter__(self) -> Syncer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Block (real time) until the folder as it is now matches the store and no batch is running.
        False on timeout."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self._busy.is_set() and self._owed is None and not self._behind(self._look().signature()):
                return True
            time.sleep(0.01)
        return False

    def status(self) -> dict[str, Any]:
        """A plain summary for a status line or the UI."""
        return {
            "folder": str(self.folder),
            "running": self._poller is not None and self._poller.is_alive(),
            "busy": self._busy.is_set(),
            "pending": self.pending(),
            "withdrawn": len(self._withdrawn),
            "builds": self.builds,
            "seq": self.last.seq if self.last else (self._old.seq if self._old else 0),
            "error": str(self.error) if self.error else None,
        }

    # The lease: one syncer per store -----------------------------------------------------------------------

    def _lease_path(self) -> Path:
        name = hashlib.sha256(str(self.store_path).encode()).hexdigest()[:16]
        return sync_dir(self.home) / f"{name}.lease"

    def _take_lease(self) -> None:
        path = self._lease_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            os.close(fd)
            raise SyncError(f"another sync is already running on {self.store_path}") from e
        self._lock_fd = fd

    def _release_lease(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)  # closing the descriptor releases the lock
            self._lock_fd = None

    def _clean_staging(self) -> None:
        """Delete what a rebuild that was killed left: hidden staged files and their bundle folders."""
        for leftover in self.store_path.parent.glob(f".{self.store_path.stem}.sync-*"):
            if leftover.is_dir():
                shutil.rmtree(leftover, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    leftover.unlink()

    # Watching --------------------------------------------------------------------------------------------

    def _watch(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # the watcher outlives any one bad look
                self.error = e
                log.exception("sync: a look at %s failed", self.folder)
            self._stop.wait(self.poll_interval)

    def _look(self) -> Scan:
        scan = scan_folder(self.folder, self.rules.excludes)
        files = dict(scan.files)
        for rel in scan.evicted:  # a note iCloud moved off the disk is still there, as it was
            known = self._notes.get(rel)
            if rel not in files and known is not None:
                files[rel] = known.state
        return Scan(files, scan.evicted, scan.excluded, scan.skipped)

    def pending(self) -> bool:
        """Whether the store is behind the folder (or the rules, or the scopes) as last looked at."""
        return self._behind(self._prev)

    def _behind(self, signature: Signature | None) -> bool:
        old = self._old
        if self._synced is None or signature is None or old is None:
            return True
        if signature != self._synced or old.rules != self.rules.digest:
            return True
        return old.scopes != self._scopes(old.store_id, old.schema)[2]

    def tick(self) -> bool:
        """One look at the folder: withdraw what vanished, restart the debounce if anything moved, and
        start a batch once the folder has been still for the debounce. Returns whether a batch was
        started (a background syncer runs it on its worker thread; otherwise it has run on return)."""
        now = self._clock()
        if self._owed is not None and not self._busy.is_set():
            self._pay_receipt()
        scan = self._look()
        signature = scan.signature()
        self._present = frozenset(scan.files)
        if signature != self._prev:
            if self._prev is not None:  # the first look is not a change: the start-up catch-up is due at once
                self._quiet.moved(now)
            self._prev = signature
        self._withdraw_gone()
        if self._busy.is_set() or now < self._retry_at:
            return False
        if not self._quiet.ready(now, self._behind(signature)):
            return False
        return self._dispatch(scan)

    def _dispatch(self, scan: Scan) -> bool:
        if not self.background:
            self._run(scan)
            return True
        self._busy.set()
        self._worker = threading.Thread(
            target=self._run, args=(scan,), name="edgewise-sync-build", daemon=True
        )
        self._worker.start()
        return True

    def sync_now(self, *, force: bool = False) -> SyncResult | None:
        """Look and sync once, in this thread, without waiting for the debounce. Returns the batch, or
        None when the store already matched. ``force`` rebuilds regardless. Raises on failure."""
        scan = self._look()
        self._prev = scan.signature()
        self._present = frozenset(scan.files)
        if self._old is None:
            self._inspect()
        self._withdraw_gone()
        return self._run(scan, force=force, raise_errors=True)

    def _withdraw_gone(self) -> None:
        """Put every stored note that is no longer in the included folder on the withdrawn list now,
        before the debounce and the rebuild: it is hidden from the next call, not the next swap."""
        old = self._old
        if old is None or not old.docs:
            return
        with self._withdrawn_lock:
            gone = {i for i in old.docs if i.removeprefix(f"{LABEL}:") not in self._present}
            if gone <= self._withdrawn:
                return
            self._withdrawn |= gone
            self._save_withdrawn(old.store_id)
            from .postings_store import purge_members  # never raises: a purge never fails the sync

            purge_members(self.home, old.store_id, gone)

    def _save_withdrawn(self, store_id: str) -> None:
        try:
            _write_withdrawn(self.home, store_id, self._withdrawn)
        except (OSError, GrantError) as e:  # a list that cannot be written must not pass silently
            self.error = SyncError(f"the withdrawn list could not be written: {e}")
            log.error("sync: %s", self.error)

    def _settle_withdrawn(self, docs: Mapping[str, str]) -> None:
        """After a swap (or a look that found nothing to change): an entry is done once its node is not
        in the served store. One whose node is still there and whose note is still gone (it vanished
        while the build ran) stays until the next swap removes it."""
        old = self._old
        if old is None:
            return
        with self._withdrawn_lock:
            keep = {
                i for i in self._withdrawn if i in docs and i.removeprefix(f"{LABEL}:") not in self._present
            }
            if keep != self._withdrawn:
                self._withdrawn = keep
                self._save_withdrawn(old.store_id)

    # One batch -------------------------------------------------------------------------------------------

    def _phase(self, name: str, **info: Any) -> None:
        if self._on_phase is not None:
            self._on_phase(name, info)

    def _run(self, scan: Scan, *, force: bool = False, raise_errors: bool = False) -> SyncResult | None:
        with self._batch_lock:
            self._busy.set()
            try:
                result = self._batch(scan, force=force)
                self.error = None
                return result
            except BaseException as e:
                self.error = e
                self._retry_at = self._clock() + RETRY_AFTER
                log.exception("sync: a batch failed; the served store is unchanged or already swapped")
                if raise_errors or not self.background:
                    raise
                return None
            finally:
                self._busy.clear()

    def _batch(self, scan: Scan, *, force: bool) -> SyncResult | None:
        started = time.monotonic()
        if self._owed is not None:
            self._pay_receipt()
        old = self._inspect()
        schema = old.schema
        if self._cache is None:
            self._cache = CachingEmbedder(self._embedder_for(schema), self._cache_entries)
            if old.synced or old.docs:
                self._warm()
        self._phase("scanned", files=len(scan.files))
        notes, unreadable = self._read(scan)
        self._phase("parsed", notes=len(notes))
        kept = {rel: n for rel, n in notes.items() if n.kept}
        fresh = {f"{LABEL}:{rel}": n.digest for rel, n in kept.items()}
        added = sorted(set(fresh) - set(old.docs))
        removed = sorted(set(old.docs) - set(fresh))
        changed = sorted(i for i in set(fresh) & set(old.docs) if fresh[i] != old.docs[i])
        scopes, skipped_scopes, scope_sig = self._scopes(old.store_id, schema)
        reason = self._reason(old, scope_sig, force)
        seen: Signature = frozenset((rel, n.state.size, n.state.mtime_ns) for rel, n in notes.items())
        if not (added or removed or changed) and reason == "changes" and self.store_path.exists():
            self._notes, self._synced = notes, seen
            self._settle_withdrawn(old.docs)
            self.checks += 1
            return None
        result = self._build_and_swap(
            old, notes, kept, scopes, skipped_scopes, scope_sig, reason, (added, changed, removed),
            counts=(scan.excluded, scan.skipped + unreadable), started=started,
        )  # fmt: skip
        self._notes, self._synced = notes, seen
        self._settle_withdrawn(self._old.docs if self._old else {})
        self.builds += 1
        self.last = result
        self._owed = result
        self._pay_receipt()
        if self._on_batch is not None:
            self._on_batch(result)
        return result

    def _reason(self, old: _Old, scope_sig: str, force: bool) -> str:
        if force:
            return "forced"
        if not old.synced:
            return "start"
        if old.rules != self.rules.digest:
            return "rules"
        if old.scopes != scope_sig:
            return "scopes"
        return "changes"

    def _read(self, scan: Scan) -> tuple[dict[str, _Note], int]:
        """The notes of this scan, parsed. A note whose size and time are what they were is not read
        again. The stat is taken before the read, so a write during the read is seen by the next scan."""
        notes: dict[str, _Note] = {}
        unreadable = 0
        for rel, state in scan.files.items():
            held = self._notes.get(rel)
            if held is not None and held.state == state:
                notes[rel] = held
            else:
                path = self.folder / rel
                try:
                    st = os.stat(path, follow_symlinks=False)
                    before = FileState(st.st_size, st.st_mtime_ns)
                    raw = path.read_bytes()
                except OSError:  # gone since the scan: the next scan sees it gone
                    continue
                notes[rel] = parse_note(rel, raw, before, self.rules)
            if not notes[rel].readable:
                unreadable += 1
        return notes, unreadable

    # The store as it is ----------------------------------------------------------------------------------

    def _embedder_for(self, schema: Schema) -> Embedder:
        if self._embedder is None:
            self._embedder = embedder_for(schema.store.embedding_model, schema.store.embedding_dimensions)
        return self._embedder

    def _served_key(self) -> tuple[int, int, int] | None:
        try:
            st = self.store_path.stat()
        except FileNotFoundError:
            return None
        return st.st_ino, st.st_size, st.st_mtime_ns

    def _inspect(self) -> _Old:
        """What the served store holds. Read once, and again only when the file under the path is a
        different one or was written in place."""
        key = self._served_key()
        if self._old is not None and key == self._old_key:
            return self._old
        if key is None:
            if self._old is None:
                if self._schema is not None:
                    schema = self._schema
                else:
                    from .resources import shipped

                    schema = Schema.load(shipped(Path("edgewise.schema.toml")))
                self._need_notes_schema(schema)
                self._old = _Old(uuid.uuid4().hex, schema, 0, "", "", "", False, {}, {}, {}, 0)
            return self._old
        try:
            store = Store.open(self.store_path, read_only=True)
        except StoreError as e:
            raise SyncError(f"cannot read the served store ({e})") from e
        with store:
            schema = store.schema
            self._need_notes_schema(schema)
            anchor_labels = {label for label, _ in self.rules.anchors()}
            counts = store.counts()["nodes"]
            foreign = sum(n for label, n in counts.items() if label != LABEL and label not in anchor_labels)
            marker = store.run(f"MATCH (s:{SYNC_LABEL}) RETURN s {{.*}} AS s")
            props = dict(marker[0]["s"]) if marker else {}
            docs: dict[str, str] = {}
            contents: dict[str, str] = {}
            for r in store.run(f"MATCH (n:{LABEL}) RETURN n.path AS path, n.title AS title, n.body AS body"):
                node_id = f"{LABEL}:{r['path']}"
                docs[node_id] = node_digest(str(r["path"]), str(r["title"]), str(r["body"]))
                contents[node_id] = content_digest(str(r["title"]), str(r["body"]))
            old = _Old(
                store_id=store.meta.store_id,
                schema=schema,
                seq=int(props.get("seq", 0)),
                digest=str(props.get("digest", "")),
                rules=str(props.get("rules", "")),
                scopes=str(props.get("scopes", "")),
                synced=bool(marker),
                docs=docs,
                contents=contents,
                regions={r.id: r.members_digest for r in region.all_regions(store)},
                foreign=foreign,
            )
        if not old.synced and old.foreign and not self._adopt:
            raise SyncError(
                f"{self.store_path} holds {old.foreign} node(s) that are not notes, and a synced store is "
                "replaced as a whole. Point the sync at a store made from a notes folder, or adopt it on "
                "purpose (adopt=True, --adopt)."
            )
        self._old, self._old_key = old, key
        return old

    @staticmethod
    def _need_notes_schema(schema: Schema) -> None:
        spec = schema.labels.get(LABEL)
        if spec is None or spec.key != "path" or not {"path", "title", "body"} <= set(spec.properties):
            raise SyncError(f"the schema needs a {LABEL} label keyed by path, with title and body")
        if "REFERENCES" not in schema.relationships:
            raise SyncError("the schema needs the REFERENCES relationship")

    def _warm(self) -> None:
        assert self._cache is not None
        try:
            with Store.open(self.store_path, read_only=True) as store:
                self._cache.warm(store)
        except StoreError:  # the cache only saves time
            log.warning("sync: could not read the served store's vectors; the first rebuild embeds all")

    # Scopes and grants -----------------------------------------------------------------------------------

    def _grants(self, store_id: str) -> list[Grant]:
        try:
            return [g for g in list_grants(self.home) if g.store_id == store_id]
        except (OSError, GrantError):
            return []

    def _scope_stamp(self) -> tuple[Any, ...]:
        """What would change the scope set: the grant files in the home and the scope files named."""
        files = [
            *sorted((self.home.root / "grants").glob("*.token")),
            *(Path(s) for s in self._extra_scopes if not isinstance(s, Scope)),
        ]
        out: list[Any] = []
        for p in files:
            try:
                st = p.stat()
                out.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((str(p), 0, 0))
        out.extend(s.id for s in self._extra_scopes if isinstance(s, Scope))
        return tuple(out)

    def _scopes(self, store_id: str, schema: Schema) -> tuple[list[CompiledScope], dict[str, str], str]:
        """The scopes whose regions every build writes, those that did not compile and why, and a
        digest of the region ids: the scopes the caller named and those of every grant in the home on
        this store (each binding of a narrowed grant too), compiled against the schema."""
        key = (self._scope_stamp(), store_id, schema.digest)
        if self._scope_cache is not None and self._scope_cache[0] == key:
            return self._scope_cache[1]
        named: list[tuple[str, Scope]] = []
        for item in self._extra_scopes:
            if isinstance(item, Scope):
                named.append((item.id, item))
                continue
            try:
                named.append((str(item), Scope.load(Path(item))))
            except (ScopeError, OSError) as e:
                raise SyncError(f"{item}: {e}") from e
        for grant in self._grants(store_id):
            for binding in grant.bindings:
                try:
                    named.append((binding.scope_id, binding.scope()))
                except (GrantError, ScopeError):
                    continue  # an altered grant file fails on its own when it is used
        compiled: dict[str, CompiledScope] = {}
        skipped: dict[str, str] = {}
        for name, scope in named:
            try:
                c = compile_scope(scope, schema)
            except ScopeError as e:
                skipped[name] = str(e)
                continue
            compiled.setdefault(c.region_id, c)
        scopes = [compiled[k] for k in sorted(compiled)]
        found = (scopes, skipped, _digest_of(sorted(compiled)))
        self._scope_cache = (key, found)
        return found

    # Build and swap --------------------------------------------------------------------------------------

    def _staged_path(self) -> Path:
        return self.store_path.parent / f".{self.store_path.stem}.sync-{uuid.uuid4().hex[:12]}.rl"

    def _build_and_swap(
        self,
        old: _Old,
        notes: Mapping[str, _Note],
        kept: Mapping[str, _Note],
        scopes: Sequence[CompiledScope],
        skipped_scopes: dict[str, str],
        scope_sig: str,
        reason: str,
        delta: tuple[list[str], list[str], list[str]],
        *,
        counts: tuple[int, int],
        started: float,
    ) -> SyncResult:
        assert self._cache is not None
        from .demo.generate_v2 import graph_digest

        added, changed, removed = delta
        schema = old.schema
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        before = old.digest or (self._digest_of_served() if self.store_path.exists() else "")
        staged = self._staged_path()
        seq = old.seq + 1
        hits0, misses0 = self._cache.hits, self._cache.misses
        try:
            ws = build_workspace(notes, self.rules)
            expected = graph_digest(ws.to_json(schema))
            write_store(ws, staged, schema, self._cache, store_id=old.store_id)
            self._phase("written", seq=seq)
            written = self._write_regions(staged, scopes, seq, expected, scope_sig)
            written, lost = self._converge(staged, old, schema, written)
            self._phase("staged", seq=seq)
            members = self._verify(staged, expected, written)
            self._phase("verified", seq=seq)
            self._swap(staged)
        except BaseException:
            self._discard(staged)
            raise
        self._phase("swapped", seq=seq)
        from .region_index import purge_hidden_at  # never raises: a purge never fails the swap

        purge_hidden_at(self.store_path, self.home)
        regions: dict[str, dict[str, str | None]] = {
            rid: {"before": old.regions.get(rid), "after": members.get(rid)}
            for rid in sorted(set(old.regions) | set(members))
        }
        moved = {rid for rid, d in regions.items() if d["before"] != d["after"]}
        with self._withdrawn_lock:
            withdrawn = tuple(i for i in removed if i in self._withdrawn)
        result = SyncResult(
            seq=seq,
            reason=reason,
            added=tuple(added),
            changed=tuple(changed),
            removed=tuple(removed),
            renamed=_renames(old, kept, added, removed),
            withdrawn=withdrawn,
            store_before=before,
            store_after=expected,
            regions=regions,
            regions_lost=tuple(lost),
            regions_skipped=skipped_scopes,
            grants_changed=tuple(
                {"token": g.token_id, "agent": g.agent, "region": g.region_id}
                for g in self._grants(old.store_id)
                if g.region_id in moved
            ),
            excluded=counts[0],
            skipped=counts[1],
            embedded=self._cache.misses - misses0,
            reused=self._cache.hits - hits0,
            seconds=round(time.monotonic() - started, 3),
        )
        self._old = _Old(
            old.store_id, schema, seq, expected, self.rules.digest, scope_sig, True,
            {f"{LABEL}:{rel}": n.digest for rel, n in kept.items()},
            {f"{LABEL}:{rel}": n.content for rel, n in kept.items()},
            members, 0,
        )  # fmt: skip
        self._old_key = self._served_key()
        with contextlib.suppress(OSError):
            self._write_head(old.store_id, seq, expected)
        return result

    def _digest_of_served(self) -> str:
        from .demo.generate_v2 import graph_digest

        with Store.open(self.store_path, read_only=True) as store:
            return graph_digest(dump_store(store))

    def _write_regions(
        self, staged: Path, scopes: Sequence[CompiledScope], seq: int, expected: str, scope_sig: str
    ) -> dict[str, CompiledScope]:
        """The sync marker and every region, in one writer session on the staged store. A region that
        cannot be computed (its start nodes are gone) is left out: a grant on it fails closed."""
        written: dict[str, CompiledScope] = {}
        with Store.open(staged, read_only=False) as store:
            props = {"seq": seq, "digest": expected, "rules": self.rules.digest, "scopes": scope_sig}
            store.run(f"CREATE (s:{SYNC_LABEL}) SET s = $p", {"p": props})
            for scope in scopes:
                self._write_region(store, scope, written)
        return written

    @staticmethod
    def _write_region(store: Store, scope: CompiledScope, written: dict[str, CompiledScope]) -> None:
        try:
            region.write(store, scope, region.compute(store, scope))
        except region.RegionError as e:
            log.warning("sync: region %s not written: %s", scope.region_id, e)
            return
        written[scope.region_id] = scope

    def _converge(
        self, staged: Path, old: _Old, schema: Schema, written: dict[str, CompiledScope]
    ) -> tuple[dict[str, CompiledScope], list[str]]:
        """Just before the swap, look again at the grants and at the served store: a grant issued while
        this build ran has its region written into the staged store too, so the swap does not undo it.
        Returns the regions written and the ids of regions the served store has that the new one lacks."""
        scopes = self._scopes(old.store_id, schema)[0]
        todo = [s for s in scopes if s.region_id not in written]
        if todo:
            with Store.open(staged, read_only=False) as store:
                for scope in todo:
                    self._write_region(store, scope, written)
        live: set[str] = set()
        if self.store_path.exists():
            try:
                with Store.open(self.store_path, read_only=True) as served:
                    live = {r.id for r in region.all_regions(served)}
            except StoreError:
                pass  # a writer holds it: the old store's own regions are what `old` says
        return written, sorted((set(old.regions) | live) - set(written))

    def _verify(self, staged: Path, expected: str, written: Mapping[str, CompiledScope]) -> dict[str, str]:
        """Reopen the staged store as a reader would and check it: the graph digest is the one the notes
        give, and every region it holds checks against its own members digest. Returns each region's
        members digest."""
        from .demo.generate_v2 import graph_digest

        with Store.open(staged, read_only=True) as store:
            if graph_digest(dump_store(store)) != expected:
                raise SyncError("the rebuilt store does not read back as the notes: it was not swapped in")
            members: dict[str, str] = {}
            for rid, scope in written.items():
                found, _ = region.open_region(store, scope)
                members[rid] = found.members_digest
            return members

    def _swap(self, staged: Path) -> None:
        """Make the staged file the served one in one rename, durably. Readers that have the old file
        open keep it; the next open reads the new one."""
        fd = os.open(staged, os.O_RDONLY)
        try:
            durable.sync(fd)
        finally:
            os.close(fd)
        os.replace(staged, self.store_path)
        durable.sync_folder(self.store_path.parent)

    @staticmethod
    def _discard(staged: Path) -> None:
        with contextlib.suppress(OSError):
            staged.unlink()
        for leftover in staged.parent.glob(f".{staged.name}.*"):  # the bundle folder Store.create makes
            shutil.rmtree(leftover, ignore_errors=True)

    def _write_head(self, store_id: str, seq: int, digest: str) -> None:
        body = json.dumps({"seq": seq, "digest": digest}, sort_keys=True) + "\n"
        durable.replace(head_path(self.home, store_id), body.encode(), full=False)

    # The receipt -----------------------------------------------------------------------------------------

    def _pay_receipt(self) -> None:
        """Append the SYNC receipt of the batch that was swapped in. If it cannot be written the batch
        stays owed and is written first on the next look; nothing is dropped."""
        owed = self._owed
        if owed is None or self._old is None:
            return
        self._append(self._old.store_id, owed, self._receipt_body(owed))
        self._owed = None

    def _receipt_body(self, r: SyncResult, *, recovered: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {
            "seq": r.seq,
            "reason": r.reason,
            "added": _listed(sorted(r.added)),
            "changed": _listed(sorted(r.changed)),
            "removed": _listed(sorted(r.removed)),
            "withdrawn": len(r.withdrawn),
            "renamed": [list(p) for p in r.renamed[:RECEIPT_IDS]],
            "renamed_n": len(r.renamed),
            "store_before": r.store_before,
            "store_after": r.store_after,
            "regions": r.regions,
            "regions_lost": list(r.regions_lost),
            "regions_skipped": sorted(r.regions_skipped),
            "grants_changed": list(r.grants_changed),
            "excluded": r.excluded,
            "skipped": r.skipped,
            "embedded": r.embedded,
            "rules": self.rules.digest,
        }
        if recovered:
            body["recovered"] = True
        return body

    def _append(self, store_id: str, r: SyncResult, body: dict[str, Any]) -> None:
        self.home.store_secret(store_id, create=True)  # the chain's head is signed under store secrets
        sink = audit.SharedAuditSink(self.home.audit_path)
        sink.append(
            build_entry(
                prev_hash=sink.last_hash(),
                delegation_chain=(f"human:{self.human}",),
                tool_name=TOOL,
                args=body,
                resource=resource_of(store_id),
                decision=DECISION,
                reason_code="RECOVERED" if body.get("recovered") else "SYNC",
                token_id=f"sync-{r.seq}",
                store_raw_args=True,
            )
        )

    def _recover_receipt(self) -> None:
        """A crash between the swap and the receipt leaves a store newer than the chain. Say so now."""
        if not self.store_path.exists():
            return
        try:
            old = self._inspect()
        except SyncError:
            return  # the first batch reports it
        if not old.synced or old.seq <= last_receipt_seq(self.home, old.store_id):
            return
        blank = SyncResult(
            seq=old.seq, reason="recovered", added=(), changed=(), removed=(), renamed=(), withdrawn=(),
            store_before="", store_after=old.digest, regions={}, regions_lost=(), regions_skipped={},
            grants_changed=(), excluded=0, skipped=0, embedded=0, reused=0, seconds=0.0,
        )  # fmt: skip
        self._append(old.store_id, blank, self._receipt_body(blank, recovered=True))
        with contextlib.suppress(OSError):
            self._write_head(old.store_id, old.seq, old.digest)


def _renames(
    old: _Old, kept: Mapping[str, _Note], added: Sequence[str], removed: Sequence[str]
) -> tuple[tuple[str, str], ...]:
    """Pairs (removed id, added id) whose note has the same title and text: a rename or a move."""
    gone: dict[str, list[str]] = {}
    for node_id in removed:
        gone.setdefault(old.contents[node_id], []).append(node_id)
    pairs: list[tuple[str, str]] = []
    for node_id in added:
        note = kept.get(node_id.removeprefix(f"{LABEL}:"))
        if note is not None and gone.get(note.content):
            pairs.append((gone[note.content].pop(0), node_id))
    return tuple(pairs)


def last_receipt_seq(home: Home, store_id: str) -> int:
    """The highest ``seq`` of a SYNC receipt for this store in the home's audit chain (0 if none)."""
    best = 0
    resource = resource_of(store_id)
    try:
        with home.audit_path.open(encoding="utf-8") as fh:
            for line in fh:
                if '"SYNC"' not in line:
                    continue
                rec = json.loads(line)
                if rec.get("decision") == DECISION and rec.get("resource") == resource:
                    best = max(best, int(json.loads(rec["args_digest"])["seq"]))
    except FileNotFoundError:
        return 0
    return best


# Command line ----------------------------------------------------------------------------------------------


def run(
    folder: str | Path,
    store: str | Path,
    *,
    once: bool = False,
    out: Callable[[str], None] = print,
    **options: Any,
) -> int:
    """What ``python -m edgewise.sync`` does, for a command that wants to call it: watch ``folder`` and
    keep ``store`` equal to it until interrupted, printing one line per batch; with ``once``, catch up
    and return. Returns the process exit code."""

    def line(r: SyncResult) -> None:
        out(
            f"sync {r.seq}: +{len(r.added)} ~{len(r.changed)} -{len(r.removed)} notes "
            f"({r.embedded} embedded, {r.seconds:.1f}s), {len(r.grants_changed)} grant(s) moved"
        )

    try:
        syncer = Syncer(folder, store, background=not once, on_batch=line, **options)
        with syncer:
            if once:
                if syncer.sync_now() is None:
                    out("sync: already up to date")
                return 0
            out(f"sync: watching {syncer.folder} -> {syncer.store_path} (Ctrl-C to stop)")
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                out("sync: stopping")
    except (SyncError, StoreError, SchemaError, GrantError, OSError) as e:
        out(f"sync: {e}")
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m edgewise.sync", description="Keep a notes folder live in an Edgewise store."
    )
    p.add_argument("folder", type=Path, help="the folder of markdown notes (read only)")
    p.add_argument("--store", type=Path, required=True, help="the .rl store to keep equal to the folder")
    p.add_argument(
        "--home", type=Path, default=None, help="the Edgewise home (default $EDGEWISE_HOME, or ./.edgewise)"
    )
    p.add_argument(
        "--schema", type=Path, default=None, help="the schema, for a store that does not exist yet"
    )
    p.add_argument(
        "--exclude", action="append", default=[], metavar="FOLDER", help="a folder to keep out; repeatable"
    )
    p.add_argument(
        "--scope",
        action="append",
        default=[],
        type=Path,
        metavar="FILE",
        help="a scope file whose region the store must hold; repeatable",
    )
    p.add_argument(
        "--debounce",
        type=float,
        default=DEFAULT_DEBOUNCE,
        help="seconds of quiet before a rebuild (default 2)",
    )
    p.add_argument(
        "--poll", type=float, default=DEFAULT_POLL, help="seconds between looks at the folder (default 0.5)"
    )
    p.add_argument("--once", action="store_true", help="catch up once and exit")
    p.add_argument(
        "--adopt", action="store_true", help="replace a store that was not made from a notes folder"
    )
    a = p.parse_args(argv)
    try:
        schema = Schema.load(a.schema) if a.schema else None
    except (SchemaError, OSError) as e:
        print(f"sync: {e}")
        return 1
    return run(
        a.folder,
        a.store,
        once=a.once,
        home=a.home,
        schema=schema,
        exclude=a.exclude,
        scopes=a.scope,
        debounce=a.debounce,
        poll_interval=a.poll,
        adopt=a.adopt,
    )


if __name__ == "__main__":
    sys.exit(main())
