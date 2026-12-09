"""Helpers for the compare runner's tests: Claude Code's stream-json made from the bench's dev recordings,
the stand-in ``claude`` (runner_fake_claude.py) and a runner wired to it.

The streams are built from the dev set's recordings only (``pilot-dev-2-after`` for arm R, Relate's own
server, and ``pilot-dev-3b`` for arm E, the crew brief), never from a counted-test or sealed set. Every
model turn, tool call, input, result, error and token count in a stream is the recording's own; what the
recordings do not hold is given the shape Claude Code writes with ``--output-format stream-json
--verbose --include-partial-messages``: the init event, the message_start / message_delta /
message_stop envelope around each turn, one assistant event per content block, tool results as user
events, a rate_limit_event and the closing result event.

One shape requirement goes beyond the recordings: the bench stops arm E when ``answer`` succeeds, while
Claude Code always ends a session with a model turn after the last tool result. So a scoped stream ends
with one short text turn (``CLOSING``), and its tokens are added to what the recording says.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from edgewise.audit import Receipt
from edgewise.runner.catalog import Catalog
from edgewise.runner.config import RunnerConfig
from edgewise.runner.convert import SideStream
from edgewise.runner.launch import SERVER
from edgewise.runner.prepare import Prepared
from edgewise.runner.run import Runner
from tests.conftest import ROOT

RECORDED: dict[str, Path] = {
    "open": ROOT / "bench/results/pilot-dev-2-after-2026-12-02/runs/r1/R",
    "scoped": ROOT / "bench/results/pilot-dev-3b-2026-12-03/runs/r1/E",
}
METRICS: dict[str, tuple[Path, str]] = {
    "open": (ROOT / "bench/results/pilot-dev-2-after-2026-12-02/metrics-v2.json", "R"),
    "scoped": (ROOT / "bench/results/pilot-dev-3b-2026-12-03/metrics-v2.json", "E"),
}
TOOLS: dict[str, tuple[str, ...]] = {"open": ("get_schema", "read_cypher"), "scoped": ("brief", "answer")}
MODEL = "claude-sonnet-5-5"
FAKE = Path(__file__).with_name("runner_fake_claude.py")
TOKEN = "test-oauth-token-not-a-secret"  # a placeholder the fake receives, never a real one
# The scoped side's closing turn (see the module docstring): its usage is added to the recording's.
CLOSING_TEXT = "Answered above, with the items it rests on."
CLOSING = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0,
    "output_tokens": 14,
}
RESETS_AT = 1_830_000_000  # a window reset far ahead of any test clock


# The dev recordings ------------------------------------------------------------------------------------


def recording(side: str, question: str = "d27") -> list[dict[str, Any]]:
    path = RECORDED[side] / f"{question}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def recorded_questions(side: str) -> list[str]:
    return sorted(p.stem for p in RECORDED[side].glob("d*.jsonl"))


def bench_metrics(side: str, question: str) -> dict[str, Any]:
    path, arm = METRICS[side]
    rows = json.loads(path.read_text(encoding="utf-8"))
    return next(r for r in rows if r["arm"] == arm and r["id"] == question)


def _tool_input_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def stream_from_recording(
    side: str,
    question: str = "d27",
    *,
    model_seconds: float = 0.0,
    tool_seconds: float = 0.0,
    partial: bool = True,
) -> list[dict[str, Any]]:
    """One side's stream-json for a dev question, as the fake plays it (pseudo-lines included)."""
    events = recording(side, question)
    server = SERVER[side]
    out: list[dict[str, Any]] = [
        {
            "type": "system",
            "subtype": "init",
            "cwd": "(the run's working folder)",
            "session_id": "",
            "tools": [f"mcp__{server}__{t}" for t in TOOLS[side]],
            "mcp_servers": [{"name": server, "status": "connected"}],
            "model": MODEL,
            "permissionMode": "dontAsk",
            "slash_commands": [],
            "apiKeySource": "none",
            "output_style": "default",
        },
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": "allowed",
                "unifiedWindows": {
                    "five_hour": {"utilization": 0.12, "resetsAt": RESETS_AT, "status": "allowed"},
                    "seven_day": {"utilization": 0.03, "resetsAt": RESETS_AT, "status": "allowed"},
                },
            },
            "session_id": "",
        },
    ]
    models = [e for e in events if e["event"] == "model"]
    tools = [e for e in events if e["event"] == "tool"]
    final = next(e for e in events if e["event"] == "final")
    turns = [(m, [t for t in tools if t["turn"] == m["turn"]]) for m in models]
    if side == "scoped":
        closing = {"turn": len(models) + 1, "text": CLOSING_TEXT, "usage": CLOSING, "stop_reason": "end_turn"}
        turns.append((closing, []))
    usage_sum = dict.fromkeys(CLOSING, 0)
    for model, calls in turns:
        n = model["turn"]
        usage = {k: int(model["usage"].get(k, 0)) for k in CLOSING}
        for k in usage_sum:
            usage_sum[k] += usage[k]
        msg_id = f"msg_{side}_{n:02d}"
        blocks: list[dict[str, Any]] = []
        if model["text"]:
            blocks.append({"type": "text", "text": model["text"]})
        for k, call in enumerate(calls):
            blocks.append(
                {
                    "type": "tool_use",
                    "id": f"toolu_{side}_{n:02d}_{k}",
                    "name": f"mcp__{server}__{call['name']}",
                    "input": call["input"],
                }
            )
        start_usage = {**usage, "output_tokens": 1}
        message = {"id": msg_id, "type": "message", "role": "assistant", "model": MODEL}
        if partial:
            out.append(
                {
                    "type": "stream_event",
                    "event": {
                        "type": "message_start",
                        "message": {**message, "content": [], "stop_reason": None, "usage": start_usage},
                    },
                    "session_id": "",
                }
            )
        if model_seconds:
            out.append({"_sleep": model_seconds})
        for i, block in enumerate(blocks):
            if partial:
                empty = (
                    {**block, "input": {}} if block["type"] == "tool_use" else {"type": "text", "text": ""}
                )
                delta = (
                    {"type": "input_json_delta", "partial_json": _tool_input_json(block["input"])}
                    if block["type"] == "tool_use"
                    else {"type": "text_delta", "text": block["text"]}
                )
                for inner in (
                    {"type": "content_block_start", "index": i, "content_block": empty},
                    {"type": "content_block_delta", "index": i, "delta": delta},
                    {"type": "content_block_stop", "index": i},
                ):
                    out.append({"type": "stream_event", "event": inner, "session_id": ""})
            out.append(
                {
                    "type": "assistant",
                    "message": {
                        **message,
                        "content": [block],
                        "stop_reason": None,
                        "usage": start_usage if partial else usage,
                    },
                    "parent_tool_use_id": None,
                    "session_id": "",
                }
            )
        if partial:
            out.append(
                {
                    "type": "stream_event",
                    "event": {
                        "type": "message_delta",
                        "delta": {"stop_reason": model["stop_reason"], "stop_sequence": None},
                        "usage": {"output_tokens": usage["output_tokens"]},
                    },
                    "session_id": "",
                }
            )
            out.append({"type": "stream_event", "event": {"type": "message_stop"}, "session_id": ""})
        for k, call in enumerate(calls):
            if tool_seconds:
                out.append({"_sleep": tool_seconds})
            if side == "scoped":
                nodes = [str(n["id"]) for n in call["nodes"]]
                out.append({"_receipt": {"tool": call["name"], "decision": "ALLOW"}})
                out.append({"_receipt": {"tool": call["name"], "decision": "RESULT", "nodes": nodes}})
            result: dict[str, Any] = {
                "tool_use_id": f"toolu_{side}_{n:02d}_{k}",
                "type": "tool_result",
                "content": [{"type": "text", "text": call["result"]}],
            }
            if call["is_error"]:
                result["is_error"] = True
            out.append(
                {
                    "type": "user",
                    "message": {"role": "user", "content": [result]},
                    "parent_tool_use_id": None,
                    "session_id": "",
                }
            )
    out.append(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "duration_ms": round(float(final.get("seconds", 0)) * 1000),
            "num_turns": len(turns),
            "result": CLOSING_TEXT if side == "scoped" else final["text"],
            "session_id": "",
            "usage": usage_sum,
            "permission_denials": [],
        }
    )
    return out


