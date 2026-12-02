"""The audit log: Ratchet's authorization decisions and Edgewise's receipts, in one hash chain.

Ratchet's broker appends an ALLOW or DENY entry for every call. After a call completes, the gate
appends a RESULT entry built with ``ratchet_core.build_entry``, so both kinds share one chain. A RESULT
entry's ``args_digest`` holds the receipt itself as JSON: the session, the node ids and edges that
came back, the characters, and the budget left. Agent arguments are only ever stored as a hash.

``verify`` replays the chain with ``ratchet_core.verify_audit_chain``; editing, removing or reordering
any line breaks it.
"""

from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from ratchet_core import verify_audit_chain


class Receipt(BaseModel):
    line: int
    at: str
    agent: str
    tool: str
    decision: str
    reason: str
    token_id: str
    session_id: str | None = None
    nodes: list[str] = []
    edges: list[tuple[str, str, str]] = []
    items: int = 0
    chars: int = 0
    hops: int = 0
    budget: dict[str, int] | None = None
    answer_id: str | None = None  # on the answer call that ended a question
    error: str | None = None
    # Set only when the second region check dropped rows the first check let through: the join and
    # the member list disagree, which never happens unless the store or the code is wrong.
    alarm: str | None = None
    dropped: int = 0


class ChainCheck(BaseModel):
    ok: bool
    entries: int
    first_bad_line: int | None = None


def _agent(chain: list[Any]) -> str:
    uri = str(chain[-1]) if chain else ""
    # ratchet://<agent>/<fingerprint>
    return uri.removeprefix("ratchet://").split("/", 1)[0] if uri else ""


def read_receipts(path: str | Path, after: int = 0) -> list[Receipt]:
    """Entries after line ``after`` (1-based line numbers), oldest first."""
    p = Path(path)
    if not p.exists():
        return []
    out: list[Receipt] = []
    with p.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if n <= after or not line.strip():
                continue
            rec = json.loads(line)
            body: dict[str, Any] = {}
            if rec.get("decision") == "RESULT":
                body = json.loads(rec["args_digest"])
            out.append(
                Receipt(
                    line=n,
                    at=datetime.fromtimestamp(float(rec["timestamp"]), UTC).isoformat(),
                    agent=_agent(rec.get("delegation_chain", [])),
                    tool=str(rec["tool_name"]),
                    decision=str(rec["decision"]),
                    reason=str(rec["reason_code"]),
                    token_id=str(rec["token_id"]),
                    session_id=body.get("session_id"),
                    nodes=list(body.get("nodes", [])),
                    edges=[tuple(e) for e in body.get("edges", [])],
                    items=int(body.get("items", 0)),
                    chars=int(body.get("chars", 0)),
                    hops=int(body.get("hops", 0)),
                    budget=body.get("budget"),
                    answer_id=body.get("answer_id"),
                    error=body.get("error"),
                    alarm=body.get("alarm"),
                    dropped=int(body.get("dropped", 0)),
                )
            )
    return out


def verify(path: str | Path) -> ChainCheck:
    p = Path(path)
    if not p.exists():
        return ChainCheck(ok=True, entries=0)
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if verify_audit_chain(p):
        return ChainCheck(ok=True, entries=len(lines))
    # Find the first line where the chain breaks: the shortest failing prefix.
    lo, hi = 1, len(lines)
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "prefix.jsonl"
        while lo < hi:
            mid = (lo + hi) // 2
            probe.write_text("\n".join(lines[:mid]) + "\n", encoding="utf-8")
            if verify_audit_chain(probe):
                lo = mid + 1
            else:
                hi = mid
    return ChainCheck(ok=False, entries=len(lines), first_bad_line=lo)
