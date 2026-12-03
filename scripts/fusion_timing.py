"""Time hybrid fusion three ways: Relate's COMBINE, one plain Cypher statement, and Python.

Builds the demo world and world v2 with hashed vectors in a temporary folder (no model download), opens
a walker under each committed scope and under a region with a start (one project, its tickets and their
decisions), and times the fusion step of ``find`` alone for the same plans
(the query is embedded once per plan, outside the clock). COMBINE runs only where it is exact, one
meaning and one keyword source on one label, so its rows compare it with the other two on those plans
only. Every timed result is checked against Python's before it counts. No store turns the
hybrid-search preview on (see edgewise.store.STORE_CONFIG), so this script opts in for its own process
with ``RELATE_PREVIEW``, as anyone who wants the COMBINE path must.

    python scripts/fusion_timing.py --repeat 20

Prints p50 and p95 in milliseconds per world, scope, plan shape and path.
"""

from __future__ import annotations

import argparse
import os
import re
import statistics
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from edgewise import Edgewise, HashEmbedder, Home, Schema, grant_for_store
from edgewise.demo.generate import build_workspace
from edgewise.demo.generate_v2 import build_world
from edgewise.graphio import Workspace, write_store
from edgewise.walker import MIN_DEPTH, SearchPlan

ROOT = Path(__file__).resolve().parents[1]
SCOPES = ("no-people", "open", "project-only")
DIMS = 64
PATHS = ("combine", "cypher", "python")
ONE_PROJECT = """id = "one-project"
labels = ["Project", "Ticket", "Decision"]

[relationships]
IN_PROJECT = "both"
DECIDED_IN = "both"

[properties]
Ticket = ["key", "title", "status"]

[region]
start = ["Project:QRY"]
depth = 2
"""


def hashed(schema_file: str) -> Schema:
    text = (ROOT / schema_file).read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    return Schema.from_toml(text)


def queries(ws: Workspace, schema: Schema, count: int) -> list[str]:
    """Whole fields and their first three words, spread evenly over the world's searchable text."""
    texts = [
        str(row[prop])
        for label, rows in sorted(ws.nodes.items())
        for row in rows
        for prop in schema.label(label).search
        if isinstance(row.get(prop), str) and row[prop].strip()
    ]
    picked = texts[:: max(1, len(texts) // count)][:count]
    return [t[:200] for t in picked] + [" ".join(t.split()[:3]) for t in picked]


def walkers(path: Path, tmp: Path) -> Iterator[Edgewise]:
    tmp.mkdir(parents=True, exist_ok=True)
    home = Home(tmp / "home")
    (tmp / "one-project.toml").write_text(ONE_PROJECT)
    for scope in [*(ROOT / "scopes" / f"{name}.toml" for name in SCOPES), tmp / "one-project.toml"]:
        grant = grant_for_store(home, path, agent="timing", scope_path=scope, ttl_seconds=600)
        with Edgewise.open(path, grant=grant, home=home) as ew:
            yield ew


def clock(
    ew: Edgewise, plan: SearchPlan, how: str, repeat: int, want: list[tuple[str, float]]
) -> list[float]:
    out = []
    for _ in range(repeat):
        start = time.perf_counter()
        got = ew._fuse(plan, MIN_DEPTH, how)
        out.append((time.perf_counter() - start) * 1000)
        if got != want or ew.fused_by != how:
            raise SystemExit(f"{how} differs from python on {plan}")
    return out


def run(name: str, path: Path, ws: Workspace, schema: Schema, tmp: Path, args: argparse.Namespace) -> None:
    times: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    texts = queries(ws, schema, args.queries)
    for ew in walkers(path, tmp):
        labels = sorted(ew.scope.labels)
        for text in texts:
            for wanted in [labels, *([label] for label in labels)]:
                plan = ew._plan(text, wanted)
                if not plan.meaning and not plan.keyword:
                    continue
                want = ew._fuse(plan, MIN_DEPTH, "python")
                exact = ew._combine_cypher(plan) is not None
                shape = "one label, 1+1" if exact else "other shapes"
                for how in PATHS if exact else PATHS[1:]:
                    times[ew.scope.id, shape, how] += clock(ew, plan, how, args.repeat, want)
    for (scope, shape, how), ms in sorted(times.items(), key=lambda kv: (*kv[0][:2], PATHS.index(kv[0][2]))):
        p50 = statistics.median(ms)
        p95 = statistics.quantiles(ms, n=20)[18]
        print(f"{name:8} {scope:12} {shape:14} {how:8} n={len(ms):5}  p50 {p50:6.2f} ms  p95 {p95:6.2f} ms")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--queries", type=int, default=12, help="fields drawn from each world")
    parser.add_argument("--repeat", type=int, default=20, help="timed runs of each plan and path")
    args = parser.parse_args()
    os.environ["RELATE_PREVIEW"] = "hybrid-search"  # COMBINE is opt-in at open; no store carries it
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        demo, demo_schema = build_workspace(7), hashed("edgewise.schema.toml")
        write_store(demo, tmp / "demo.rl", demo_schema, HashEmbedder(DIMS), store_id="demo-seed-7")
        run("demo", tmp / "demo.rl", demo, demo_schema, tmp / "a", args)
        v2, v2_schema = build_world(7).workspace, hashed("world-v2.schema.toml")
        write_store(v2, tmp / "v2.rl", v2_schema, HashEmbedder(DIMS), store_id="world-v2-seed-7")
        run("world v2", tmp / "v2.rl", v2, v2_schema, tmp / "b", args)


if __name__ == "__main__":
    main()
