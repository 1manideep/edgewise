"""One grant's region as a plain folder of markdown notes, the way a team keeps notes in Obsidian.

Every item in the region becomes one note: a readable file name, the item's properties as front matter,
its title as the heading, a one-line summary, its text, and its links as ``[[wiki links]]`` to the other
notes' names. Nothing outside the region is in the folder: no note, no link, no title, no summary word.
A link to an item outside the region is left out exactly as the walker leaves it out.

The folder is the opponent of bench arm N (a notes agent with list, grep and read tools) and the left
side of the side-by-side demo. It is built from the store, under the same scope file and the same stored
region that arm E walks, and it is deterministic: the same store and region give a byte-identical
folder. ``content_sha256`` is its fingerprint, which the bench manifest freezes.

Layout, beside the committed mirror (``data/demo-v2-graph/``), whose page format it follows::

    QRY/QRY Exports and reports.md                 the project
    QRY/tickets/QRY-1 Report template drops ....md
    QRY/decisions/D-07 Exports run as ....md
    QRY/docs/Report template runbook.md
    QRY/commits/22f052be84 Simplify report ....md
    people/Tomas Ashgrove-Lee.md

Unlike the mirror, the front matter holds only the short properties (the text is the note's body, said
once), and a link line names its note, never a path or a private mark.

Lifecycle marks. Given the region's resolved ``LifeView`` (``life=``), each note also carries what the view
says about its item, as the front matter a person keeps in Obsidian: ``status: "outdated"``,
``replaced_by: "[[Newer note]]"`` with ``replaced:``, ``aliases``, ``tags``, ``badge``, ``pinned``,
``same_as`` and ``conflicts_with`` (spec section 5), so the folder an agent reads says the same things
Edgewise's brief does and a stale note is as plain to the one as to the other. The marks come from the view
alone: members only, links only to other notes of the folder. A key the item already has as a property is
not written twice. With no view, or one that says nothing, the folder is the folder it always was, byte
for byte, and so is its fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .demo.generate_v2 import _cap, _natural, _title
from .graphio import dump_store
from .region import ensure as ensure_region
from .region import open_region
from .scope import CompiledScope, Scope, compile_scope
from .store import Store

if TYPE_CHECKING:
    from .lifecycle.view import LifeView

NOTES_FORMAT = "edgewise-notes/1"
NOTES_DIR = "notes"  # inside a cache entry: the notes themselves, and nothing else
RECORD = "notes.json"  # beside it: what was built, from what, and the fingerprint
FOLDERS = {"Ticket": "tickets", "Decision": "decisions", "Doc": "docs", "Commit": "commits"}
STEM_CHARS = 120  # a file name stays well under every file system's limit
_UNSAFE = re.compile(r'[\\:*?"<>|#^\[\]]')  # breaks a file name or an Obsidian link
_SPACES = re.compile(r"\s+")
_LINK = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")


class NotesError(RuntimeError):
    """The folder cannot be built, or a folder on disk is not the one that was built."""


# The items ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RegionItems:
    """What a scope's stored region holds: each member's visible properties, and the links between
    members that the scope lets a walker see, each with the directions it is seen from."""

    region: str
    members_digest: str
    graph_digest: str
    items: Mapping[str, tuple[str, dict[str, Any]]]  # id -> (label, visible properties)
    links: tuple[tuple[str, str, str], ...]  # (type, from, to), both ends members
    out_ok: frozenset[str]  # link types a note lists from their start
    in_ok: frozenset[str]  # link types a note lists at their end


def read_region(store_path: Path, scope: CompiledScope) -> RegionItems:
    """The region of ``scope`` in the store, written first if the store does not have it (exactly as
    issuing a grant does), then read and checked as the walker reads it (``open_region``)."""
    from .demo.generate_v2 import graph_digest

    ensure_region(store_path, scope)
    with Store.open(store_path, read_only=True) as store:
        found, members = open_region(store, scope)
        data = dump_store(store)
    items: dict[str, tuple[str, dict[str, Any]]] = {}
    for label, rows in data["nodes"].items():
        if label not in scope.labels:
            continue
        key = scope.schema.label(label).key
        visible = scope.visible_props(label)
        for row in rows:
            node = f"{label}:{row[key]}"
            if node in members:
                items[node] = (label, {p: row[p] for p in visible if p in row})
    missing = members - items.keys()
    if missing:
        raise NotesError(f"the region {found.id} names {len(missing)} item(s) the store does not hold")
    allowed = {rel for rel, _ in scope.edges}
    links = tuple(
        sorted(
            (rel, a, b)
            for rel, pairs in data["edges"].items()
            if rel in allowed
            for a, b in pairs
            if a in items and b in items
        )
    )
    return RegionItems(
        region=found.id,
        members_digest=found.members_digest,
        graph_digest=graph_digest(data),
        items=items,
        links=links,
        out_ok=frozenset(rel for rel, d in scope.edges if d == "out"),
        in_ok=frozenset(rel for rel, d in scope.edges if d == "in"),
    )


# The notes ----------------------------------------------------------------------------------------------


def _safe(text: str) -> str:
    """A title as a file name and link target: no character a file system or an Obsidian link breaks
    on, one space between words, no trailing dot, at most ``STEM_CHARS`` characters."""
    text = _SPACES.sub(" ", _UNSAFE.sub("", text.replace("/", "-"))).strip()
    if len(text) > STEM_CHARS:
        cut = text[:STEM_CHARS]
        text = cut[: cut.rfind(" ")] if " " in cut else cut
    return text.rstrip(". ") or "untitled"


def _base_stem(label: str, key: str, props: Mapping[str, Any], schema: Any) -> str:
    if label == "Person":
        return _safe(str(props.get("name") or key))
    if label == "Doc":
        return _safe(str(props.get("title") or key.rsplit("/", 1)[-1].removesuffix(".md")))
    return _safe(_title(schema, label, dict(props)) or key)


def _stems(
    items: Mapping[str, tuple[str, dict[str, Any]]], schema: Any, home: Mapping[str, str]
) -> dict[str, str]:
    """Each item's note name, unique in the whole folder (ignoring case) so a ``[[name]]`` link finds
    one note. When items would share a name (two docs with one title in two projects), each of them
    adds its project's key; if that is not enough, its own key instead. Every item of a clash is
    renamed, so no name depends on which item came first."""
    base = {
        node: _base_stem(label, node.split(":", 1)[1], props, schema)
        for node, (label, props) in items.items()
    }

    def clashes(stems: Mapping[str, str]) -> set[str]:
        groups: dict[str, list[str]] = defaultdict(list)
        for node, stem in stems.items():
            groups[stem.casefold()].append(node)
        return {node for nodes in groups.values() if len(nodes) > 1 for node in nodes}

    stems = dict(base)
    for node in clashes(stems):
        if node in home:
            stems[node] = _safe(f"{base[node]} ({home[node]})")
    for node in clashes(stems):
        key = node.split(":", 1)[1].removeprefix("docs/").removesuffix(".md")
        stems[node] = _safe(f"{base[node]} ({key})")
    if clashes(stems):
        raise NotesError("two items map to the same note name")
    return stems


def _homes(
    items: Mapping[str, tuple[str, dict[str, Any]]], links: Iterable[tuple[str, str, str]]
) -> dict[str, str]:
    """The project each item is filed under, from links inside the region only: a ticket's or doc's
    project, the project of the ticket a decision was made in, of the tickets a commit fixes."""
    home = {node: node.split(":", 1)[1] for node, (label, _) in items.items() if label == "Project"}
    by_type: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel, a, b in links:
        by_type[rel].append((a, b))
    for a, b in by_type["IN_PROJECT"]:
        home.setdefault(a, b.split(":", 1)[1])
    for a, b in sorted(by_type["DECIDED_IN"]):
        if b in home:
            home.setdefault(a, home[b])
    for a, b in sorted(by_type["FIXES"]):
        if b in home:
            home.setdefault(a, home[b])
    return home


def note_paths(region: RegionItems, schema: Any) -> tuple[dict[str, str], dict[str, str]]:
    """Each item's note name and its path in the folder (posix, relative to the folder)."""
    home = _homes(region.items, region.links)
    stems = _stems(region.items, schema, home)
    paths = {}
    for node, (label, _) in region.items.items():
        key = node.split(":", 1)[1]
        if label == "Project":
            folder = key
        elif label == "Person":
            folder = "people"
        else:
            folder = f"{home.get(node, 'unfiled')}/{FOLDERS.get(label, label.lower() + 's')}"
        paths[node] = f"{folder}/{stems[node]}.md"
    return stems, paths


