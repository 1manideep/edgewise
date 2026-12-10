"""Do the fence rules of this checkout give the same scope files and graph digest as these builds?

Run from the repository root, with the worlds the builds made still in worlds/ (git-ignored):
    PYTHONPATH=src python bench/results/anyrepo-2026-12-10/same_fence.py \
        worlds/neo4j/neo4j-graphrag-python worlds/encode/httpx
"""

import json
import sys
from pathlib import Path

from edgewise.anyrepo import build as b
from edgewise.anyrepo import grants as g
from edgewise.anyrepo import snapshot as s
from edgewise.demo.generate_v2 import graph_digest
from edgewise.schema import Schema

for w in sys.argv[1:]:
    wd = Path(w)
    snap = s.load(wd / "snapshot.json")
    fence, trimmed = g.fence_for(snap)
    trimmed = b.without_strangers(trimmed)
    world = b.build_world(trimmed, Schema.load(b.SCHEMA_FILE))
    rules = g.rules_for(world, fence)
    same = all(rules.by_role[r].text == (wd / "scopes" / f"{r}.toml").read_text() for r in g.ROLES)
    m = json.loads((wd / "manifest.json").read_text())
    print(
        w,
        "scopes identical:",
        same,
        "| digest",
        graph_digest(world.data()) == m.get("graph_digest"),
        "| security",
        fence.security,
        "| drafts",
        len(fence.drafts),
        "| branches",
        len(fence.branches),
    )
