"""A live check of the printed AutoGen config. Not part of the suite (no ``test_`` prefix).

It opens AutoGen's real ``McpWorkbench`` against the real ``edgewise serve`` with a role's own grant,
lists the tools the role sees, calls ``find`` and prints what came back. Run it with an interpreter that
has autogen-agentchat and autogen-ext[mcp] (a throwaway venv, never the project's), giving the command and
the args of the role's printed ``StdioServerParams``::

    /tmp/autogen-probe/venv/bin/python -I tests/live_autogen_check.py \\
        ~/work/edgewise/.venv/bin/edgewise serve --store S.rl --grant G.json --home H [--text "..."]

``--text`` (last, optional) is the find query; the default asks for the pricing decision. Everything
before it is the command and its args, as printed by ``edgewise crew config <crew> --for autogen``.
"""

from __future__ import annotations

import asyncio
import sys

from autogen_ext.tools.mcp import McpWorkbench, StdioServerParams

TEXT = "pricing decision for invoices"


def split(argv: list[str]) -> tuple[str, list[str], str]:
    text = TEXT
    if "--text" in argv:
        at = argv.index("--text")
        text, argv = argv[at + 1], argv[:at]
    return argv[0], argv[1:], text


async def main(command: str, args: list[str], text: str) -> int:
    params = StdioServerParams(command=command, args=args, read_timeout_seconds=60)
    async with McpWorkbench(server_params=params) as workbench:
        tools = await workbench.list_tools()
        print(f"tools the role sees ({len(tools)}): {', '.join(t['name'] for t in tools)}")
        found = await workbench.call_tool("find", arguments={"text": text})
        print(f"find({text!r}) is_error={found.is_error}")
        for part in found.result:
            print(part.content)
        return 1 if found.is_error else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(*split(sys.argv[1:]))))
