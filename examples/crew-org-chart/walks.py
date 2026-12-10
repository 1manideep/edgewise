"""Scripted walks for the crew org chart example: each role calls Edgewise's MCP tools the way
its agent would, through the exact server its printed config starts (``edgewise serve --store --grant
--home``, over stdio, with the MCP Python SDK that CrewAI's and LangGraph's adapters use).

The calls are scripted, not chosen by a model: no llm runs and nothing is paid for. What they leave is
real: every call goes through the gate and leaves a receipt in the home's audit chain, which is what
``edgewise crew drift`` reads. Contractor agent's grant allows find and answer only, so its walk is refused by
the gate, as an agent's would be.

    python examples/crew-org-chart/walks.py [--home <home>] [--crew product-crew]

The home defaults to $EDGEWISE_HOME, as for ``edgewise`` itself.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from edgewise import Home, crew

ID = re.compile(r"\b(?:Project|Ticket|Commit|Decision|Doc|Person):[A-Za-z0-9_/-]+(?:\.[A-Za-z0-9_-]+)*")
SESSION = re.compile(r"\bsession (s-[0-9a-z-]+|[0-9a-f-]{8,})")

# Per role: what it asks, as (tool, arguments). "{n}" is the n-th node id the walk has been shown so far,
# so a step can follow from what an earlier step returned, as an agent would.
#
# Each find's five hits must be the same on every build of world v2. A build embeds its texts on the
# machine it runs on, and two builds with the same graph digest can differ in the fourth decimal place:
# between the store the counted bench ran on (built Dec 2) and a fresh build on Linux x86, the cosines of
# Product agent's find moved by up to 1.1e-4. Its text was once "pricing decision for invoices", and its
# fifth hit was a tie, 1.2e-5 apart in cosine, between a Billing decision (D-279) and an Accounts and
# sign-in one (D-193): the ratchet proposed starting from Billing alone on one store (347 nodes) and from
# both projects on the other (705). tests/test_crew_example_finds.py holds every find here to the same
# hits under noise about four times the largest shift measured.
SCRIPT: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "product": [
        ("find", {"text": "invoice pricing decision", "labels": ["Decision"]}),
        ("walk", {"node": "{0}", "types": ["CITES"]}),
        ("walk", {"node": "{0}", "types": ["DECIDED_IN"]}),
        ("answer", {"text": "The invoice pricing decision and the docs it cites.", "cites": ["{0}", "{1}"]}),
    ],
    "qa": [
        ("find", {"text": "export to CSV fails", "labels": ["Ticket"]}),
        ("walk", {"node": "{0}", "types": ["DUPLICATES"]}),
        ("walk", {"node": "{0}", "types": ["FIXES"]}),
        ("answer", {"text": "The CSV export ticket, its duplicates and what fixes it.", "cites": ["{0}"]}),
    ],
    "contractor": [
        ("find", {"text": "how to reset a password", "labels": ["Doc"]}),
        ("walk", {"node": "{0}"}),  # not in Contractor agent's grant: the gate refuses it
        ("answer", {"text": "The help doc on resetting a password.", "cites": ["{0}"]}),
    ],
}


def server_for(home: Home, rec: dict[str, Any], key: str) -> StdioServerParameters:
    """The server the role's printed config starts: the same command and arguments."""
    role = rec["roles"][key]
    args = crew.serve_args(rec["store_path"], role["grant_file"], home)
    command = shutil.which("edgewise")
    if command is None:  # no entry point on PATH: run the same CLI module with this Python
        command, args = sys.executable, ["-m", "edgewise.cli", *args]
    env = {k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "PYTHONPATH", "EDGEWISE_MODEL_CACHE")}
    return StdioServerParameters(command=command, args=args, env=env)


def fill(value: Any, seen: Sequence[str]) -> Any:
    if isinstance(value, str):
        return re.sub(
            r"\{(\d+)\}", lambda m: seen[int(m.group(1))] if int(m.group(1)) < len(seen) else "", value
        )
    if isinstance(value, list):
        return [fill(v, seen) for v in value if fill(v, seen) != ""]
    return value


async def walk_role(home: Home, rec: dict[str, Any], key: str) -> None:
    seen: list[str] = []
    session: str | None = None
    log = (home.root / "walks-serve.log").open("a", encoding="utf-8")  # the servers' own log lines
    async with (
        stdio_client(server_for(home, rec, key), errlog=log) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        for tool, template in SCRIPT[key]:
            args = {k: fill(v, seen) for k, v in template.items()}
            if session is not None and tool in ("find", "walk", "answer"):
                args["session"] = session
            result = await client.call_tool(tool, args)
            text = "".join(getattr(c, "text", "") for c in result.content)
            if result.is_error:
                print(f"  {key:<10} {tool:<7} refused: {text.strip().splitlines()[0]}")
                continue
            for node in ID.findall(text):
                if node not in seen:
                    seen.append(node)
            m = SESSION.search(text)
            if m and session is None:
                session = m.group(1)
            shown = ", ".join(ID.findall(text)[:3])
            print(f"  {key:<10} {tool:<7} ok: {shown or text.strip().splitlines()[0][:80]}")
    log.close()


async def main(argv: Sequence[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    env_home = os.environ.get("EDGEWISE_HOME")
    ap.add_argument("--home", type=Path, default=Path(env_home) if env_home else None)
    ap.add_argument("--crew", default="product-crew")
    a = ap.parse_args(argv)
    if a.home is None:
        raise SystemExit("Name the crew's home: --home <folder>, or set EDGEWISE_HOME.")
    home = Home(a.home)
    rec = crew.load_record(home, a.crew)
    if rec is None:
        raise SystemExit(f"No crew {a.crew} in {a.home}: run edgewise crew import first.")
    for key in sorted(SCRIPT):
        if key in rec["roles"]:
            await walk_role(home, rec, key)


if __name__ == "__main__":
    asyncio.run(main())
