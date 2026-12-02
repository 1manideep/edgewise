"""The AI clients of one home: each is an Edgewise agent with its own key, grant and link, plus a display
name and a hue slot for the UI.

The identity is the agent and its grant (docs/specs/one-memory-many-ais.md section 1). This file only
records how the UI names each one, so it holds no secret and no authority:

    <home>/clients.json   {"clients": [{"name": "claude-code", "display": "Claude Code", "slot": 0}, ...]}

A slot is 0 to 3, one per hue the UI owns; a fifth client gets no slot. An agent missing from the file
shows under its agent name, with no slot.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from .grants import AGENT_NAME, Home

FILE = "clients.json"
SLOTS = 4
MAX_DISPLAY_CHARS = 40


class ClientError(ValueError):
    """A client entry, display name or slot is not valid."""


@dataclass(frozen=True)
class Client:
    name: str
    display: str
    slot: int | None


def path(home: Home) -> Path:
    return home.root / FILE


def _display(text: str) -> str:
    """A display name: plain text, 1 to 40 characters after trimming, no control or invisible characters."""
    clean = unicodedata.normalize("NFC", text).strip()
    if not 1 <= len(clean) <= MAX_DISPLAY_CHARS:
        raise ClientError(f"A display name is 1 to {MAX_DISPLAY_CHARS} characters.")
    if any(unicodedata.category(ch)[0] == "C" for ch in clean):
        raise ClientError("A display name is plain text, with no control or invisible characters.")
    return clean


def _slot(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < SLOTS:
        raise ClientError(f"A slot is a whole number from 0 to {SLOTS - 1}.")
    return value


def _check(clients: Iterable[Client]) -> list[Client]:
    out: list[Client] = []
    names: set[str] = set()
    slots: dict[int, str] = {}
    for c in clients:
        if not AGENT_NAME.fullmatch(c.name):
            raise ClientError(f"{c.name!r} is not a valid agent name.")
        if c.name in names:
            raise ClientError(f"{c.name} is listed twice.")
        if c.slot is not None and c.slot in slots:
            raise ClientError(f"Slot {c.slot} is taken by {slots[c.slot]}.")
        names.add(c.name)
        if c.slot is not None:
            slots[c.slot] = c.name
        out.append(c)
    return sorted(out, key=lambda c: (c.slot is None, c.slot if c.slot is not None else 0, c.name))


def load(home: Home) -> list[Client]:
    """The clients in slot order (clients with no slot last, by name). No file means no clients."""
    p = path(home)
    if not p.exists():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))["clients"]
        clients = [Client(str(r["name"]), _display(str(r["display"])), _slot(r.get("slot"))) for r in rows]
    except (KeyError, TypeError, ValueError) as e:
        raise ClientError(f"{p} is not a valid clients file ({e})") from e
    return _check(clients)


def save(home: Home, clients: Iterable[Client]) -> None:
    checked = _check(clients)
    p = path(home)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"clients": [asdict(c) for c in checked]}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def place(home: Home, name: str, display: str, slot: int | None = None) -> list[Client]:
    """Every client after adding ``name`` or renaming it, without writing anything. A client keeps its
    slot unless ``slot`` moves it; one without a slot takes ``slot`` or the lowest free one (none when
    all four are taken)."""
    if not AGENT_NAME.fullmatch(name):
        raise ClientError(f"{name!r} is not a valid agent name: use lowercase letters, digits and hyphens.")
    display = _display(display)
    slot = _slot(slot)
    clients = load(home)
    current = next((c for c in clients if c.name == name), None)
    others = [c for c in clients if c.name != name]
    taken = {c.slot: c for c in others if c.slot is not None}
    if slot is not None and slot in taken:
        owner = taken[slot]
        raise ClientError(f"Slot {slot} is {owner.display}'s ({owner.name}). Pick another slot.")
    if slot is None and current is not None:
        slot = current.slot
    if slot is None:
        slot = next((s for s in range(SLOTS) if s not in taken), None)
    return _check([*others, Client(name, display, slot)])


def upsert(home: Home, name: str, display: str, slot: int | None = None) -> Client:
    """Add a client or update it (see ``place``), and write the file."""
    clients = place(home, name, display, slot)
    save(home, clients)
    return next(c for c in clients if c.name == name)


def find(home: Home, name: str) -> Client | None:
    return next((c for c in load(home) if c.name == name), None)


def display_name(home: Home, agent: str) -> str:
    """How the UI names an agent: its client display name, or the agent name itself."""
    try:
        found = find(home, agent)
    except ClientError:
        return agent
    return found.display if found is not None else agent
