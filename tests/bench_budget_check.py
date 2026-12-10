"""How long the budget check before dispatch takes. Not part of the suite (no ``test_`` prefix).

It issues one budgeted grant on a copy of world v2 in a scratch folder, makes one real ``find`` call
through the walker so the home's audit log holds a real RESULT receipt, then copies that receipt so the
log holds N calls inside the window (the copies differ only in their time). For each N it opens a new
``BudgetGuard``, lets it read the log once, and times ``check("find")``: the incremental read of the log
(nothing new) plus the one Cypher statement on the guard's in-memory Relate graph. Run it from the repo
root::

    PYTHONPATH=src python tests/bench_budget_check.py [data/demo-v2.rl]

It prints one line per N: the median and the 95th percentile of 200 checks, in milliseconds.
"""

from __future__ import annotations

import json
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

from edgewise.budgets import Budget, BudgetGuard, ModelBudget, ToolBudget
from edgewise.grants import Home, grant_for_store
from edgewise.walker import Edgewise

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "scopes" / "v2" / "claude.toml"
BUDGET = Budget(
    tools={"find": ToolBudget(calls=1_000_000, per="1h")},
    model=ModelBudget(name="bench-model", pool="bench/pool", chars=1_000_000_000, per="1h"),
)
SIZES = (0, 10, 100, 1_000, 10_000)
CHECKS = 200


def main(store_src: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / "v2.rl"
        shutil.copyfile(store_src, store)
        home = Home(Path(tmp) / "home")
        grant = grant_for_store(
            home, store, agent="bench", scope_path=SCOPE, ttl_seconds=86400, budget=BUDGET
        )
        with Edgewise.open(store, grant=grant, home=home) as ew:
            ew.find("query planner")
        lines = home.audit_path.read_text().splitlines()
        result = next(json.loads(x) for x in reversed(lines) if json.loads(x).get("decision") == "RESULT")
        print(f"one guard, a tool budget and a model pool; {CHECKS} checks per row")
        print(f"{'calls in the window':>20}  {'median ms':>9}  {'p95 ms':>7}")
        for n in SIZES:
            now = time.time()
            copies = []
            for i in range(n):
                rec = dict(result)
                rec["timestamp"] = now - 3000 * (i + 1) / (n + 1)  # spread over the last 50 minutes
                copies.append(json.dumps(rec))
            home.audit_path.write_text("".join(x + "\n" for x in copies))
            guard = BudgetGuard(home, grant)
            try:
                guard.check("find")  # the first check reads the whole log
                times = []
                for _ in range(CHECKS):
                    t0 = time.perf_counter()
                    guard.check("find")
                    times.append((time.perf_counter() - t0) * 1000)
            finally:
                guard.close()
            times.sort()
            p95 = times[int(len(times) * 0.95) - 1]
            print(f"{n:>20,}  {statistics.median(times):>9.2f}  {p95:>7.2f}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "demo-v2.rl")