@dataclass(frozen=True)
class Expected:
    """What a side's totals must be for a dev question: the recording's own numbers."""

    question: str
    turns: int
    tokens_in: int
    tokens_out: int
    tool_calls: int
    items: list[int]  # per tool call, in order
    nodes: list[list[str]]  # per tool call
    answer: str


def expected(side: str, question: str = "d27") -> Expected:
    events = recording(side, question)
    models = [e for e in events if e["event"] == "model"]
    tools = [e for e in events if e["event"] == "tool"]
    final = next(e for e in events if e["event"] == "final")
    usages = [m["usage"] for m in models] + ([CLOSING] if side == "scoped" else [])

    def tokens_in(u: Mapping[str, int]) -> int:
        return (
            int(u.get("input_tokens", 0))
            + int(u.get("cache_creation_input_tokens", 0))
            + int(u.get("cache_read_input_tokens", 0))
        )

    answered = [t for t in tools if t["name"] == "answer" and not t["is_error"]]
    return Expected(
        question=events[0]["question"],
        turns=len(usages),
        tokens_in=sum(tokens_in(u) for u in usages),
        tokens_out=sum(int(u.get("output_tokens", 0)) for u in usages),
        tool_calls=len(tools),
        items=[len(t["nodes"]) for t in tools],
        nodes=[[str(n["id"]) for n in t["nodes"]] for t in tools],
        answer=answered[-1]["input"]["text"] if answered else final["text"],
    )


