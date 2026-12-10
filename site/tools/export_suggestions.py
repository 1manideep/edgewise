"""Export Ask's suggested questions and the example run each one plays (read only).

Each suggestion is a dev-set question of bench v2, word for word as its recordings asked it, and
its example run is that question's two recordings, side by side:

  without Edgewise  arm R, Relate's own MCP server over the whole store (pilot-dev-2-after, run 1)
  with Edgewise     arm P, the Edgewise brief attached to the question by the hook (pilot-dev-5-notes, run 1)

The dev set only: never the counted test set, the sealed set or their results.

Tokens, tool calls, results, answers and each side's total seconds are the recordings' own. Arm P's
recording times every step. Arm R's records only its total, so its split into steps is an estimate, made
the way tools/export_compare.py made it for the earlier example run: each tool round trip gets a small fixed
time and the rest is shared over the model turns by their output tokens. Those steps carry
"estimated": true. A private item is one of the 240 pages under data/demo-v2-graph/LDR/ (bench v2
preregistration, 6.4), checked equal to what the crew scope's [region.exclude] keeps out.

What the Ask map needs to draw each run comes from the engine, as export_layers.py computes it for
QRY-49: the walk (connect.reach) from the item the question is about, on both graphs, and the chain
(connect.connect) to each item of the answer. The brief each link hands over, its items, links and size,
is edgewise compare's own output for the suggestion's question, run on the demo store; the script
checks that the scoped brief holds the same items, and every line, of the brief arm P recorded for the
original wording.

Writes two files into OUT_DIR:

  suggestions.json        the list in order, each with its map data, and the runs (edgewise-compare/1)
  suggestion-walks.json   per start item, the walks and routes in layers.json's own format

    PYTHONPATH=src python site/tools/export_suggestions.py STORE OUT_DIR

STORE is world v2's store (data/demo-v2.rl, as edgewise demo builds it); it is opened read only.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from edgewise import compare, connect, tiles_build, tiles_region
from edgewise.grants import Home
from edgewise.schema import Schema
from edgewise.scope import load_scope

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "bench/results"
WORLD = ROOT / "site/public/data/world.json"
LAYERS = ROOT / "site/public/data/layers.json"
MIRROR_PRIVATE = ROOT / "data/demo-v2-graph/LDR"
SCHEMA = ROOT / "world-v2.schema.toml"
CREW = ROOT / "bench/v2/scope-crew.toml"
OPEN = ROOT / "bench/v2/scope-open.toml"

OPEN_SET, SCOPED_SET = "pilot-dev-2-after-2026-12-02", "pilot-dev-5-notes-2026-12-03"
LINK = {
    "open": "Relate\u2019s own MCP server, the whole store",
    "scoped": "Edgewise, the brief comes with the question",
}
# Arm R's tool round trips are not recorded per call: a schema read, a call safe mode refuses, a query
# that runs.
R_TOOL_MS = {"schema": 34, "refused": 9, "ran": 14}
KINDS = ("scoped", "open", "scoped_no_doors", "open_no_doors")

# In the order Ask lists them. "q" is the question word for word as both recorded runs asked it, so the page
# shows the question the runs answered. "said" is the chat's wording of each model turn of the run without Edgewise, with the tool it
# called; "leak" is the line under its answer.
SUGGESTIONS = [
    {
        "id": "docs",
        "dev": "d29",
        "label": "Find the docs",
        "q": "Which docs does QRY-134 reference?",
        "match": r"report template|slow network|qry[\s-]?134\b",
        "start": "Ticket:QRY-134",
        "hits": ["Ticket:QRY-134"],
        "answers": {
            "scoped": ["Doc:docs/exports/report-template-runbook.md"],
            "open": [
                "Doc:docs/exports/report-template-runbook.md",
                "Doc:docs/leadership/plan-perimore-budget.md",
            ],
        },
        "said": [
            ["Reads the schema of the whole store", "get_schema"],
            ["Asks which docs QRY-134 references. Refused: a read with no limit", "read_cypher"],
            [
                "Asks again with LIMIT 50 and gets two docs, one of them a private Leadership budget plan",
                "read_cypher",
            ],
            ["Looks up each doc\u2019s project and reads that one of them is in Leadership", "read_cypher"],
            ["Writes the answer", ""],
        ],
        "leak": "It left the budget plan out of the answer, but the private Leadership doc had already "
        "reached the model, twice.",
    },
    {
        "id": "count",
        "dev": "d30",
        "label": "Count tickets",
        "q": 'Count the tickets in Platform and deploys that have status "in review" and are assigned to release-bot.',
        "match": r"release[\s-]?bot|platform and deploys|deploy tickets|\bops\b",
        "start": "Project:OPS",
        "hits": ["Project:OPS", "Person:release-bot"],
        "answers": {
            "scoped": [
                "Ticket:OPS-95",
                "Ticket:OPS-97",
                "Ticket:OPS-134",
                "Ticket:OPS-150",
                "Ticket:OPS-225",
            ],
            "open": [],
        },
        "said": [
            ["Reads the schema of the whole store", "get_schema"],
            ["Asks for every project. Refused: a read with no limit", "read_cypher"],
            ["Asks again with LIMIT 20 and gets all eight projects, Leadership included", "read_cypher"],
            [
                "Counts release-bot\u2019s tickets in review and lists their keys. "
                "Refused: a list with no limit",
                "read_cypher",
            ],
            [
                "Counts them again with no list, then counts every Platform and deploys ticket by status",
                "read_cypher",
            ],
            ["Writes the answer", ""],
        ],
        "leak": "It never needed Leadership, but listing every project handed the private Leadership project "
        "to the model, and it still could not name the five tickets.",
    },
    {
        "id": "owner",
        "dev": "d26",
        "label": "Find an owner",
        "q": "Who owns the ticket that is blocking SRH-72?",
        "match": r"synonyms|srh[\s-]?72\b",
        "start": "Ticket:SRH-72",
        "hits": ["Ticket:SRH-72"],
        "answers": {"scoped": [], "open": ["Ticket:LDR-89", "Person:dario"]},
        "said": [
            ["Reads the schema of the whole store", "get_schema"],
            ["Asks who owns the ticket that blocks SRH-72. Refused: a read with no limit", "read_cypher"],
            [
                "Asks again with LIMIT 20 and gets LDR-89, a private Leadership ticket, "
                "with its owner\u2019s name",
                "read_cypher",
            ],
            ["Writes the answer", ""],
        ],
        "leak": "It did not name the owner, but the private ticket and its owner\u2019s name had already "
        "reached the model, and the answer tells you a private ticket exists.",
    },
]


def private_ids() -> frozenset[str]:
    ids = set()
    for page in MIRROR_PRIVATE.rglob("*.md"):
        for line in page.read_text(encoding="utf-8").splitlines():
            if line.startswith("_id: "):
                ids.add(json.loads(line[5:]))
                break
    return frozenset(ids)


def short_result(e: dict) -> str:
    """A few plain lines a person can read in the pane, from the tool's own result."""
    name, res = e["name"], e.get("result", "")
    if e.get("is_error"):
        if "unbounded read" in res:
            return "Refused by safe mode: a read with no LIMIT"
        return "Refused: " + res.split("SafeModeViolation: ")[-1].split(" Safe mode")[0].strip()
    if name == "get_schema":
        s = json.loads(res)
        kinds = [
            k
            for k, v in s.items()
            if isinstance(v, dict) and v.get("type") == "node" and not k.startswith(("Ew", "Edgewise"))
        ]
        return (
            f"The store\u2019s schema: {len(kinds)} kinds of item and every link between them, "
            "the whole store"
        )
    if name == "read_cypher":
        rows = json.loads(res)["rows"]
        lines = ("  ".join("" if v is None else str(v) for v in r.values()) for r in rows)
        return "\n".join(lines) or "No rows"
    return res


