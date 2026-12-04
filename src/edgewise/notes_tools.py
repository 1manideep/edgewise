"""File tools over a folder of notes, modelled on Claude Code's Glob, Grep and Read.

``list_files`` finds paths by glob pattern, ``grep`` searches contents with a regular expression, and
``read_file`` returns a file's lines with line numbers. Their limits are close to Claude Code's: 100
paths from a glob, 250 entries from a grep unless the caller asks for another limit, 2,000 lines from a
read, 2,000 characters a line, and 30,000 characters in any one result.

The tools never leave the folder. Every path is read relative to it (a leading ``/`` is the folder
itself); ``..`` may not climb above it; a symbolic link anywhere on a path is refused; and the walks of
``list_files`` and ``grep`` never follow or report a link. Files are read from disk on every call, as a
file tool would read them.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

GLOB_LIMIT = 100
GREP_HEAD_LIMIT = 250
READ_LINES = 2000
LINE_CHARS = 2000
RESULT_CHARS = 30_000
MAX_CONTEXT = 20
MODES = ("files_with_matches", "content", "count")


class NotesToolError(ValueError):
    """A call the tools refuse: a bad argument, a path outside the folder, a file that is not there."""


@dataclass
class Found:
    """A tool's text, and the files whose content (or path) it shows, in the order it shows them."""

    text: str
    files: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)  # the file lines it shows, for the links they hold


def _expand_braces(pattern: str) -> list[str]:
    """``a{b,c}d`` as ``abd`` and ``acd``, as glob tools read it (nested braces work)."""
    depth = 0
    start = -1
    for i, ch in enumerate(pattern):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                inner = pattern[start + 1 : i]
                parts, level, last = [], 0, 0
                for j, c in enumerate(inner):
                    if c == "{":
                        level += 1
                    elif c == "}":
                        level -= 1
                    elif c == "," and level == 0:
                        parts.append(inner[last:j])
                        last = j + 1
                parts.append(inner[last:])
                if len(parts) == 1:
                    continue
                return [x for p in parts for x in _expand_braces(pattern[:start] + p + pattern[i + 1 :])]
    return [pattern]


def glob_matcher(pattern: str) -> re.Pattern[str]:
    """A compiled glob: ``*`` and ``?`` stay inside one folder, ``**`` crosses folders, ``[...]`` and
    ``{a,b}`` work, and case is ignored. A pattern without ``/`` matches a file name in any folder."""
    pattern = pattern.strip().replace("\\", "/").removeprefix("./").lstrip("/")
    if not pattern:
        raise NotesToolError("the pattern is empty")
    alternatives = []
    for one in _expand_braces(pattern):
        if "/" not in one:
            one = "**/" + one
        alternatives.append(_translate(one))
    return re.compile("|".join(f"(?:{a})" for a in alternatives), re.IGNORECASE)


def _translate(pattern: str) -> str:
    """One glob (no braces) as a regular expression over a posix path."""
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i) and (i == 0 or pattern[i - 1] == "/"):
            out.append("(?:.*/)?")  # no folder, or any number of them
            i += 3
        elif pattern.startswith("**", i) and (i == 0 or pattern[i - 1] == "/") and i + 2 == n:
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            while i < n and pattern[i] == "*":
                i += 1
            out.append("[^/]*")
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        elif pattern[i] == "[":
            end = pattern.find("]", i + 2 if pattern[i + 1 : i + 2] in ("!", "^", "]") else i + 1)
            if end == -1:
                out.append(re.escape("["))
                i += 1
                continue
            inner = pattern[i + 1 : end]
            if inner[:1] in ("!", "^"):
                inner = "^" + inner[1:]
            out.append("[" + inner.replace("\\", "\\\\").replace("/", "") + "]")
            i = end + 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return "".join(out)


