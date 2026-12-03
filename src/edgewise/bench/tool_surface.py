"""The published tool list of every bench arm, pinned (docs/specs/regions-and-protocol-v2.md 10.2).

What a model is handed on every turn is the tool list: names, descriptions and input schemas, and for
the Edgewise arms the server's instructions. A change to any of it changes what a bench measures, so
``tests/golden/tool_tokens.json`` records each arm's list, tool by tool, with a SHA-256 of each tool and
of the whole. ``tests/test_tool_surface.py`` fails on any difference and names the tool and what about it
changed; ``python scripts/count_tool_tokens.py --write`` records the new list on purpose.

Everything here is offline. Arms F and A are built on an empty throwaway store with hashed vectors, only
to read the tools they publish. Arm R's tools are whatever Relate's own server lists: the bench pins the
binary instead (version and SHA-256 in every manifest), so R is not in the golden.

Sizes are characters of the exact JSON a request carries, which is exact, and an estimate of tokens, which
is not: counting tokens takes the API's endpoint, and nothing here calls it.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from ..embed import HashEmbedder
from ..mcp_server import INSTRUCTIONS
from ..schema import Schema
from ..store import Store
from .arms import ToolSpec, edgewise_tool_specs

FORMAT: Final = 1
ARMS: Final = ("F", "A", "E", "B")
ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "tests" / "golden" / "tool_tokens.json"
REGEN = "python scripts/count_tool_tokens.py --write"

# Spec 10.2 measured 986 tokens for a surface of about 1,700 characters, 285 of them the API's fixed
# tool-use preamble: about 2.4 characters a token. An estimate only; the endpoint's count is the truth.
PREAMBLE_TOKENS: Final = 285
CHARS_PER_TOKEN: Final = 2.4


def _digest(value: Any) -> str:
    return hashlib.sha256(compact(value).encode()).hexdigest()


def compact(value: Any) -> str:
    """The JSON a request carries for ``value``: sorted keys, no spaces, characters as they are."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _tools(specs: Sequence[ToolSpec]) -> dict[str, dict[str, Any]]:
    return {
        t.name: {"description": t.description, "input_schema": t.input_schema, "sha256": _digest(
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        )}
        for t in specs
    }  # fmt: skip


def _flat_and_typical() -> tuple[list[ToolSpec], list[ToolSpec]]:
    """The tools of arms F and A. They are built by the arms' own constructors, so they are the lists the
    runs send, read from an empty store."""
    from .arm_flat import FlatArm
    from .arms import TypicalArm

    text = (ROOT / "edgewise.schema.toml").read_text()
    text = re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-64"', text)
    text = re.sub(r"embedding_dimensions = \d+", "embedding_dimensions = 64", text)
    with tempfile.TemporaryDirectory(prefix="edgewise-surface-") as tmp:
        path = Path(tmp) / "empty.rl"
        Store.create(path, Schema.from_toml(text), HashEmbedder(64), store_id="tool-surface").close()
        flat, typical = FlatArm(path), TypicalArm(path)
        try:
            return list(flat.tools), list(typical.tools)
        finally:
            flat.close()
            typical.close()


def current() -> dict[str, Any]:
    """The published surface of every arm as the tree builds it now, in the golden's own shape."""
    flat, typical = _flat_and_typical()
    edgewise = edgewise_tool_specs()
    arms: dict[str, dict[str, Any]] = {}
    for name, specs, instructions in (
        ("F", flat, None),
        ("A", typical, None),
        ("E", edgewise, INSTRUCTIONS),
        ("B", edgewise, INSTRUCTIONS),
    ):
        tools = _tools(specs)
        body = compact(
            [{"name": n, **{k: v for k, v in t.items() if k != "sha256"}} for n, t in tools.items()]
        )
        chars = len(body) + len(instructions or "")
        arms[name] = {
            "tools": tools,
            "instructions": instructions,
            "sha256": _digest({"tools": body, "instructions": instructions}),
            "characters": chars,
            "estimated_tokens": round(chars / CHARS_PER_TOKEN) + PREAMBLE_TOKENS,
        }
    return {
        "format": FORMAT,
        "about": (
            "The tool list each bench arm publishes, pinned (spec 10.2). Arm R's tools are Relate's own and "
            "are pinned by its binary's SHA-256 in every manifest, not here. characters is exact. "
            "estimated_tokens is characters / 2.4 plus 285, an offline estimate, not a count."
        ),
        "estimate": {"characters_per_token": CHARS_PER_TOKEN, "preamble_tokens": PREAMBLE_TOKENS},
        "arms": arms,
    }


def differences(golden: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """One sentence for each thing that differs, naming the arm and the tool, empty when none does."""
    out: list[str] = []
    if golden.get("format") != now.get("format"):
        return [f"the golden's format is {golden.get('format')} and the tree's is {now.get('format')}"]
    gone = sorted(set(golden["arms"]) - set(now["arms"]))
    new = sorted(set(now["arms"]) - set(golden["arms"]))
    out += [f"arm {a} is in the golden and not in the tree" for a in gone]
    out += [f"arm {a} is in the tree and not in the golden" for a in new]
    for arm in sorted(set(golden["arms"]) & set(now["arms"])):
        g, n = golden["arms"][arm], now["arms"][arm]
        gt, nt = g["tools"], n["tools"]
        out += [f"arm {arm}: tool {t} is no longer published" for t in gt if t not in nt]
        out += [f"arm {arm}: tool {t} is newly published" for t in nt if t not in gt]
        for tool in (t for t in gt if t in nt):
            a, b = gt[tool], nt[tool]
            if a["description"] != b["description"]:
                out.append(f"arm {arm}: the description of tool {tool} changed")
            if a["input_schema"] != b["input_schema"]:
                out.append(f"arm {arm}: {_schema_change(tool, a['input_schema'], b['input_schema'])}")
        if g["instructions"] != n["instructions"]:
            out.append(f"arm {arm}: the server instructions changed")
        if not any(o.startswith(f"arm {arm}") for o in out) and g["sha256"] != n["sha256"]:
            out.append(f"arm {arm}: the published list differs from the golden")
        if g["characters"] != n["characters"]:
            out.append(
                f"arm {arm}: {g['characters']} characters (about {g['estimated_tokens']} tokens, estimated) "
                f"became {n['characters']} (about {n['estimated_tokens']})"
            )
    return out


def _schema_change(tool: str, old: Mapping[str, Any], new: Mapping[str, Any]) -> str:
    po, pn = old.get("properties", {}), new.get("properties", {})
    parts = [f"parameter {p} was added" for p in pn if p not in po]
    parts += [f"parameter {p} was removed" for p in po if p not in pn]
    parts += [f"parameter {p} changed" for p in po if p in pn and po[p] != pn[p]]
    if set(old.get("required", [])) != set(new.get("required", [])):
        parts.append("the required parameters changed")
    return f"the input schema of tool {tool} changed" + (": " + ", ".join(parts) if parts else "")


def render(surface: Mapping[str, Any]) -> str:
    return json.dumps(surface, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def load_golden(path: Path = GOLDEN) -> dict[str, Any]:
    return dict(json.loads(path.read_text(encoding="utf-8")))
