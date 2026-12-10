"""Record the live service's answers, for the page to show when the hosted service does not answer.

The hosted live service (https://edgewise-api.manideep.info) stops when it is idle. A visitor who meets it asleep
still gets a real answer: one of these recordings, labelled Recorded, with the date and the question it was
recorded for. Nothing in the two files is written by hand. This script starts the same service the VM runs
(python -m edgewise.runner live, src/edgewise/runner/live.py) on world v2, on a free port of 127.0.0.1, with a
fresh state folder, and keeps what it answered, byte for byte as JSON:

  recorded-briefs.json     GET /api/brief?q=<question> for each question in QUESTIONS, and the ledger receipt
                           of each answer (GET /api/brief/runs/<run>)
  recorded-receipts.json   GET /api/fence/receipts?limit=200 and GET /api/fence, taken after those questions
                           and a few tool calls on the scoped MCP link (a find for QRY-49, a walk from it, and a walk on
                           Ticket:LDR-13, which the fence answers as an unknown id)

The service runs on a copy of STORE in a temporary folder, opened read only; the copy, the state folder and its
key are deleted at the end. The MCP calls need the mcp package (it is in the project's venv); without it they
are skipped and the receipts say so in "about".

    PYTHONPATH=src python site/tools/export_recorded.py data/demo-v2.rl site/public/data
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

COMMAND = "PYTHONPATH=src python site/tools/export_recorded.py data/demo-v2.rl site/public/data"

# README's question, Ask's three suggestions (site/public/data/suggestions.json), the questions judges typed,
# then a spread over the seven public projects with real keys from site/public/data/world.json: for each, one
# "which tickets is X blocked by?" (a ticket with blockers) and one "who owns X?" or "which docs does X
# reference?" (a ticket with references), so most typed questions find a recording close to them.
QUESTIONS = [
    "which tickets is QRY-49 blocked by?",
    "Which docs does QRY-134 reference?",
    'Count the tickets in Platform and deploys that have status "in review" and are assigned to release-bot.',
    "Who owns the ticket that is blocking SRH-72?",
    "Who can see LDR-13?",
    "What decisions cite the Billing retry doc?",
    "What fixes QRY-49?",
    "Why is the audit log export ignoring the date filter?",
    "QRY-49 is stuck, what is in its way?",
    "which tickets is QRY-179 blocked by?",
    "which docs does QRY-126 reference?",
    "which tickets is OPS-28 blocked by?",
    "who owns OPS-115?",
    "which tickets is IDN-84 blocked by?",
    "which docs does IDN-165 reference?",
    "which tickets is LNT-170 blocked by?",
    "which docs does LNT-89 reference?",
    "which tickets is TLY-92 blocked by?",
    "who owns TLY-124?",
    "which tickets is SRH-21 blocked by?",
    "which docs does SRH-150 reference?",
    "which tickets is HLP-60 blocked by?",
    "who owns HLP-138?",
    "What fixes OPS-85?",
    "Who reviewed the fix for TLY-109?",
    "What decisions were made about the billing email?",
    "Which tickets reference the billing email runbook?",
    "Who works on the search synonyms?",
    "What is blocking the payment retry work?",
    "Who owns the report filter tickets?",
]

MCP_CALLS = [
    ("find", {"text": "QRY-49"}),   # the walk below may start only from an id the session was given
    ("walk", {"node": "Ticket:QRY-49", "types": ["BLOCKS"]}),
    ("walk", {"node": "Ticket:LDR-13"}),
]

MCP_CLIENT = r"""
import asyncio, json, sys
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def drive(url, calls):
    out = []
    async with streamable_http_client(url) as (read, write, *_):
        async with ClientSession(read, write) as s:
            await s.initialize()
            for tool, args in calls:
                r = await s.call_tool(tool, args)
                out.append({"tool": tool, "args": args, "error": bool(r.is_error),
                            "text": "\n".join(c.text for c in r.content if getattr(c, "type", "") == "text")})
    return out