class NotesTools:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.real = self.root.resolve(strict=True)
        if not self.real.is_dir():
            raise NotesToolError(f"{root} is not a folder")

    # Paths ----------------------------------------------------------------------------------------------

    def resolve(self, path: str | None) -> Path:
        """``path`` inside the folder, or a refusal. Read relative to the folder, with ``/`` as the
        folder itself; ``..`` may not climb above it; no part of it may be a symbolic link."""
        if path is None:
            return self.root
        if not isinstance(path, str) or "\x00" in path:
            raise NotesToolError("the path is not a string of text")
        parts: list[str] = []
        for part in PurePosixPath(path.strip().replace("\\", "/")).parts:
            if part in ("/", "", "."):
                continue
            if part == "..":
                if not parts:
                    raise NotesToolError(f"{path} is outside the notes folder")
                parts.pop()
                continue
            parts.append(part)
        here = self.root
        for part in parts:
            here = here / part
            if here.is_symlink():
                raise NotesToolError(f"{path} is outside the notes folder")
        real = here.resolve()
        if real != self.real and not real.is_relative_to(self.real):
            raise NotesToolError(f"{path} is outside the notes folder")
        return here

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _files(self, under: Path) -> list[Path]:
        """Every plain file under ``under``, in path order, never through a symbolic link."""
        if under.is_file():
            return [under]
        if not under.is_dir():
            raise NotesToolError(f"no such file or folder: {self.rel(under) or '.'}")
        found = []
        for dirpath, dirnames, filenames in os.walk(under, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not Path(dirpath, d).is_symlink())
            for name in filenames:
                path = Path(dirpath, name)
                if not path.is_symlink() and path.is_file():
                    found.append(path)
        return sorted(found, key=self.rel)

    # The tools ------------------------------------------------------------------------------------------

    def list_files(self, pattern: str, path: str | None = None) -> Found:
        match = glob_matcher(pattern)
        hits = [self.rel(p) for p in self._files(self.resolve(path)) if match.fullmatch(self.rel(p))]
        if not hits:
            return Found("No files found")
        shown = hits[:GLOB_LIMIT]
        text = "\n".join(shown)
        if len(hits) > GLOB_LIMIT:
            text += (
                f"\n(Results are truncated: {len(hits)} files match, the first {GLOB_LIMIT} are shown. "
                "Use a more specific path or pattern.)"
            )
        return _capped(Found(text, shown))

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        *,
        glob: str | None = None,
        output_mode: str = "files_with_matches",
        case_insensitive: bool = False,
        context: int = 0,
        head_limit: int | None = None,
    ) -> Found:
        if output_mode not in MODES:
            raise NotesToolError(f"output_mode is one of {', '.join(MODES)}")
        if not isinstance(context, int) or isinstance(context, bool) or not 0 <= context <= MAX_CONTEXT:
            raise NotesToolError(f"context is a number of lines from 0 to {MAX_CONTEXT}")
        limit = GREP_HEAD_LIMIT if head_limit is None else head_limit
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise NotesToolError("head_limit is a whole number of at least 1")
        try:
            regex = re.compile(pattern, re.IGNORECASE if case_insensitive else 0)
        except re.error as e:
            raise NotesToolError(f"invalid regular expression: {e}") from None
        only = glob_matcher(glob) if glob else None
        files = [p for p in self._files(self.resolve(path)) if only is None or only.fullmatch(self.rel(p))]
        if output_mode == "files_with_matches":
            hits = [self.rel(p) for p in files if regex.search(_read(p))]
            if not hits:
                return Found("No files found")
            shown = hits[:limit]
            return _capped(
                Found(_listed(f"Found {len(hits)} {_plural(len(hits), 'file')}", shown, len(hits)), shown)
            )
        if output_mode == "count":
            counts = []
            for p in files:
                n = sum(1 for line in _read(p).splitlines() if regex.search(line))
                if n:
                    counts.append((self.rel(p), n))
            if not counts:
                return Found("No matches found")
            total = sum(n for _, n in counts)
            first = counts[:limit]
            body = [f"{rel}:{n}" for rel, n in first]
            many = len(counts)
            note = f"Found {total} matching {_plural(total, 'line')} in {many} {_plural(many, 'file')}"
            return _capped(Found(_listed(note, body, many), [r for r, _ in first]))
        out: list[str] = []
        shown_files: list[str] = []
        shown_lines: list[str] = []
        entries = 0
        more = False
        for p in files:
            lines = _read(p).splitlines()
            marks = [i for i, line in enumerate(lines) if regex.search(line)]
            if not marks:
                continue
            rel = self.rel(p)
            keep: list[int] = []
            for i in marks:
                keep.extend(range(max(0, i - context), min(len(lines), i + context + 1)))
            keep = sorted(set(keep))
            hit = set(marks)
            last = None
            for i in keep:
                if entries >= limit:
                    more = True
                    break
                if context and last is not None and i != last + 1:
                    out.append("--")  # between groups of context, as grep prints them
                sep = ":" if i in hit else "-"
                out.append(f"{rel}{sep}{i + 1}{sep}{_clip(lines[i])}")
                shown_lines.append(lines[i])
                if rel not in shown_files:
                    shown_files.append(rel)
                entries += 1
                last = i
            if more:
                break
            if context:
                out.append("--")
        if out and out[-1] == "--":
            out.pop()
        if not out:
            return Found("No matches found")
        text = "\n".join(out)
        if more:
            text += f"\n(Results are truncated at {limit} lines. Raise head_limit or narrow the pattern.)"
        return _capped(Found(text, shown_files, shown_lines))

    def read_file(self, path: str, offset: int | None = None, limit: int | None = None) -> Found:
        if not isinstance(path, str) or not path.strip():
            raise NotesToolError("path is required")
        target = self.resolve(path)
        if target.is_dir():
            raise NotesToolError(
                f"{self.rel(target) or '.'} is a folder; use list_files to see what is in it"
            )
        if not target.is_file():
            raise NotesToolError(f"no such file: {path}")
        start = 1 if offset is None else offset
        count = READ_LINES if limit is None else limit
        for name, value in (("offset", start), ("limit", count)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise NotesToolError(f"{name} is a whole number of at least 1")
        lines = _read(target).splitlines()
        rel = self.rel(target)
        if not lines:
            return Found("(This file is empty.)", [rel])
        if start > len(lines):
            raise NotesToolError(f"{rel} has {len(lines)} lines; offset {start} is past its end")
        count = min(count, READ_LINES)
        part = lines[start - 1 : start - 1 + count]
        text = "\n".join(f"{start + i:>6}\t{_clip(line)}" for i, line in enumerate(part))
        rest = len(lines) - (start - 1 + len(part))
        if rest > 0:
            text += f"\n({rest} more lines: read on with offset {start + len(part)}.)"
        return _capped(Found(text, [rel], part))


def _plural(n: int, word: str) -> str:
    return word if n == 1 else word + "s"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _clip(line: str) -> str:
    return line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + " [line cut]"


def _listed(head: str, rows: list[str], total: int) -> str:
    text = head + "\n" + "\n".join(rows)
    if total > len(rows):
        text += f"\n(Results are truncated at {len(rows)}. Raise head_limit or narrow the pattern.)"
    return text


def _capped(found: Found) -> Found:
    """At most ``RESULT_CHARS`` characters, cut at a line, with a note saying so."""
    if len(found.text) <= RESULT_CHARS:
        return found
    cut = found.text[:RESULT_CHARS]
    cut = cut[: cut.rfind("\n")] if "\n" in cut else cut
    found.text = cut + f"\n(Output cut at {RESULT_CHARS:,} characters. Narrow the search.)"
    found.files = [f for f in found.files if f in cut]
    found.lines = [line for line in found.lines if _clip(line) in cut]
    return found
