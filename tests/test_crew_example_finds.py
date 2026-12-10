"""The crew org chart example prints the same on every build of world v2.

``examples/crew-org-chart/run.sh`` works on a copy of data/demo-v2.rl, and a reader builds that store on
their own machine: the graph is the one the repository records (its digest is checked), but the vectors
are the local model's, and two builds can differ in the fourth decimal place. The counted bench's store
(built Dec 2) and a fresh build on Linux x86 do: the cosines of Product agent's find moved by up to
1.1e-4 between them. Each role's scripted walk (``walks.py``) starts with a find, so a find whose hits sit
on a near tie makes the example print one thing on one machine and another elsewhere. Product agent's
find once did: its fifth hit was a Billing decision on one store and an Accounts and sign-in one on the
other, and the ratchet proposed 347 nodes from Billing on the first, 705 from both projects on the second.

- Every find in ``walks.SCRIPT`` keeps its hits (the first three, which the transcript prints, in order)
  when the query vector moves by noise about four times the largest shift measured. (At ten times,
  Contractor agent's second and third hits begin to trade places; at four, no hit of any role moves.)
- The example itself, as run.sh runs it, prints the drift rows and the ratchet's narrower grants that
  examples/crew-org-chart/README.md and docs/crew-org-chart.md show.

Both need the real store and the local model: data/demo-v2.rl (or ``EDGEWISE_REAL_V2_STORE``), with the
graph digest the repository records.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from edgewise.demo import generate_v2
from edgewise.demo.worlds import recorded_digest
from edgewise.grants import Home
from edgewise.graphio import dump_store
from edgewise.store import Store
from edgewise.walker import FIND_K, MIN_DEPTH, Edgewise, SearchPlan
from tests.conftest import ROOT
from tests.test_crew import crew_folder, do_import, grant_of
from tests.test_embed import _model_cached

EXAMPLE = ROOT / "examples" / "crew-org-chart"
SIGMA = 5e-4  # per coordinate of the query vector; the two builds' cosines moved by at most 1.1e-4
DRAWS = 200
PRINTED = 3  # walks.py prints the first three ids of each result


def _real_store() -> Path | None:
    """World v2 with real vectors: ``EDGEWISE_REAL_V2_STORE`` or data/demo-v2.rl."""
    env = os.environ.get("EDGEWISE_REAL_V2_STORE")
    path = Path(env).expanduser() if env else ROOT / "data" / "demo-v2.rl"
    return path if path.is_file() else None


REAL = _real_store()
pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(
        REAL is None or not _model_cached(),
        reason="needs world v2 with real vectors (data/demo-v2.rl, or set EDGEWISE_REAL_V2_STORE) and the "
        "local model",
    ),
]


def walks() -> ModuleType:
    """examples/crew-org-chart/walks.py, as a module (its folder name is not a package name)."""
    spec = importlib.util.spec_from_file_location("crew_example_walks", EXAMPLE / "walks.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hits(ew: Edgewise, plan: SearchPlan, n: int) -> list[str]:
    """The top ``n`` of a find's fused hits, as ``Edgewise._search`` takes them (no key is named)."""
    return [i for i, _ in ew._fuse(plan, max(MIN_DEPTH, 4 * n))][:n]


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the real store, refused unless its graph is the one the repository records."""
    assert REAL is not None
    path = tmp_path_factory.mktemp("real-v2") / "demo-v2.rl"
    shutil.copyfile(REAL, path)
    with Store.open(path) as st:
        digest = generate_v2.graph_digest(dump_store(st))
    if digest != recorded_digest():
        pytest.skip(f"{REAL} is not world v2 as the repository records it (graph digest {digest})")
    return path


def test_every_scripted_find_keeps_its_hits_when_the_vectors_move(store: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    do_import(home, store, crew_folder(tmp_path))
    script = walks().SCRIPT
    rng = np.random.default_rng(7)
    moved: dict[str, int] = {}
    for role, steps in sorted(script.items()):
        tool, args = steps[0]
        assert tool == "find", role
        with Edgewise.open(store, grant=grant_of(home, role), home=home) as ew:
            n = ew._k(args.get("k"), FIND_K)
            plan = ew._plan(args["text"], args["labels"])
            assert plan.vector is not None
            assert not ew._exact(args["text"], args["labels"])
            base = hits(ew, plan, n)
            found = ew.find(args["text"], labels=args["labels"], session=ew.start())
            assert [v.id for v in found.nodes] == base, role  # the walker's own find, unperturbed
            q = np.asarray(plan.vector)
            moved[role] = 0
            for _ in range(DRAWS):
                noisy = dataclasses.replace(plan, vector=(q + rng.normal(0, SIGMA, q.size)).tolist())
                got = hits(ew, noisy, n)
                if set(got) != set(base) or got[:PRINTED] != base[:PRINTED]:
                    moved[role] += 1
    assert moved == dict.fromkeys(script, 0), f"draws (of {DRAWS}) that changed a role's hits: {moved}"


RATCHET = "The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):"
PRODUCT = (
    "  product: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only from "
    "Project:TLY; depth 3 to 2"
)
QA = "  qa: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start only from Project:QRY"
CONTRACTOR = "  contractor: The grant already matches what it used. Nothing to narrow."
DRIFT_ROWS = [
    "  contractor  1          2      1       5 of 46     2 of 2      1 of 2       0 of 1",
    "  product     1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4",
    "  qa          1          4      0       6 of 832    3 of 5      2 of 3       1 of 3",
]


@pytest.mark.skipif(shutil.which("bash") is None, reason="run.sh needs bash")
def test_run_sh_prints_the_narrower_grants_the_pages_show(store: Path, tmp_path: Path) -> None:
    """The command examples/crew-org-chart/README.md names, as a reader runs it, on the real store as it
    is (the ``store`` fixture only checks its graph: the find test imports a crew into that copy)."""
    assert REAL is not None
    bin_dir = str(Path(sys.executable).parent)
    env = {
        **os.environ,
        "STORE": str(REAL),
        "WORK": str(tmp_path / "work"),
        "PYTHON": sys.executable,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONPATH": str(ROOT / "src"),  # the checkout's own code, in walks.py's servers too
    }
    env.pop("EDGEWISE_HOME", None)
    done = subprocess.run(
        ["bash", str(EXAMPLE / "run.sh")], env=env, capture_output=True, text=True, timeout=600, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
    out = re.sub(r"\x1b\[[0-9;]*m", "", done.stdout).splitlines()
    ratchet = out.index(RATCHET)
    assert out[ratchet + 1 : ratchet + 4] == [CONTRACTOR, PRODUCT, QA]
    for row in DRIFT_ROWS:
        assert row in out