def render_notes(region: RegionItems, schema: Any, life: LifeView | None = None) -> dict[str, str]:
    """Every note's text by its path. Pure: the same region (and view) gives the same bytes. ``life`` is
    the region's resolved lifecycle view; its marks go into each note's front matter."""
    stems, paths = note_paths(region, schema)
    marks = life_marks(life, stems) if life is not None else {}
    items = region.items
    out_links: dict[str, list[tuple[str, str]]] = defaultdict(list)
    in_links: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel, a, b in region.links:
        out_links[a].append((rel, b))
        in_links[b].append((rel, a))
    home = _homes(items, region.links)

    def key_of(node: str) -> str:
        return node.split(":", 1)[1]

    def one(rel: str, node: str) -> list[str]:
        return sorted((key_of(b) for r, b in out_links[node] if r == rel), key=_sort_key)

    def back(rel: str, node: str) -> list[str]:
        return sorted((key_of(a) for r, a in in_links[node] if r == rel), key=_sort_key)

    def where(node: str) -> str:
        pk = home.get(node)
        if pk is None:
            return ""
        project = items.get(f"Project:{pk}")
        name = project[1].get("name") if project else None
        return f" in {name} ({pk})" if name else f" in {pk}"

    def link(rel: str, arrow: str, other: str) -> str:
        key = key_of(other)
        stem = stems[other]
        named = "" if stem.startswith(key) else f" ({key})"
        return f"- {rel} {arrow} [[{stem}]]{named}"

    def summary(node: str, label: str, row: Mapping[str, Any]) -> str:
        if label == "Ticket":
            who, by = one("ASSIGNED_TO", node), one("REPORTED_BY", node)
            parts = [f"Ticket{where(node)}."]
            state = [f"Status: {row['status']}." if row.get("status") else ""]
            state.append(f"Priority: {row['priority']}." if row.get("priority") else "")
            parts += [s for s in state if s]
            parts.append(f"Assigned to {', '.join(who)}." if who else "Not assigned.")
            if by:
                parts.append(f"Reported by {', '.join(by)}.")
            dates = [f"created {row['created'][:10]}" if row.get("created") else ""]
            dates.append(f"updated {row['updated'][:10]}" if row.get("updated") else "")
            dated = ", ".join(d for d in dates if d)
            if dated:
                parts.append(_cap(dated) + ".")
            return " ".join(parts)
        if label == "Decision":
            made_in, made_by = one("DECIDED_IN", node), one("DECIDED_BY", node)
            head = f"Decision{where(node)}"
            if made_in:
                head += f", made in {', '.join(made_in)}"
            if made_by:
                head += f" by {', '.join(made_by)}"
            if row.get("decided_at"):
                head += f" on {row['decided_at'][:10]}"
            newer, older = back("SUPERSEDES", node), one("SUPERSEDES", node)
            parts = [head + "."]
            if older:
                parts.append(f"Replaces {', '.join(older)}.")
            parts.append(f"Superseded by {', '.join(newer)}." if newer else "Current: nothing supersedes it.")
            return " ".join(parts)
        if label == "Doc":
            authors = one("AUTHORED_BY", node)
            return f"Doc{where(node)}" + (f", written by {', '.join(authors)}." if authors else ".")
        if label == "Commit":
            authors, reviewed, fixes = one("AUTHORED_BY", node), one("REVIEWED_BY", node), one("FIXES", node)
            head = f"Commit{where(node)}"
            if authors:
                head += f" by {', '.join(authors)}"
            if row.get("at"):
                head += f" on {row['at'][:10]}"
            head += f", reviewed by {', '.join(reviewed)}." if reviewed else ", not reviewed."
            return head + (f" Fixes {', '.join(fixes)}." if fixes else "")
        if label == "Person":
            member = one("MEMBER_OF", node)
            role = _cap(str(row["role"])) + "." if row.get("role") else ""
            return " ".join(x for x in (role, f"Member of {', '.join(member)}." if member else "") if x)
        return ""

    notes: dict[str, str] = {}
    for node in sorted(items, key=_sort_node):
        label, row = items[node]
        spec = schema.label(label)
        text_props = [p for p in spec.properties if spec.properties[p] == "text"]
        lines = ["---", f"_id: {json.dumps(node)}", f"_label: {json.dumps(label)}"]
        lines += [
            f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(row.items()) if k not in text_props
        ]
        lines += [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in marks.get(node, ()) if k not in row]
        heading = _heading(schema, label, node, row)
        lines += ["---", "", f"# {heading}", ""]
        said = summary(node, label, row)
        if said:
            lines += [said, ""]
        for p in text_props:
            value = row.get(p)
            if value and str(value) not in heading:
                lines += [str(value), ""]
        links = [link(r, "->", b) for r, b in sorted(out_links[node], key=_sort_link) if r in region.out_ok]
        links += [link(r, "<-", a) for r, a in sorted(in_links[node], key=_sort_link) if r in region.in_ok]
        if links:
            lines += ["## Links", "", *links, ""]
        notes[paths[node]] = "\n".join(lines).rstrip("\n") + "\n"
    return notes


