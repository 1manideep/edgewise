"""Bench v2 commands: building world v2, and sealing the owner's question file.

They live here, not in ``cli.py``, so the bench can grow without touching the engine's CLI module.
``register`` adds them to the ``edgewise bench`` group.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from ..demo import generate_v2


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _recorded_digest(mirror: Path | None) -> str | None:
    """The graph digest an existing mirror's README records, if there is one."""
    readme = mirror / "README.md" if mirror is not None else None
    if readme is None or not readme.is_file():
        return None
    found = re.search(r"^- Graph digest: `(sha256:[0-9a-f]{64})`$", readme.read_text(encoding="utf-8"), re.M)
    return found.group(1) if found else None


def _add_bench_regions(store: Path) -> None:
    """Store the regions of arms B and E (spec section 15: a store gets its regions after its build),
    so no conversation has to write one while other arms read the store."""
    from ..region import RegionError, add
    from .arm_edgewise_v2 import CREW_SCOPE, OPEN_SCOPE

    files = [f for f in (OPEN_SCOPE, CREW_SCOPE) if f.is_file()]
    try:
        added = add(store, files)
    except RegionError as e:
        _fail(str(e))
    for a in added:
        if a.region is None:
            _fail(f"{a.file}: {a.note}")
        typer.echo(f"{store}: region {a.region.id} ({a.file}), {a.region.members:,} nodes")


def generate_v2_command(
    *,
    seed: int,
    scale: float,
    out: Path | None,
    mirror: Path | None,
    schema: Path | None,
    overwrite: bool,
) -> None:
    """``edgewise demo generate --world v2``: the store, its mirror and the canary list.

    The mirror and the canary list are written by default only for seed 7 at scale 1, the world the
    bench runs on, so building a bigger world for timing never overwrites the committed mirror."""
    from ..demo.worlds import Ahead, BuildError, Progress, compact, embed_workers, planned_batches
    from ..embed import embedder_for
    from ..graphio import dump_store, write_store
    from ..schema import Schema, SchemaError
    from ..store import Store, StoreError

    the_world = scale == 1.0 and seed == generate_v2.DEFAULT_SEED
    out = out or Path("data/demo-v2.rl" if scale == 1.0 else f"data/demo-v2-scale-{scale:g}.rl")
    mirror = mirror or (Path("data/demo-v2-graph") if the_world else None)
    canaries = Path("bench/v2/canaries.json") if the_world else None
    try:
        world = generate_v2.build_world(seed, scale)
        loaded = Schema.load(schema or Path(generate_v2.SCHEMA_FILE))
        data = generate_v2.world_json(world)
        digest = generate_v2.graph_digest(data)
        recorded = _recorded_digest(mirror)
        if recorded is not None and recorded != digest and not overwrite:
            _fail(
                f"{mirror}/README.md records {recorded}, but this build gives {digest}. The generator or "
                "its settings changed; pass --overwrite to replace the mirror."
            )
        if out.exists():
            if not overwrite:
                _fail(f"{out} already exists; pass --overwrite to replace it")
            out.unlink()
        typer.echo(f"Building {out} (every text is embedded on this machine; it takes minutes)...", err=True)
        # Embedded ahead of the store, on worker threads, as the demo's build is: the same batches, so
        # the same vectors (demo.worlds.Ahead).
        planned = planned_batches(world.workspace, loaded)
        inner = embedder_for(loaded.store.embedding_model, loaded.store.embedding_dimensions)
        with Ahead(inner, planned, embed_workers()) as ahead:
            embedder = Progress(ahead, sum(len(texts) for texts in planned))
            write_store(
                world.workspace, out, loaded, embedder, store_id=f"world-v2-seed-{seed}-scale-{scale:g}"
            )
        with Store.open(out) as store:
            stored = generate_v2.graph_digest(dump_store(store))
    except (SchemaError, StoreError, ValueError, OSError) as e:
        _fail(str(e))
    if stored != digest:
        _fail(f"{out}: the store reads back as {stored}, not {digest}; the build is broken")
    nodes = sum(len(rows) for rows in data["nodes"].values())
    edges = sum(len(pairs) for pairs in data["edges"].values())
    typer.echo(f"{out}: {nodes:,} nodes, {edges:,} relationships")
    _add_bench_regions(out)
    try:
        compacted = compact(out, lambda line: typer.echo(line.strip()))
    except BuildError as e:
        _fail(str(e))
    if compacted:
        with Store.open(out) as store:
            if generate_v2.graph_digest(dump_store(store)) != digest:
                _fail(f"{out}: the compacted store no longer reads back as {digest}")
    if mirror is not None:
        generate_v2.write_mirror(data, mirror, loaded, canaries=world.canaries, seed=seed)
        typer.echo(f"{mirror}: markdown mirror written")
    if canaries is not None:
        generate_v2.write_canaries(world.canaries, canaries, digest)
        typer.echo(f"{canaries}: {len(world.canaries)} canaries")
    if recorded == digest:
        typer.echo(f"graph digest {digest} (matches the one recorded in {mirror}/README.md)")
    else:
        typer.echo(f"graph digest {digest}")


