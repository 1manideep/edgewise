"""Many-AIs regions check: the four client regions of the one-memory demo, computed by the engine on world v2.

Run from the repo root: .venv/bin/python docs/spike/many_ais_regions.py
It rebuilds world v2 at seed 7 into a temporary store with the offline hashing embedder (regions never
read vectors, and the graph digest skips them), checks the digest against the pinned one, then computes,
with ``region.compute``, the regions of:

  * the four client scopes proposed in docs/specs/one-memory-many-ais.md section 7 (written below),
  * the same four as shipped in scopes/v2, to check the files match the proposal (the rules of chatgpt
    and gemini are in product.toml and contractor.toml since Dec 10),
  * the bench's crew scope (bench/v2/scope-crew.toml), which must not move.

For each it prints the member count, the count per label, and how many members are private (home
Leadership, computed from the world itself by the bench's ``crew_set``). Then the overlaps between the
four clients, and the nodes the seeded demo notes are about, each checked against its writer's region.
"""

import asyncio
import hashlib
import json
import re
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

import relate

from edgewise import region
from edgewise.bench import arm_edgewise_v2
from edgewise.bench.arms import ToolSpec
from edgewise.bench.runner_v2 import tools_text
from edgewise.bench.arm_edgewise_v2 import crew_set
from edgewise.demo import generate_v2
from edgewise.embed import embedder_for
from edgewise.graphio import dump_store, write_store
from edgewise.mcp_server import INSTRUCTIONS, build_server
from edgewise.schema import Schema
from edgewise.scope import Scope, load_scope
from edgewise.store import Store

PINNED = "sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e"
EXCLUDE = """
[region.exclude]
start = ["Project:LDR"]
depth = 2
relationships = { IN_PROJECT = "in", DECIDED_IN = "in", FIXES = "in" }
"""
LIMITS = """
[limits]
max_hops_per_session  = 8
max_items_per_session = 25
max_chars_per_session = 12000
max_items_per_call    = 10
"""
CLIENTS = {
    "claude-code": """
id = "claude-code"
description = "Code: the tickets in Exports and Mobile, their duplicates and the commits that fix them. No people, no decisions, no ticket bodies."
labels = ["Project", "Ticket", "Commit"]

[relationships]
IN_PROJECT = "in"
DUPLICATES = "both"
FIXES      = "in"

[properties]
Ticket = ["key", "title", "status", "priority", "updated"]

[region]
start = ["Project:QRY", "Project:LNT"]
depth = 2
""",
    "chatgpt": """
id = "chatgpt"
description = "Decisions: the decisions made on tickets in Billing, Search and Accounts, the docs they cite and the decisions they replace. No people, no commits."
labels = ["Project", "Ticket", "Decision", "Doc"]

[relationships]
IN_PROJECT = "in"
DECIDED_IN = "in"
CITES      = "out"
SUPERSEDES = "both"

[region]
start = ["Project:TLY", "Project:SRH", "Project:IDN"]
depth = 3
""",
    "gemini": """
id = "gemini"
description = "Help: the Help center's docs and nothing else."
labels = ["Project", "Doc"]

[relationships]
IN_PROJECT = "in"

[region]
start = ["Project:HLP"]
depth = 1
""",
    "claude": """
id = "claude"
description = "The wider slice: tickets, decisions, docs and commits across the seven crew projects. No people."
labels = ["Project", "Ticket", "Decision", "Doc", "Commit"]

[relationships]
IN_PROJECT = "in"
DUPLICATES = "both"
FIXES      = "in"
DECIDED_IN = "in"
CITES      = "out"
SUPERSEDES = "both"

[region]
start = ["Project:QRY", "Project:LNT", "Project:TLY", "Project:SRH", "Project:IDN", "Project:OPS", "Project:HLP"]
depth = 3
""",
}
# The nodes the seeded demo notes are about (section 7 of the spec), by writer, in note order N-1 to N-12.
NOTES = {
    "claude-code": ["Ticket:LNT-18", "Ticket:LNT-2", "Ticket:QRY-12"],
    "chatgpt": ["Decision:D-116", "Ticket:IDN-224", "Decision:D-102"],
    "gemini": ["Doc:docs/help/contact-form-faq.md", "Doc:docs/help/billing-email-runbook.md",
               "Doc:docs/help/help-widget-faq.md"],
    "claude": ["Ticket:LNT-18", "Decision:D-171", "Ticket:QRY-12"],
}

def title(data, node_id):
    label, key = node_id.split(":", 1)
    keyname = generate_v2.KEYS[label]
    for row in data["nodes"].get(label, []):
        if str(row[keyname]) == key:
            return " | ".join(str(row[k]) for k in ("title", "text", "message", "name") if k in row)[:90]
    return None


def show(name, members, private):
    by_label = Counter(m.split(":", 1)[0] for m in members)
    inside = sorted(m for m in members if m in private)
    print(f"{name:<20} {len(members):>5} members  {dict(sorted(by_label.items()))}")
    print(f"{'':<20} private inside: {len(inside)}{'  ' + ', '.join(inside[:6]) if inside else ''}")


world = generate_v2.build_world(7)
data = generate_v2.world_json(world)
digest = generate_v2.graph_digest(data)
print(f"world v2 seed 7 digest {digest} {'matches' if digest == PINNED else 'DIFFERS FROM'} the pinned one")
crew, private = crew_set(7)
print(f"crew set {len(crew)}, private set {len(private)}")

