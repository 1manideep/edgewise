"""Run the README's quick start against an installed edgewise and time every step.

Run it with the Python of the environment you want to check, from an empty folder, so nothing in a
repository checkout can help:

    python quickstart_check.py --workdir /tmp/empty

Each step prints its seconds. It exits 1 at the first step that fails. ``--bench-set`` also scores a
committed bench run set (needs a checkout, because the transcripts live in ``bench/results``).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import NoReturn

from mcp import Client
from mcp.client.stdio import StdioServerParameters

TOOLS = {"answer", "begin", "end", "find", "neighbors", "next_hop", "path", "why"}
RESULTS: list[tuple[str, float]] = []


class StepFailed(Exception):
    pass


def fail(step: str, why: str) -> NoReturn:
    raise StepFailed(f"{step}: {why}")


def leaves(e: BaseException) -> Iterator[BaseException]:
    if isinstance(e, BaseExceptionGroup):
        for sub in e.exceptions:
            yield from leaves(sub)
    else:
        yield e


@contextlib.contextmanager
def timed(step: str) -> Iterator[None]:
    start = time.monotonic()
    try:
        yield
    finally:
        seconds = time.monotonic() - start
        RESULTS.append((step, seconds))
        print(f"{seconds:8.2f}s  {step}", flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers or {})  # noqa: S310 (a local URL)
    try:
        with urllib.request.urlopen(request, timeout=5) as r:  # noqa: S310
            if "text/event-stream" in r.headers.get("Content-Type", ""):
                return r.status, "(an event stream, left open)"
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except TimeoutError:
        return 0, ""


class Server:
    """A long-running edgewise command, stopped when the block ends."""

    def __init__(self, step: str, args: list[str], url: str, cwd: Path, env: dict[str, str]):
        self.step, self.url = step, url
        self.proc = subprocess.Popen(  # noqa: S603
            args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )

    def wait_ready(self, limit: float = 300.0) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                fail(
                    self.step,
                    f"exited {self.proc.returncode}: {self.proc.stdout and self.proc.stdout.read()}",
                )
            with contextlib.suppress(OSError):
                if get(self.url)[0] == 200:
                    return
            time.sleep(0.2)
        fail(self.step, f"not serving {self.url} after {limit:.0f}s")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def run(step: str, args: list[str], cwd: Path, env: dict[str, str], expect: str = "") -> str:
    with timed(step):
        p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=900)  # noqa: S603
    if p.returncode != 0:
        fail(step, f"exit {p.returncode}: {p.stdout}{p.stderr}")
    if expect and expect not in p.stdout + p.stderr:
        fail(step, f"output lacks {expect!r}: {p.stdout}{p.stderr}")
    return p.stdout


async def walk(client: Client, who: str) -> None:
    names = {t.name for t in (await client.list_tools()).tools}
    if names != TOOLS:
        fail(who, f"tools are {sorted(names)}")
    begun = (
        await client.call_tool("begin", {"question": "What blocks the CSV export timeout?"})
    ).structured_content
    if not begun or "session_id" not in begun:
        fail(who, f"begin gave {begun}")
    found = (
        await client.call_tool(
            "find", {"session_id": begun["session_id"], "text": "CSV export times out", "k": 1}
        )
    ).structured_content
    if not found or not found["nodes"] or "CSV export times out" not in found["nodes"][0]["title"]:
        fail(who, f"find gave {found}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", type=Path, required=True, help="Where to run: the quick start's folder.")
    ap.add_argument(
        "--installed",
        action="store_true",
        help="Fail unless edgewise is imported from site-packages, so no checkout can be helping.",
    )
    ap.add_argument("--bench-set", help="Also score this committed run set (needs bench/results here).")
    args = ap.parse_args()
    work: Path = args.workdir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    bin_dir = Path(sys.executable).parent
    edgewise = shutil.which("edgewise", path=str(bin_dir))
    if edgewise is None:
        fail("find edgewise", f"no edgewise script next to {sys.executable}")
    import edgewise as pkg

    where = Path(pkg.__file__).parent
    print(f"edgewise {pkg.__version__} from {where}", flush=True)
    if args.installed and "site-packages" not in where.parts:
        fail("installed", f"edgewise is imported from {where}, not from an installed package")
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    env.pop("EDGEWISE_HOME", None)

    run("edgewise --help", [edgewise, "--help"], work, env, expect="demo")

    # edgewise demo: first run seeds two agents and walks; the UI answers at /. World v1 ships in the
    # package, so this starts in seconds; world v2, the default, is built on first use and takes minutes.
    ui = free_port()
    server = Server(
        "edgewise demo",
        [edgewise, "demo", "--world", "v1", "--no-open", "--port", str(ui)],
        f"http://127.0.0.1:{ui}/",
        work,
        env,
    )
    with timed("edgewise demo: first run, until the UI answers"):
        server.wait_ready()
    try:
        code, page = get(f"http://127.0.0.1:{ui}/")
        if "<div id=" not in page:
            fail("UI at /", f"no app root in the page ({code})")
        code, agents = get(f"http://127.0.0.1:{ui}/api/agents")
        if code != 200 or "demo-scoped" not in agents:
            fail("UI agents", f"{code} {agents[:200]}")
        asset = re.search(r'(?:src|href)="(/assets/[^"]+\.js)"', page)
        if not asset or get(f"http://127.0.0.1:{ui}{asset.group(1)}")[0] != 200:
            fail("UI assets", "the page's script is missing")
    finally:
        server.stop()

    # The same command a second time: the grants and walks exist, only the server starts.
    ui = free_port()
    server = Server(
        "edgewise demo",
        [edgewise, "demo", "--world", "v1", "--no-open", "--port", str(ui)],
        f"http://127.0.0.1:{ui}/",
        work,
        env,
    )
    with timed("edgewise demo: second run, until the UI answers"):
        server.wait_ready()
    server.stop()

    # The Claude Code line, over stdio, with the demo grants.
    for grant in ("demo.open.token", "demo-scoped.no-people.token"):
        path = work / ".edgewise" / "grants" / grant
        if not path.is_file():
            fail("grants", f"{path} was not made by edgewise demo")
        params = StdioServerParameters(
            command=edgewise,
            args=["serve", "--store", "data/demo.rl", "--grant", str(path)],
            cwd=work,
            env=env,
        )

        async def stdio(p: StdioServerParameters = params, g: str = grant) -> None:
            async with Client(p) as client:
                await walk(client, f"MCP stdio {g}")

        with timed(f"MCP over stdio, {grant}: list tools, begin, find"):
            asyncio.run(stdio())

    # edgewise host: the UI and both links on one port; a GET on a link is refused, not held open.
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    server = Server("edgewise host", [edgewise, "host", "--port", str(port)], f"{base}/", work, env)
    with timed("edgewise host: until the UI answers"):
        server.wait_ready()
    try:

        async def http() -> None:
            async with Client(f"{base}/mcp/scoped") as client:
                await walk(client, "MCP over HTTP /mcp/scoped")

        with timed("MCP over HTTP, /mcp/scoped: list tools, begin, find"):
            asyncio.run(http())
        code, _ = get(f"{base}/mcp/open", {"Accept": "text/event-stream"})
        if code != 405:
            fail("GET /mcp/open", f"{code}, not 405: an event stream would stay open")
    finally:
        server.stop()

    run("edgewise bench run --help", [edgewise, "bench", "run", "--help"], work, env, expect="--arms")
    if args.bench_set:
        run(
            "edgewise bench report",
            [edgewise, "bench", "report", "--set", args.bench_set],
            work,
            env,
            expect="report.md",
        )

    total = sum(s for _, s in RESULTS)
    print(f"OK  {len(RESULTS)} steps, {total:.1f}s in all", flush=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:  # report the first real failure, whatever wraps it
        failed = [x for x in leaves(e) if isinstance(x, StepFailed)]
        if not failed and isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"FAIL  {failed[0] if failed else repr(e)}", flush=True)
        sys.exit(1)