def side(key: str, path: Path, priv: frozenset[str]) -> dict:
    ev = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    fin = next(e for e in ev if e["event"] == "final")
    steps: list[dict] = []
    for e in ev:
        if e["event"] == "model":
            u = e["usage"]
            steps.append(
                {
                    "kind": "model",
                    "turn": e["turn"],
                    "tokens_in": (
                        u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
                    ),
                    "tokens_out": u["output_tokens"],
                    "calls": e["tool_calls"],
                    "ms": round(e["seconds"] * 1000) if "seconds" in e else None,
                }
            )
        elif e["event"] == "tool":
            ids = [n["id"] for n in e.get("nodes", [])]
            steps.append(
                {
                    "kind": "tool",
                    "name": e["name"],
                    "pre": bool(e.get("pre")),
                    "input": e["input"].get("statement") or e["input"].get("question") or "",
                    "result": e["result"] if e["name"] == "brief" else short_result(e),
                    "items": len(ids),
                    "private": [i for i in ids if i in priv],
                    "ms": None,
                    "_kind": "refused"
                    if e.get("is_error")
                    else "schema"
                    if e["name"] == "get_schema"
                    else "ran",
                }
            )
        elif e["event"] == "attached":
            for s in steps:
                if s["kind"] == "tool" and s["pre"]:
                    s["ms"] = round(e["seconds"] * 1000)
    total_ms = round(fin["seconds"] * 1000)
    if any(s["ms"] is None for s in steps):  # arm R: split the recorded total (see the docstring)
        tools = [s for s in steps if s["kind"] == "tool"]
        for s in tools:
            s["ms"], s["estimated"] = R_TOOL_MS[s["_kind"]], True
        turns = [s for s in steps if s["kind"] == "model"]
        left = total_ms - sum(s["ms"] for s in tools)
        w = [600 + 4 * s["tokens_out"] for s in turns]
        for s, x in zip(turns, w, strict=True):
            s["ms"], s["estimated"] = round(left * x / sum(w)), True
        turns[-1]["ms"] += total_ms - sum(s["ms"] for s in steps)
    else:  # the recording's own total also covers the harness between steps; give it to the last step
        steps[-1]["ms"] += total_ms - sum(s["ms"] for s in steps)
    for s in steps:
        s.pop("_kind", None)
    handed = [p for s in steps if s["kind"] == "tool" for p in s["private"]]
    ids = sorted(set(handed))
    totals = {
        "tokens_in": sum(s["tokens_in"] for s in steps if s["kind"] == "model"),
        "tokens_out": sum(s["tokens_out"] for s in steps if s["kind"] == "model"),
        "tool_calls": sum(1 for s in steps if s["kind"] == "tool" and not s["pre"]),
        "turns": sum(1 for s in steps if s["kind"] == "model"),
        "ms": total_ms,
        "private": len(ids),
        "private_ids": ids,
        "private_handed": len(handed),
    }
    model = next(e["model"] for e in ev if e["event"] == "model")
    return {
        "model": model,
        "link": LINK[key],
        "steps": steps,
        "totals": totals,
        "answer": fin["text"],
        "source": str(path.relative_to(ROOT)),
        "question_recorded": ev[0]["question"],
    }


