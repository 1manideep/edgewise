"""The worlds ``edgewise demo`` can show, and how it finds or builds the store of each.

v2, the default, is the world bench v2 runs on: 3,949 made-up nodes, seven crew projects and the
owner's private Leadership project. Its store is built the first time it is asked for, from the
seeded generator, on this machine: no key, and no network once the embedding model is cached. The
build is checked against the graph digest the repository records, so the world a judge sees is the
world the bench ran on. v1 is the 200-node world of the v1 bench; its store ships in the package.

Where a v2 store lives: ``--store`` if given; else ``data/demo-v2.rl`` in a checkout (the folder
holds ``data/demo-v2-graph``), where ``edgewise demo generate --world v2`` also writes it; else
``~/.cache/edgewise/worlds/demo-v2.rl`` (or ``$EDGEWISE_WORLDS``), so ``uvx edgewise demo`` works
from any folder.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from ..embed import Embedder
from ..graphio import Workspace
from ..resources import shipped
from ..schema import Schema
from ..store import embed_text

V2_MIRROR = Path("data/demo-v2-graph")


@dataclass(frozen=True)
class World:
    name: str
    about: str  # one line for the console
    store: Path  # the store's path in the repository
    agents: Mapping[str, Path]  # demo agent -> its scope file; the first sees everything
    walks: Mapping[str, Sequence[str]]  # demo agent -> question ids it walks (demo/questions.toml)
    links: Mapping[str, str]  # MCP link name -> the demo agent whose grant it serves
    hidden: str | None = None  # a node the scoped agent asks for and is refused, so receipts show it
    built: bool = False  # True: the store is generated on first use, not shipped
    # The scope files the README issues grants from while the demo runs. The demo stores their regions
    # before it serves, because a running server holds the store and a missing region cannot be written.
    grant_scopes: Path | None = None

    def scope_dir(self) -> Path:
        """The folder the UI lists scopes from: the one that holds this world's scope files."""
        return shipped(next(iter(self.agents.values()))).parent


V1 = World(
    name="v1",
    about="world v1: 200 nodes, one team's tracker (the v1 bench)",
    store=Path("data/demo.rl"),
    agents={"demo": Path("scopes/open.toml"), "demo-scoped": Path("scopes/no-people.toml")},
    walks={"demo": ["q09", "q13", "q06"], "demo-scoped": ["q16", "q15"]},
    links={"open": "demo", "scoped": "demo-scoped"},
)

V2 = World(
    name="v2",
    about="world v2: 3,949 nodes, seven crew projects and the owner's private Leadership project",
    store=Path("data/demo-v2.rl"),
    agents={"demo": Path("bench/v2/scope-open.toml"), "demo-scoped": Path("bench/v2/scope-crew.toml")},
    walks={"demo": ["q09", "q13", "q06"], "demo-scoped": ["q16", "q15"]},
    links={"open": "demo", "scoped": "demo-scoped"},
    hidden="Project:LDR",
    built=True,
    grant_scopes=Path("scopes/v2"),
)

WORLDS = {w.name: w for w in (V2, V1)}  # the first is the default


def worlds_dir() -> Path:
    """Where a world built outside a checkout is kept."""
    env = os.environ.get("EDGEWISE_WORLDS")
    return Path(env).expanduser() if env else Path.home() / ".cache" / "edgewise" / "worlds"


def store_path(world: World, given: Path | None = None) -> Path:
    """The store to serve for ``world``: as given, else the checkout's, else the one in worlds_dir()."""
    if given is not None:
        return shipped(given)
    if not world.built:
        return shipped(world.store)
    if world.store.is_file() or (V2_MIRROR / "README.md").is_file():
        return world.store
    return worlds_dir() / world.store.name


def recorded_digest() -> str | None:
    """The graph digest data/demo-v2-graph/README.md records for world v2 (shipped in the package)."""
    readme = shipped(V2_MIRROR / "README.md")
    if not readme.is_file():
        return None
    found = re.search(r"^- Graph digest: `(sha256:[0-9a-f]{64})`$", readme.read_text(encoding="utf-8"), re.M)
    return found.group(1) if found else None


