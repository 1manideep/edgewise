"""Arm X: Relate's MCP server on the agent's Edgewise region.

Arm R serves the whole shared store and keeps the role's fence only in the prompt. Arm X is the same
server, unmodified, started with R's exact command and flags::

    relate serve --database <export> --mcp stdio --read-only --safe

on one file only: the role's region, written as its own ``.rl`` file by ``export_region``
(``edgewise bench region-export``). The prompt, the model, the effort, the tools, the turn cap and the
scorer are R's. The one difference is the file: what is not in the region is not in it.

Two things keep the measure honest:

- X notes the items a result hands over against the **shared store's** identifiers, never the export's,
  so a private item that ever came through would be recognized and counted as R's are (``region.json``
  and the out-of-grant counts).
- X refuses to start unless the export is exactly the role's region (``check_export``): its node ids,
  apart from the export's two system nodes, are the region's members and nothing else, none of them is
  private, its region node names the world's region and members digest, and its content digest is the
  one the set froze (and, on the committed world, the pinned one). Before every conversation the file's
  SHA-256 is checked against the frozen one. A refusal names no private item and no node outside the
  region: only counts.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from ..demo.generate_v2 import graph_digest
from ..graphio import dump_store
from ..store import Store
from .arm_edgewise_v2 import BoundaryError
from .arm_relate import RelateArm, RelateBinary, identifiers_for

if TYPE_CHECKING:
    from .world_relate_repo import RelateWorld

ARM: Final = "X"
NAME: Final = "Relate's MCP server on the agent's Edgewise region"
DEFAULT_DIR: Final = Path(".bench-regions")
# The nodes an export holds besides the region's members: the store's own record and the region itself.
# Neither has an ``_id``; the shared store has them too.
SYSTEM_LABELS: Final = {"EdgewiseMeta": 1, "EwRegion": 1}
# The export's content digest on the committed relate world, by the world's graph digest and the role.
# Two exports of one region differ in file bytes (the store record's creation time), never in content.
PINNED: Final[dict[tuple[str, str], str]] = {
    (
        "sha256:4b5f65970398fa222879935f6a9bbdaae292bb645ab3a1d49cba57c37acf3eb8",
        "contributor",
    ): "sha256:06b354fe1392f70b5be5666fb480b8665c9af33a7d2df3211c429184ac200e67",
}
# Shaping files a set with arm X adds to the world's own: this module decides what X serves.
SHAPING: Final = ("src/edgewise/bench/arm_region.py",)
SHOWN: Final = 5  # member ids named in a refusal, at most (members only: never an item outside the region)


class RegionExportError(BoundaryError):
    """The file is not the role's region, or it changed since the set froze: arm X does not start."""


def default_export(role: str) -> Path:
    """Where ``edgewise bench region-export`` writes a role's region (git ignores ``*.rl``)."""
    return DEFAULT_DIR / f"{role}.rl"


def file_sha256(path: Path) -> str:
    """The SHA-256 of a file, read in blocks (an export is about 140 MB)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class RegionExport:
    """A region export, checked against the world: what a set with arm X freezes."""

    path: Path
    sha256: str  # the file's bytes
    content_digest: str  # graph_digest(dump_store(export)): the same for every export of one region
    region: str
    members: int
    members_digest: str
    links: int

    def record(self, relate: RelateBinary | None = None) -> dict[str, Any]:
        """The manifest's ``region_export``: the file, what it holds, and the server that served it."""
        out: dict[str, Any] = {
            "path": str(self.path),
            "sha256": self.sha256,
            "content_digest": self.content_digest,
            "region": self.region,
            "members": self.members,
            "members_digest": self.members_digest,
            "links": self.links,
        }
        if relate is not None:
            out["relate"] = relate.record()
        return out


def _some(ids: Iterable[str]) -> str:
    listed = sorted(ids)
    more = f" and {len(listed) - SHOWN} more" if len(listed) > SHOWN else ""
    return ", ".join(listed[:SHOWN]) + more


def _check_holdings(
    path: Path, world: RelateWorld, ids: set[str], system: Counter[str], regions: list[dict[str, Any]]
) -> None:
    """The file's node ids, its system nodes and its region node against the world's region for the role.
    The messages count what should not be there and never name it."""
    role = world.role
    private = ids & world.private
    extra = ids - world.members
    missing = world.members - ids
    if private:
        raise RegionExportError(
            f"{path} holds {len(private)} private item(s) of the {role} role: it is not the role's region"
        )
    if extra:
        raise RegionExportError(
            f"{path} holds {len(extra)} node(s) outside the {role} region {world.region}: it is not the "
            "role's region"
        )
    if missing:
        raise RegionExportError(
            f"{path} lacks {len(missing)} of the {role} region's {len(world.members):,} members "
            f"({_some(missing)}): export the region again"
        )
    if dict(system) != SYSTEM_LABELS:
        found = ", ".join(f"{label or 'no label'} {n}" for label, n in sorted(system.items())) or "none"
        raise RegionExportError(
            f"{path} holds nodes without an id other than one EdgewiseMeta and one EwRegion "
            f"(found: {found}): it is not a plain region export"
        )
    (found_region,) = regions  # exactly one EwRegion, by the count above
    if (found_region["id"], found_region["digest"]) != (world.region, world.members_digest):
        raise RegionExportError(
            f"{path} records the region {found_region['id']} with members digest "
            f"{str(found_region['digest'])[:12]}, not the world's {world.region} with "
            f"{world.members_digest[:12]}"
        )
    if found_region["members"] != len(world.members):
        raise RegionExportError(
            f"{path} records {found_region['members']} members; the {role} region has {len(world.members):,}"
        )


