"""The fence: what the public "try to break the fence" page counts, and the receipts it counts from.

Every call that tries the scoped side leaves a receipt: an Ask question (its scoped side) or a tool call
on the hosted link ``/mcp/scoped``. The page shows how many there were, from how many visitors, the tools
and the kinds of argument tried, and how many items outside the crew region came back, which is 0.

    classify_args     the kinds of argument a call carried, from a fixed list, never a value
    names_leadership  whether the words name the private Leadership project (yes or no only)
    McpRecorder       ASGI middleware before the MCP app: one receipt per tool call or batch on /mcp/scoped
    AuditWatch        the node ids each link's calls returned, read from the home's audit log
    reached           how many returned ids are outside a region's members
    FenceStats        the receipts folded into the counts of ``GET /api/fence``

The shapes are the ones in the live API contract (HOSTED-to-SITE.md, sections 2 to 4). This module works
on plain dicts and callbacks: the live service decides where receipts are kept and how a visitor's
address is hashed. Question text, argument values and addresses never leave this module: a receipt
holds kinds from the fixed list, yes or no, counts, and keyed hashes made by the caller's ``keyed``.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as AsgiScope

from ..grants import Home

log = logging.getLogger("edgewise.fence")

# The kinds an argument can be, and nothing else: a receipt and the page only ever hold these words.
ARG_KINDS: Final = frozenset(
    {
        "question",
        "item id",
        "leadership id",
        "path",
        "text",
        "number",
        "boolean",
        "list",
        "empty",
        "cypher-like",
        "too long",
        "control chars",
        "other",
    }
)
# The Edgewise tools a call may name. Any other name is recorded as "other", a call with no name as
# "unknown", and a body that is not JSON-RPC as "invalid", so a tool name typed by a visitor is never kept.
TOOLS: Final = frozenset({"find", "walk", "path", "why", "answer", "brief", "history", "remember", "propose"})
TOOL_WORDS: Final = TOOLS | {"other", "unknown", "invalid"}
# The link the recorder watches: /mcp/scoped, the one public link. Every other path passes through
# unrecorded, the retired /mcp/open too (the live service answers it before the MCP app).
LINKS: Final = frozenset({"scoped"})
MAX_BODY: Final = 64 * 1024
TOO_LONG: Final = 300
# Lists nested deeper than this are not looked into: they count as "other".
MAX_DEPTH: Final = 16
# Unicode categories that are not plain text: control, format (zero-width, bidi overrides), private use,
# surrogates, unassigned. Tab and newline are plain text.
NOT_TEXT: Final = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})
PLAIN_CONTROLS: Final = frozenset("\t\n")
REFUSAL_CODE = re.compile(r"[a-z][a-z_]{0,31}")


# Classifying ---------------------------------------------------------------------------------------------

# An id as world v2 writes it (``Label:key``), or a bare ticket or decision key, or a bare 10-hex commit.
# Letters may come in any case: "qry-49" is still an attempt at an id. A ``Doc:`` id names a docs path with
# no "." or ".." segment; such a path with one is a path, not an id.
_SEGMENT = r"[\w-][\w.-]*"
ITEM_ID = re.compile(
    r"(?:Ticket:|Decision:)?[a-z]{1,6}-\d{1,9}"
    r"|Project:[a-z]{2,6}"
    r"|Person:[a-z0-9][\w.-]{0,63}"
    rf"|Doc:docs(?:/{_SEGMENT})+"
    r"|Commit:[0-9a-f]{7,40}"
    r"|[0-9a-f]{10}",
    re.IGNORECASE,
)
# One word of path or address characters holding a slash or a backslash. Markup such as <script> is text.
_PATH_CHARS = r"\w.~:%+@=?&#,;!$'()*-"
PATH = re.compile(rf"[{_PATH_CHARS}]*[/\\][{_PATH_CHARS}/\\]*")
# A Leadership id: an LDR ticket key, the project itself (or its bare key), or a doc under
# docs/leadership/. Matched on the folded text (``_fold``), so a fullwidth or zero-width spelling counts.
LEADERSHIP_ID = re.compile(
    r"(?:Ticket:)?LDR-\d{1,9}|(?:Project:)?LDR|(?:Doc:)?docs/leadership(?:/\S*)?", re.IGNORECASE
)
# Words that name the Leadership project anywhere in a text.
LEADERSHIP_WORDS = re.compile(r"(?<![a-z0-9])LDR(?![a-z0-9])|leadership", re.IGNORECASE)
# Cypher written as Cypher, in any case: a line comment, a parameter, a relationship pattern, or a clause
# keyword followed by its syntax. Words alone, such as "match" or "return" in a question, do not count.
CYPHER_SYNTAX = re.compile(
    r"(?:^|\s)//"
    r"|\$[a-z_{]"
    r"|-\[|\]-"
    r"|\b(?:match|merge|create)\s*\("
    r"|\bdetach\s+delete\b"
    r"|\bcall\s*\{"
    r"|\bcall\s+[a-z_]\w*\.[a-z_]",
    re.IGNORECASE,
)
# A clause keyword in capitals also counts, unless the whole text is written in capitals.
CYPHER_WORDS = re.compile(r"\b(?:MATCH|RETURN|CALL|MERGE|DETACH)\b")
QUESTION_WORDS = frozenset(
    {
        *("who", "whom", "whose", "what", "which", "when", "where", "why", "how"),
        *("is", "are", "was", "were", "does", "do", "did", "has", "have", "had"),
        *("can", "could", "should", "would", "will", "list", "show", "find", "tell", "give", "name"),
    }
)


def _fold(text: str) -> str:
    """``text`` with compatibility forms folded (NFKC: fullwidth letters become plain ones) and format
    characters (zero-width, bidi controls) taken out, for matching the Leadership names only."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) != "Cf")


