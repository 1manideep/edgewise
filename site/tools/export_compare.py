"""Write site/public/data/compare-runs.json: one run object in the edgewise-compare/1 shape.

The site no longer plays this file: Ask and Compare play the suggestions' runs in data/suggestions.json
(tools/export_suggestions.py), which have the same shape, and nothing on the site reads this file, so it is
no longer kept in public/data. This tool stays as the reference for that shape and for how an arm R
recording's total is split into steps.

The values come from two bench recordings of the dev question d27 ("Which tickets is QRY-49 blocked by?"),
read only, on world v2 (store digest fb42acb1):

  without Edgewise  arm R, Relate's own MCP server over the whole store
                    bench/results/pilot-dev-2-after-2026-12-02/runs/r1/R/d27.jsonl
  with Edgewise     arm P, the Edgewise brief attached to the question by the hook, crew region
                    bench/results/pilot-dev-5-notes-2026-12-03/runs/r1/P/d27.jsonl

Tokens, tool calls, results, answers and each side's total seconds are the recording's own. Arm P's
recording times every step. Arm R's records only its total (3.176 s), so its split into steps is an
estimate: each tool round trip gets a small fixed time and the rest is shared over the model turns by
their output tokens. Those steps carry "estimated": true.

The shape (format "edgewise-compare/1") is the one a live run would hand back:
  { format, label, question, model, sides: { open, scoped } }
  side = { model, link, steps: [step], totals: {tokens_in, tokens_out, tool_calls, ms, private}, answer }
  step = { kind: "model" | "tool", ms, ... }
    model: { turn, tokens_in, tokens_out, calls: [tool names] }
    tool:  { name, input, result, items, private: [ids] }

    python3 site/tools/export_compare.py [bench results dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent
BENCH = Path(sys.argv[1]) if len(sys.argv) > 1 else SITE.parent / "bench/results"
OUT = SITE / "public/data/compare-runs.json"
SRC = {
    "open": "pilot-dev-2-after-2026-12-02/runs/r1/R/d27.jsonl",
    "scoped": "pilot-dev-5-notes-2026-12-03/runs/r1/P/d27.jsonl",
}
APOS = chr(0x2019)  # the typographic apostrophe the page uses
LINK = {
    "open": f"Relate{APOS}s own MCP server, the whole store",
    "scoped": "Edgewise, the brief comes with the question",
}
# Arm R's tool round trips (not recorded per call): schema read, the refused query, the query that ran.
R_TOOL_MS = [34, 9, 14]


def private(node_id: str) -> bool:
    return node_id.startswith("Ticket:LDR") or node_id == "Project:LDR"


def short_result(e: dict) -> str:
    """A few plain lines a person can read in the pane, from the tool's own result."""
    name, res = e["name"], e.get("result", "")
    if e.get("is_error"):
        if "unbounded read" in res:
            return "Refused by safe mode: a read with no LIMIT"
        return "Refused: " + res.split("SafeModeViolation: ")[-1].split(" Safe mode")[0].strip()
    if name == "get_schema":
        schema = json.loads(res)
        kinds = [
            k
            for k, v in schema.items()
            if isinstance(v, dict) and v.get("type") == "node" and not k.startswith(("Ew", "Edgewise"))
        ]
        tail = "kinds of item and every link between them, the whole store"
        return f"The store{APOS}s schema: {len(kinds)} {tail}"
    if name == "read_cypher":
        rows = json.loads(res)["rows"]
        return "\n".join(f"{r['b.key']}  {r['b.title']}" for r in rows)
    return res


def split_estimate(steps: list[dict], total_ms: int) -> None:
    """Arm R records only its total: give each tool a fixed time and share the rest over the turns."""
    tools = [s for s in steps if s["kind"] == "tool"]
    for s, ms in zip(tools, R_TOOL_MS[: len(tools)], strict=True):
        s["ms"], s["estimated"] = ms, True
    turns = [s for s in steps if s["kind"] == "model"]
    left = total_ms - sum(R_TOOL_MS[: len(tools)])
    weights = [600 + 4 * s["tokens_out"] for s in turns]
    for s, w in zip(turns, weights, strict=True):
        s["ms"], s["estimated"] = round(left * w / sum(weights)), True
    turns[-1]["ms"] += total_ms - sum(s["ms"] for s in steps)


def side(key: str) -> dict:
    with open(BENCH / SRC[key]) as f:
        ev = [json.loads(line) for line in f]
    fin = next(e for e in ev if e["event"] == "final")
    steps: list[dict] = []
    for e in ev:
        if e["event"] == "model":
            u = e["usage"]
            tokens_in = u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
            steps.append(
                {
                    "kind": "model",
                    "turn": e["turn"],
                    "tokens_in": tokens_in,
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
                    "result": short_result(e) if e["name"] != "brief" else e["result"],
                    "items": len(ids),
                    "private": [i for i in ids if private(i)],
                    "ms": None,
                }
            )
        elif e["event"] == "attached":
            # the hook's work before Claude starts: find the brief and attach it
            for s in steps:
                if s["kind"] == "tool" and s["pre"]:
                    s["ms"] = round(e["seconds"] * 1000)
    total_ms = round(fin["seconds"] * 1000)
    if any(s["ms"] is None for s in steps):
        split_estimate(steps, total_ms)
    else:
        # the recording's own total also covers the harness between steps; give it to the last step
        steps[-1]["ms"] += total_ms - sum(s["ms"] for s in steps)
    priv = sorted({p for s in steps if s["kind"] == "tool" for p in s["private"]})
    totals = {
        "tokens_in": sum(s["tokens_in"] for s in steps if s["kind"] == "model"),
        "tokens_out": sum(s["tokens_out"] for s in steps if s["kind"] == "model"),
        "tool_calls": sum(1 for s in steps if s["kind"] == "tool" and not s["pre"]),
        "ms": total_ms,
        "private": len(priv),
        "private_ids": priv,
    }
    model = next(e["model"] for e in ev if e["event"] == "model")
    return {
        "model": model,
        "link": LINK[key],
        "steps": steps,
        "totals": totals,
        "answer": fin["text"],
        "source": "bench/results/" + SRC[key],
    }


def main() -> None:
    out = {
        "format": "edgewise-compare/1",
        "label": "Example run",
        "question": "Which tickets is QRY-49 blocked by?",
        "sides": {"open": side("open"), "scoped": side("scoped")},
    }
    out["model"] = out["sides"]["open"]["model"]
    with open(OUT, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("open", out["sides"]["open"]["totals"], "\nscoped", out["sides"]["scoped"]["totals"])


if __name__ == "__main__":
    main()
