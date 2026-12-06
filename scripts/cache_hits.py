#!/usr/bin/env python3
"""Count how often an arm's first model turn read the shared prompt prefix from the cache.

The cost-weighted input of the counted run (docs/results.md, "Cost-weighted input") prices cache writes
and reads at their ratios to plain input, so it depends on which conversation found the prefix already
cached. This script shows that for two arms with the same raw input: for each recorded conversation it
reads the first ``model`` event's ``usage`` and counts it as a cache hit when ``cache_read_input_tokens``
is above zero. It reads only the ``event`` and ``usage`` fields of each line; no question or answer text.

    python scripts/cache_hits.py bench/results/counted-test-2026-12-03 --arms B E \\
        --out bench/results/cache-hits-2026-12-03

writes summary.md and command.txt there, and prints the table.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def first_model_usage(path: Path) -> dict[str, Any] | None:
    """The ``usage`` of the first ``model`` event in one conversation file, or None if it has none."""
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event") == "model":
                usage = event.get("usage") or {}
                return {
                    k: int(usage.get(k, 0))
                    for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                }
    return None


def count(root: Path, arm: str) -> dict[str, Any]:
    """Per run and in total: conversations, and those whose first model turn read from the cache."""
    runs: dict[str, tuple[int, int]] = {}
    for run_dir in sorted((root / "runs").glob("r*")):
        files = sorted((run_dir / arm).glob("*.jsonl"))
        hits = 0
        seen = 0
        for f in files:
            usage = first_model_usage(f)
            if usage is None:
                continue
            seen += 1
            hits += usage["cache_read_input_tokens"] > 0
        runs[run_dir.name] = (hits, seen)
    return {
        "arm": arm,
        "runs": runs,
        "hits": sum(h for h, _ in runs.values()),
        "conversations": sum(n for _, n in runs.values()),
    }


def table(rows: list[dict[str, Any]]) -> str:
    names = sorted({r for row in rows for r in row["runs"]})
    head = "| Arm | " + " | ".join(names) + " | All runs |"
    rule = "|---|" + "---|" * len(names) + "---|"
    body = [
        f"| {row['arm']} | "
        + " | ".join(f"{row['runs'][n][0]} of {row['runs'][n][1]}" for n in names)
        + f" | {row['hits']} of {row['conversations']} |"
        for row in rows
    ]
    return "\n".join([head, rule, *body])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("results", type=Path, help="a bench results folder with runs/r*/<arm>/*.jsonl")
    ap.add_argument("--arms", nargs="+", default=["B", "E"])
    ap.add_argument("--out", type=Path, help="folder to write summary.md and command.txt")
    args = ap.parse_args(argv)

    rows = [count(args.results, arm) for arm in args.arms]
    if not any(row["conversations"] for row in rows):
        print(f"no conversations under {args.results}/runs/r*/<arm>/", file=sys.stderr)
        return 1
    text = table(rows)
    print(text)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "summary.md").write_text(
            f"# First model turn read from the cache: {', '.join(args.arms)} on {args.results.name}\n\n"
            "A conversation counts when the `usage` of its first `model` event has "
            "`cache_read_input_tokens` above zero. Only the `event` and `usage` fields are read.\n\n"
            f"{text}\n\n"
            "Why it matters: cost-weighted input prices a cache read at a fraction of plain input, so an "
            "arm whose first turn usually found the shared prefix cached reads far lower on that column at "
            "the same raw input. Compare raw input tokens across arms.\n",
            encoding="utf-8",
        )
        (args.out / "command.txt").write_text(
            "python scripts/cache_hits.py "
            + " ".join([str(args.results), "--arms", *args.arms, "--out", str(args.out)])
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