# Playing a stream without a process -----------------------------------------------------------------------


@dataclass
class Played:
    side: dict[str, Any]
    stream: SideStream
    finished: list[dict[str, Any]] = field(default_factory=list)  # steps in the order feed returned them


def play(
    side: str,
    lines: Iterable[Mapping[str, Any]],
    catalog: Catalog,
    *,
    step: float = 0.01,
    max_turns: int = 12,
    receipts: bool = True,
) -> Played:
    """Feed a stream to a SideStream with a clock that moves ``step`` seconds per event (and by each
    ``_sleep``); ``_receipt`` lines become the receipts the scoped side reads."""
    pending: list[Receipt] = []
    written = 0

    def source() -> list[Receipt]:
        fresh = list(pending)
        pending.clear()
        return fresh

    stream = SideStream(
        side,
        catalog,
        spawned_at=0.0,
        receipts=source if side == "scoped" and receipts else None,
        max_turns=max_turns,
    )
    now = 1.0
    finished: list[dict[str, Any]] = []
    for line in lines:
        if "_sleep" in line:
            now += float(line["_sleep"])
            continue
        if "_receipt" in line:
            r = line["_receipt"]
            written += 1
            pending.append(
                Receipt(
                    line=written,
                    at="2026-12-09T00:00:00+00:00",
                    agent="crew",
                    tool=r["tool"],
                    decision=r.get("decision", "RESULT"),
                    reason="OK",
                    token_id="t",
                    nodes=list(r.get("nodes", [])),
                )
            )
            continue
        if any(k.startswith("_") for k in line):
            continue
        now += step
        finished += stream.feed(dict(line), now)
    return Played(stream.finish(now + step), stream, finished)


