"""Import a graph from a JSON file in the canonical form.

    {"nodes": {"Ticket": [{"key": "T-1", "title": "..."}], ...},
     "edges": {"BLOCKS": [["Ticket:T-1", "Ticket:T-2"]], ...}}

Node ids are ``<Label>:<key>``. ``edgewise export json`` writes this form from any store.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..graphio import Workspace


def read_json(path: str | Path) -> Workspace:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    return Workspace.from_json(data)