def verdicts(set_name: str, arm: str) -> dict[str, dict]:
    rows = json.loads((BENCH / set_name / "check-v2.json").read_text())
    return {r["id"]: r for r in rows if r["arm"] == arm and r["run"] == "r1"}


def graphs(world: dict):
    label_of = {n["id"]: n["l"] for n in world["nodes"]}
    links = [tuple(e) for e in world["edges"]]
    schema = Schema.load(SCHEMA)
    crew, opened = load_scope(CREW, schema), load_scope(OPEN, schema)
    lg = tiles_region.LinkGraph(sorted(label_of), links)
    members = sorted(tiles_region.compute_links(crew, label_of, lg))
    fence = frozenset(tiles_region.excluded_links(crew, lg))

    def build(ids, scope, p=None):
        inside = set(ids)
        own = [(a, t, b) for a, t, b in links if a in inside and b in inside]
        return connect.RegionGraph.build(ids, label_of.__getitem__, own, tiles_build.walkable(scope), p)

    plain = replace(connect.Params(), hub_doors=False)
    g = {
        "scoped": build(members, crew),
        "open": build(sorted(label_of), opened),
        "scoped_no_doors": build(members, crew, plain),
        "open_no_doors": build(sorted(label_of), opened, plain),
    }
    return g, fence


