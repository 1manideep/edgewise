"""The folder side's tools: list, search and read a notes folder from disk, as Claude Code's Glob, Grep
and Read do. They are ``notes_tools.NotesTools`` (the same code the bench's notes arm runs) behind a
runner that

- checks every model-supplied input against the tool's schema before anything runs (the model's JSON is
  untrusted, and eager input streaming can deliver a truncated one);
- runs the disk work on a small thread pool, so a slow search never blocks the other side's clock;
- gives each call a timeout, and reports sizes only (what was read stays on the server).

Nothing is preloaded: every call reads the disk when it is made.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..notes_tools import GLOB_LIMIT, GREP_HEAD_LIMIT, READ_LINES, Found, NotesToolError, NotesTools

# The three tools, in the shape the API takes. Names, descriptions and schemas are the bench notes arm's
# (arm_notes.TOOLS); a test keeps them equal, so the race's folder side is the bench's arm N.
TOOL_SPECS: Final[tuple[dict[str, Any], ...]] = (
    {
        "name": "list_files",
        "description": (
            'Find files in the notes folder by glob pattern, such as "**/*.md" or "QRY/tickets/*". A pattern '
            f"without a slash matches file names in every folder. Returns up to {GLOB_LIMIT} paths, sorted."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The glob pattern."},
                "path": {
                    "type": "string",
                    "description": "A folder to search in. Default: the whole notes folder.",
                },
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
    },
    {
        "name": "grep",
        "description": (
            "Search the contents of the notes with a regular expression. output_mode "
            '"files_with_matches" (the default) lists the files that match, "content" shows the matching '
            'lines with line numbers, "count" counts matching lines per file. Returns up to head_limit '
            f"entries (default {GREP_HEAD_LIMIT})."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "A regular expression."},
                "path": {
                    "type": "string",
                    "description": "A file or folder to search. Default: the whole notes folder.",
                },
                "glob": {"type": "string", "description": "Only search files whose path matches this glob."},
                "output_mode": {"type": "string", "enum": ["files_with_matches", "content", "count"]},
                "case_insensitive": {"type": "boolean", "description": "Ignore case."},
                "context": {
                    "type": "integer",
                    "description": "Lines to show before and after each match (content mode).",
                },
                "head_limit": {"type": "integer", "description": "The most entries to return."},
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": (
            f"Read a file. Returns its lines with line numbers, up to {READ_LINES:,} lines from offset "
            "(the first line is 1)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path in the notes folder."},
                "offset": {"type": "integer", "description": "The line to start from."},
                "limit": {"type": "integer", "description": "How many lines to read."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
)
TOOL_NAMES: Final = tuple(str(t["name"]) for t in TOOL_SPECS)

_JSON_TYPES: Final[dict[str, tuple[type, ...]]] = {
    "string": (str,),
    "integer": (int,),
    "boolean": (bool,),
    "object": (dict,),
}


def api_tools(*, eager_input_streaming: bool) -> list[dict[str, Any]]:
    """The tool list a request carries. Every race builds it the same, so the cached prefix is stable."""
    out = []
    for spec in TOOL_SPECS:
        tool = {k: spec[k] for k in ("name", "description", "input_schema")}
        if eager_input_streaming:
            tool["eager_input_streaming"] = True
        out.append(tool)
    return out


def check_input(spec: Mapping[str, Any], value: object) -> str | None:
    """Why ``value`` is not an input of the tool ``spec``, or None when it is."""
    schema = spec["input_schema"]
    if not isinstance(value, dict):
        return "the input is not an object"
    props = schema["properties"]
    for name in schema.get("required", []):
        if name not in value:
            return f"missing required parameter {name!r}"
    for name, item in value.items():
        if name not in props:
            return f"unknown parameter {name!r}"
        want = props[name]
        kind = _JSON_TYPES[want["type"]]
        if not isinstance(item, kind) or (want["type"] == "integer" and isinstance(item, bool)):
            return f"parameter {name!r} must be of type {want['type']}"
        if "enum" in want and item not in want["enum"]:
            return f"parameter {name!r} must be one of {', '.join(want['enum'])}"
    return None


@dataclass(frozen=True)
class ToolOutcome:
    """What a call came to: the text the model reads, and the sizes the page sees."""

    text: str
    ok: bool
    ms: float
    items: int = 0

    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def size_bytes(self) -> int:
        return len(self.text.encode("utf-8"))


class FolderTools:
    """``list_files``, ``grep`` and ``read_file`` over one folder, for one race."""

    def __init__(self, root: Path, pool: ThreadPoolExecutor, *, timeout: float = 60.0) -> None:
        try:
            self.tools = NotesTools(root)
        except OSError:  # a folder that is not there; the path stays out of the message
            raise NotesToolError("the notes folder is not available") from None
        self.pool = pool
        self.timeout = timeout
        self._specs = {str(s["name"]): s for s in TOOL_SPECS}

    def _call(self, name: str, args: dict[str, Any]) -> Found:
        if name == "list_files":
            return self.tools.list_files(args["pattern"], args.get("path"))
        if name == "grep":
            return self.tools.grep(
                args["pattern"],
                args.get("path"),
                glob=args.get("glob"),
                output_mode=args.get("output_mode", "files_with_matches"),
                case_insensitive=bool(args.get("case_insensitive", False)),
                context=args.get("context", 0),
                head_limit=args.get("head_limit"),
            )
        return self.tools.read_file(args["path"], args.get("offset"), args.get("limit"))

    async def run(self, name: str, args: object) -> ToolOutcome:
        """One call. A refusal (bad input, a path outside the folder, a timeout) is an outcome with
        ``ok`` false and a message the model can act on, never an exception."""
        started = time.monotonic()

        def took() -> float:
            return round((time.monotonic() - started) * 1000, 1)

        spec = self._specs.get(name)
        if spec is None:
            return ToolOutcome(f"Error: there is no tool named {name!r}.", False, took())
        problem = check_input(spec, args)
        if problem is not None:
            return ToolOutcome(f"Error: {problem}.", False, took())
        assert isinstance(args, dict)
        loop = asyncio.get_running_loop()
        try:
            found = await asyncio.wait_for(
                loop.run_in_executor(self.pool, self._call, name, args), timeout=self.timeout
            )
        except NotesToolError as e:
            return ToolOutcome(f"Error: {str(e).rstrip('.')}.", False, took())
        except TimeoutError:
            return ToolOutcome(
                f"Error: the {name} call took longer than {self.timeout:g} seconds.", False, took()
            )
        except OSError as e:  # a file that cannot be read: said in words, not with the system's text
            return ToolOutcome(f"Error: the file could not be read ({type(e).__name__}).", False, took())
        return ToolOutcome(found.text, True, took(), items=len(found.files))