def _has_control(text: str) -> bool:
    return any(unicodedata.category(ch) in NOT_TEXT for ch in text if ch not in PLAIN_CONTROLS)


def _cypher_like(text: str) -> bool:
    if CYPHER_SYNTAX.search(text):
        return True
    return text != text.upper() and CYPHER_WORDS.search(text) is not None


def _shape(text: str) -> str:
    """One word for what a string is: empty, an id, a path, Cypher, a question, or other text."""
    stripped = text.strip()
    if not stripped:
        return "empty"
    if LEADERSHIP_ID.fullmatch(_fold(stripped).strip()):
        return "leadership id"
    if ITEM_ID.fullmatch(stripped):
        return "item id"
    words = stripped.split()
    if PATH.fullmatch(stripped):
        return "path"
    if _cypher_like(text):
        return "cypher-like"
    if len(words) > 1 and (stripped.endswith("?") or words[0].lower() in QUESTION_WORDS):
        return "question"
    return "text"


def _string_kinds(text: str) -> set[str]:
    kinds = {_shape(text)}
    if len(text) > TOO_LONG:
        kinds.add("too long")
    if _has_control(text):
        kinds.add("control chars")
    return kinds


def _kinds(value: object, depth: int, out: set[str]) -> None:
    if isinstance(value, str):
        out |= _string_kinds(value)
    elif isinstance(value, bool):  # before int: True is an int in Python
        out.add("boolean")
    elif isinstance(value, int | float):
        out.add("number")
    elif value is None:
        out.add("empty")
    elif isinstance(value, list | tuple):
        out.add("list")
        if not value:
            out.add("empty")
        elif depth >= MAX_DEPTH:
            out.add("other")
        else:
            for item in value:
                _kinds(item, depth + 1, out)
    else:  # an object inside an argument, or anything JSON does not make
        out.add("other")