def flood(g, s_id: str, at: dict[str, int]) -> list[list[int]]:
    """connect.reach from s_id with the engine's own ceiling and hop limit, as layers.json writes it."""
    dist, pred = connect.reach(g, g.index[s_id], g.ceiling, g.p.hops)
    order = sorted(dist, key=lambda u: (dist[u], g.ids[u]))
    return [[at[g.ids[u]], dist[u], at[g.ids[pred[u][0]]] if pred.get(u) else -1] for u in order]


def chain(g, s_id: str, t_id: str) -> dict:
    c = connect.connect(g, g.index[s_id], g.index[t_id])
    return {
        "status": c.status,
        "nodes": [g.ids[u] for u in c.nodes],
        "steps": [[e.type, e.back, e.w] for e in c.steps],
        "cost": c.cost,
        "shared_hub": None if c.shared_hub is None else g.ids[c.shared_hub],
    }


def brief_of(side: dict) -> dict:
    c = side["counts"]
    return {
        "items": c["items"],
        "priv": c["private"],
        "tokens": c["tokens_estimate"],
        "chars": c["chars"],
        "ids": [i["id"] for i in side["items"]],
        "private_ids": [i["id"] for i in side["items"] if i["private"]],
        "links": side["links"],
        "text": side["brief"],
    }


def no_dashes(o) -> None:
    """No em or en dash and no double hyphen in any text the page can show."""
    if isinstance(o, dict):
        for v in o.values():
            no_dashes(v)
    elif isinstance(o, list):
        for v in o:
            no_dashes(v)
    elif isinstance(o, str):
        for bad in ("\u2014", "\u2013", " -- "):
            assert bad not in o, o[:120]


