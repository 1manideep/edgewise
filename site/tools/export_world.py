"""Export world v2 for the Edgewise app mockup, with the real engine.

Reads the crew example's store copy (regions for chatgpt, claude-code and gemini already stored there) and
writes one trimmed JSON file the page fetches: nodes, typed links, each region's members, who-can-see and
why-not for a handful of items, and the receipts of the crew example's scripted walks.

    PYTHONPATH=~/Downloads/Edgewise-integ/src python export_world.py STORE HOME OUT
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

from edgewise import Home
from edgewise.query import REGION_LABEL
from edgewise.region import who_can_see, why_not
from edgewise.scope import load_scope
from edgewise.store import Store

INTEG = Path(__file__).resolve().parents[2]
SCOPES = {
    "chatgpt": INTEG / "scopes/v2/chatgpt.toml",
    "claude-code": INTEG / "scopes/v2/claude-code.toml",
    "gemini": INTEG / "scopes/v2/gemini.toml",
    "v2-crew": INTEG / "bench/v2/scope-crew.toml",
}
TITLE = {
    "Project": "name",
    "Ticket": "title",
    "Decision": "text",
    "Person": "name",
    "Doc": "title",
    "Commit": "message",
}
KEY = {
    "Project": "key",
    "Ticket": "key",
    "Decision": "id",
    "Person": "handle",
    "Doc": "path",
    "Commit": "sha",
}
# The crew example's three agents (examples/crew-org-chart), as their regions are named in the store.
AGENTS = ("chatgpt", "claude-code", "gemini")
PICKS = [
    "Ticket:QRY-49",
    "Ticket:LDR-13",
    "Decision:D-527",
    "Project:LDR",
    "Ticket:QRY-112",
    "Ticket:TLY-7",
    "Project:HLP",
]


def main(store_path: str, home_path: str, out: str) -> None:
    home = Home(Path(home_path))
    with Store.open(store_path) as st:
        schema = st.schema
        nodes = []
        for label in schema.labels:
            props = schema.label(label).properties
            rows = st.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p")
            for r in rows:
                p = dict(r["p"])
                title = p.get(TITLE[label]) if TITLE[label] in props else None
                key = p.get(KEY[label]) if KEY[label] in props else None
                nodes.append(
                    {
                        "id": p["_id"],
                        "l": label,
                        "k": str(key or ""),
                        "t": str(title or "")[:90],
                        **({"s": p["status"]} if "status" in p and label == "Ticket" else {}),
                    }
                )
        home_of: dict[str, str] = {}
        for r in st.run("MATCH (n)-[:IN_PROJECT]->(p:Project) RETURN n._id AS n, p._id AS p"):
            home_of[r["n"]] = r["p"]
        for r in st.run(
            "MATCH (n)-[:DECIDED_IN|FIXES]->(t:Ticket)-[:IN_PROJECT]->(p:Project) "
            "RETURN n._id AS n, p._id AS p"
        ):
            home_of.setdefault(r["n"], r["p"])
        for n in nodes:
            if n["l"] == "Project":
                n["p"] = n["id"]
            elif n["id"] in home_of:
                n["p"] = home_of[n["id"]]
        edges = []
        for rel in schema.relationships:
            for r in st.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b"):
                edges.append([r["a"], rel, r["b"]])
        regions = {}
        for r in st.run(f"MATCH (g:{REGION_LABEL}) RETURN g.id AS id"):
            rid = r["id"]
            members = [
                x["id"]
                for x in st.run(
                    f"MATCH (:{REGION_LABEL} {{id: $id}})-[:SEES]->(n) RETURN n._id AS id", {"id": rid}
                )
            ]
            if rid.split("@")[0] in ("v2-crew", *AGENTS):
                regions[rid] = members
        compiled = {name: load_scope(path, schema) for name, path in SCOPES.items()}
        by_region = {}
        for rid in regions:
            for name, sc in compiled.items():
                if rid.startswith((sc.id + "@", name + "@")):
                    by_region[rid] = sc
        who = {}
        for item in PICKS:
            who[item] = [
                {"region": s.region.id, "depth": s.depth, "path": s.path.text() if s.path else None}
                for s in who_can_see(st, item, by_region, home=home)
            ]
        why = {}
        for name, sc in compiled.items():
            why[name] = {item: why_not(st, sc, item, home=home) for item in PICKS}
        scopes = {
            name: {"toml": path.read_text(), "rule": tomllib.loads(path.read_text())}
            for name, path in SCOPES.items()
        }
    receipts = [
        json.loads(line) for line in (Path(home_path) / "audit.jsonl").read_text().splitlines() if line
    ]
    for rc in receipts:
        chain = rc.pop("delegation_chain", None) or [""]
        rc["agent"] = chain[0].split("/")[2] if chain[0].startswith("ratchet://") else ""
        rc["token_id"] = rc.get("token_id", "")[:12]
        try:
            rc["args"] = json.loads(rc.pop("args_digest"))
        except (ValueError, TypeError, KeyError):
            rc["args"] = None
    data = {
        "nodes": nodes,
        "edges": edges,
        "regions": regions,
        "who": who,
        "why": why,
        "scopes": scopes,
        "receipts": receipts,
    }
    Path(out).write_text(json.dumps(data, separators=(",", ":")))
    print(
        len(nodes),
        "nodes",
        len(edges),
        "edges",
        {k: len(v) for k, v in regions.items()},
        Path(out).stat().st_size,
        "bytes",
    )


if __name__ == "__main__":
    main(*sys.argv[1:4])
