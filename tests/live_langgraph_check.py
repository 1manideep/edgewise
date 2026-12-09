"""A live check of the printed LangGraph config. Not part of the suite (no ``test_`` prefix).

It opens LangChain's real ``MultiServerMCPClient`` with the connection dict exactly as the printed block
has it (``"transport": "stdio"``), against the real ``edgewise serve`` with a role's own grant, lists the
tools the role sees, calls ``find`` and prints what came back. No model and no API key: only the client
and its tools. Run it with an interpreter that has langchain-mcp-adapters (a throwaway venv, never the
project's), giving the command and the args of the role's printed connection::

    /tmp/langgraph-probe/venv/bin/python -I tests/live_langgraph_check.py \\
        edgewise serve --store S.rl --grant G.json --home H \\
        [--text "..."] [--call TOOL '{"arg": "value"}']

``--text`` (optional) is the find query; the default asks for the pricing decision. ``--call`` (optional,
repeatable) also calls another tool by name with a JSON object, to show what the framework surfaces when
the role's grant refuses it. Everything before the first option is the command and its args, as printed by
``edgewise crew config <crew> --for langgraph``. Exits 1 if find fails or is missing.
"""

from __future__ import annotations

import asyncio
import json
import sys

from langchain_mcp_adapters.client import MultiServerMCPClient

TEXT = "pricing decision for invoices"


def split(argv: list[str]) -> tuple[str, list[str], str, list[tuple[str, dict]]]:
    text, calls = TEXT, []
    while any(a in ("--text", "--call") for a in argv):
        at = max(i for i, a in enumerate(argv) if a in ("--text", "--call"))
        if argv[at] == "--text":
            text = argv[at + 1]
        else:
            calls.insert(0, (argv[at + 1], json.loads(argv[at + 2])))
        argv = argv[:at]
    return argv[0], argv[1:], text, calls


async def main(command: str, args: list[str], text: str, calls: list[tuple[str, dict]]) -> int:
    client = MultiServerMCPClient(
        {"edgewise-check": {"command": command, "args": args, "transport": "stdio"}}
    )
    tools = await client.get_tools(server_name="edgewise-check")
    by_name = {t.name: t for t in tools}
    print(f"tools the role sees ({len(tools)}): {', '.join(by_name)}")
    failed = False
    for name, arguments in [("find", {"text": text}), *calls]:
        print(f"{name}({json.dumps(arguments)})")
        if name not in by_name:
            print(f"  no tool named {name} in the list")
            failed = failed or name == "find"
            continue
        try:
            print(await by_name[name].ainvoke(arguments))
        except Exception as e:  # what the framework surfaces for a refusal or an error
            print(f"  raised {type(e).__name__}: {e}")
            failed = failed or name == "find"
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(*split(sys.argv[1:]))))