print(json.dumps(asyncio.run(drive(sys.argv[1], json.loads(sys.argv[2])))))
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(base: str, path: str) -> tuple[int, object]:
    try:
        with urllib.request.urlopen(base + path, timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    store, out = Path(argv[0]), Path(argv[1])
    if not store.is_file():
        print(f"no store at {store}", file=sys.stderr)
        return 2
    work = Path(tempfile.mkdtemp(prefix="edgewise-recorded-"))
    proc = None
    try:
        copy = work / "demo-v2.rl"
        shutil.copyfile(store, copy)
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "HF_HUB_OFFLINE": "1"}
        log = (work / "service.log").open("wb")
        proc = subprocess.Popen(
            [sys.executable, "-m", "edgewise.runner", "live", "--store", str(copy), "--state", str(work / "state"),
             "--port", str(port), "--brief-per-minute", "1000"],
            env=env, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 180
        while True:
            try:
                status, body = get(base, "/api/live/health")
                if status == 200 and isinstance(body, dict) and body.get("ready") is True:
                    break
            except OSError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                print((work / "service.log").read_text(errors="replace")[-3000:], file=sys.stderr)
                print("the live service did not start", file=sys.stderr)
                return 1
            time.sleep(0.5)

        briefs = []
        for q in QUESTIONS:
            status, body = get(base, "/api/brief?q=" + urllib.parse.quote(q))
            if status != 200 or not isinstance(body, dict) or body.get("format") != "edgewise-brief/1":
                print(f"{q!r}: {status} {body}", file=sys.stderr)
                return 1
            rs, receipt = get(base, body["ledger"])
            if rs != 200:
                print(f"{q!r}: ledger {rs}", file=sys.stderr)
                return 1
            briefs.append({"q": q, "brief": body, "receipt": receipt})
            print(f"  {len(body['sides']['scoped']['items']):3d} scoped items  {q}")

        mcp_note = ""
        try:
            import mcp  # noqa: F401
        except ImportError:
            mcp_note = " The scoped MCP link was not called: the mcp package is not installed."
        if not mcp_note:
            rc = subprocess.run([sys.executable, "-c", MCP_CLIENT, base + "/mcp/scoped", json.dumps(MCP_CALLS)],
                                capture_output=True, text=True, timeout=180)
            if rc.returncode != 0:
                print(rc.stderr[-2000:], file=sys.stderr)
                return 1
            for c in json.loads(rc.stdout.strip().splitlines()[-1]):
                print(f"  mcp {c['tool']} {json.dumps(c['args'])}: {c['text'].splitlines()[0][:90] if c['text'] else ''}")

        rs, receipts = get(base, "/api/fence/receipts?limit=200")
        fs, fence = get(base, "/api/fence")
        if rs != 200 or fs != 200 or not isinstance(receipts, dict) or receipts.get("chain") != "ok":
            print(f"receipts {rs}, fence {fs}", file=sys.stderr)
            return 1
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.mkdir(parents=True, exist_ok=True)
        about = ("Real answers of the live service (src/edgewise/runner/live.py) on world v2, recorded from a local "
                 "run with a fresh ledger, for the page to show, labelled Recorded, when the hosted service does "
                 "not answer. Nothing here is written by hand.")
        (out / "recorded-briefs.json").write_text(json.dumps({
            "format": "edgewise-recorded-briefs/1",
            "about": about + " Each entry: the question, the /api/brief answer as it came, and its ledger receipt "
                             "(/api/brief/runs/<run>).",
            "recorded_at": when,
            "command": COMMAND,
            "briefs": briefs,
        }, ensure_ascii=False, separators=(",", ":")) + "\n")
        (out / "recorded-receipts.json").write_text(json.dumps({
            "format": "edgewise-recorded-receipts/1",
            "about": about + " The ledger after the questions of recorded-briefs.json and "
                             + ("three tool calls on the scoped MCP link (a find for QRY-49, a walk from it, a walk on "
                                "Ticket:LDR-13). " if not mcp_note else "")
                             + "receipts is /api/fence/receipts?limit=200 as it came, fence is /api/fence." + mcp_note,
            "recorded_at": when,
            "command": COMMAND,
            "receipts": receipts,
            "fence": fence,
        }, ensure_ascii=False, separators=(",", ":")) + "\n")
        for name in ("recorded-briefs.json", "recorded-receipts.json"):
            print(f"wrote {out / name} ({(out / name).stat().st_size:,} bytes)")
        return 0
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