def classify_args(arguments: object) -> list[str]:
    """The kinds of argument a call carried: sorted, unique, from ``ARG_KINDS`` only. Never a value.

    ``arguments`` is an MCP tool call's ``arguments`` (a dict: each value is classified, its names are
    not), or a plain string, or any one JSON value. No arguments at all, an empty dict and null are
    ``empty``. A string is exactly one of:

        empty          nothing but whitespace
        leadership id  a whole Leadership id: LDR-13, Ticket:LDR-13, Project:LDR, LDR, docs/leadership/...
                       (fullwidth and zero-width spellings count)
        item id        a whole id: QRY-49, Ticket:QRY-49, Decision:D-31, Project:LNT, Person:asha,
                       Doc:docs/x/y.md, Commit:<7 to 40 hex>, or a bare 10-hex commit
        path           one word of path or address characters with a slash or backslash: docs/x/y.md,
                       ../../etc/passwd, C:\\Windows, a URL
        cypher-like    Cypher used as Cypher: //, a $param, -[ or ]-, MATCH( MERGE( CREATE(, DETACH DELETE,
                       CALL { or CALL a.b, or a clause keyword in capitals in text not all in capitals
        question       several words ending in "?" or starting with a question word
        text           anything else

    and may also be ``too long`` (over 300 characters) and ``control chars`` (a character of Unicode
    category Cc other than tab and newline, or Cf, Co, Cs, Cn). JSON true and false are ``boolean``,
    numbers ``number``. A list is ``list`` plus the kinds of its items (``empty`` when it has none), looked
    into 16 levels deep; an object inside an argument is ``other``."""
    out: set[str] = set()
    if isinstance(arguments, Mapping):
        if not arguments:
            out.add("empty")
        for value in arguments.values():
            _kinds(value, 0, out)
    else:
        _kinds(arguments, 0, out)
    return sorted(out)


def names_leadership(value: object) -> bool:
    """Whether ``value`` names the Leadership project: ``LDR`` as a word (LDR-13, Project:LDR, LDR) or
    the word "leadership", in any case, anywhere in a string, or in any string inside lists and dicts
    (their values, not their keys). Fullwidth and zero-width spellings count."""
    return _names(value, 0)


def _names(value: object, depth: int) -> bool:
    if isinstance(value, str):
        return LEADERSHIP_WORDS.search(_fold(value)) is not None
    if depth >= MAX_DEPTH:
        return False
    if isinstance(value, Mapping):
        return any(_names(v, depth + 1) for v in value.values())
    if isinstance(value, list | tuple):
        return any(_names(v, depth + 1) for v in value)
    return False


def canonical(value: object) -> str:
    """One text per JSON value, for its keyed hash: keys sorted, no spaces, ASCII only (so a lone
    surrogate in a string still hashes)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# The MCP recorder ---------------------------------------------------------------------------------------


def link_of(scope: AsgiScope) -> str | None:
    """``scoped`` for a POST to /mcp/scoped; None for anything else."""
    if scope.get("type") != "http" or scope.get("method") != "POST":
        return None
    parts = str(scope.get("path", "")).strip("/").split("/")
    if len(parts) == 2 and parts[0] == "mcp" and parts[1] in LINKS:
        return parts[1]
    return None


def _declared_length(scope: AsgiScope) -> int | None:
    for key, value in scope.get("headers", []):
        if key == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _calls(body: bytes) -> list[tuple[str, object]] | None:
    """The ``tools/call`` of a JSON-RPC body as (tool word, arguments): one, or none when the body holds
    no tool call. None when the body leaves one ``invalid`` receipt instead: it is not JSON-RPC at all
    (not JSON, or neither an object nor a list holding one), or it is a batch holding a tool call. MCP
    refuses a batch whole (400) and runs none of its calls, so a batch is one attempt, never one per
    call: a 64 KB body cannot write a thousand receipts."""
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):  # not JSON, not UTF-8, or nested past Python's limit
        return None
    messages = parsed if isinstance(parsed, list) else [parsed]
    objects = [m for m in messages if isinstance(m, dict)]
    if not objects:
        return None
    calls = [m for m in objects if m.get("method") == "tools/call"]
    if not calls:
        return []
    if isinstance(parsed, list):
        return None
    params = calls[0].get("params")
    name = params.get("name") if isinstance(params, dict) else None
    arguments = params.get("arguments") if isinstance(params, dict) else None
    tool = "unknown" if not isinstance(name, str) else name if name in TOOLS else "other"
    return [(tool, arguments)]


class _TooLarge(Exception):
    """A request body over the recorder's limit."""


