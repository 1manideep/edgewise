"""Summaries and the report, from metrics only (DESIGN.md section 12.6).

Per arm and run: questions answered correctly, and per-question medians of items, characters, input
tokens, hops and seconds, plus the total items and fields outside arm C's scope. Across runs: the median
and the range of each. The pre-registered bar (bench/PREREGISTRATION.md) is checked on those numbers, and
the README block is generated from summary.json; no number is typed by hand.
"""

from __future__ import annotations

import json
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from .score import QuestionScore

README_START = "<!-- bench:start -->"
README_END = "<!-- bench:end -->"
SETTINGS = (
    "provider",
    "model",
    "effort",
    "max_tokens",
    "sampling",
    "max_turns",
    "arms",
    "question_count",
    "questions_sha256",
    "store_id",
    "started",
    "finished",
)
ARM_NAMES = {"A": "Typical tools (search, read_item)", "B": "Edgewise, open scope", "C": "Edgewise, scoped"}


def _median(xs: list[float]) -> float:
    return float(statistics.median(xs)) if xs else 0.0


def _span(xs: list[float]) -> dict[str, float]:
    return {"median": _median(xs), "min": float(min(xs)) if xs else 0.0, "max": float(max(xs)) if xs else 0.0}


def summarize(manifest: dict[str, Any], scores: list[QuestionScore]) -> dict[str, Any]:
    per_run: dict[str, dict[str, list[QuestionScore]]] = defaultdict(lambda: defaultdict(list))
    for s in scores:
        per_run[s.arm][s.run].append(s)
    arms: dict[str, Any] = {}
    for arm, runs in sorted(per_run.items()):
        rows: list[dict[str, Any]] = []
        for run, qs in sorted(runs.items()):
            rows.append(
                {
                    "run": run,
                    "correct": sum(1 for q in qs if q.status == "correct"),
                    "undecided": sum(1 for q in qs if q.status == "undecided"),
                    "questions": len(qs),
                    "items": _median([q.items for q in qs]),
                    "distinct_items": _median([q.distinct_items for q in qs]),
                    "chars": _median([q.chars for q in qs]),
                    "input_tokens": _median([q.input_tokens for q in qs]),
                    "output_tokens": _median([q.output_tokens for q in qs]),
                    "hops": _median([q.hops for q in qs]),
                    "seconds": _median([q.seconds for q in qs]),
                    "out_of_grant_items": sum(q.out_of_grant_items for q in qs),
                    "out_of_grant_fields": sum(q.out_of_grant_fields for q in qs),
                    "total_input_tokens": sum(q.input_tokens for q in qs),
                    "total_output_tokens": sum(q.output_tokens for q in qs),
                }
            )
        keys = [k for k in rows[0] if k not in ("run",)]
        arms[arm] = {
            "name": ARM_NAMES.get(arm, arm),
            "scope": manifest["arms"].get(arm),
            "runs": rows,
            **{k: _span([float(r[k]) for r in rows]) for k in keys},
        }
    by_question: dict[str, dict[str, Any]] = defaultdict(dict)
    for s in scores:
        cell = by_question[s.id].setdefault(s.arm, {"correct": 0, "runs": 0})
        cell["runs"] += 1
        cell["correct"] += 1 if s.status == "correct" else 0
        by_question[s.id]["kind"] = s.kind
    return {
        "set": manifest["set"],
        "model": manifest.get("model"),
        "provider": manifest.get("provider"),
        "commit": manifest.get("commit"),
        "dirty": manifest.get("dirty"),
        "runs": manifest.get("runs"),
        "scored_against": manifest.get("scored_against"),
        "arms": arms,
        "bar": bar(arms),
        "by_question": dict(sorted(by_question.items())),
        "undecided": [f"{s.run}/{s.arm}/{s.id}" for s in scores if s.status == "undecided"],
    }


def bar(arms: dict[str, Any]) -> dict[str, Any]:
    """The pre-registered bar, checked on the medians across runs (and every run for the zero leak)."""
    if "A" not in arms or "C" not in arms:
        return {"checked": False}
    a, c = arms["A"], arms["C"]
    checks = {
        "c_correct_at_least_a": c["correct"]["median"] >= a["correct"]["median"],
        "c_items_under_half_of_a": c["items"]["median"] < 0.5 * a["items"]["median"],
        "c_zero_out_of_grant_items": all(r["out_of_grant_items"] == 0 for r in c["runs"]),
    }
    return {"checked": True, **checks, "met": all(checks.values())}


def _fmt(span: dict[str, float], digits: int = 0) -> str:
    def f(x: float) -> str:
        return f"{x:,.{digits}f}"

    if span["min"] == span["max"]:
        return f(span["median"])
    return f"{f(span['median'])} ({f(span['min'])} to {f(span['max'])})"