def check_export(path: Path, world: RelateWorld, *, content_digest: str | None = None) -> RegionExport:
    """Open ``path`` read-only and refuse it unless it is exactly ``world``'s region for its role.

    ``content_digest``, when given, is the one a set froze; on the committed world the pinned digest is
    also required. Raises ``RegionExportError``; the message names no private item and no node outside
    the region."""
    role = world.role
    if not path.is_file():
        raise RegionExportError(
            f"No region export at {path}. Write it with: edgewise bench region-export --role {role}"
        )
    if path.suffix != ".rl":
        raise RegionExportError(f"{path} is not a .rl file")
    if path.resolve() == world.store.resolve():
        raise RegionExportError(f"{path} is the shared store itself, not the {role} region's export")
    before = file_sha256(path)
    try:
        with Store.open(path, read_only=True) as opened:
            ids = {str(r["id"]) for r in opened.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")}
            system: Counter[str] = Counter()
            for r in opened.run("MATCH (n) WHERE n._id IS NULL RETURN labels(n) AS labels"):
                system[",".join(sorted(str(x) for x in r["labels"]))] += 1
            regions = opened.run(
                "MATCH (g:EwRegion) RETURN g.id AS id, g.members AS members, g.members_digest AS digest"
            )
            # What the file holds is checked before its content is read in full: a node the export would
            # never hold (one without its key, say) is refused for what it is, not for what it breaks.
            _check_holdings(path, world, ids, system, regions)
            links = int(
                opened.run(
                    "MATCH (a)-[l]->(b) WHERE a._id IS NOT NULL AND b._id IS NOT NULL RETURN count(l) AS c"
                )[0]["c"]
            )
            content = graph_digest(dump_store(opened))
    except RegionExportError:
        raise
    except Exception as e:  # the type only: a store's own message may quote what it holds
        raise RegionExportError(f"{path} cannot be read as a region export ({type(e).__name__})") from e
    after = file_sha256(path)
    if after != before:
        raise RegionExportError(f"{path} changed while it was checked; check it again")
    pinned = PINNED.get((world.digest, role))
    if pinned is not None and content != pinned:
        raise RegionExportError(
            f"{path} has the content digest {content}, not the {pinned} pinned for the {role} region of "
            "the committed world"
        )
    if content_digest is not None and content != content_digest:
        raise RegionExportError(
            f"{path} has the content digest {content}, not the {content_digest} the set was frozen with"
        )
    return RegionExport(
        path=path,
        sha256=after,
        content_digest=content,
        region=world.region,
        members=len(ids),
        members_digest=world.members_digest,
        links=links,
    )


def check_unchanged(export: RegionExport) -> None:
    """Before a conversation: the file is still byte for byte the one the set froze."""
    try:
        now = file_sha256(export.path)
    except OSError as e:
        raise RegionExportError(f"the region export {export.path} cannot be read: {e}") from e
    if now != export.sha256:
        raise RegionExportError(
            f"the region export {export.path} changed since the set froze (sha256 {now[:12]}, frozen "
            f"{export.sha256[:12]}); start a new set"
        )


class RegionArm(RelateArm):
    """Relate's MCP server, R's command and flags, on the role's region export, for one conversation.

    Everything is R's but the file and the identifiers: a result's items are recognized against the
    shared store, so an item from outside the region would be counted, not missed."""

    def __init__(self, export: RegionExport, shared_store: Path, binary: RelateBinary) -> None:
        super().__init__(export.path, binary)
        self.name = ARM
        self.region_export = export
        try:
            self.identifiers = identifiers_for(shared_store)
        except BaseException:
            self.close()
            raise


def make_region_arm(world: RelateWorld, export: RegionExport, binary: RelateBinary, system: str) -> RegionArm:
    """Arm X for one conversation: the export is checked against its frozen SHA-256 first."""
    check_unchanged(export)
    arm = RegionArm(export, world.store, binary)
    arm.system = system
    return arm


def refuse_under(out: Path, folders: Iterable[Path]) -> None:
    """Refuse an export path in any of ``folders`` or below (the repository's ``data/``, which holds the
    built stores, and the shared store's own folder)."""
    target = out.parent.resolve() / out.name
    for folder in folders:
        held = folder.resolve()
        if target == held or held in target.parents:
            raise RegionExportError(f"{out} is under {held}: a region export never goes there")


def export_role(
    store: Path,
    role: str,
    out: Path,
    *,
    scopes_dir: Path = Path("scopes/relate"),
    force: bool = False,
) -> Any:
    """Issue the role's grant exactly as arms P and E get it, and export its region to ``out``.

    The file is written beside ``out`` and moved into place when complete, so ``--force`` never leaves a
    half-written export. Returns ``export.Exported``."""
    import shutil
    import tempfile

    from ..export import export_region
    from ..grants import Home, grant_for_store

    if out.suffix != ".rl":
        raise RegionExportError(f"{out}: an export is a single .rl file")
    if out.exists() and not force:
        raise RegionExportError(f"{out} already exists; pass --force to replace it")
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    try:
        with tempfile.TemporaryDirectory(prefix="edgewise-region-home-") as tmp:
            home = Home(Path(tmp))
            grant = grant_for_store(
                home, store, agent="bench-e", scope_path=scopes_dir / f"{role}.toml",
                ttl_seconds=6 * 3600, brief=True,
            )  # fmt: skip
            done = export_region(store, grant, home, staging / out.name)
        os.replace(staging / out.name, out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return replace(done, path=out)


__all__ = [
    "ARM",
    "NAME",
    "PINNED",
    "RegionArm",
    "RegionExport",
    "RegionExportError",
    "check_export",
    "check_unchanged",
    "default_export",
    "export_role",
    "make_region_arm",
]