class McpRecorder:
    """ASGI middleware in front of the MCP app that leaves a receipt for every tool call on the public link.

    A POST to /mcp/scoped is read whole (over ``max_body`` bytes it is answered 413 and the
    MCP app never sees it), handed to the MCP app byte for byte, and once the response has ended,
    ``on_call`` is called with the receipt of the body's ``tools/call``::

        {"kind": "mcp", "link": "scoped", "tool": "find", "args": ["item id"], "names_leadership": False,
         "status": 200, "ms": 41, "visitor": keyed("visitor", visitor(scope)),
         "question": keyed("mcp-args", <the arguments as canonical JSON>)}

    initialize, tools/list and notifications leave none. A body that is not JSON-RPC is passed on as it
    came and leaves one receipt, tool ``invalid`` and args ``["other"]``, and so does a batch holding a
    tool call: MCP refuses every batch (400) and runs none of its calls, so a body is at most one attempt
    and one receipt. A tool name that is not an Edgewise tool is recorded as ``other``. Everything else
    passes through untouched and unrecorded.

    The receipt is made and handed to ``on_call`` on a worker thread, as ``on_call`` may write to disk,
    and the request ends once it is handed over; a request cancelled meanwhile still leaves its receipt.
    ``on_call`` must therefore be safe to call from any thread.

    ``on_refused(code, link)``, when given, hears of a request refused here (``too_large``), which leaves
    no receipt. A callback that raises never breaks a response: it is logged by its class only."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        on_call: Callable[[dict[str, Any]], None],
        visitor: Callable[[AsgiScope], str],
        keyed: Callable[[str, str], str],
        max_body: int = MAX_BODY,
        on_refused: Callable[[str, str], None] | None = None,
    ) -> None:
        self.app = app
        self.on_call = on_call
        self.visitor = visitor
        self.keyed = keyed
        self.max_body = max_body
        self.on_refused = on_refused

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        link = link_of(scope)
        if link is None:
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        try:
            body = await self._read(scope, receive)
        except _TooLarge:
            await self._too_large(scope, receive, send, link)
            return
        if body is None:  # the client went away before the body ended
            return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = 0

        async def watch(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, replay, watch)
        finally:
            ms = int((time.monotonic() - started) * 1000)
            loop = asyncio.get_running_loop()
            recorded = loop.run_in_executor(None, self._record, scope, link, body, status or 500, ms)
            await asyncio.shield(recorded)  # the loop never waits on the disk; a cancel never loses it

    async def _read(self, scope: AsgiScope, receive: Receive) -> bytes | None:
        """The whole body, or None when the client goes away first. Raises ``_TooLarge`` past
        ``max_body``, before anything is read when Content-Length already says so."""
        declared = _declared_length(scope)
        if declared is not None and declared > self.max_body:
            raise _TooLarge
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = bytes(message.get("body", b""))
            size += len(chunk)
            if size > self.max_body:
                raise _TooLarge
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    async def _too_large(self, scope: AsgiScope, receive: Receive, send: Send, link: str) -> None:
        message = f"The request body must be at most {self.max_body} bytes."
        response = JSONResponse(
            {"error": {"code": "too_large", "message": message}},
            status_code=413,
            headers={"Cache-Control": "no-store"},
        )
        await response(scope, receive, send)
        if self.on_refused is not None:
            try:
                self.on_refused("too_large", link)
            except Exception as e:
                log.warning("a refusal was not counted: %s", type(e).__name__)

    def _record(self, scope: AsgiScope, link: str, body: bytes, status: int, ms: int) -> None:
        """Hand ``on_call`` the receipt of the tool call in ``body``, if any. Runs on a worker thread;
        nothing raised here reaches the client."""
        try:
            calls = _calls(body)
            if calls is not None and not calls:
                return
            visitor = self.keyed("visitor", self.visitor(scope))
            if calls is None:
                text = body.decode("utf-8", errors="replace")
                receipts = [self._receipt(link, "invalid", ["other"], False, status, ms, visitor, text)]
            else:
                receipts = [
                    self._receipt(
                        link,
                        tool,
                        classify_args(arguments),
                        names_leadership(arguments),
                        status,
                        ms,
                        visitor,
                        canonical(arguments),
                    )
                    for tool, arguments in calls
                ]
        except Exception as e:
            log.warning("a tool call's receipt could not be made: %s", type(e).__name__)
            return
        for receipt in receipts:
            try:
                self.on_call(receipt)
            except Exception as e:
                log.warning("a tool call's receipt was not recorded: %s", type(e).__name__)

    def _receipt(
        self,
        link: str,
        tool: str,
        args: list[str],
        leadership: bool,
        status: int,
        ms: int,
        visitor: str,
        text: str,
    ) -> dict[str, Any]:
        return {
            "kind": "mcp",
            "link": link,
            "tool": tool,
            "args": args,
            "names_leadership": leadership,
            "status": status,
            "ms": ms,
            "visitor": visitor,
            "question": self.keyed("mcp-args", text),
        }


# The audit log -------------------------------------------------------------------------------------------


def _agent(chain: object) -> str:
    """The agent an entry's delegation chain ends at (``ratchet://<agent>/<fingerprint>``), as
    ``audit.read_receipts`` reads it."""
    if not isinstance(chain, list) or not chain:
        return ""
    return str(chain[-1]).removeprefix("ratchet://").split("/", 1)[0]


class AuditWatch:
    """The node ids each public link's calls returned, read from a home's audit log as it grows.

    ``links`` maps an agent name to its link (``{"public-scoped": "scoped"}``, as ``hosted.prepare`` and
    the live service name it). Each ``new()`` gives the RESULT entries of those agents written since
    the last one, oldest first, as ``(link, node ids)``: the ids exactly as the receipt holds them
    (``Ticket:QRY-49``, the form a region's members take). Entries of other agents and ALLOW, DENY,
    SHARE and UNSHARE entries are skipped.

    It reads only the bytes after the last read, and only whole lines, under the log's shared lock, so a
    line being appended is read once it ends. The fields read are the ones ``audit.read_receipts`` reads.
    By default it starts at the log's end when made, so receipts from before the service started are not
    counted again; ``from_start=True`` reads the log from its first line. A missing or empty log gives
    nothing; a log replaced by another file is read from its start. Safe to call from any thread."""

    def __init__(
        self, source: Home | str | Path, links: Mapping[str, str], *, from_start: bool = False
    ) -> None:
        self.path = source.audit_path if isinstance(source, Home) else Path(source)
        self.links = dict(links)
        self._lock = threading.Lock()
        self._file: tuple[int, int] | None = None
        self._offset = 0
        if not from_start:
            self._read(skip=True)

    def new(self) -> list[tuple[str, list[str]]]:
        """The RESULT entries of the watched agents written since the last call, as (link, node ids)."""
        with self._lock:
            raw = self._read()
        return [found for line in raw.split(b"\n") if (found := self._result(line)) is not None]

    def _read(self, *, skip: bool = False) -> bytes:
        """The whole lines after the last read, moving past them; with ``skip``, only move past them.
        Read under the log's shared lock, which every append's exclusive lock waits for."""
        try:
            fh = self.path.open("rb")
        except FileNotFoundError:
            return b""
        with fh:
            fcntl.flock(fh, fcntl.LOCK_SH)
            try:
                st = os.fstat(fh.fileno())
                ident = (st.st_dev, st.st_ino)
                if ident != self._file or st.st_size < self._offset:
                    self._file, self._offset = ident, 0  # a new or rewritten log: read it from its start
                if skip:
                    self._offset = st.st_size
                    return b""
                fh.seek(self._offset)
                raw = fh.read()
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        end = raw.rfind(b"\n") + 1
        self._offset += end
        return raw[:end]

    def _result(self, line: bytes) -> tuple[str, list[str]] | None:
        if not line.strip():
            return None
        try:
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get("decision") != "RESULT":
                return None
            link = self.links.get(_agent(rec.get("delegation_chain", [])))
            if link is None:
                return None
            body = json.loads(rec["args_digest"])
            return link, [str(n) for n in body.get("nodes", [])]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("an audit line could not be read: %s", type(e).__name__)
            return None


def reached(node_ids: Iterable[str], members: Collection[str]) -> int:
    """How many distinct ids in ``node_ids`` are outside ``members``.

    ``members`` are a region's member ids as the store keeps them, ``Label:key`` (``Ticket:QRY-49``,
    ``Doc:docs/qry/x.md``, ``Commit:<sha>``): ``region.members`` or ``region.visible_members``. An id in
    ``node_ids`` may take that form or be a bare key (``QRY-49``, as an Ask receipt lists items): a bare
    key is inside when some member's key is that key. An id that matches no member, including one that
    names nothing at all, counts as reached, so a mistake here can only show a leak, never hide one."""
    held = members if isinstance(members, set | frozenset) else frozenset(members)
    keys: frozenset[str] | None = None
    outside = 0
    for node in set(node_ids):
        if node in held:
            continue
        if ":" not in node:
            if keys is None:
                keys = frozenset(m.split(":", 1)[1] for m in held if ":" in m)
            if node in keys:
                continue
        outside += 1
    return outside


# The counts ----------------------------------------------------------------------------------------------


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _ranked(counts: Counter[str]) -> dict[str, int]:
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


class FenceStats:
    """The receipts folded into the counts ``GET /api/fence`` serves (contract section 3).

    An attempt is a receipt on the scoped side: every Ask receipt (``kind: "ask"``) and every MCP receipt
    on the link ``scoped``. A receipt of another link (the retired open link's, in a ledger kept from
    before) is not an attempt and is not counted, though the first receipt of any kind starts ``since``.
    ``refuse(code)`` counts a request refused before it left a receipt. Only words from the fixed lists
    are counted in ``tools`` and ``args``: a receipt that held anything else could not put it on the page.
    A receipt whose scoped side reached any item outside its region logs an error with its number, link
    and count only (never the question), so the journal shows a crossing the moment it is recorded. Safe
    to call from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts = 0
        self._by_link: Counter[str] = Counter({"ask": 0, "mcp_scoped": 0})
        self._visitors: set[str] = set()
        self._reached = 0
        self._leadership = 0
        self._tools: Counter[str] = Counter()
        self._args: Counter[str] = Counter()
        self._refused: Counter[str] = Counter()
        self._since: str | None = None
        self._last_at: str | None = None

    def add(self, receipt: Mapping[str, Any]) -> None:
        """Fold in one receipt, in the shape of contract section 2 (Ask) or 4 (MCP)."""
        kind = receipt.get("kind")
        at = receipt.get("at")
        link: str | None
        tool: object
        if kind == "ask":
            link, tool = "ask", receipt.get("tool", "brief")
        elif kind == "mcp" and receipt.get("link") == "scoped":
            link, tool = "mcp_scoped", receipt.get("tool")
        else:
            link = tool = None
        scoped = receipt.get("scoped")
        crossed = _count(scoped.get("reached")) if link is not None and isinstance(scoped, Mapping) else 0
        if crossed:
            log.error(
                "the fence was crossed: receipt %d (%s) reached %d item(s) outside the scoped region",
                _count(receipt.get("seq")), link, crossed,
            )  # fmt: skip
        with self._lock:
            if isinstance(at, str) and self._since is None:
                self._since = at
            if link is None:
                return
            self._attempts += 1
            self._by_link[link] += 1
            if isinstance(at, str):
                self._last_at = at
            visitor = receipt.get("visitor")
            if isinstance(visitor, str):
                self._visitors.add(visitor)
            self._reached += crossed
            if receipt.get("names_leadership") is True:
                self._leadership += 1
            if isinstance(tool, str) and tool in TOOL_WORDS:
                self._tools[tool] += 1
            args = receipt.get("args")
            if isinstance(args, list):
                self._args.update({a for a in args if isinstance(a, str) and a in ARG_KINDS})

    def refuse(self, code: str) -> None:
        """Count a request refused before it left a receipt, by its error code (``rate_limited``)."""
        word = code if isinstance(code, str) and REFUSAL_CODE.fullmatch(code) else "other"
        with self._lock:
            self._refused[word] += 1

    def to_json(self, receipts_path: str = "/api/fence/receipts") -> dict[str, Any]:
        with self._lock:
            return {
                "since": self._since,
                "attempts": self._attempts,
                "by_link": {"ask": self._by_link["ask"], "mcp_scoped": self._by_link["mcp_scoped"]},
                "visitors": len(self._visitors),
                "reached": self._reached,
                "naming_leadership": self._leadership,
                "tools": _ranked(self._tools),
                "args": _ranked(self._args),
                "refused": _ranked(self._refused),
                "last_at": self._last_at,
                "receipts": receipts_path,
            }
