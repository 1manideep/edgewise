"""Run the bench: every question, in every arm, for every run, written to transcripts.

Layout of a result set (DESIGN.md section 12.6):

    bench/results/<set>/manifest.json            what ran: commit, model, provider, settings, arms, scopes
    bench/results/<set>/runs/<run>/<arm>.jsonl   one line per event: question, model turn, tool call, final

Each question starts a fresh conversation (and, in arms B and C, a fresh grant and walker). Scoring and
the report read only these files.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .._version import __version__
from ..demo.questions import Question
from ..store import Store
from .arms import Arm, ToolSpec, edgewise_tool_specs, make_arm
from .providers import Provider, ToolResult

MAX_TURNS = 25


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603, S607
    except (OSError, subprocess.CalledProcessError):
        return ""


def manifest(
    *,
    set_id: str,
    provider: Provider,
    arms: Sequence[str],
    runs: int,
    scopes: dict[str, Path],
    store_path: Path,
    questions_path: Path | None,
    questions: Sequence[Question],
    arm_labels: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with Store.open(store_path) as store:
        store_id = store.meta.store_id
    qtext = json.dumps([q.model_dump(mode="json") for q in questions], sort_keys=True)
    return {
        "set": set_id,
        "started": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "commit": _git("rev-parse", "HEAD"),
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "edgewise": __version__,
        "store": str(store_path),
        "store_id": store_id,
        "questions": str(questions_path) if questions_path else "edgewise.demo:questions.toml",
        "questions_sha256": hashlib.sha256(qtext.encode()).hexdigest(),
        "question_count": len(questions),
        "arms": arm_labels or {a: ("none" if a == "A" else Path(scopes[a]).stem) for a in arms},
        "scored_against": Path(scopes["C"]).stem if "C" in scopes else None,
        "runs": runs,
        "max_turns": MAX_TURNS,
        **provider.settings(),
        **(extra or {}),
    }


def run_question(arm: Arm, provider: Provider, q: Question, write: Callable[[dict[str, Any]], None]) -> None:
    started = time.monotonic()
    write({"event": "question", "id": q.id, "kind": q.kind, "question": q.question})
    conv = provider.conversation(arm.system, arm.tools)
    turn = None
    error = None
    turns = 0
    try:
        turn = conv.ask(q.question)
        while True:
            turns += 1
            write(
                {
                    "event": "model",
                    "id": q.id,
                    "turn": turns,
                    "stop_reason": turn.stop_reason,
                    "text": turn.text,
                    "tool_calls": [c.name for c in turn.tool_calls],
                    "usage": turn.usage,
                    "model": turn.model,
                }
            )
            if not turn.tool_calls or turn.stop_reason not in ("tool_use", "pause_turn"):
                break
            if turns >= MAX_TURNS:
                write({"event": "limit", "id": q.id, "turns": turns})
                break
            results = []
            for call in turn.tool_calls:
                outcome = arm.call(call.name, call.input)
                write(
                    {
                        "event": "tool",
                        "id": q.id,
                        "turn": turns,
                        "name": call.name,
                        "input": call.input,
                        "is_error": outcome.is_error,
                        "chars": len(outcome.text),
                        "hops": outcome.hops,
                        "nodes": outcome.nodes,
                        "result": outcome.text,
                    }
                )
                results.append(ToolResult(call.id, outcome.text, outcome.is_error))
            turn = conv.reply(results)
    except Exception as e:  # recorded in the transcript; one failure does not stop the set
        error = f"{type(e).__name__}: {e}"
    write(
        {
            "event": "final",
            "id": q.id,
            "text": turn.text if turn else "",
            "stop_reason": turn.stop_reason if turn else None,
            "turns": turns,
            "seconds": round(time.monotonic() - started, 3),
            "error": error,
        }
    )


def run_set(
    *,
    out: Path,
    set_id: str,
    provider: Provider,
    questions: Sequence[Question],
    store_path: Path,
    scopes: dict[str, Path],
    arms: Sequence[str] = ("A", "B", "C"),
    runs: int = 1,
    jobs: int = 4,
    questions_path: Path | None = None,
    progress: Callable[[str], None] = lambda _: None,
    make: Callable[[str], Arm] | None = None,
    arm_labels: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> Path:
    """Run every question in every arm. ``make`` builds an arm by name instead of ``make_arm`` (the Pawl
    simulation's arms); ``arm_labels`` and ``extra`` go into the manifest."""
    root = out / set_id
    if (root / "manifest.json").exists():
        raise FileExistsError(f"{root} already has a run set; use a new --set name")
    (root / "runs").mkdir(parents=True)
    meta = manifest(
        set_id=set_id,
        provider=provider,
        arms=arms,
        runs=runs,
        scopes=scopes,
        store_path=store_path,
        questions_path=questions_path,
        questions=questions,
        arm_labels=arm_labels,
        extra=extra,
    )
    (root / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    tools: list[ToolSpec] = edgewise_tool_specs()

    def one(run: int, arm_name: str, q: Question) -> list[dict[str, Any]]:
        lines: list[dict[str, Any]] = []
        arm = make(arm_name) if make is not None else make_arm(arm_name, store_path, scopes, tools)
        try:
            run_question(arm, provider, q, lines.append)
        finally:
            arm.close()
        progress(f"run {run} arm {arm_name} {q.id}: done")
        return lines

    for run in range(1, runs + 1):
        run_dir = root / "runs" / f"r{run}"
        run_dir.mkdir()
        for arm_name in arms:
            with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
                results = list(pool.map(lambda q, r=run, a=arm_name: one(r, a, q), questions))
            with (run_dir / f"{arm_name}.jsonl").open("w", encoding="utf-8") as fh:
                for lines in results:  # question order, whatever order they finished in
                    for line in lines:
                        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    meta["finished"] = datetime.now(UTC).replace(microsecond=0).isoformat()
    (root / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    return root