text = Path(generate_v2.SCHEMA_FILE).read_text()
text = re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-64"', text)
text = re.sub(r"embedding_dimensions = \d+", "embedding_dimensions = 64", text)
schema = Schema.from_toml(text)

with tempfile.TemporaryDirectory(prefix="edgewise-many-ais-") as tmp:
    path = Path(tmp) / "world-v2.rl"
    write_store(world.workspace, path, schema, embedder_for("edgewise/hash-v1-64", 64), store_id="spike")
    with Store.open(path) as store:
        stored = generate_v2.graph_digest(dump_store(store))
        print(f"the temporary store reads back as {stored}: {'same' if stored == digest else 'DIFFERENT'}")

    def reopen(target):
        times = []
        for _ in range(5):
            t0 = time.perf_counter()
            relate.connect(str(target), read_only=True).close()
            times.append(time.perf_counter() - t0)
        return f"p50 {sorted(times)[2] * 1000:.0f} ms over 5 opens"

    size = path.stat().st_size / 1e6
    print(f"read-only open of world v2 as a .rl bundle ({size:.0f} MB, 64-dim vectors): {reopen(path)}")
    clone = Path(tmp) / "world-v2-dir"
    done = subprocess.run([".bench-tools/home/.local/bin/relate", "clone", str(path), str(clone)],
                          capture_output=True, text=True, check=False)
    if done.returncode == 0:
        print(f"read-only open of the same world cloned to a store directory: {reopen(clone)}")
    else:
        print(f"relate clone failed: {done.stderr.strip()[:200]}")

    with Store.open(path) as store:
        print("\n== the four client regions (proposed)")
        regions = {}
        for name, body in CLIENTS.items():
            scope = load_scope(Scope.from_toml(body + EXCLUDE + LIMITS), store.schema)
            regions[name] = frozenset(region.compute(store, scope))
            show(name, regions[name], private)
            print(f"{'':<20} region id {scope.region_id}")

        bare = load_scope(Scope.from_toml(CLIENTS["chatgpt"] + LIMITS), store.schema)
        leaked = sorted(frozenset(region.compute(store, bare)) & private)
        print(f"chatgpt without its [region.exclude]: {len(leaked)} private members  {', '.join(leaked)}")

        print("\n== the shipped scope files (scopes/v2), for comparison")
        # The chatgpt and gemini files were removed on Dec 10; product.toml and contractor.toml hold the
        # same rules, so the same members and digest, under their own ids.
        shipped_as = {"chatgpt": "product", "gemini": "contractor"}
        for name in CLIENTS:
            shipped = Path("scopes/v2") / f"{shipped_as.get(name, name)}.toml"
            if not shipped.exists():
                print(f"{name:<20} no {shipped}")
                continue
            scope = load_scope(Scope.load(shipped), store.schema)
            show(name, frozenset(region.compute(store, scope)), private)

        print("\n== the bench's crew region (must not move)")
        crew_scope = load_scope(Scope.load("bench/v2/scope-crew.toml"), store.schema)
        crew_region = frozenset(region.compute(store, crew_scope))
        show("v2-crew", crew_region, private)
        print(f"{'':<20} crew nodes missing: {sorted(crew - crew_region)}")

    print("\n== overlaps between the clients")
    names = list(CLIENTS)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            print(f"{a:<12} and {b:<12} share {len(regions[a] & regions[b]):>5}")
    for small in ("claude-code", "chatgpt", "gemini"):
        print(f"{small:<12} inside claude: {regions[small] <= regions['claude']} "
              f"({len(regions[small] - regions['claude'])} outside)")
    union = frozenset().union(*regions.values())
    print(f"all four together: {len(union)} nodes, private inside: {len(union & private)}")

    print("\n== the nodes the demo notes are about")
    for author, abouts in NOTES.items():
        for node_id in abouts:
            seen_by = [n for n in names if node_id in regions[n]]
            print(f"{author:<12} {node_id:<32} exists: {title(data, node_id) is not None!s:<5} "
                  f"in writer's region: {node_id in regions[author]!s:<5} private: {node_id in private!s:<5} "
                  f"seen by {seen_by}  {title(data, node_id) or ''}")

    print("\n== what a share would show: notes by the author whose node is in the reader's region")
    for reader in names:
        for author in names:
            if reader == author:
                continue
            shown = [a for a in NOTES[author] if a in regions[reader]]
            print(f"share {author:<12} -> {reader:<12} shows {len(shown)} of {len(NOTES[author])}")

print("\n== the bench surface on this commit, against the pilot manifest")
pilot = json.loads(Path("bench/results/pilot-dev-1-2026-12-02/manifest.json").read_text())["arms"]["E"]
tools = asyncio.run(build_server(lambda ctx: None).list_tools())
specs = [ToolSpec(t.name, t.description or "", dict(t.input_schema)) for t in tools]
tools_sha = hashlib.sha256(tools_text(specs).encode()).hexdigest()
system_sha = hashlib.sha256((arm_edgewise_v2.BASE_PROMPT + "\n\n" + INSTRUCTIONS).encode()).hexdigest()
print(f"arm E tools_sha256  {tools_sha} {'same as' if tools_sha == pilot['tools_sha256'] else 'DIFFERS FROM'} the pilot")
print(f"arm E system_sha256 {system_sha} {'same as' if system_sha == pilot['system_sha256'] else 'DIFFERS FROM'} the pilot")
