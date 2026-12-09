"""A stand-in for ``claude -p`` in the runner's tests: no model, no network, no account.

The tests write a small wrapper as the runner's ``claude`` binary that runs
``python runner_fake_claude.py <control folder> <the arguments the runner passed>``, so nothing about the
test travels in the environment the runner builds. Standard library only: the runner gives Claude Code
no PYTHONPATH, so this file must not import edgewise.

What it does, in order:

1. Records what it was given in ``<control>/calls/<side>-<pid>.json``: its arguments, its whole
   environment, its working folder, the question on stdin, the MCP config, and what its HOME, config
   folder, temp folder and working folder held when it started.
2. Starts a child process standing for its MCP server. It shares the process group, as a real server
   does, and outlives this process unless the runner stops the group. Its pid is in the record.
3. Writes a file into HOME, CLAUDE_CONFIG_DIR, TMPDIR and the working folder, as Claude Code writes its
   own state, so a test can show that the next run starts without them.
4. Plays ``<control>/<side>.jsonl``, where the side is ``open`` when the MCP config names the relate
   server and ``scoped`` when it names edgewise. Each line is a stream-json event, written to stdout and
   flushed, with its ``session_id`` set to the run's own, or one of these:

     {"_sleep": seconds}              wait
     {"_receipt": {"tool", "decision", "nodes"}}
                                      append one audit entry to the scoped server's home, in the form
                                      the Edgewise server writes (edgewise.audit.read_receipts reads it)
     {"_stderr": "text"}              write a line to stderr
     {"_ignore_term": true}           ignore SIGTERM from here on: the runner has to send SIGKILL
     {"_exit": code}                  exit at once with this code

   Blank lines and lines starting with ``#`` are skipped. A side with no script plays nothing and exits 0.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _value(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None


def _listing(folder: str | None) -> list[str] | None:
    if not folder or not os.path.isdir(folder):
        return None
    return sorted(str(p.relative_to(folder)) for p in Path(folder).rglob("*"))


def main() -> int:
    control, args = Path(sys.argv[1]), sys.argv[2:]
    question = sys.stdin.read()
    config_path = _value(args, "--mcp-config")
    config: dict[str, Any] = json.loads(Path(config_path).read_text()) if config_path else {}
    servers = config.get("mcpServers", {})
    side = "open" if "relate" in servers else "scoped"
    session = _value(args, "--session-id") or "no-session"
    scoped_home = None
    if "edgewise" in servers:
        scoped_home = _value(servers["edgewise"].get("args", []), "--home")

    server = subprocess.Popen(  # stands for the MCP server: same process group, outlives us if left
        [sys.executable, "-c", "import time; time.sleep(300)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    record = {
        "side": side,
        "pid": os.getpid(),
        "pgid": os.getpgid(0),
        "server_pid": server.pid,
        "argv": args,
        "env": dict(os.environ),
        "cwd": os.getcwd(),
        "stdin": question,
        "mcp_config": config,
        "at_start": {
            "home": _listing(os.environ.get("HOME")),
            "config": _listing(os.environ.get("CLAUDE_CONFIG_DIR")),
            "tmp": _listing(os.environ.get("TMPDIR")),
            "cwd": _listing(os.getcwd()),
        },
    }
    calls = control / "calls"
    calls.mkdir(exist_ok=True)
    (calls / f"{side}-{os.getpid()}.json").write_text(json.dumps(record))

    for folder, name in (
        (os.environ.get("HOME"), ".claude.json"),
        (os.environ.get("CLAUDE_CONFIG_DIR"), "session.jsonl"),
        (os.environ.get("TMPDIR"), "scratch"),
        (os.getcwd(), "notes.md"),
    ):
        if folder and os.path.isdir(folder):
            Path(folder, name).write_text(session)

    script = control / f"{side}.jsonl"
    lines = script.read_text().splitlines() if script.exists() else []
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        event = json.loads(line)
        if "_sleep" in event:
            time.sleep(float(event["_sleep"]))
        elif "_receipt" in event:
            _receipt(scoped_home, event["_receipt"], session)
        elif "_stderr" in event:
            print(event["_stderr"], file=sys.stderr, flush=True)
        elif "_ignore_term" in event:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        elif "_exit" in event:
            sys.stdout.flush()
            os._exit(int(event["_exit"]))
        else:
            if "session_id" in event:
                event["session_id"] = session
            sys.stdout.write(json.dumps(event) + "\n")
            sys.stdout.flush()
    return 0


def _receipt(home: str | None, receipt: dict[str, Any], session: str) -> None:
    if home is None:
        raise SystemExit("a receipt on a side with no Edgewise home")
    nodes = list(receipt.get("nodes", []))
    entry = {
        "timestamp": time.time(),
        "tool_name": receipt["tool"],
        "decision": receipt.get("decision", "RESULT"),
        "reason_code": receipt.get("reason", "OK"),
        "token_id": "fake-token",
        "delegation_chain": ["ratchet://crew/fake"],
    }
    if entry["decision"] == "RESULT":
        entry["args_digest"] = json.dumps({"session_id": session, "nodes": nodes, "items": len(nodes)})
    Path(home).mkdir(parents=True, exist_ok=True)
    with Path(home, "audit.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")


if __name__ == "__main__":
    sys.exit(main())
