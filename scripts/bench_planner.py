"""The brief planner at scale: build world v2 at any size, then time the planner and the whole brief and
fingerprint every DEV brief, in a fresh process per run.

    python scripts/bench_planner.py build --scale 25 --out DIR
        World v2 (seed 7) at that scale in DIR/world.rl: no vectors (the planner never reads them), nodes
        and links written in chunks (one commit per label would pass Relate's 256 MB limit near 20k
        items), and the crew region stored. DIR/world.json says how long each step took.

    python scripts/bench_planner.py run --store DIR/world.rl --out RESULT.json [--reps 5] [--arm]
        Opens a copy of the store under the crew grant and briefs every DEV question ``--reps`` times
        (the first pass is reported apart as the cold pass). Writes the sha256 of each full attached brief
        (the prompt as arm P attaches it, never the text), and p50/p95/max of:
          plan     the planner (``brief.plan``): reading the question against the region's names
          names    ``brief._names``: each id's written name, worked out per brief
          briefer  ``Briefer.brief``: plan and build, the pure-CPU part of a brief
          brief    ``prebrief.brief_once``: the whole call an agent makes
        plus the lexicon's and the title index's build time and memory (tracemalloc), and the planner on
        two 1,000-character prompts (the walker's longest): many titles, and an adversarial punctuation
        run. ``--arm`` also fingerprints the briefs through arm P itself (``PreBriefedArm``), the bench's
        own path, and counts how many match the direct ones.

Run each step through the machine's heavy-job semaphore; the 98k world takes about 30 s to build and
needs about 1 GB. The same script runs on older trees (no title index there): put that tree's ``src``
first on PYTHONPATH and the index fields come out empty.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SEED = 7
NODE_CHUNK = 1024
EDGE_CHUNK = 20000
STRESS_CHARS = 1000  # walker.MAX_TEXT_CHARS: the longest question an agent can ask


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def _stats(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {}
    v = sorted(values)
    return {
        "n": len(v),
        "p50": round(statistics.median(v), 3),
        "p95": round(v[min(len(v) - 1, round(0.95 * (len(v) - 1)))], 3),
        "max": round(v[-1], 3),
        "mean": round(statistics.fmean(v), 3),
    }


def _rss_mb() -> float:
    cmd = ["ps", "-o", "rss=", "-p", str(os.getpid())]  # ps from PATH, fixed arguments
    out = subprocess.run(cmd, capture_output=True, text=True).stdout  # noqa: S603 - the command above
    return round(int(out.strip() or 0) / 1024, 1)


# Build -------------------------------------------------------------------------------------------------


class _NoVectors:
    """The embedder a vector-free schema asks for: named as the schema says, never called."""

    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name = model_name
        self.dimensions = dimensions

    def embed_passages(self, texts: Sequence[str]) -> Any:
        raise AssertionError("this store holds no vectors")

    def embed_query(self, text: str) -> Any:
        raise AssertionError("this store holds no vectors")


def build(scale: float, out: Path) -> dict[str, Any]:
    from edgewise.demo import generate_v2
    from edgewise.region import add as region_add
    from edgewise.schema import Schema
    from edgewise.store import Store

    out.mkdir(parents=True, exist_ok=True)
    path = out / "world.rl"
    if path.exists():
        path.unlink()
    text = (ROOT / "world-v2.schema.toml").read_text(encoding="utf-8")
    schema = Schema.from_toml(re.sub(r"(?m)^embed = .*\n", "", text))
    r: dict[str, Any] = {"scale": scale, "seed": SEED}
    t0 = time.perf_counter()
    ws = generate_v2.build_world(SEED, scale).workspace
    r["generate_s"] = round(time.perf_counter() - t0, 2)
    r["nodes"] = sum(len(v) for v in ws.nodes.values())
    r["links"] = sum(len(v) for v in ws.edges.values())
    embedder = _NoVectors(schema.store.embedding_model, schema.store.embedding_dimensions)
    store_id = f"world-v2-seed-{SEED}-scale-{scale:g}".replace(".", "p")
    t0 = time.perf_counter()
    with Store.create(path, schema, embedder, store_id=store_id) as store:
        for label in schema.labels:
            rows = ws.nodes.get(label) or []
            for k in range(0, len(rows), NODE_CHUNK):
                store.add_nodes(label, rows[k : k + NODE_CHUNK])
        for rel in schema.relationships:
            pairs = list(ws.edges.get(rel) or [])
            for k in range(0, len(pairs), EDGE_CHUNK):
                store.add_edges(rel, pairs[k : k + EDGE_CHUNK])
    r["write_s"] = round(time.perf_counter() - t0, 2)
    t0 = time.perf_counter()
    added = region_add(path, [ROOT / "bench/v2/scope-crew.toml"])
    r["region_s"] = round(time.perf_counter() - t0, 2)
    r["members"] = [a.region.members for a in added if a.region]
    r["file_mb"] = round(path.stat().st_size / 2**20, 1)
    (out / "world.json").write_text(json.dumps(r, indent=1))
    return r


# Run ---------------------------------------------------------------------------------------------------


class _Timer:
    """The durations (milliseconds) of every call to a wrapped function, since the last ``take``."""

    def __init__(self) -> None:
        self.times: list[float] = []

    def take(self) -> list[float]:
        out, self.times = self.times, []
        return out


@contextmanager
def _timed(owner: Any, name: str) -> Iterator[_Timer]:
    """Time every call of ``owner.name`` while the block runs. The wrapper is a plain function, so a
    method stays a method (it is bound like the original)."""
    original = getattr(owner, name)
    timer = _Timer()

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            timer.times.append(_ms(time.perf_counter() - t0))

    setattr(owner, name, wrapper)
    try:
        yield timer
    finally:
        setattr(owner, name, original)


def _traced_bytes(make: Callable[[], Any]) -> tuple[Any, int]:
    """What ``make()`` leaves allocated, in bytes: the size of the structure it returns."""
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        made = make()
        return made, tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()


def _best_ms(make: Callable[[], Any], runs: int = 3) -> float:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        make()
        times.append(time.perf_counter() - t0)
    return _ms(min(times))


def _stress_prompts(gists: dict[str, str]) -> dict[str, str]:
    """Two prompts of the walker's longest length, made from the region, not from any question: many
    titles written out (many hits), and ``a-a-a-...`` (every other character a word edge: the most
    places a title could start and end)."""
    ids = sorted(gists)
    step = max(1, len(ids) // 97)
    parts: list[str] = []
    for node_id in ids[::step]:
        title = " ".join(gists[node_id].split())
        if title:
            parts.append(title)
        if sum(len(p) + 2 for p in parts) >= STRESS_CHARS:
            break
    many = ", ".join(parts)[:STRESS_CHARS]
    edges = ("a-" * STRESS_CHARS)[:STRESS_CHARS]
    return {"many_titles": many, "punctuation": edges}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def run(store: Path, reps: int, arm: bool, work: Path) -> dict[str, Any]:
    import edgewise
    from edgewise import brief as briefing
    from edgewise import prebrief
    from edgewise.bench.arm_attached import PreBriefedArm, attach
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
    from edgewise.bench.v2 import load_questions
    from edgewise.grants import Home, grant_for_store
    from edgewise.walker import Edgewise

    try:
        from edgewise import title_index
    except ImportError:  # a tree from before the index
        title_index = None  # type: ignore[assignment]

    _, questions = load_questions(ROOT / "bench/v2/questions-dev.toml")
    r: dict[str, Any] = {
        "edgewise": str(Path(edgewise.__file__).parent),
        "store": str(store),
        "python": platform.python_version(),
        "load_before": [round(x, 1) for x in os.getloadavg()],
        "questions": len(questions),
        "reps": reps,
        "rss_imports_mb": _rss_mb(),
    }
    copy = work / "store.rl"
    shutil.copyfile(store, copy)  # a grant writes into the store: every run starts from the same file

    if arm:
        a = PreBriefedArm(copy)
        try:
            arm_digests = {q.id: _digest(a.prepare(q.question)[0]) for q in questions}
        finally:
            a.close()
        r["arm_digests"] = arm_digests

    home = Home(work / "home")
    grant = grant_for_store(
        home, copy, agent="planner-bench", scope_path=CREW_SCOPE, ttl_seconds=3600, brief=True
    )
    t0 = time.perf_counter()
    ew = Edgewise.open(copy, grant=grant, home=home)
    r["open_s"] = round(time.perf_counter() - t0, 3)
    try:
        t0 = time.perf_counter()
        b = ew.briefer
        r["briefer_build_s"] = round(time.perf_counter() - t0, 3)
        r["rss_briefer_mb"] = _rss_mb()
        gists = dict(b.lex.gists)
        r["members"] = len(ew.members)
        r["titles"] = len(b.lex.titles)

        # The lexicon (and, on trees that have it, the title index inside it): time and memory.
        r["lexicon_build_ms"] = _best_ms(lambda: briefing.Lexicon.build(gists))
        _, lex_bytes = _traced_bytes(lambda: briefing.Lexicon.build(gists))
        r["lexicon_bytes_per_member"] = round(lex_bytes / max(1, len(gists)), 1)
        if title_index is not None:
            pairs = list(gists.items())
            r["index_build_ms"] = _best_ms(lambda: title_index.TitleIndex.build(pairs))
            _, ix_bytes = _traced_bytes(lambda: title_index.TitleIndex.build(pairs))
            r["index_bytes_per_member"] = round(ix_bytes / max(1, len(gists)), 1)
            titles = b.lex.titles
            r["index_extra_ms"] = _best_ms(lambda: title_index.TitleIndex(titles))
            _, extra = _traced_bytes(lambda: title_index.TitleIndex(titles))
            r["index_extra_bytes_per_member"] = round(extra / max(1, len(gists)), 1)

        digests: dict[str, str] = {}
        stable = True
        cold: dict[str, list[float]] = {}
        warm: dict[str, list[float]] = {"plan": [], "names": [], "briefer": [], "brief": []}
        with (
            _timed(briefing, "plan") as plan_t,
            _timed(briefing, "_names") as names_t,
            _timed(briefing.Briefer, "brief") as briefer_t,
        ):
            for rep in range(reps):
                once: list[float] = []
                for q in questions:
                    t0 = time.perf_counter()
                    res = prebrief.brief_once(ew, q.question)
                    once.append(_ms(time.perf_counter() - t0))
                    d = _digest(attach(q.question, [prebrief.block(res.text)]))
                    if rep == 0:
                        digests[q.id] = d
                    elif digests[q.id] != d:
                        stable = False
                parts = {
                    "plan": plan_t.take(),
                    "names": names_t.take(),
                    "briefer": briefer_t.take(),
                    "brief": once,
                }
                if rep == 0:
                    cold = parts
                else:
                    for k, v in parts.items():
                        warm[k].extend(v)

            stress: dict[str, float] = {}
            for name, prompt in _stress_prompts(gists).items():
                times = []
                for _ in range(max(3, reps)):
                    t0 = time.perf_counter()
                    briefing.plan(
                        prompt,
                        b.lex,
                        b.graph,
                        schema_types=b.schema_types,
                        allowed_types=b.allowed_types,
                        labels=b.labels,
                    )
                    times.append(_ms(time.perf_counter() - t0))
                plan_t.take()
                stress[f"{name}_plan_ms_p50"] = round(statistics.median(times), 3)
        r["cold"] = {k: _stats(v) for k, v in cold.items()}
        r["warm"] = {k: _stats(v) for k, v in warm.items()}
        r["stress"] = stress
        r["stable_across_reps"] = stable
        r["digests"] = digests
        if arm:
            r["arm_vs_direct_equal"] = sum(r["arm_digests"][k] == digests[k] for k in digests)
        r["rss_end_mb"] = _rss_mb()
    finally:
        ew.close()
    r["load_after"] = [round(x, 1) for x in os.getloadavg()]
    return r


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="world v2 at a scale, no vectors, crew region stored")
    b.add_argument("--scale", type=float, required=True)
    b.add_argument("--out", type=Path, required=True)
    rn = sub.add_parser("run", help="time the planner and fingerprint the DEV briefs on a store")
    rn.add_argument("--store", type=Path, required=True)
    rn.add_argument("--out", type=Path, required=True)
    rn.add_argument("--reps", type=int, default=5)
    rn.add_argument("--arm", action="store_true", help="also fingerprint through arm P (PreBriefedArm)")
    args = ap.parse_args(list(argv) if argv is not None else None)
    os.chdir(ROOT)  # the bench reads its scope and question files relative to the repository
    if args.cmd == "build":
        print(json.dumps(build(args.scale, args.out)))
        return 0
    if args.reps < 2:
        ap.error("--reps must be at least 2: the first pass is the cold one")
    with tempfile.TemporaryDirectory(prefix="bench-planner-", dir=args.out.parent) as tmp:
        result = run(args.store, args.reps, args.arm, Path(tmp))
    args.out.write_text(json.dumps(result, indent=1, sort_keys=True))
    summary: dict[str, Any] = {
        k: result[k] for k in ("members", "titles", "lexicon_build_ms", "stable_across_reps") if k in result
    }
    summary.update({k: result["warm"][k].get("p50") for k in ("plan", "names", "briefer", "brief")})
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
