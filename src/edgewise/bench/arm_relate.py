"""Arm R: Relate's own MCP server, unmodified (docs/specs/bench-v2.md section 4).

The bench installs the ``relate`` binary with Relate's official installer, which checks a signed
SHA256SUMS before it installs anything. It runs under a tools folder with its own ``HOME``, so nothing
lands in the user's own home. The bench checks the version and records the binary's SHA-256.

Each conversation starts its own server::

    relate serve --database <store> --mcp stdio --read-only --safe

and the model gets exactly the tools that server lists (``get_schema`` and ``read_cypher``), with their
own names, descriptions and schemas. Results go back to the model as the server returns them: rows,
stats, plan, notifications and errors, whole nodes with their vectors when a statement returns whole
nodes. The arm only reads them, to note which items were handed over.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import ssl
import subprocess
import urllib.request
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import anyio
from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..store import Store
from .arms import Arm, ToolOutcome, ToolSpec
from .v2 import BASE_PROMPT

RELATE_VERSION = "1.6.0"  # the version relate-db is pinned to: a CLI reads only stores of its own format
INSTALLER_URL = "https://relatedb.ai/install.sh"
USER_AGENT = "edgewise-bench (install-relate)"
DEFAULT_TOOLS = Path(".bench-tools")
CALL_TIMEOUT = 120.0  # seconds; a statement may ask the server for no bound, the client still waits no longer
_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class RelateMissingError(RuntimeError):
    pass


@dataclass(frozen=True)
class RelateBinary:
    path: Path
    home: Path
    version: str
    sha256: str

    def record(self) -> dict[str, str]:
        return {"version": self.version, "sha256": self.sha256}


def binary_path(tools: Path) -> Path:
    return tools / "home" / ".local" / "bin" / "relate"


def _download(url: str) -> bytes:
    """Fetch over https only, verified against certifi's CA bundle (a python.org Python on macOS has no
    system bundle). The site refuses urllib's default User-Agent, so the request names this tool."""
    if not url.startswith("https://"):
        raise ValueError(f"refusing to download over plain http: {url}")
    import certifi

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - https only
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(request, timeout=60, context=context) as response:  # noqa: S310
        return bytes(response.read())


# The one line of Relate's installer that takes the newest release's tag from releases.json. The installer
# has no option to name a release, and since Relate 1.6.0 it installs that one, which this bench refuses.
_LATEST_TAG = "0) tag=$latest_tag ;;"


def pinned(script: bytes) -> bytes:
    """Relate's installer, set to install ``RELATE_VERSION`` instead of the newest release. Everything
    else stays: it still checks the release's SHA256SUMS signature, that the signed version header names
    this tag, and the binary's checksum. Raises if the installer no longer has the line to change."""
    text = script.decode("utf-8", errors="replace")
    if text.count(_LATEST_TAG) != 1:
        raise RelateMissingError(
            f"Relate's installer at {INSTALLER_URL} has changed, so it cannot be set to install "
            f"{RELATE_VERSION}. Install Relate {RELATE_VERSION} another way "
            f"(deploy/gcp/vm/install-relate.sh) and put it at {binary_path(DEFAULT_TOOLS)}."
        )
    return text.replace(_LATEST_TAG, f"0) tag=v{RELATE_VERSION} ;;").encode("utf-8")


