"""Cut a region into a tile set (``edgewise.tiles_build``) and swap it in as ``ROOT/current``.

From an Edgewise store whose region is written:

    python scripts/build_tiles.py --store STORE.rl --scope SCOPE.toml --root DIR

From a world in files, never loaded into one store (the region is the scope's rule over the links):

    python scripts/build_tiles.py --nodes nodes.jsonl --links links.jsonl --schema SCHEMA.toml \\
        --scope SCOPE.toml --store-id ID --root DIR [--embed none|hash|model]

``nodes.jsonl`` holds ``{"label": ..., "props": {...}}`` a line, with an optional ``"vectors"`` map
(``_embedding``, ``_emb_<prop>``); ``links.jsonl`` holds ``{"from": id, "type": ..., "to": id}``.
``--embed`` computes the vectors of members that carry none: ``hash`` with the offline hashing embedder
(for tests and benchmarks), ``model`` with the schema's own model.

Options: ``--items-per-tile`` (256), ``--hub-chunk`` (4096 links per hub piece), ``--relate PATH`` (the
``relate`` tool, to compact each tile; ``EDGEWISE_RELATE`` or ``relate`` on the PATH by default),
``--no-compact``, ``--jobs`` (clones at once, up to 4 by default), ``--keep`` (sets kept, 2).
Everything the scope's exclude reaches is the gate's forbidden set. Prints the build report as JSON;
exits 1 when the gate or its control fails.

Run it through the machine's heavy-job semaphore: it opens the store whole (a store source) or holds the
links in packed arrays (about 20 bytes a link).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--scope", type=Path, required=True)
    ap.add_argument("--store", type=Path)
    ap.add_argument("--nodes", type=Path)
    ap.add_argument("--links", type=Path)
    ap.add_argument("--schema", type=Path)
    ap.add_argument("--store-id")
    ap.add_argument("--embed", choices=["none", "hash", "model"], default="none")
    ap.add_argument("--items-per-tile", type=int, default=None)
    ap.add_argument("--hub-chunk", type=int, default=None)
    ap.add_argument("--relate", type=Path)
    ap.add_argument("--no-compact", action="store_true")
    ap.add_argument("--keep", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=None, help="relate clone processes at once")
    a = ap.parse_args(argv)

    from edgewise import tiles, tiles_build
    from edgewise.embed import HashEmbedder, embedder_for
    from edgewise.schema import Schema
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    kw: dict[str, object] = {"keep": a.keep, "log": lambda msg: print(msg, file=sys.stderr, flush=True)}
    if a.items_per_tile:
        kw["items_per_tile"] = a.items_per_tile
    if a.hub_chunk:
        kw["hub_chunk"] = a.hub_chunk
    if a.jobs:
        kw["jobs"] = a.jobs
    if not a.no_compact:
        kw["cli"] = str(a.relate) if a.relate else tiles_build.relate_cli()
    scope_model = Scope.load(a.scope)

    if a.store is not None:
        with Store.open(a.store) as store:
            scope = compile_scope(scope_model, store.schema)
            src = tiles_build.StoreSource(store, scope)
            report = tiles_build.build(src, a.root, forbidden=src.excluded(), **kw)  # type: ignore[arg-type]
    else:
        if not (a.nodes and a.links and a.schema and a.store_id):
            ap.error("a world in files needs --nodes, --links, --schema and --store-id")
        schema = Schema.load(a.schema)
        scope = compile_scope(scope_model, schema)
        dims = int(schema.store.embedding_dimensions)
        if a.embed == "hash":
            kw["embedder"] = HashEmbedder(dims)
        elif a.embed == "model":
            kw["embedder"] = embedder_for(schema.store.embedding_model, dims)
        files = tiles_build.JsonlSource(a.nodes, a.links, schema, scope, store_id=a.store_id)
        report = tiles_build.build(files, a.root, forbidden=files.excluded(), **kw)  # type: ignore[arg-type]
    out = asdict(report)
    out["current"] = str(tiles.resolve_set(a.root))
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # a failed gate, a bad source: one plain line and a non-zero exit
        from edgewise.tiles_build import BuildError

        if isinstance(e, BuildError):
            print(f"build_tiles: {e}", file=sys.stderr)
            sys.exit(1)
        raise