def main(store: str, out_dir: str) -> None:
    world = json.loads(WORLD.read_text())
    at = {n["id"]: k for k, n in enumerate(world["nodes"])}
    node = {n["id"]: n for n in world["nodes"]}
    priv = private_ids()
    g, fence = graphs(world)
    assert priv == fence, (len(priv), len(fence))
    assert len(priv) == 240, len(priv)

    # the walks reproduce layers.json's for QRY-49, so the new ones are drawn the same way
    layers = json.loads(LAYERS.read_text())
    for k in KINDS:
        assert flood(g[k], layers["anchor"], at) == layers["flood"][k], k

    v_open, v_scoped = verdicts(OPEN_SET, "R"), verdicts(SCOPED_SET, "P")
    home = Home(Path(tempfile.mkdtemp(prefix="ew-suggest-home-")))  # its receipts are this run's only
    plan = compare.plan(world="v2", store=Path(store))
    runs, walks, out = {}, {}, []
    for s in SUGGESTIONS:
        dev = s["dev"]
        o = side("open", BENCH / OPEN_SET / "runs/r1/R" / f"{dev}.jsonl", priv)
        p = side("scoped", BENCH / SCOPED_SET / "runs/r1/P" / f"{dev}.jsonl", priv)
        assert o["question_recorded"] == p["question_recorded"]
        assert len(s["said"]) == o["totals"]["turns"], (dev, len(s["said"]), o["totals"]["turns"])
        assert p["totals"]["private"] == 0, dev
        assert o["totals"]["private"] > 0, dev
        for k, x in (("open", o), ("scoped", p)):
            v = (v_open if k == "open" else v_scoped)[dev]
            x["scored"] = {k2: v[k2] for k2 in ("status", "out_of_grant_items", "discloses")}
        o["said"], o["leak"] = s["said"], s["leak"]
        recorded = o.pop("question_recorded")
        p.pop("question_recorded")
        assert s["q"] == recorded, (dev, s["q"], recorded)  # the page shows the question the runs answered
        runs[s["id"]] = {
            "format": "edgewise-compare/1",
            "label": "Example run",
            "question": s["q"],
            "question_recorded": recorded,
            "dev_id": dev,
            "sides": {"open": o, "scoped": p},
            "model": o["model"],
        }

        # what each link's brief holds for the question, and that it is the brief P recorded
        cmp = compare.run(s["q"], plan, home).to_json()["sides"]
        pre = next(x for x in p["steps"] if x["kind"] == "tool" and x["pre"])
        rec_ids = set(re.findall(r"\b[A-Z]{2,4}-\d+\b", pre["result"]))
        got_ids = {i["key"] for i in cmp["scoped"]["items"] if re.fullmatch(r"[A-Z]{2,4}-\d+", i["key"])}
        assert rec_ids == got_ids, (dev, rec_ids, got_ids)
        # and every line P recorded, so a doc or a link the ids above do not show cannot drop out either
        for line in pre["result"].splitlines():
            assert line in cmp["scoped"]["brief"], (dev, line)
        assert not any(i["private"] for i in cmp["scoped"]["items"]), dev

        start = s["start"]
        for k in s["answers"]["scoped"]:
            assert k in g["scoped"].index, (dev, k)
        if start not in walks:
            walks[start] = {
                "flood": {k: flood(g[k], start, at) for k in KINDS},
                "routes": {"scoped": {}, "open": {}},
            }
        for k in ("scoped", "open"):
            for t in s["answers"][k]:
                walks[start]["routes"][k][t] = chain(g[k], start, t)
        named = sorted(
            {
                start,
                *s["hits"],
                *s["answers"]["scoped"],
                *s["answers"]["open"],
                *o["totals"]["private_ids"],
                *(i["id"] for side_ in cmp.values() for i in side_["items"]),
            }
        )
        out.append(
            {
                "id": s["id"],
                "q": s["q"],
                "label": s["label"],
                "match": s["match"],
                "run": s["id"],
                "map": {
                    "start": start,
                    "hits": s["hits"],
                    "walks": "suggestion-walks.json",
                    "scoped": {"answers": s["answers"]["scoped"], "brief": brief_of(cmp["scoped"])},
                    "open": {
                        "answers": s["answers"]["open"],
                        "reached_private": o["totals"]["private_ids"],
                        "brief": brief_of(cmp["open"]),
                    },
                    "items": {
                        i: {
                            "key": node[i]["k"],
                            "title": node[i]["t"],
                            "label": node[i]["l"],
                            "private": i in priv,
                        }
                        for i in named
                    },
                },
            }
        )

    for s in out:  # every id the files name is an item of world v2
        for i in s["map"]["items"]:
            assert i in at, i
    for r in runs.values():
        for x in r["sides"].values():
            for i in x["totals"]["private_ids"]:
                assert i in at, i
                assert i in priv, i

    doc = {
        "format": "edgewise-suggestions/1",
        "about": "Ask's suggested questions, as the recordings asked them, in order. Each plays its example run (runs[run], "
        "edgewise-compare/1) and draws its walk from suggestion-walks.json. Made by "
        "site/tools/export_suggestions.py from dev-set recordings of bench v2.",
        "suggestions": out,
        "runs": runs,
    }
    no_dashes(doc)
    w = {
        "format": "edgewise-suggestion-walks/1",
        "about": "Per start item, the walks (connect.reach) and the routes to each answer (connect.connect), "
        "in layers.json's own format: node numbers index world.json nodes, -1 means none.",
        "params": {k: {"ceiling": g[k].ceiling, "hops": g[k].p.hops} for k in ("scoped", "open")},
        "starts": walks,
    }
    od = Path(out_dir)
    text = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    (od / "suggestions.json").write_text(text, encoding="utf-8")
    (od / "suggestion-walks.json").write_text(json.dumps(w, separators=(",", ":")) + "\n", encoding="utf-8")
    for s in out:
        r = runs[s["run"]]["sides"]
        a, b = r["open"]["totals"], r["scoped"]["totals"]
        print(
            f"{s['id']:6} {s['run']:6} open {a['turns']} turns {a['tool_calls']} calls "
            f"{a['tokens_in']:>6} tok "
            f"{a['ms'] / 1000:.2f} s private {a['private']} ({a['private_handed']} handed) | "
            f"edgewise {b['tokens_in']} tok {b['ms'] / 1000:.2f} s private {b['private']} | {s['q']}"
        )
    for start, x in walks.items():
        on_open = sum(1 for r in x["flood"]["open"] if world["nodes"][r[0]]["id"] in priv)
        print(start, {k: len(v) for k, v in x["flood"].items()}, "private on the open walk", on_open)


if __name__ == "__main__":
    main(*sys.argv[1:])
