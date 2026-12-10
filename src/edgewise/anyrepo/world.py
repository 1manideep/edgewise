"""The world folder for one repository, the roles, and what a role's fence keeps out.

worlds/OWNER/NAME/
    raw/repo/        the clone (git-ignored, like the whole folder)
    raw/github/      the API pages and state.json (every call made, never a token)
    raw/pin.json     the pinned commit
    snapshot.json    the pseudonymous snapshot the offline build reads
    store.rl         the store, with each role's region
    scopes/          one scope file per role: ROLE.toml, its id the role's name
    manifest.json    the source, the counts, the digests and each role's region
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .. import region
from ..relate_world.build import careless
from ..scope import Scope, compile_scope
from ..store import Store

WORLDS_DIR = Path("worlds")
ROLES = ("maintainer", "contributor", "docs")
_REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class WorldError(ValueError):
    """The repository name or the world folder is not usable."""


def check_repo(repo: str) -> str:
    """``repo`` if it is an ``owner/name`` GitHub repository name, else WorldError."""
    if (
        not _REPO_NAME.fullmatch(repo)
        or repo.split("/")[1] in {".", ".."}
        or repo.split("/")[0] in {".", ".."}
    ):
        raise WorldError(f"{repo!r} is not an owner/name repository")
    return repo


@dataclass(frozen=True)
class WorldDir:
    """The paths of one repository's world folder."""

    root: Path

    @classmethod
    def for_repo(cls, repo: str, base: Path = WORLDS_DIR) -> WorldDir:
        owner, name = check_repo(repo).split("/")
        return cls(base / owner / name)

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def clone(self) -> Path:
        return self.raw / "repo"

    @property
    def snapshot(self) -> Path:
        return self.root / "snapshot.json"

    @property
    def store(self) -> Path:
        return self.root / "store.rl"

    @property
    def scopes(self) -> Path:
        return self.root / "scopes"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    def scope_file(self, role: str) -> Path:
        return self.scopes / f"{role}.toml"


def kept_out(store: Store, scope: Scope) -> frozenset[str]:
    """What the scope's fence keeps out: the nodes the same rule without its exclude reaches and the
    stored region does not hold. Empty for a rule with no exclude."""
    if scope.region is None or scope.region.exclude is None:
        return frozenset()
    fenced = region.members(store, compile_scope(scope, store.schema).region_id)
    loose = region.compute(store, compile_scope(careless(scope), store.schema))
    return frozenset(loose) - frozenset(fenced)
