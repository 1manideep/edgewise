"""Carry a store written by an older Relate to the Relate Edgewise pins, without its source.

Most stores are built again from their source (``edgewise demo``, ``edgewise demo generate``). The relate
world's store is built from a snapshot of relatedb/relate (``edgewise world relate-fetch``) that a later
fetch cannot reproduce, because issues and pull requests change. This carries such a store instead:

1. ``relate clone`` with a CLI of the library's own version (``edgewise.relate_cli``) writes a new bundle
   in that version's format with every node, relationship, property, vector, internal id, index and
   constraint of the old one. The source is only read.
2. Every vector index is made again with Edgewise's own definition (``store.vector_index_ddl``):
   quantization off, so a search scores every vector exactly. An index made by Relate 1.5.0 records the
   BINARY quantization 1.5.0 never used, and Relate 1.6.0 would search it through the binary companion.
3. The graph digest is taken again (``graphio.dump_store``), and with ``--digest`` checked against the
   one given.

Run from the repository root with the Python that has the pinned relate-db, and a CLI of that version:

    EDGEWISE_RELATE=/path/to/relate PYTHONPATH=src python scripts/carry_store.py OLD.rl NEW.rl \\
        --digest sha256:...
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from edgewise.demo import generate_v2  # noqa: E402
from edgewise.graphio import dump_store  # noqa: E402
from edgewise.relate_cli import cli_env, library_version, relate_cli  # noqa: E402
from edgewise.schema import vector_index, vector_property  # noqa: E402
from edgewise.store import Store, vector_index_ddl  # noqa: E402


def graph_digest(store: Store) -> str:
    """The digest ``edgewise world relate`` and world v2 record for a store, from what it reads back as."""
    return str(generate_v2.graph_digest(dump_store(store)))


def vector_indexes(store: Store) -> list[dict[str, object]]:
    """Each vector index of the store: its name, label, property and dimensions."""
    rows = store.run("SHOW INDEXES YIELD name, type, labelsOrTypes, properties, options")
    return [
        {
            "name": str(r["name"]),
            "label": str(r["labelsOrTypes"][0]),
            "property": str(r["properties"][0]),
            "dimensions": int(r["options"]["indexConfig"]["vector.dimensions"]),
            "options": r["options"]["indexConfig"],
        }
        for r in rows
        if r["type"] == "VECTOR"
    ]


def source_of(label: str, prop: str, name: str) -> str | None:
    """The embed source an index of Edgewise's covers: None for ``_embedding``, else the property."""
    for source in (None, prop.removeprefix("_emb_")):
        if vector_property(source) == prop and vector_index(label, source) == name:
            return source
    raise SystemExit(f"{name}: not an index Edgewise makes ({label}.{prop})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old", type=Path, help="the store to carry (only read)")
    ap.add_argument("new", type=Path, help="the store to write (must not exist)")
    ap.add_argument("--digest", help="the graph digest the new store must read back as")
    a = ap.parse_args()
    if a.new.exists():
        raise SystemExit(f"{a.new} exists; carry into a new path")
    cli = relate_cli()
    if cli is None:
        raise SystemExit(f"no relate CLI of version {library_version()} (set EDGEWISE_RELATE)")
    done = subprocess.run(  # noqa: S603 - the CLI relate_cli() checked, and two paths
        [str(cli), "clone", str(a.old.resolve()), str(a.new.resolve())],
        env=cli_env(cli),
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
    )
    if done.returncode != 0 or not a.new.is_file():
        raise SystemExit(f"relate clone failed: {(done.stderr or done.stdout).strip()[:500]}")
    report: dict[str, object] = {"relate": library_version(), "cli": str(cli)}
    report["old_bytes"] = a.old.stat().st_size
    with Store.open(a.new, read_only=False) as store:
        before = vector_indexes(store)
        for ix in before:
            source = source_of(str(ix["label"]), str(ix["property"]), str(ix["name"]))
            store.run(f"DROP INDEX {ix['name']}")
            store.run(vector_index_ddl(str(ix["label"]), source, int(ix["dimensions"])))  # type: ignore[call-overload]
        after = vector_indexes(store)
        report["vector_indexes"] = len(after)
        report["options_before"] = sorted({json.dumps(ix["options"], sort_keys=True) for ix in before})
        report["options_after"] = sorted({json.dumps(ix["options"], sort_keys=True) for ix in after})
        if sorted(str(ix["name"]) for ix in after) != sorted(str(ix["name"]) for ix in before):
            raise SystemExit("the vector indexes made again are not the ones the store had")
    with Store.open(a.new, read_only=True) as store:
        report["graph_digest"] = graph_digest(store)
    report["new_bytes"] = a.new.stat().st_size
    print(json.dumps(report, indent=2))
    if a.digest and report["graph_digest"] != a.digest:
        raise SystemExit(f"the carried store reads back as {report['graph_digest']}, not {a.digest}")


if __name__ == "__main__":
    main()