def life_marks(life: LifeView | None, stems: Mapping[str, str]) -> dict[str, list[tuple[str, Any]]]:
    """The front matter keys and values a view gives each note, by item id, in the order a note lists them:
    status, replaced_by and replaced, aliases, same_as, tags, badge, pinned, conflicts_with. A view that
    says nothing gives none. Links name notes by ``[[stem]]``; one to an item with no note here is
    left out."""
    if life is None or life.is_empty:
        return {}
    out: dict[str, dict[str, Any]] = defaultdict(dict)

    def link(node: str) -> str | None:
        return f"[[{stems[node]}]]" if node in stems else None

    for node in life.outdated:
        if node in stems:
            out[node]["status"] = "outdated"
    for node, redirect in life.succ.items():
        target = link(redirect.to)
        if node in stems and target is not None:
            out[node]["replaced_by"] = target
            if redirect.on:
                out[node]["replaced"] = redirect.on
    for alias, nodes in life.aliases.items():
        for node in nodes:
            if node in stems:
                out[node].setdefault("aliases", []).append(alias)
    for node, canonical in life.same_as.items():
        target = link(canonical)
        if node in stems and target is not None:
            out[node]["same_as"] = target
    for node, tags in life.tags.items():
        if node in stems:
            out[node]["tags"] = sorted(tags)
    for node, tier in life.tier.items():
        if node in stems:
            out[node].setdefault("badge", []).append(tier)
    for node in life.decision:
        if node in stems:
            out[node].setdefault("badge", []).append("decision")
    for topic, node in life.pins.items():
        if node in stems:
            out[node].setdefault("pinned", []).append(topic)
    for a, b in life.conflicts:
        for here, there in ((a, b), (b, a)):
            target = link(there)
            if here in stems and target is not None:
                out[here].setdefault("conflicts_with", []).append(target)
    order = (
        "status",
        "replaced_by",
        "replaced",
        "aliases",
        "same_as",
        "tags",
        "badge",
        "pinned",
        "conflicts_with",
    )
    result: dict[str, list[tuple[str, Any]]] = {}
    for node, keys in out.items():
        row: list[tuple[str, Any]] = []
        for key in order:
            if key not in keys:
                continue
            value = keys[key]
            if isinstance(value, list):
                value = sorted(set(value))
                if key in ("pinned",) and len(value) == 1:
                    value = value[0]
            row.append((key, value))
        result[node] = row
    return result


