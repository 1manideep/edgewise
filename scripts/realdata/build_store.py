"""Build a Relate store from a converted OpenAlex world, to prove the import works end to end.

    PYTHONPATH=src python scripts/realdata/build_store.py OUT_DIR/graph.json STORE.rl [--hash]

Reads the whole graph into memory (``edgewise import json`` does the same), so it is meant for worlds up to
about 100k papers; at a million, build the store in tiles instead. ``--hash`` uses the offline hashing
embedder, which is fast and not semantic; without it the pinned bge-small model embeds every paper.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from edgewise import FastEmbedder, HashEmbedder, Schema, Store
from edgewise.graphio import write_store
from edgewise.importers.jsonfile import read_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "graph", type=Path, help="graph.json written by the converter (schema.toml sits beside it)"
    )
    parser.add_argument("store", type=Path, help="the .rl file to create")
    parser.add_argument("--hash", action="store_true", help="use the offline hashing embedder")
    args = parser.parse_args(argv)
    schema_text = (args.graph.parent / "schema.toml").read_text(encoding="utf-8")
    if args.hash:
        schema_text = re.sub(
            r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-64"', schema_text
        )
        schema_text = re.sub(r"embedding_dimensions = \d+", "embedding_dimensions = 64", schema_text)
        embedder = HashEmbedder(64)
    else:
        embedder = FastEmbedder()
    schema = Schema.from_toml(schema_text)
    start = time.perf_counter()
    ws = read_json(args.graph)
    write_store(ws, args.store, schema, embedder)
    with Store.open(args.store) as store:
        counts = store.counts()
    print(f"built {args.store} in {time.perf_counter() - start:.0f}s: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
