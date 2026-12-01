"""Import a folder of markdown files.

Two kinds of file are read:

* Edgewise mirror files (``edgewise demo generate`` writes them to data/demo-graph/): front matter with
  ``_id``, ``_label`` and every property as a JSON value, and a ``## Links`` list whose ``->`` lines are
  the node's outgoing edges. These read back into exactly the graph they came from.
* Any other markdown file becomes a ``Doc``: its path relative to the folder, its first ``# `` heading
  (or file name) as the title, and its text as the body. Links between such files, ``[text](other.md)``
  or ``[[other]]``, become ``REFERENCES`` edges.

The mirror's own README (an index of every file) is skipped.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..graphio import Workspace

_LINK_LINE = re.compile(r"^- ([A-Z][A-Z0-9_]*) -> \[([^\]]+)\]")
_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
_WIKI_LINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
_HEADING = re.compile(r"^# (.+)$", re.MULTILINE)
MIRROR_INDEX = "<!-- edgewise mirror index -->"  # the mirror's README; an index, not a document


def _front_matter(text: str) -> tuple[dict[str, str], str] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        name, sep, value = line.partition(": ")
        if sep:
            fields[name.strip()] = value
    return fields, text[end + 5 :]


def read_markdown(folder: str | Path) -> Workspace:
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(f"{root} is not a folder")
    ws = Workspace()
    plain: dict[str, str] = {}
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        parsed = _front_matter(text)
        if parsed and "_id" in parsed[0] and "_label" in parsed[0]:
            fields, body = parsed
            node_id = json.loads(fields.pop("_id"))
            label = json.loads(fields.pop("_label"))
            props: dict[str, Any] = {name: json.loads(value) for name, value in fields.items()}
            ws.add(label, props)
            for line in body.splitlines():
                m = _LINK_LINE.match(line)
                if m:
                    ws.link(m.group(1), node_id, m.group(2))
        elif MIRROR_INDEX not in text:
            plain[rel] = text
    for rel, text in plain.items():
        heading = _HEADING.search(text)
        title = heading.group(1).strip() if heading else Path(rel).stem.replace("-", " ")
        ws.add("Doc", {"path": rel, "title": title, "body": text.strip()})
    by_stem = {Path(rel).stem.lower(): rel for rel in plain}
    for rel, text in plain.items():
        here = Path(rel).parent
        targets = set()
        for target in _MD_LINK.findall(text):
            resolved = (here / target).as_posix()
            parts: list[str] = []
            for part in resolved.split("/"):
                if part == "..":
                    if parts:
                        parts.pop()
                elif part not in ("", "."):
                    parts.append(part)
            targets.add("/".join(parts))
        for name in _WIKI_LINK.findall(text):
            hit = by_stem.get(Path(name.strip()).stem.lower())
            if hit:
                targets.add(hit)
        for target in sorted(targets):
            if target in plain and target != rel:
                ws.link("REFERENCES", f"Doc:{rel}", f"Doc:{target}")
    return ws