def _heading(schema: Any, label: str, node: str, row: Mapping[str, Any]) -> str:
    """The note's title: the mirror's title line (key and title), except a person reads "Name (handle)"
    and a doc its own title (its path is in the front matter)."""
    key = node.split(":", 1)[1]
    if label == "Person" and row.get("name"):
        return f"{row['name']} ({key})"
    if label == "Doc" and row.get("title"):
        return str(row["title"])
    return _title(schema, label, dict(row)) or key


def _sort_key(key: str) -> tuple[str, int, str]:
    return _natural(f"x:{key}")


def _sort_node(node: str) -> tuple[str, tuple[str, int, str]]:
    return node.split(":", 1)[0], _natural(node)


def _sort_link(pair: tuple[str, str]) -> tuple[str, str, tuple[str, int, str]]:
    rel, other = pair
    return rel, other.split(":", 1)[0], _natural(other)


def links_in(text: str) -> list[str]:
    """The note names a text links to, in order (``[[name]]`` and ``[[name|alias]]``)."""
    return [m.group(1).strip() for m in _LINK.finditer(text)]


# On disk ------------------------------------------------------------------------------------------------


def write_notes(notes: Mapping[str, str], folder: Path) -> None:
    """Write the notes under ``folder``, which must not exist yet."""
    folder.mkdir(parents=True)
    for rel, text in sorted(notes.items()):
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