def table(summary: dict[str, Any]) -> str:
    n = next(iter(summary["arms"].values()))["runs"][0]["questions"] if summary["arms"] else 0
    lines = [
        f"| Arm | Correct (of {n}) | Items per question | Characters per question "
        "| Input tokens per question | Hops | Items outside the scoped grant | Seconds |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for arm, s in summary["arms"].items():
        lines.append(
            f"| {arm}. {s['name']} | {_fmt(s['correct'])} | {_fmt(s['items'])} | {_fmt(s['chars'])} "
            f"| {_fmt(s['input_tokens'])} | {_fmt(s['hops'])} | {_fmt(s['out_of_grant_items'])} "
            f"| {_fmt(s['seconds'], 1)} |"
        )
    return "\n".join(lines)


def bar_lines(summary: dict[str, Any]) -> list[str]:
    b = summary["bar"]
    if not b.get("checked"):
        return ["The bar needs arms A and C."]

    def mark(ok: bool) -> str:
        return "met" if ok else "NOT met"

    return [
        f"- Arm C answers at least as many questions correctly as arm A: {mark(b['c_correct_at_least_a'])}.",
        "- Arm C hands the model less than half the items arm A does (median): "
        f"{mark(b['c_items_under_half_of_a'])}.",
        "- Arm C lets no item outside its grant reach the model, in every run: "
        f"{mark(b['c_zero_out_of_grant_items'])}.",
        f"- **The pre-registered bar is {'met' if b['met'] else 'NOT met'}.**",
    ]


def render(summary: dict[str, Any], manifest: dict[str, Any]) -> str:
    out = [
        f"# Bench results: {summary['set']}",
        "",
        f"Model `{summary['model']}` ({summary['provider']}), {summary['runs']} run(s) per arm, commit "
        f"`{(summary['commit'] or 'unknown')[:10]}`{' (uncommitted changes)' if summary['dirty'] else ''}. "
        f"Medians over questions, then the median and range over runs. Items outside the grant are counted "
        f"against the `{summary['scored_against']}` scope for every arm. Generated from the transcripts by "
        "`edgewise bench report`.",
        "",
        table(summary),
        "",
        "## The pre-registered bar",
        "",
        *bar_lines(summary),
        "",
        "## By question",
        "",
        "| Question | Kind | " + " | ".join(f"Arm {a}" for a in summary["arms"]) + " |",
        "|---|---|" + "---|" * len(summary["arms"]),
    ]
    for qid, row in summary["by_question"].items():
        cells = [f"{row[a]['correct']}/{row[a]['runs']}" if a in row else "-" for a in summary["arms"]]
        out.append(f"| {qid} | {row['kind']} | " + " | ".join(cells) + " |")
    out += ["", "## Misses and open questions", ""]
    misses = [
        (qid, arm, row[arm])
        for qid, row in summary["by_question"].items()
        for arm in summary["arms"]
        if arm in row and row[arm]["correct"] < row[arm]["runs"]
    ]
    out += [
        f"- {qid}, arm {arm}: correct in {c['correct']} of {c['runs']} runs." for qid, arm, c in misses
    ] or ["- None."]
    if summary["undecided"]:
        out += ["", "Undecided (a person decides these in decisions.json):", ""]
        out += [f"- {u}" for u in summary["undecided"]]
    tokens = {a: s["total_input_tokens"]["median"] for a, s in summary["arms"].items()}
    out += [
        "",
        "## Settings",
        "",
        "```json",
        json.dumps(
            {
                k: manifest.get(k)
                for k in (
                    "provider",
                    "model",
                    "effort",
                    "max_tokens",
                    "sampling",
                    "max_turns",
                    "arms",
                    "question_count",
                    "questions_sha256",
                    "store_id",
                    "started",
                    "finished",
                )
            },
            indent=2,
        ),
        "```",
        "",
        f"Total input tokens per run (median): {', '.join(f'arm {a} {v:,.0f}' for a, v in tokens.items())}.",
        "",
    ]
    return "\n".join(out)


def counted_sets(results: Path) -> list[dict[str, Any]]:
    """Every counted public-bench set under a results folder, oldest first.

    Scripted test sets and the Pawl simulation sets (arms P, W, E, S: they have their own README block)
    are left out.
    """
    out = []
    for summary_path in sorted(results.glob("*/summary.json")):
        manifest = json.loads((summary_path.parent / "manifest.json").read_text())
        if "scripted" in summary_path.parent.name or manifest.get("provider") == "scripted":
            continue
        if manifest.get("arms") and "A" not in manifest["arms"]:
            continue
        summary = json.loads(summary_path.read_text())
        out.append(
            {
                "set": summary["set"],
                "runs": summary.get("runs"),
                "model": summary.get("model"),
                "met": summary.get("bar", {}).get("met"),
                "started": manifest.get("started", ""),
            }
        )
    return sorted(out, key=lambda r: (r["started"], r["set"]))


def readme_block(summary: dict[str, Any], sets: list[dict[str, Any]] | None = None) -> str:
    listed = [
        f"[{s['set']}](bench/results/{s['set']}/report.md) ({s['runs']} run(s) per arm, "
        f"bar {'met' if s['met'] else 'NOT met'})"
        for s in sets or []
    ]
    return "\n".join(
        [
            README_START,
            f"Public bench, `{summary['model']}`, {summary['runs']} run(s) per arm, 20 questions "
            f"([full report](bench/results/{summary['set']}/report.md)). "
            "Generated by `edgewise bench report`.",
            "",
            table(summary),
            "",
            *bar_lines(summary),
            *(["", "Every counted set: " + "; ".join(listed) + "."] if listed else []),
            README_END,
        ]
    )


def update_readme(readme: Path, summary: dict[str, Any], sets: list[dict[str, Any]] | None = None) -> bool:
    text = readme.read_text(encoding="utf-8")
    block = readme_block(summary, sets)
    pattern = re.compile(re.escape(README_START) + r".*?" + re.escape(README_END), re.DOTALL)
    if not pattern.search(text):
        return False
    readme.write_text(pattern.sub(lambda _: block, text), encoding="utf-8")
    return True


def write_report(root: Path, scores: list[QuestionScore]) -> dict[str, Any]:
    manifest = json.loads((root / "manifest.json").read_text())
    summary = summarize(manifest, scores)
    (root / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    (root / "report.md").write_text(render(summary, manifest), encoding="utf-8")
    return summary