def install(tools: Path = DEFAULT_TOOLS, *, fetch: Callable[[str], bytes] = _download) -> RelateBinary:
    """Run Relate's official installer, set to install ``RELATE_VERSION`` (see ``pinned``), with ``HOME``
    set to ``tools/home``, then check the result."""
    home = (tools / "home").resolve()
    home.mkdir(parents=True, exist_ok=True)
    script = tools.resolve() / "install.sh"
    script.write_bytes(pinned(fetch(INSTALLER_URL)))
    done = subprocess.run(  # noqa: S603 - a fixed program and the script just written
        ["/bin/sh", str(script)],
        env={"HOME": str(home), "PATH": _PATH},
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise RelateMissingError(f"Relate's installer failed: {done.stderr.strip() or done.stdout.strip()}")
    found = locate(tools)
    record = {**found.record(), "installer_sha256": hashlib.sha256(script.read_bytes()).hexdigest()}
    (tools / "relate.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return found


def locate(tools: Path = DEFAULT_TOOLS) -> RelateBinary:
    """The installed binary, checked: it runs, it is ``RELATE_VERSION``, and here is its SHA-256."""
    path = binary_path(tools).resolve()
    if not path.is_file():
        raise RelateMissingError(f"No relate binary at {path}. Run: edgewise bench install-relate")
    out = subprocess.run(  # noqa: S603 - the binary the installer verified
        [str(path), "--version"],
        env={"HOME": str((tools / "home").resolve()), "PATH": _PATH},
        capture_output=True,
        text=True,
        check=False,
    )
    found = re.search(r"Relate v(\d+\.\d+\.\d+)", out.stdout)
    version = found.group(1) if found else "unknown"
    if version != RELATE_VERSION:
        raise RelateMissingError(
            f"{path} is Relate {version}; the bench is measured on {RELATE_VERSION}. "
            "Reinstall with: edgewise bench install-relate"
        )
    return RelateBinary(
        path=path,
        home=(tools / "home").resolve(),
        version=version,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


# Which items a result handed over ----------------------------------------------------------------------


@functools.lru_cache(maxsize=4)
def _identifiers(store_path: str, mtime: float) -> dict[str, str]:
    """Every node id and key in a store, lowercased, to the node id. Keys are the part after the label."""
    out: dict[str, str] = {}
    with Store.open(store_path, read_only=True) as store:
        for row in store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id"):
            node = str(row["id"])
            out[node.lower()] = node
            out.setdefault(node.split(":", 1)[1].lower(), node)
    return out


def identifiers_for(store_path: Path) -> dict[str, str]:
    return _identifiers(str(store_path.resolve()), store_path.stat().st_mtime)


def recognize(text: str, identifiers: dict[str, str]) -> list[dict[str, Any]]:
    """The items one ``read_cypher`` result handed over, each once: whole nodes by their ``_id``, and any
    value in a row that is exactly an item's id or key (a ticket key, a decision id, a doc path, a commit
    sha, a handle, a project key). Only the rows are read, not the plan or the stats."""
    try:
        payload = json.loads(text)
    except ValueError:
        return []
    rows = payload.get("rows") if isinstance(payload, dict) else None
    found: dict[str, None] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            props = value.get("properties")
            if value.get("kind") == "node" and isinstance(props, dict) and isinstance(props.get("_id"), str):
                found.setdefault(props["_id"])
                return
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str):
            node = identifiers.get(value.lower())
            if node is not None:
                found.setdefault(node)

    walk(rows or [])
    return [{"id": node, "label": node.split(":", 1)[0], "props": {}} for node in found]


# The client ------------------------------------------------------------------------------------------


@asynccontextmanager
async def _session(params: StdioServerParameters, errlog: TextIO) -> AsyncIterator[ClientSession]:
    async with stdio_client(params, errlog=errlog) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


class _StdioClient:
    """One MCP client session over stdio, driven from synchronous code through an anyio portal."""

    def __init__(self, params: StdioServerParameters) -> None:
        self._errlog = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - closed in close()
        self._portal_cm = start_blocking_portal()
        self._portal = self._portal_cm.__enter__()
        try:
            self._session_cm = self._portal.wrap_async_context_manager(_session(params, self._errlog))
            self.session = self._session_cm.__enter__()
            self.tools = self._portal.call(self.session.list_tools).tools
        except BaseException:
            self._portal_cm.__exit__(None, None, None)
            self._errlog.close()
            raise

    async def _call(self, name: str, args: dict[str, Any], timeout: float) -> Any:
        with anyio.fail_after(timeout):
            return await self.session.call_tool(name, args)

    def call(self, name: str, args: dict[str, Any], timeout: float) -> Any:
        return self._portal.call(self._call, name, args, timeout)

    def close(self) -> None:
        try:
            self._session_cm.__exit__(None, None, None)
        finally:
            self._portal_cm.__exit__(None, None, None)
            self._errlog.close()


class RelateArm(Arm):
    """Relate's MCP server for one conversation."""

    def __init__(self, store_path: Path, binary: RelateBinary, *, timeout: float = CALL_TIMEOUT) -> None:
        self.name = "R"
        self.scope_id = "none"
        self.system = BASE_PROMPT
        self.timeout = timeout
        self.binary = binary
        self.identifiers = identifiers_for(store_path)
        args = ["serve", "--database", str(store_path.resolve()), "--mcp", "stdio", "--read-only", "--safe"]
        env = {"HOME": str(binary.home), "PATH": _PATH}
        self._client = _StdioClient(StdioServerParameters(command=str(binary.path), args=args, env=env))
        self.tools = [ToolSpec(t.name, t.description or "", dict(t.input_schema)) for t in self._client.tools]

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        try:
            result = self._client.call(name, args, self.timeout)
        except TimeoutError:
            return ToolOutcome(
                f"Error executing tool {name}: no reply from the server in {self.timeout:g} seconds.",
                is_error=True,
            )
        text = "".join(str(getattr(c, "text", "")) for c in getattr(result, "content", []))
        is_error = bool(getattr(result, "is_error", False))
        nodes = [] if is_error or name != "read_cypher" else recognize(text, self.identifiers)
        return ToolOutcome(text, is_error=is_error, nodes=nodes)

    def close(self) -> None:
        self._client.close()