def content_sha256(folder: Path) -> tuple[str, int, int]:
    """The folder's fingerprint: SHA-256 over every file's path and the SHA-256 of its bytes, in path
    order, one ``<path>\\0<sha256>\\n`` line each. Returns it with the number of files and bytes.

    Anything but plain files and folders (a symbolic link, a device) refuses: the folder is not one
    this module wrote."""
    lines = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        for name in sorted(dirnames):
            if Path(dirpath, name).is_symlink():
                raise NotesError(f"{Path(dirpath, name)} is a symbolic link; the notes folder holds none")
        for name in filenames:
            path = Path(dirpath, name)
            if path.is_symlink() or not path.is_file():
                raise NotesError(f"{path} is not a plain file; the notes folder holds only notes")
            data = path.read_bytes()
            total += len(data)
            rel = path.relative_to(folder).as_posix()
            lines.append(f"{rel}\0{hashlib.sha256(data).hexdigest()}\n")
    lines.sort()
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest(), len(lines), total


@dataclass(frozen=True)
class NotesFolder:
    """A built folder of notes, checked against its fingerprint when opened."""

    root: Path  # the notes, and nothing else
    sha256: str
    files: int
    bytes: int
    region: str
    members: int
    index: Mapping[str, str]  # note path -> item id
    names: Mapping[str, str]  # note name -> item id
    life: str = ""  # the digest of the lifecycle view whose marks the notes carry; empty for none

    def record(self) -> dict[str, Any]:
        """What a bench manifest freezes; with no lifecycle marks, exactly what it always recorded."""
        out = {
            "format": NOTES_FORMAT,
            "region": self.region,
            "members": self.members,
            "files": self.files,
            "bytes": self.bytes,
            "sha256": self.sha256,
        }
        if self.life:
            out["life"] = self.life
        return out