# The stand-in claude ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class FakeClaude:
    binary: Path
    control: Path

    def script(self, side: str, lines: Iterable[Mapping[str, Any] | str]) -> None:
        text = "\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines)
        (self.control / f"{side}.jsonl").write_text(text + "\n", encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        folder = self.control / "calls"
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime_ns) if folder.is_dir() else []
        return [json.loads(p.read_text(encoding="utf-8")) for p in files]

    def call(self, side: str) -> dict[str, Any]:
        found = [c for c in self.calls() if c["side"] == side]
        assert len(found) == 1, f"{len(found)} {side} calls"
        return found[0]

    def clear_calls(self) -> None:
        for p in (self.control / "calls").glob("*.json"):
            p.unlink()


def install_fake_claude(folder: Path) -> FakeClaude:
    """A ``claude`` binary in ``folder/bin`` that runs the fake with ``folder/control``."""
    control = folder / "control"
    control.mkdir(parents=True)
    binary = folder / "bin" / "claude"
    binary.parent.mkdir(parents=True)
    binary.write_text(
        "#!/bin/sh\n"
        f'exec {shlex.quote(sys.executable)} {shlex.quote(str(FAKE))} {shlex.quote(str(control))} "$@"\n',
        encoding="utf-8",
    )
    binary.chmod(0o755)
    return FakeClaude(binary, control)


def make_runner(
    folder: Path,
    fake: FakeClaude,
    catalog: Catalog,
    *,
    token: str | None = TOKEN,
    usage: Any = None,
    grant_issuer: Any = None,
    **changes: Any,
) -> Runner:
    """A runner on the fake claude. The store copies are placeholders: the fake never opens them, and the
    real copies are tested on their own (test_runner_config.py)."""
    relate = folder / "relate"
    relate.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    relate.chmod(0o755)
    stores = folder / "stores"
    stores.mkdir()
    open_store, scoped_store = stores / "open.rl", stores / "scoped.rl"
    for f in (open_store, scoped_store):
        f.write_bytes(b"placeholder")
    cfg = RunnerConfig(
        claude=fake.binary, relate=relate, store=open_store, state_dir=folder / "state", **changes
    )
    prepared = Prepared(
        source=open_store,
        digest="0" * 64,
        open_store=open_store,
        scoped_store=scoped_store,
        boundary={"region": "v2-crew@test", "private_inside": 0},
        catalog=catalog,
    )

    def issue(_cfg: RunnerConfig, store: Path, home: Path) -> Path:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        grant = home / "grants" / "crew.grant"
        grant.parent.mkdir()
        grant.write_text(str(store), encoding="utf-8")
        return grant

    return Runner(cfg, token=token, prepared=prepared, usage=usage, grant_issuer=grant_issuer or issue)


def default_scripts(fake: FakeClaude, question: str = "d27", **timing: float) -> None:
    for side in ("open", "scoped"):
        fake.script(side, stream_from_recording(side, question, **timing))


# Processes ------------------------------------------------------------------------------------------------


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_gone(pids: Iterable[int], seconds: float = 5.0) -> list[int]:
    """The pids still running after ``seconds`` (a killed orphan is reaped by init a moment later)."""
    left = list(pids)
    deadline = time.monotonic() + seconds
    while left and time.monotonic() < deadline:
        left = [p for p in left if alive(p)]
        if left:
            time.sleep(0.05)
    return left


def pids_of(fake: FakeClaude) -> list[int]:
    return [p for c in fake.calls() for p in (c["pid"], c["server_pid"])]


class Events:
    """Collects what a runner emits, in order."""

    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, data: dict[str, Any]) -> None:
        self.items.append((name, data))

    def of(self, side: str) -> list[tuple[str, dict[str, Any]]]:
        return [(n, d) for n, d in self.items if d.get("side") == side]

    def names(self, side: str) -> list[str]:
        return [n for n, _ in self.of(side)]

    def __iter__(self) -> Iterator[tuple[str, dict[str, Any]]]:
        return iter(self.items)
