"""Replay the counted bench of Dec 3 on today's code, call by call, and compare every result byte for byte.

The lifecycle spec (section 14, proof 3, decision 20.10): the counted results stand on new code only if
every tool call and every brief the models saw comes back the same. This script reads each transcript of
``bench/results/counted-test-2026-12-03`` (and the Haiku and notes runs), opens the store the manifest
names (checked against the manifest's graph digest, and copied, so the counted store is never written),
builds each conversation's arm exactly as the runner did, and re-executes, in order, the calls made
before the model's turn (arm P's brief, arm G's search and reads), the attached text, and every tool
call the model made, with the inputs it made them with. Each result's text, error flag, hops and nodes
are compared with the transcript.

Session and answer ids are random per run: each recorded id is mapped to the id the replay got at the
same place, the model's later inputs are rewritten with the replay's ids, and both texts read ``X`` for
them before comparing (as the golden-file test does). Arm R is Relate's own server: its JSON carries
query timings (every ``*_ms`` key), which are dropped, and ``get_schema`` counts the store's region
nodes (``EwRegion``), which depend on how many regions were written into the store file by then, not on
any code; that one count reads ``X``. Nothing else is masked.

It prints arm, counts and mismatching call numbers only (``r2/t17 call 3``), never question, answer or
result text. Exit status 0 means every call matched.

    PYTHONPATH=src python scripts/replay_counted.py --store data/demo-v2.rl [--arms E,P] [--runs 1]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path("bench/results")
SETS = ("counted-test-2026-12-03", "counted-test-haiku-2026-12-03", "counted-test-notes-2026-12-03")
REGION_LABEL = "EwRegion"  # edgewise.query.REGION_LABEL
_ID = re.compile(r"\b(session|answer) ([0-9a-f]{8,16})\b", re.IGNORECASE)


def plain(text: str) -> str:
    """Session and answer ids read ``X``; everything else must match (tests/test_export.py's ``_plain``)."""
    return _ID.sub(lambda m: f"{m.group(1)} X", text)


def relate_plain(text: str) -> str:
    """Arm R's result without its timings and its region-node count (see the module text)."""
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def strip(x: Any) -> Any:
        if isinstance(x, dict):
            out = {k: strip(v) for k, v in x.items() if not k.endswith("_ms")}
            if isinstance(out.get(REGION_LABEL), dict) and "count" in out[REGION_LABEL]:
                out[REGION_LABEL] = {**out[REGION_LABEL], "count": "X"}
            return out
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x

    return json.dumps(strip(data), sort_keys=True, ensure_ascii=False)


def ids_in(text: str) -> list[str]:
    return [m.group(2) for m in _ID.finditer(text)]


def rewrite(value: Any, ids: dict[str, str]) -> Any:
    """``value`` (a tool input) with every recorded session or answer id replaced by the replay's."""
    if isinstance(value, str):
        for old, new in ids.items():
            value = re.sub(rf"\b{re.escape(old)}\b", new, value)
        return value
    if isinstance(value, list):
        return [rewrite(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: rewrite(v, ids) for k, v in value.items()}
    return value


@dataclass
class Replayed:
    """One conversation's replay: how many calls, and the numbers of those that differed."""

    set: str
    run: int
    arm: str
    qid: str
    calls: int = 0
    mismatched: list[int] = field(default_factory=list)
    skipped: str | None = None  # why nothing was replayed (an arm the runner could not start, say)
    error: str | None = None  # an exception type, never its message (it may quote a result)


def conversations(
    root: Path, arms: set[str] | None, runs: set[int] | None
) -> Iterator[tuple[int, str, Path]]:
    for run_dir in sorted((root / "runs").glob("r*")):
        run = int(run_dir.name[1:])
        if runs is not None and run not in runs:
            continue
        for arm_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
            if arms is not None and arm_dir.name not in arms:
                continue
            for path in sorted(arm_dir.glob("*.jsonl")):
                yield run, arm_dir.name, path


def _same(
    arm: str, event: dict[str, Any], text: str, is_error: bool, hops: int, nodes: list[dict[str, Any]]
) -> bool:
    norm = relate_plain if arm == "R" else plain
    return (
        norm(event["result"]) == norm(text)
        and bool(event["is_error"]) == bool(is_error)
        and int(event.get("hops", 0)) == int(hops)
        and event.get("nodes", []) == nodes
    )


def replay_one(set_id: str, run: int, arm_name: str, path: Path, setup: Any) -> Replayed:
    from edgewise.bench.arms_v2 import make_v2_arm

    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    head = events[0]
    out = Replayed(set_id, run, arm_name, str(head.get("id", path.stem)))
    final = events[-1]
    if str(final.get("error") or "").startswith("arm did not start"):
        out.skipped = "arm did not start in the counted run"
        return out
    try:
        arm = make_v2_arm(arm_name, setup)
    except Exception as e:  # recorded by type only, never its message
        out.error = f"arm did not start: {type(e).__name__}"
        return out
    ids: dict[str, str] = {}
    number = 0
    try:
        pre_events = [e for e in events if e["event"] == "tool" and e.get("pre")]
        attached = next((e for e in events if e["event"] == "attached"), None)
        if pre_events or attached is not None:
            prompt, pre = arm.prepare(head["question"])
            if len(pre) != len(pre_events):
                number += 1
                out.mismatched.append(number)
            for want, got in zip(pre_events, pre, strict=False):
                number += 1
                o = got.outcome
                if want["name"] != got.name or not _same(arm_name, want, o.text, o.is_error, o.hops, o.nodes):
                    out.mismatched.append(number)
                ids |= dict(zip(ids_in(want["result"]), ids_in(o.text), strict=False))
            if attached is not None:
                number += 1
                if plain(attached["text"]) != plain(prompt):
                    out.mismatched.append(number)
        for want in (e for e in events if e["event"] == "tool" and not e.get("pre")):
            number += 1
            o = arm.call(want["name"], rewrite(want["input"], ids))
            if not _same(arm_name, want, o.text, o.is_error, o.hops, o.nodes):
                out.mismatched.append(number)
            ids |= dict(zip(ids_in(want["result"]), ids_in(o.text), strict=False))
    except Exception as e:  # recorded by type only, never its message
        out.error = type(e).__name__
    finally:
        out.calls = number
        arm.close()
    return out


def check_store(store: Path, manifest: dict[str, Any]) -> None:
    from edgewise.bench.runner_v2 import store_digest

    want = manifest["stores"]["shared"]["digest"]
    got = store_digest(store)
    if got != want:
        raise SystemExit(
            f"{store} is not the store this set ran on (graph digest {got[:19]}, wanted {want[:19]})"
        )


def replay_set(
    set_id: str,
    store: Path,
    *,
    arms: set[str] | None,
    runs: set[int] | None,
    limit: int | None,
    jobs: int,
    notes_cache: Path,
) -> list[Replayed]:
    from edgewise.bench.arms import edgewise_tool_specs
    from edgewise.bench.arms_v2 import ArmSetup

    root = RESULTS / set_id
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    check_store(store, manifest)
    profile = manifest.get("edgewise_protocol") or "full"
    profile = "full" if profile == "v2" else profile
    setup = ArmSetup(
        store=store,
        edgewise_tools=tuple(edgewise_tool_specs(profile)),
        edgewise_profile=profile,
        notes_cache=notes_cache,
    )
    work = list(conversations(root, arms, runs))[:limit]
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(lambda w: replay_one(set_id, w[0], w[1], w[2], setup), work))


def report(results: list[Replayed]) -> int:
    """Per set and arm: conversations, calls, mismatched calls; then each mismatch by number."""
    bad = 0
    by: dict[tuple[str, str], list[Replayed]] = {}
    for r in results:
        by.setdefault((r.set, r.arm), []).append(r)
    for (set_id, arm), rs in sorted(by.items()):
        calls = sum(r.calls for r in rs)
        wrong = sum(len(r.mismatched) for r in rs)
        errors = sum(1 for r in rs if r.error)
        skipped = sum(1 for r in rs if r.skipped)
        bad += wrong + errors
        line = f"{set_id}  {arm}  {len(rs)} conversations  {calls} calls  {wrong} mismatched"
        if errors:
            line += f"  {errors} errors"
        if skipped:
            line += f"  {skipped} skipped"
        print(line)
        for r in rs:
            if r.mismatched:
                print(f"    r{r.run}/{r.qid} call {', '.join(map(str, r.mismatched))}")
            if r.error:
                print(f"    r{r.run}/{r.qid} {r.error}")
    total = sum(r.calls for r in results)
    print(f"{len(results)} conversations, {total} calls, {bad} mismatched or failed")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", type=Path, default=Path("data/demo-v2.rl"), help="the counted store (copied)")
    ap.add_argument("--sets", default=",".join(SETS), help="comma-separated result sets")
    ap.add_argument("--arms", help="comma-separated arms (default: all)")
    ap.add_argument("--runs", help="comma-separated run numbers (default: all)")
    ap.add_argument("--limit", type=int, help="at most this many conversations per set")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--relate-tools", type=Path, help="the folder holding the Relate binary (arm R)")
    args = ap.parse_args(argv)
    store = args.store.expanduser().resolve()
    os.chdir(ROOT)  # the arms read scope files and the results relative to the repository
    if args.relate_tools is not None:  # make_arm imports locate when it builds arm R, so this reaches it
        from functools import partial

        from edgewise.bench import arm_relate

        arm_relate.locate = partial(arm_relate.locate, args.relate_tools.expanduser().resolve())
    arms = set(args.arms.split(",")) if args.arms else None
    runs = {int(r) for r in args.runs.split(",")} if args.runs else None
    results: list[Replayed] = []
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="ew-replay-") as tmp:
        copy = Path(tmp) / "demo-v2.rl"
        shutil.copyfile(store, copy)
        for set_id in args.sets.split(","):
            results += replay_set(
                set_id,
                copy,
                arms=arms,
                runs=runs,
                limit=args.limit,
                jobs=args.jobs,
                notes_cache=Path(tmp) / "notes",
            )
    code = report(results)
    print(f"{time.perf_counter() - started:.0f} s", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