def export_notes(
    store_path: Path, scope_path: Path, out: Path, *, life: LifeView | None = None
) -> NotesFolder:
    """Write the notes of ``scope_path``'s region to ``out`` (which must not exist). ``life`` is the region's
    resolved lifecycle view, whose marks each note carries in its front matter."""
    scope = compiled_scope(store_path, scope_path)
    region = read_region(store_path, scope)
    notes = render_notes(region, scope.schema, life)
    if out.exists():
        raise NotesError(f"{out} exists; pick a new folder")
    write_notes(notes, out)
    return _folder(out, region, scope.schema, life)


def compiled_scope(store_path: Path, scope_path: Path) -> CompiledScope:
    """A scope file compiled against the store's own schema."""
    with Store.open(store_path, read_only=True) as store:
        return compile_scope(Scope.load(scope_path), store.schema)


def _life_digest(life: LifeView | None) -> str:
    """The digest that names a view's marks, or empty for no view or one that says nothing."""
    return "" if life is None or life.is_empty else life.life_digest


def _folder(root: Path, region: RegionItems, schema: Any, life: LifeView | None = None) -> NotesFolder:
    stems, paths = note_paths(region, schema)
    sha, files, size = content_sha256(root)
    return NotesFolder(
        root=root,
        sha256=sha,
        files=files,
        bytes=size,
        region=region.region,
        members=len(region.items),
        index={p: node for node, p in paths.items()},
        names={s: node for node, s in stems.items()},
        life=_life_digest(life),
    )


def _source_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


@cache
def _region_for(
    store: str, size: int, mtime_ns: int, scope_path: str, scope_text: str
) -> tuple[RegionItems, Any]:
    scope = compiled_scope(Path(store), Path(scope_path))
    return read_region(Path(store), scope), scope.schema


def store_region(store_path: Path, scope_path: Path) -> None:
    """Write the scope's region into the store if it is not there yet, exactly as issuing a grant does."""
    ensure_region(store_path, compiled_scope(store_path, scope_path))


def ensure_notes(
    store_path: Path, scope_path: Path, cache_root: Path, *, life: LifeView | None = None
) -> NotesFolder:
    """The notes of ``scope_path``'s region, built once into ``cache_root`` and checked on every open.

    A cache entry is named by what shapes the notes: this format, this module's source, the store's
    graph digest, and the region's id and member digest (and the lifecycle view's digest, when its marks are
    in the notes). It holds ``notes/`` (only the notes) and
    ``notes.json`` (the record and the fingerprint). An entry whose files no longer give its recorded
    fingerprint refuses to open: it was changed after it was built."""
    stat = store_path.stat()
    region, schema = _region_for(
        str(store_path.resolve()),
        stat.st_size,
        stat.st_mtime_ns,
        str(scope_path),
        scope_path.read_text("utf-8"),
    )
    parts = [NOTES_FORMAT, _source_sha256(), region.graph_digest, region.region, region.members_digest]
    if _life_digest(life):
        parts.append(_life_digest(life))
    key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:20]
    entry = cache_root / key
    if not (entry / RECORD).is_file():
        cache_root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=cache_root, prefix=f".{key}."))
        try:
            write_notes(render_notes(region, schema, life), tmp / NOTES_DIR)
            built = _folder(tmp / NOTES_DIR, region, schema, life)
            (tmp / RECORD).write_text(json.dumps(built.record(), indent=2) + "\n", encoding="utf-8")
            try:
                os.rename(tmp, entry)
            except OSError:  # another process built it first: the same bytes, kept as they are
                if not (entry / RECORD).is_file():
                    raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    recorded = json.loads((entry / RECORD).read_text(encoding="utf-8"))
    folder = _folder(entry / NOTES_DIR, region, schema, life)
    if folder.record() != recorded:
        raise NotesError(
            f"the notes in {entry} are not the notes that were built there (fingerprint "
            f"{folder.sha256[:12]}, recorded {str(recorded.get('sha256'))[:12]}); "
            "delete the folder to rebuild it"
        )
    return folder
