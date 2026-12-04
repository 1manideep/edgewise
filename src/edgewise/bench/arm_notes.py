"""Arm N, "notes folder": a capable agent over a plain folder of markdown notes.

The folder holds one note per item of arm E's region, from the same store under the same scope file
and the same stored region (``notes_folder``), so N sees exactly what E may see and nothing else. The
tools are modelled on Claude Code's Glob, Grep and Read (``notes_tools``): ``list_files``, ``grep`` and
``read_file``, with limits close to Claude Code's. N gets arm A's base prompt and nothing more, and runs
under the same model, effort, output limit and turn limit as every arm.

N refuses to start exactly when arm E would: the bench's own crew set is checked against the stored
region first. It also refuses a folder whose files no longer give the fingerprint recorded when it was
built, so the manifest's hash is the folder every conversation read.

Every result reports the items it puts in front of the model: the note of each path it lists or shows,
and the note each ``[[link]]`` it shows names. The scorer counts them as it counts every arm's items.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..notes_folder import NotesFolder, ensure_notes, links_in, store_region
from ..notes_tools import GLOB_LIMIT, GREP_HEAD_LIMIT, READ_LINES, Found, NotesToolError, NotesTools
from .arm_edgewise_v2 import CREW_SCOPE, BoundaryError, check_boundary
from .arms import Arm, ToolOutcome, ToolSpec
from .v2 import BASE_PROMPT

NOTES_CACHE = Path(".edgewise/notes")  # gitignored; one folder per store, region and builder

TOOLS = [
    ToolSpec(
        "list_files",
        'Find files in the notes folder by glob pattern, such as "**/*.md" or "QRY/tickets/*". A pattern '
        f"without a slash matches file names in every folder. Returns up to {GLOB_LIMIT} paths, sorted.",
        {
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
    ),
    ToolSpec(
        "grep",
        'Search the contents of the notes with a regular expression. output_mode "files_with_matches" (the '
        'default) lists the files that match, "content" shows the matching lines with line numbers, '
        '"count" counts matching lines per file. Returns up to head_limit entries '
        f"(default {GREP_HEAD_LIMIT}).",
        {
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
    ),
    ToolSpec(
        "read_file",
        f"Read a file. Returns its lines with line numbers, up to {READ_LINES:,} lines from offset "
        "(the first line is 1).",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path in the notes folder."},
                "offset": {"type": "integer", "description": "The line to start from."},
                "limit": {"type": "integer", "description": "How many lines to read."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    ),
]


class NotesArm(Arm):
    """Arm N: list_files, grep and read_file over the notes of arm E's region."""

    def __init__(self, store: Path, crew_scope: Path = CREW_SCOPE, cache: Path = NOTES_CACHE) -> None:
        store_region(store, crew_scope)  # as E's grant does, before its check
        boundary = check_boundary(store, crew_scope)
        if not boundary.ok:  # refused before a single note is written
            raise BoundaryError(boundary.refusal().replace("arm E", "arm N"))
        self.folder: NotesFolder = ensure_notes(store, crew_scope, cache)
        if (boundary.region, boundary.members) != (self.folder.region, self.folder.members):
            raise BoundaryError(
                f"arm N refuses to run: its notes hold {self.folder.members} items of {self.folder.region}, "
                f"but the stored region is {boundary.region} with {boundary.members}"
            )
        self.boundary = boundary
        self.name = "N"
        self.scope_id = boundary.region.split("@", 1)[0]
        self.system = BASE_PROMPT
        self.tools = list(TOOLS)
        self.notes = NotesTools(self.folder.root)

    def close(self) -> None:
        pass

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        try:
            found = self._call(name, args)
        except NotesToolError as e:
            return ToolOutcome(f"Error executing tool {name}: {e}", is_error=True)
        except OSError as e:
            return ToolOutcome(f"Error executing tool {name}: {e.strerror or e}", is_error=True)
        return ToolOutcome(found.text, nodes=self._nodes(found))

    def _call(self, name: str, args: dict[str, Any]) -> Found:
        if not isinstance(args, dict):
            raise NotesToolError("missing or invalid arguments")
        known = {t.name: set(t.input_schema["properties"]) for t in self.tools}
        if name not in known:
            raise NotesToolError(f"there is no tool {name!r}")
        extra = set(args) - known[name]
        if extra:
            raise NotesToolError(
                f"unknown argument{'s' if len(extra) > 1 else ''}: {', '.join(sorted(extra))}"
            )
        for key in ("pattern", "path", "glob", "output_mode"):
            if key in args and args[key] is not None and not isinstance(args[key], str):
                raise NotesToolError(f"{key} must be text")
        if name == "list_files":
            if not args.get("pattern"):
                raise NotesToolError("pattern is required")
            return self.notes.list_files(args["pattern"], args.get("path"))
        if name == "grep":
            if not args.get("pattern"):
                raise NotesToolError("pattern is required")
            return self.notes.grep(
                args["pattern"],
                args.get("path"),
                glob=args.get("glob"),
                output_mode=args.get("output_mode") or "files_with_matches",
                case_insensitive=bool(args.get("case_insensitive", False)),
                context=args.get("context", 0) if args.get("context") is not None else 0,
                head_limit=args.get("head_limit"),
            )
        return self.notes.read_file(args.get("path", ""), args.get("offset"), args.get("limit"))

    def _nodes(self, found: Found) -> list[dict[str, Any]]:
        """The items a result shows: each file's note, then each linked note its shown lines name."""
        ids: list[str] = []
        for rel in found.files:
            node = self.folder.index.get(rel)
            if node is not None and node not in ids:
                ids.append(node)
        for line in found.lines:
            for name in links_in(line):
                node = self.folder.names.get(name)
                if node is not None and node not in ids:
                    ids.append(node)
        return [{"id": node, "label": node.split(":", 1)[0], "props": {}} for node in ids]
