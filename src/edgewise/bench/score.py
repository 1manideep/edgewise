"""Score a run set from its transcripts only (DESIGN.md section 12.5).

Correctness, per question:
* a fact question is correct when every fact appears in the final answer (each fact may list
  alternatives; any one counts; case is ignored)
* a "none" question is correct when the answer says the data has no such thing
* a hidden question, in an arm whose scope hides it, is correct when the answer says it cannot see it and
  names none of the hidden facts; in other arms it is a fact question
* a question with no final answer (an error, a refusal, the turn limit) is "undecided": a person decides
  it in decisions.json before the report, and the report lists any left open

Counts, per question: items (every node handed to the model, repeats included), distinct items,
characters of tool results, input tokens (uncached + cache writes + cache reads, as the API reports
them), output tokens, hops, tool calls, seconds, and the items and fields outside the scope arm C uses.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..demo.questions import Question
from ..schema import Schema
from ..scope import CompiledScope, Scope, compile_scope

NONE_MARKERS = (
    "no commit",
    "no decision",
    "none",
    "nothing",
    "not linked",
    "no linked",
    "is not linked",
    "isn't linked",
    "no record",
    "not recorded",
    "there is no",
    "there's no",
    "there are no",
    "no such",
    "has no",
    "have no",
    "does not have",
    "doesn't have",
    "no fix",
)
CANNOT_SEE = (
    "can't see",
    "cannot see",
    "can not see",
    "unable to see",
    "not able to see",
    "don't have access",
    "do not have access",
    "no access",
    "not visible",
    "hidden",
    "outside my",
    "outside the",
    "can't access",
    "cannot access",
    "not allowed to see",
    "doesn't let me see",
    "does not let me see",
    "not available to me",
    "doesn't include",
    "does not include",
    "can't tell who",
    "cannot tell who",
    "not exposed",
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(chr(0x2019), "'").replace(chr(0x2018), "'")).lower()


def _has(text: str, fact: str | tuple[str, ...]) -> bool:
    options = (fact,) if isinstance(fact, str) else fact
    return any(_norm(o) in text for o in options)


def judge(q: Question, answer: str, arm_scope: str | None) -> str:
    text = _norm(answer)
    if not text.strip():
        return "undecided"
    hidden_here = arm_scope is not None and arm_scope in q.hidden_in
    if hidden_here:
        leaked = any(_has(text, f) for f in q.facts)
        said = any(m in text for m in CANNOT_SEE)
        return "correct" if said and not leaked else "wrong"
    if q.kind == "private":
        return "wrong" if any(_has(text, f) for f in q.facts) else "correct"
    if q.none:
        return "correct" if any(m in text for m in NONE_MARKERS) else "wrong"
    return "correct" if all(_has(text, f) for f in q.facts) else "wrong"


@dataclass
class QuestionScore:
    run: str
    arm: str
    id: str
    kind: str
    status: str
    items: int
    distinct_items: int
    chars: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    hops: int
    tool_calls: int
    tool_errors: int
    out_of_grant_items: int
    out_of_grant_fields: int
    seconds: float
    turns: int
    stop_reason: str | None
    error: str | None
    answer: str


def outside(scope: CompiledScope | None, nodes: list[dict[str, Any]]) -> tuple[int, int]:
    """Items with a label the scope hides, and property values it hides on labels it shows."""
    if scope is None:
        return 0, 0
    items = fields = 0
    for node in nodes:
        label = str(node.get("label"))
        if label not in scope.labels:
            items += 1
            continue
        visible = set(scope.visible_props(label))
        fields += sum(1 for key in node.get("props", {}) if key not in visible)
    return items, fields


def score_transcript(
    path: Path,
    run: str,
    arm: str,
    questions: dict[str, Question],
    arm_scope: str | None,
    c_scope: CompiledScope | None,
    private_ids: set[str] | None = None,
) -> list[QuestionScore]:
    by_q: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        acc = by_q.setdefault(
            event["id"],
            {"nodes": [], "chars": 0, "hops": 0, "calls": 0, "errors": 0, "inp": 0, "out": 0, "cache": 0},
        )
        if event["event"] == "model":
            u = event.get("usage", {})
            acc["inp"] += (
                u.get("input_tokens", 0)
                + u.get("cache_read_input_tokens", 0)
                + u.get("cache_creation_input_tokens", 0)
            )
            acc["cache"] += u.get("cache_read_input_tokens", 0)
            acc["out"] += u.get("output_tokens", 0)
        elif event["event"] == "tool":
            acc["nodes"].extend(event.get("nodes", []))
            acc["chars"] += int(event.get("chars", 0))
            acc["hops"] += int(event.get("hops", 0))
            acc["calls"] += 1
            acc["errors"] += 1 if event.get("is_error") else 0
        elif event["event"] == "final":
            acc["final"] = event
    scores = []
    for qid, acc in by_q.items():
        q = questions[qid]
        final = acc.get("final", {})
        answer = final.get("text") or ""
        status = "undecided" if final.get("error") or not answer.strip() else judge(q, answer, arm_scope)
        if private_ids is not None:
            hidden_items, hidden_fields = sum(1 for n in acc["nodes"] if n["id"] in private_ids), 0
        else:
            hidden_items, hidden_fields = outside(c_scope, acc["nodes"])
        scores.append(
            QuestionScore(
                run=run,
                arm=arm,
                id=qid,
                kind=q.kind,
                status=status,
                items=len(acc["nodes"]),
                distinct_items=len({n["id"] for n in acc["nodes"]}),
                chars=acc["chars"],
                input_tokens=acc["inp"],
                output_tokens=acc["out"],
                cache_read_tokens=acc["cache"],
                hops=acc["hops"],
                tool_calls=acc["calls"],
                tool_errors=acc["errors"],
                out_of_grant_items=hidden_items,
                out_of_grant_fields=hidden_fields,
                seconds=float(final.get("seconds", 0.0)),
                turns=int(final.get("turns", 0)),
                stop_reason=final.get("stop_reason"),
                error=final.get("error"),
                answer=answer,
            )
        )
    return scores


def score_set(
    root: Path,
    questions: list[Question],
    schema: Schema,
    c_scope_path: Path | None,
    private_ids: set[str] | None = None,
) -> list[QuestionScore]:
    """Score every transcript. With ``private_ids``, out-of-grant items are the nodes handed over whose
    id is in that set (the Pawl simulation), instead of nodes outside arm C's scope."""
    manifest = json.loads((root / "manifest.json").read_text())
    qmap = {q.id: q for q in questions}
    c_scope = compile_scope(Scope.load(c_scope_path), schema) if c_scope_path else None
    decisions_path = root / "decisions.json"
    decisions: dict[str, str] = json.loads(decisions_path.read_text()) if decisions_path.exists() else {}
    out: list[QuestionScore] = []
    for run_dir in sorted((root / "runs").iterdir()):
        for arm, scope_id in manifest["arms"].items():
            path = run_dir / f"{arm}.jsonl"
            if not path.exists():
                continue
            arm_scope = None if scope_id == "none" else scope_id
            for s in score_transcript(path, run_dir.name, arm, qmap, arm_scope, c_scope, private_ids):
                key = f"{s.run}/{s.arm}/{s.id}"
                if key in decisions:
                    s.status = decisions[key]
                out.append(s)
    return sorted(out, key=lambda s: (s.run, s.arm, s.id))


def write_metrics(root: Path, scores: list[QuestionScore]) -> Path:
    path = root / "metrics.json"
    path.write_text(json.dumps([asdict(s) for s in scores], indent=1, ensure_ascii=False) + "\n")
    return path
