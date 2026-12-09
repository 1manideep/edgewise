"""The runner's own copies of the demo store, made once per store version.

The public demo store (``/var/lib/edgewise/stores/demo.rl``) belongs to the main service and is
read-only here. The runner copies it, checks each copy byte for byte, and keeps two:

  open.rl    the store exactly as published, for Relate's server: the whole store
  scoped.rl  the same store with the crew region written into it, for Edgewise

The crew region is written by the engine from the crew scope (``scope-crew.toml``, the bench's own
``bench/v2/scope-crew.toml`` byte for byte), then held against the bench's crew set
(``bench.arm_edgewise_v2.check_boundary``): a region with any Leadership item in it, or any item that is
not in world v2, stops the runner from going live. Both copies are then made read-only.

Each run issues its own grant on ``scoped.rl`` into that run's own Edgewise home (``issue_grant``), so no
run shares a grant, an agent key or an audit log with another.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..grants import Home, grant_for_store
from .catalog import Catalog
from .config import RunnerConfig

GRANT_TTL_SECONDS: Final = 15 * 60
AGENT: Final = "crew"


class PrepareError(RuntimeError):
    """The runner cannot go live on this store."""


@dataclass(frozen=True)
class Prepared:
    source: Path
    digest: str
    open_store: Path
    scoped_store: Path
    boundary: dict[str, Any]
    catalog: Catalog


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _copy_checked(source: Path, dest: Path, digest: str) -> None:
    shutil.copyfile(source, dest)
    if file_sha256(dest) != digest:
        raise PrepareError(f"the copy of {source} does not match it byte for byte")


def _build(cfg: RunnerConfig, source: Path, digest: str, folder: Path) -> None:
    from ..bench.arm_edgewise_v2 import check_boundary

    cfg.stores_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    work = Path(tempfile.mkdtemp(dir=cfg.stores_dir, prefix=f".{folder.name}-"))
    try:
        open_store, scoped_store = work / "open.rl", work / "scoped.rl"
        _copy_checked(source, open_store, digest)
        _copy_checked(source, scoped_store, digest)
        with tempfile.TemporaryDirectory(prefix="runner-prepare-") as home:
            grant_for_store(
                Home(home), scoped_store, agent=AGENT, scope_path=cfg.scope_path, ttl_seconds=60, brief=True
            )
        boundary = check_boundary(scoped_store, cfg.scope_path)
        if not boundary.ok:
            raise PrepareError(boundary.refusal())
        if file_sha256(open_store) != digest:
            raise PrepareError("the open copy changed while the crew region was written")
        for f in (open_store, scoped_store):
            f.chmod(0o440)
        record = {"source": str(source), "digest": digest, "boundary": boundary.record()}
        (work / "ready.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        os.replace(work, folder)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def prepare(cfg: RunnerConfig) -> Prepared:
    """The copies for the live demo store, made now if this store version has none yet."""
    try:
        source = cfg.store.resolve(strict=True)
    except OSError as e:
        raise PrepareError(f"no demo store at {cfg.store}") from e
    if not cfg.scope_path.is_file():
        raise PrepareError(f"no crew scope at {cfg.scope_path}")
    digest = file_sha256(source)
    folder = cfg.stores_dir / digest[:16]
    marker = folder / "ready.json"
    if not marker.is_file():
        shutil.rmtree(folder, ignore_errors=True)
        _build(cfg, source, digest, folder)
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record.get("digest") != digest:
        raise PrepareError(f"{folder} was made from another store")
    for old in cfg.stores_dir.iterdir():
        if old != folder and old.is_dir():
            shutil.rmtree(old, ignore_errors=True)  # an earlier store version, or a build that died
    open_store, scoped_store = folder / "open.rl", folder / "scoped.rl"
    return Prepared(
        source, digest, open_store, scoped_store, dict(record["boundary"]), Catalog.for_store(open_store)
    )


def issue_grant(cfg: RunnerConfig, scoped_store: Path, home_dir: Path) -> Path:
    """A fresh grant for one run, in that run's own Edgewise home; returns the grant file."""
    home = Home(home_dir)
    grant = grant_for_store(
        home, scoped_store, agent=AGENT, scope_path=cfg.scope_path, ttl_seconds=GRANT_TTL_SECONDS, brief=True
    )
    return home.grant_path(grant.agent, grant.scope_id, grant.store_id)
