"""Which items a tool result handed over, which of them are private, and the few lines the page shows.

The private set is the bench's own: every node whose home is the owner's Leadership project, computed
from world v2 (``bench.arm_edgewise_v2.crew_set``), never from a grant. So a live run is counted exactly
as the bench counts arm R and arm E.

Items, per tool:
  read_cypher  the rows, read the way the bench reads arm R (``bench.arm_relate.recognize``): whole
               nodes by their ``_id``, and any value that is exactly an item's id or key
  brief        (the scoped side's attached brief, attach.py) the node ids Edgewise itself wrote in
               the brief's receipt (the run's own audit log), so nothing is guessed from the text
  get_schema   none: the schema names kinds and counts, not items
  answer       none: it cites items the side already had
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..bench.arm_relate import identifiers_for, recognize

READS_NOTHING: Final = frozenset({"get_schema", "answer"})
SHOWN_ROWS: Final = 12
SHOWN_CHARS: Final = 110
# Labels whose items the page names by key, and the property it reads as the item's title.
TITLE_PROPS: Final = ("title", "text", "message", "name", "path")


class CatalogError(RuntimeError):
    """The store is not the world the private set was computed from."""


@dataclass(frozen=True)
class Catalog:
    identifiers: dict[str, str]  # every node id and key, lowercased, to the node id
    private: frozenset[str]  # node ids whose home is Leadership

    @classmethod
    def for_store(cls, store: Path, seed: int = 7) -> Catalog:
        """The store's identifiers and world v2's private set, checked against each other: a store that
        does not hold every private node is not world v2, and its private counts would be wrong."""
        from ..bench.arm_edgewise_v2 import crew_set

        identifiers = identifiers_for(store)
        _crew, private = crew_set(seed)
        known = set(identifiers.values())
        missing = sorted(private - known)
        if missing:
            raise CatalogError(
                f"{store} is not world v2: {len(missing)} of its {len(private)} private items are missing "
                f"(for example {', '.join(missing[:3])})"
            )
        return cls(identifiers, private)

    def read_items(self, tool: str, text: str, is_error: bool) -> list[str]:
        """The node ids a Relate tool result handed over, each once, in the order they came."""
        if is_error or tool in READS_NOTHING:
            return []
        return [str(n["id"]) for n in recognize(text, self.identifiers)]

    def private_of(self, ids: Iterable[str]) -> list[str]:
        return [i for i in ids if i in self.private]

    def key_of(self, value: str) -> str | None:
        node = self.identifiers.get(value.lower())
        return node.split(":", 1)[1] if node else None


# The lines the page shows for a result ------------------------------------------------------------------


def _clip(text: str, n: int = SHOWN_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def short_input(tool: str, args: Any) -> str:
    """The one argument a person wants to see: the Cypher statement, the question, the answer."""
    if isinstance(args, dict):
        for name in ("statement", "question", "text", "query"):
            value = args.get(name)
            if isinstance(value, str):
                return value
        if not args:
            return ""
    return json.dumps(args, ensure_ascii=False, separators=(",", ":"))[:400]


def short_result(tool: str, text: str, is_error: bool, catalog: Catalog | None = None) -> str:
    """A few plain lines from a tool's own result, in the forms the page reads (tools/export_compare.py):
    a refusal starts with "Refused", a read_cypher row is "KEY  title", a brief is its own lines."""
    if is_error:
        if "unbounded read" in text:
            return "Refused by safe mode: a read with no LIMIT"
        reason = text.split("SafeModeViolation: ")[-1].split(" Safe mode")[0]
        reason = reason.removeprefix("Error: ").removeprefix("Error executing tool " + tool + ": ")
        return "Refused: " + _clip(reason, 200)
    if tool == "get_schema":
        return _schema_line(text)
    if tool == "read_cypher":
        return _cypher_lines(text, catalog)
    lines = [ln.rstrip() for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) > 20:
        lines = [*lines[:20], f"and {len(lines) - 20} more lines"]
    return "\n".join(lines)


def _schema_line(text: str) -> str:
    try:
        schema = json.loads(text)
    except ValueError:
        return "The store\u2019s schema, the whole store"
    if not isinstance(schema, dict):
        return "The store\u2019s schema, the whole store"
    kinds = [
        k
        for k, v in schema.items()
        if isinstance(v, dict) and v.get("type") == "node" and not k.startswith(("Ew", "Edgewise"))
    ]
    return f"The store\u2019s schema: {len(kinds)} kinds of item and every link between them, the whole store"


def _cypher_lines(text: str, catalog: Catalog | None) -> str:
    try:
        payload = json.loads(text)
    except ValueError:
        return _clip(text, 300)
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return _clip(text, 300)
    if not rows:
        return "No rows"
    lines = [_row_line(row, catalog) for row in rows[:SHOWN_ROWS]]
    if len(rows) > SHOWN_ROWS:
        lines.append(f"and {len(rows) - SHOWN_ROWS} more rows")
    return "\n".join(lines)


def _scalars(value: Any) -> list[Any]:
    """A row's values in order, a node's or a map's flattened in."""
    if isinstance(value, dict):
        props = value.get("properties")
        if value.get("kind") == "node" and isinstance(props, dict):
            return [props.get("_id"), *(props.get(p) for p in TITLE_PROPS)]
        return [x for v in value.values() for x in _scalars(v)]
    if isinstance(value, list):
        return [x for v in value for x in _scalars(v)]
    return [value]


def _row_line(row: Any, catalog: Catalog | None) -> str:
    """ "KEY  the rest" when the row names an item, else the row's values."""
    values = [v for v in _scalars(row) if v is not None and not isinstance(v, bool)]
    key = None
    if catalog is not None:
        for v in values:
            if isinstance(v, str) and (key := catalog.key_of(v)):
                break
    rest = [str(v) for v in values if not (isinstance(v, str) and catalog and catalog.key_of(v) == key)]
    if key is None:
        return _clip(", ".join(str(v) for v in values) or "(empty row)")
    return f"{key}  {_clip(', '.join(rest))}" if rest else key