def clock(seconds: float) -> str:
    """6m 41s, or 48s."""
    m, s = divmod(round(seconds), 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


class Progress:
    """An embedder that reports how many texts it has embedded and how long the rest will take.

    Every call passes through unchanged, batch by batch, so each vector is the one the plain embedder
    gives (the model's output depends on which texts share a batch)."""

    def __init__(self, inner: Embedder, total: int, out: TextIO | None = None) -> None:
        self.inner = inner
        self.total = max(total, 1)
        self.done = 0
        self.out = out or sys.stderr
        self.live = self.out.isatty()
        self.started = time.monotonic()
        self.first: float | None = None  # when the first batch came back: the model is loaded by then
        self.first_done = 0
        self.shown = -1

    @property
    def model_name(self) -> str:
        return self.inner.model_name

    @property
    def dimensions(self) -> int:
        return self.inner.dimensions

    def embed_query(self, text: str) -> list[float]:
        return self.inner.embed_query(text)

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self.inner.embed_passages(texts)
        now = time.monotonic()
        if self.first is None:
            self.first, self.first_done = now, len(texts)
        self.done += len(texts)
        self._show(now)
        return vectors

    def _show(self, now: float) -> None:
        percent = min(100, self.done * 100 // self.total)
        line = (
            f"  embedding {self.done:,} of {self.total:,} texts  {percent:3d}%  {clock(now - self.started)}"
        )
        assert self.first is not None
        rate_done = self.done - self.first_done
        left = (self.total - self.done) * (now - self.first) / rate_done if rate_done > 0 else 0.0
        if left >= 1:
            line += f", about {clock(left)} left"
        if self.live:
            self.out.write("\r" + line.ljust(78) + ("\n" if self.done >= self.total else ""))
            self.out.flush()
        elif percent // 10 != self.shown // 10 or self.done >= self.total:
            self.out.write(line + "\n")
            self.out.flush()
        self.shown = percent


def texts_to_embed(workspace: Workspace, schema: Schema) -> int:
    """How many texts a build embeds: one per vector and node that has text, as ``Store.add_nodes``
    makes them."""
    total = 0
    for label, rows in workspace.nodes.items():
        spec = schema.label(label)
        if not spec.embed:
            continue
        props: list[str | None] = [None, *spec.embed] if len(spec.embed) > 1 else [None]
        for row in rows:
            coerced = schema.coerce_node(label, row)
            total += sum(1 for p in props if embed_text(spec, coerced, p))
    return total


class BuildError(RuntimeError):
    pass


BENCH_RELATE = Path(".bench-tools/home/.local/bin/relate")  # where edgewise bench install-relate puts it
RELATE_VERSION = "Relate v1.5.0"


def _cli_env(binary: Path) -> dict[str, str]:
    home = binary.parents[2] if binary == BENCH_RELATE.resolve() else Path.home()  # the bench's own HOME
    return {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "RELATE_TELEMETRY": "0",
        "DO_NOT_TRACK": "1",
    }


def relate_cli() -> Path | None:
    """A Relate 1.5.0 command line, if one is here: the bench's (``edgewise bench install-relate``),
    else ``relate`` on PATH. ``pip install`` does not bring one."""
    for found in (BENCH_RELATE, shutil.which("relate")):
        if found is None or not Path(found).is_file():
            continue
        binary = Path(found).resolve()
        out = subprocess.run(  # noqa: S603 - a relate binary, asked for its version
            [str(binary), "--version"], env=_cli_env(binary), capture_output=True, text=True, timeout=60
        )
        if RELATE_VERSION in out.stdout:
            return binary
    return None


def compact(path: Path, say: Callable[[str], None]) -> bool:
    """Rewrite a store without the pages its build freed, with ``relate clone``, when a Relate 1.5.0 CLI
    is here; return whether it did.

    A build commits each label in one transaction, and the bundle keeps the space that transaction's
    write-ahead log took (world v2: 72 of 119 MB) as free pages; Relate's Python API has no call that
    gives it back. ``relate clone`` writes a new bundle with every node, relationship, property, vector,
    internal id, index and constraint of the old one (compared in full on world v2) and no free pages.
    The caller checks the graph digest again after it."""
    cli = relate_cli()
    if cli is None:
        return False
    before = path.stat().st_size
    copy = path.with_name(path.stem + ".compact.rl")
    copy.unlink(missing_ok=True)
    try:
        done = subprocess.run(  # noqa: S603 - the relate binary relate_cli() checked
            [str(cli), "clone", str(path.resolve()), str(copy.resolve())],
            env=_cli_env(cli),
            capture_output=True,
            text=True,
            timeout=900,
        )
        if done.returncode != 0 or not copy.is_file():
            raise BuildError(f"relate clone failed: {(done.stderr or done.stdout).strip()[:300]}")
        copy.replace(path)
    finally:
        copy.unlink(missing_ok=True)
    say(f"  compacted with relate clone: {before / 1e6:.0f} MB to {path.stat().st_size / 1e6:.0f} MB")
    return True


def build_v2(out: Path, say: Callable[[str], None]) -> float:
    """Build the world v2 store at ``out`` with its two bench regions and return the seconds it took.

    The store is written beside ``out`` and moved into place only once it reads back as the graph the
    repository records, so a build that stops halfway leaves nothing that looks finished."""
    from ..embed import embedder_for
    from ..graphio import dump_store, write_store
    from ..region import add
    from ..store import Store
    from . import generate_v2

    started = time.monotonic()
    world = generate_v2.build_world(generate_v2.DEFAULT_SEED, 1.0)
    schema = Schema.load(shipped(Path(generate_v2.SCHEMA_FILE)))
    digest = generate_v2.graph_digest(generate_v2.world_json(world))
    recorded = recorded_digest()
    if recorded is not None and recorded != digest:
        raise BuildError(f"the generator gives {digest}, but the repository records {recorded}")
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.stem + ".partial.rl")
    partial.unlink(missing_ok=True)
    try:
        embedder = Progress(
            embedder_for(schema.store.embedding_model, schema.store.embedding_dimensions),
            texts_to_embed(world.workspace, schema),
        )
        write_store(
            world.workspace, partial, schema, embedder, store_id=f"world-v2-seed-{world.seed}-scale-1"
        )
        for added in add(partial, [shipped(f) for f in V2.agents.values()]):
            if added.region is None:
                raise BuildError(f"{added.file}: {added.note}")
            say(f"  region {added.region.id}: {added.region.members:,} nodes")
        compact(partial, say)
        say("  checking the graph against the digest the repository records...")
        with Store.open(partial) as store:
            stored = generate_v2.graph_digest(dump_store(store))
        if stored != digest:
            raise BuildError(f"the store reads back as {stored}, not {digest}")
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return time.monotonic() - started
