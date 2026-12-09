"""Measure the find timing channel: does ``find`` take longer when nodes outside the region match?

Copies world v2 (``data/demo-v2.rl``) to a temporary folder, issues one grant (claude-code's by default), and
counts, for every word in the store's commit messages, the commits inside the region and outside it that
the keyword indexes match. It picks words spread over the hidden counts, plus one word in no commit, and
times them interleaved: the whole ``find`` call through the walker and the gate, and the region's keyword
search statement alone. Then it fits a straight line to time against hidden matches and estimates how
many calls an agent needs to tell a word with N hidden matches from one with none.

    python scripts/find_timing.py --repeat 300

Section 9 of docs/specs/regions-and-protocol-v2.md has the numbers and what they mean.
"""

from __future__ import annotations

import argparse
import random
import re
import shutil
import statistics
import tempfile
import time
from pathlib import Path

from edgewise import Edgewise, Home, grant_for_store
from edgewise.query import fulltext_search
from edgewise.region import open_region
from edgewise.schema import fulltext_index
from edgewise.scope import compile_scope
from edgewise.store import Store

ROOT = Path(__file__).resolve().parents[1]
ABSENT = "zzzqqq"  # in no commit at all
# Two-sided test at 95% confidence with 80% power: calls per word = 2 (1.96 + 0.84)^2 (spread / gap)^2.
Z = 1.96 + 0.84


def calls_needed(spread: float, gap: float) -> float:
    return 2 * Z**2 * (spread / gap) ** 2


def slope(x: list[float], y: list[float]) -> float:
    mx, my = statistics.fmean(x), statistics.fmean(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / sum((a - mx) ** 2 for a in x)


def quartile_range(values: list[float]) -> float:
    q = statistics.quantiles(values, n=4)
    return q[2] - q[0]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repeat", type=int, default=300, help="timed calls per word")
    parser.add_argument("--store", type=Path, default=ROOT / "data/demo-v2.rl")
    parser.add_argument("--scope", type=Path, default=ROOT / "scopes/v2/claude-code.toml")
    parser.add_argument("--agent", default="claude-code")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="find-timing-") as tmp:
        store_path = Path(tmp) / "world.rl"
        shutil.copy(args.store, store_path)
        home = Home(Path(tmp) / "home")
        grant = grant_for_store(home, store_path, agent=args.agent, scope_path=args.scope, ttl_seconds=3600)

        with Store.open(store_path, read_only=True) as st:
            scope = compile_scope(grant.scope(), st.schema)
            region, members = open_region(st, scope)
            messages = [str(r["m"]) for r in st.run("MATCH (n:Commit) RETURN n.message AS m")]

            def matches(word: str) -> tuple[int, int]:
                ids: set[str] = set()
                for prop in ("sha", "message"):
                    rows = st.run(
                        f"MATCH (n:Commit) SEARCH n IN (FULLTEXT INDEX {fulltext_index('Commit', prop)} "
                        "FOR $q LIMIT 100000) SCORE AS s RETURN n._id AS id",
                        {"q": word},
                    )
                    ids |= {r["id"] for r in rows}
                return len(ids & members), len(ids - members)

            vocabulary = sorted({w for m in messages for w in re.findall(r"[a-z]{3,}", m.lower())})
            counted = {w: matches(w) for w in vocabulary}
        counted[ABSENT] = (0, 0)

        # Twelve words spread evenly over the hidden counts, the three with the most, and the absent word.
        by_hidden = sorted(counted.items(), key=lambda kv: (kv[1][1], kv[0]))
        picked = {by_hidden[i * (len(by_hidden) - 1) // 11][0] for i in range(12)}
        picked |= {w for w, _ in by_hidden[-3:]} | {ABSENT}
        words = sorted(picked, key=lambda w: (counted[w][1], w))

        full: dict[str, list[float]] = {w: [] for w in words}
        bare: dict[str, list[float]] = {w: [] for w in words}
        statement = fulltext_search(scope, "Commit", "message")
        with Edgewise.open(store_path, grant=grant, home=home) as ew:
            for w in words:  # warm up
                ew.find(w, labels=["Commit"], session=ew.start())
            order = [w for w in words for _ in range(args.repeat)]
            random.Random(7).shuffle(order)  # noqa: S311 - a seeded call order, not security
            for w in order:
                session = ew.start()
                t0 = time.perf_counter()
                ew.find(w, labels=["Commit"], session=session)
                full[w].append(time.perf_counter() - t0)
                t0 = time.perf_counter()
                ew.store.run(statement, {"rid": region.id, "q": w, "k": 20})
                bare[w].append(time.perf_counter() - t0)

    print(f"{len(messages)} commits, {len(members)} region members, {args.repeat} interleaved calls per word")
    print(f"{'word':<14}{'in':>5}{'hidden':>8}{'find ms':>10}{'iqr':>8}{'search ms':>11}{'iqr':>8}")
    hidden = [float(counted[w][1]) for w in words]
    for w in words:
        inside, outside = counted[w]
        print(
            f"{w:<14}{inside:>5}{outside:>8}{statistics.median(full[w]) * 1e3:>10.3f}"
            f"{quartile_range(full[w]) * 1e3:>8.3f}{statistics.median(bare[w]) * 1e3:>11.3f}"
            f"{quartile_range(bare[w]) * 1e3:>8.3f}"
        )
    per_find = slope(hidden, [statistics.median(full[w]) for w in words])
    per_search = slope(hidden, [statistics.median(bare[w]) for w in words])
    find_spread = statistics.median(statistics.pstdev(full[w]) for w in words)
    search_spread = statistics.median(quartile_range(bare[w]) / 1.349 for w in words)
    print(f"each hidden match adds {per_find * 1e6:.2f} us to find, {per_search * 1e6:.2f} us to the search")
    print(f"spread per call (sd): find {find_spread * 1e3:.3f} ms, search {search_spread * 1e3:.3f} ms")
    print("calls per word to tell N hidden matches from none, at the find's spread and at the search's:")
    for n in (1, 10, 40, 240):
        gap = per_find * n
        loud, quiet = calls_needed(find_spread, gap), calls_needed(search_spread, gap)
        print(f"  N = {n:>3}: {loud:>12,.0f} {quiet:>10,.0f}")


if __name__ == "__main__":
    main()