def register(bench_app: typer.Typer) -> None:
    from .commands_embargo import register as register_embargo
    from .commands_fence_attack import register as register_fence_attack
    from .commands_hostile import register as register_hostile
    from .commands_qgen_relate import register as register_qgen_relate
    from .commands_region_fence import register as register_region_fence
    from .commands_region_x import register as register_region_x
    from .commands_relate_run import register as register_relate_run
    from .commands_run_v2 import register as register_run_v2

    register_run_v2(bench_app)
    register_hostile(bench_app)
    register_qgen_relate(bench_app)
    register_relate_run(bench_app)
    register_fence_attack(bench_app)
    register_embargo(bench_app)
    register_region_x(bench_app)
    register_region_fence(bench_app)

    @bench_app.command("seal")
    def seal_command(
        file: Annotated[Path, typer.Argument(help="Your question file, outside the repository.")],
        check: Annotated[bool, typer.Option("--check", help="Validate the file; record nothing.")] = False,
        record: Annotated[
            Path | None, typer.Option(help="Where the hash goes (default bench/v2/sealed.json).")
        ] = None,
        replace: Annotated[
            bool, typer.Option("--replace", help="Replace an existing seal. Only before any counted run.")
        ] = False,
        expect: Annotated[int, typer.Option(help="How many questions the file must hold.")] = 12,
    ) -> None:
        """Seal the owner's question file: record its SHA-256 and nothing of its content."""
        from . import sealed

        if check:
            found = sealed.check_file(file, expect=expect)
            kinds = {k: sum(1 for q in found.questions if q.kind == k) for k in sealed.KINDS}
            typer.echo(
                f"{file}: {len(found.questions)} questions ("
                + ", ".join(f"{n} {k}" for k, n in kinds.items())
                + f"), {len(found.errors)} errors, {len(found.warnings)} warnings"
            )
            for e in found.errors:
                typer.echo(f"error: {e}")
            for w in found.warnings:
                typer.echo(f"warning: {w}")
            if not found.ok:
                raise typer.Exit(1)
            typer.echo("The file is ready to seal. Seal it with the same command without --check.")
            return
        try:
            entry = sealed.seal(file, record=record, replace=replace, expect=expect)
        except sealed.SealError as e:
            _fail(str(e))
        typer.echo(f"Sealed {entry['questions']} questions: sha256 {entry['sha256']}")
        typer.echo(f"Recorded in {record or sealed.default_record()}. Do not change {file} from now on.")

    @bench_app.command("questions-v2")
    def questions_command(
        store: Annotated[Path, typer.Option(help="The world v2 store.")] = Path("data/demo-v2.rl"),
        out: Annotated[Path, typer.Option(help="Where the question files go.")] = Path("bench/v2"),
        check: Annotated[
            bool, typer.Option("--check", help="Regenerate and compare with the files; write nothing.")
        ] = False,
    ) -> None:
        """Generate the v2 test set (60) and dev set (30).

        Every answer is computed by Cypher on the store and again by an independent Python walk of its
        canonical JSON; any difference stops it."""
        from ..store import Store, StoreError
        from . import qgen

        if not store.exists():
            _fail(f"{store} does not exist; build it with: edgewise demo generate --world v2")
        try:
            with Store.open(store, read_only=True) as s:
                made = qgen.generate(s)
        except (StoreError, ValueError) as e:
            _fail(str(e))
        typer.echo(f"Cypher and the Python walk agree on all {made.anchors:,} eligible anchors.")
        stale = []
        for name, text in made.files.items():
            path = out / name
            if check:
                same = path.is_file() and path.read_text(encoding="utf-8") == text
                typer.echo(f"{path}: {'matches' if same else 'DIFFERS from'} a fresh generation")
                stale += [] if same else [path]
            else:
                out.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                typer.echo(f"{path}: {text.count('[[question]]')} questions")
        typer.echo(f"graph digest {made.digest}")
        if stale:
            raise typer.Exit(1)

    @bench_app.command("reveal")
    def reveal_command(
        file: Annotated[Path, typer.Argument(help="The sealed question file.")],
        record: Annotated[Path | None, typer.Option(help="The seal (default bench/v2/sealed.json).")] = None,
    ) -> None:
        """After the counted runs: check the file against its seal, then copy it into the repository."""
        from . import sealed

        try:
            entry, dest = sealed.reveal(file, record=record)
        except sealed.SealError as e:
            _fail(str(e))
        typer.echo(f"{file} matches the seal ({entry['sha256'][:16]}...). Copied to {dest}.")

    @bench_app.command("seal-template")
    def seal_template_command(
        file: Annotated[Path, typer.Argument(help="Where to write the empty question file.")],
    ) -> None:
        """Write an empty question file (twelve blank questions and the format) to fill in."""
        from . import sealed

        if sealed.inside_repo(file) is not None:
            _fail(f"{file} is inside the repository. Write it outside, so it cannot be committed.")
        if file.exists():
            _fail(f"{file} already exists; not overwriting it.")
        file.write_text(sealed.template(), encoding="utf-8")
        typer.echo(f"{file}: twelve empty questions to fill in")
