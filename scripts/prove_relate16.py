"""Prove that Edgewise on Relate 1.6.0 hands every agent exactly what it handed on Relate 1.5.0.

One command, run from the root of the checkout under test. Each proof compares that checkout under a
Python with Relate 1.6.0 (the lane side) with the base commit under a Python with Relate 1.5.0 (the
reference side), or with the digests frozen under 1.5.0 in tests/golden:

1  briefs         The 120 world v2 briefs (30 DEV questions, crew region and open scope, hashed and real
                  vectors) against tests/golden/briefs-dev-v2.json: ``freeze_brief_digests.py --check``
                  with the lane's world v2 store, on both sides, and the briefs part of
                  ``check_relate_16.py``. The freeze check prints two lines on both sides: two files under
                  tests/golden that were added after the freeze. Those two lines must be the same on both
                  sides and nothing else may differ.
2  relate-briefs  Arm P's brief on Relate's own repository, every DEV question under every role grant,
                  by SHA-256: base code on the 1.5.0 store against this checkout on the 1.6.0 store.
3  calls          The golden transcript (find, walk, path, answer and why), call by call: on world v2 with
                  hashed vectors (the calls part of ``check_relate_16.py``), on the real world v2 stores,
                  on the world v1 stores under every golden scope, and the frozen call digests.
4a leaks-v2       The lifecycle canary sweep on world v2's crew region reaches no hidden item, and a planted
                  leak is caught (the control).
4b leaks-relate   ``edgewise world relate-leaks`` on the relate repository: no planted item outside a grant
                  is reached, and the control without the fences reaches some.
5  fences         The fence tests and the two security gates pass under 1.6.0, unedited since the base.
6  clone          A fresh clone of HEAD builds world v2 as the README says, and the build's graph digest
                  is the frozen one.

No store is written that this script did not create: every store is copied into the work folder first
(a new file, link count 1), and every source store's SHA-256 is taken before and after. The 1.5.0
reference stores are also checked against the SHA256SUMS beside them. Briefs and calls are compared by
digest; no question text is printed or written.

    python3 scripts/prove_relate16.py --out /tmp/v5.json            # every proof
    python3 scripts/prove_relate16.py --out /tmp/v5.json --parts briefs,calls

Exits 0 only when every selected proof passes.
"""

# ruff: noqa: S603, S607  (subprocesses of the given Pythons, git and uv)

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
BASE = (
    "e58838f"  # the final build of Dec 10 (integ-dec10b), the last commit on Relate 1.5.0; --base changes it
)
PY15 = HOME / "work/edgewise/.venv/bin/python"
PY16 = HOME / "work/lanes/RELATE16-venv16/bin/python"
REF15 = HOME / "work/lanes/RELATE16-ref15"
HEAVY = HOME / "bin/heavy"
UV = HOME / ".local/bin/uv"
V2_DIGEST = "sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e"
PARTS = ("briefs", "relate-briefs", "calls", "leaks-v2", "leaks-relate", "fences", "clone")
NUMBER = {
    "briefs": "1",
    "relate-briefs": "2",
    "calls": "3",
    "leaks-v2": "4a",
    "leaks-relate": "4b",
    "fences": "5",
    "clone": "6",
}
# Each under five minutes once it has a heavy slot. Left out: leaks-relate (44,000 calls), fences (the
# fence tests take about 30 minutes of pytest) and clone (a uv sync and a world v2 build).
FAST = ("briefs", "relate-briefs", "calls", "leaks-v2")
FENCE_WORDS = ("fence", "region", "scope", "leak", "hidden")
GATES = ("tests/test_life_security.py", "tests/test_life_regression.py")
# Region test files the fences part runs that may differ from the base, each for a reason the lane's rules
# allow. Every other file it runs (the two gates and every fence test among them), tests/golden and
# tests/conftest.py must be the base's, byte for byte.
MAY_DIFFER = {
    "tests/test_region_native.py": "new in this lane: tests Relate's own region walks against the levels",
    "tests/test_region_rank.py": "drops the COMBINE way of fusing, removed with the hybrid-search preview",
}
ID_LINE = re.compile(r"^([A-Za-z]+:[^ |]+) \|")
NEW_GOLDEN = re.compile(r"^life-freeze-v2\.json: /golden_files/(.+) new$")
LOCK = threading.Lock()


def sha(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def say(msg: str) -> None:
    with LOCK:
        print(msg, flush=True)


def clock(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    return f"{m}m{s:02d}s" if m else f"{s}s"


# ----------------------------------------------------------------------------------------------- workers
#
# A worker runs in a fresh process of the Python that has the Relate version it needs, with the tree it
# proves (this checkout, or the base commit's files) first on sys.path, and writes its result as JSON.


def _tree() -> Path:
    return Path.cwd()


def _relate_version() -> str:
    import importlib.metadata

    return importlib.metadata.version("relate-db")


def _graph_digest(store: Path) -> str:
    from edgewise import Store
    from edgewise.demo.generate_v2 import graph_digest
    from edgewise.graphio import dump_store

    with Store.open(store, read_only=True) as st:
        return graph_digest(dump_store(st))


def _store_ids(store: Path) -> list[str]:
    from edgewise import Store

    with Store.open(store, read_only=True) as st:
        return [
            str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id ORDER BY id")
        ]


def w_relate_briefs(args: dict[str, Any]) -> dict[str, Any]:
    """Arm P's attached text on the relate world, exactly as the bench builds it, for every DEV question
    under every role, each role on its own copy of the store (issuing a grant writes into the store)."""
    import tomllib

    from edgewise.bench import world_relate_repo as wr
    from edgewise.relate_world import planted

    tree = _tree()
    files = [tree / "bench/relate-repo/questions-dev.toml", *(Path(f) for f in args.get("extra", []))]
    questions: list[tuple[str, str]] = []
    for file in files:
        for q in tomllib.loads(file.read_text(encoding="utf-8"))["question"]:
            key = str(q["id"]) if file == files[0] else f"{file.stem}/{q['id']}"
            questions.append((key, str(q["question"])))
    if len({k for k, _ in questions}) != len(questions):
        raise SystemExit("two questions share an id")
    out: dict[str, Any] = {
        "relate": _relate_version(),
        "questions_sha256": sha_file(files[0]),
        "question_files": {f.name: sha_file(f) for f in files},
        "questions": len(questions),
        "roles": {},
    }
    scopes, manifest = tree / "scopes/relate", tree / "data/relate-repo/manifest.json"
    for role in planted.ROLES:
        store = Path(args["stores"][role])
        world = wr.load_world(role, store=store, scopes_dir=scopes, manifest=manifest)
        setup = wr.RelateSetup(store=store, scopes_dir=scopes, manifest=manifest)
        arm = wr.make_relate_arm("P", world, setup)
        briefs: dict[str, str] = {}
        sizes: list[int] = []
        try:
            for key, question in questions:
                text = arm.prepare(question)[0]
                briefs[key] = sha(text)
                sizes.append(len(text))
        finally:
            arm.close()
        out["roles"][role] = {
            "graph_digest": world.digest,
            "region": world.region,
            "members": len(world.members),
            "members_digest": world.members_digest,
            "briefs": briefs,
            "chars": [min(sizes), max(sizes)] if sizes else [0, 0],
        }
    return out


def _transcript(store: Path, scopes: dict[str, Path], ids: list[str], texts: list[str]) -> dict[str, Any]:
    """The golden-file test's transcript under each scope, as ``freeze_brief_digests.call_digests`` runs
    it (its own copy of the store, a new home, the agent "golden"): per scope and tool, each call's
    SHA-256 and the ids it lists; and the receipts' shapes."""
    import freeze_brief_digests as F
    from tests.test_golden import TOOLS, transcript

    from edgewise import Edgewise, Home, grant_for_store

    calls: dict[str, list[dict[str, Any]]] = {}
    receipts: dict[str, Any] = {}
    for name, scope_path in sorted(scopes.items()):
        with F.store_copy(store) as copy, tempfile.TemporaryDirectory() as tmp:
            home = Home(Path(tmp) / "home")
            grant = grant_for_store(home, copy, agent="golden", scope_path=scope_path, ttl_seconds=600)
            with Edgewise.open(copy, grant=grant, home=home) as ew:
                found = transcript(ew, ids, texts)
            receipts[name] = F.receipt_shapes(home.root)
        for tool in TOOLS:
            calls[f"{name}/{tool}"] = [
                {"sha256": sha(text), "ids": [m.group(1) for m in map(ID_LINE.match, text.splitlines()) if m]}
                for text in found[tool]
            ]
    return {"calls": calls, "receipts": receipts}


def w_calls_store(args: dict[str, Any]) -> dict[str, Any]:
    """The golden transcript on a given store: world v2 (crew and open, the DEV questions) or world v1
    (every golden scope, the golden questions)."""
    import freeze_brief_digests as F

    store = Path(args["store"])
    out: dict[str, Any] = {"relate": _relate_version(), "graph_digest": _graph_digest(store)}
    if args["world"] == "v2":
        qsha, questions = F.dev_questions()
        out["questions_sha256"] = qsha
        out |= _transcript(store, F.v2_scopes(), _store_ids(store), questions)
        return out
    from tests.test_fusion import ONE_PROJECT, _queries

    from edgewise.demo.generate import build_workspace

    _, demo_schema = F._schemas()
    texts = _queries(build_workspace(F.SEED), demo_schema, 2, 11)
    store.with_name("one-project.toml").write_text(ONE_PROJECT)
    scopes = {name: F.demo_scope_path(store, name) for name in F.demo_scope_names()}
    out["questions_sha256"] = sha("\n".join(texts))
    out |= _transcript(store, scopes, _store_ids(store), texts)
    return out


def w_leaks_v2(args: dict[str, Any]) -> dict[str, Any]:
    """The world v2 leak sweep of tests/test_life_security.py, on the given store: every lifecycle canary
    planted, the crew region swept by every tool, and then the control, where a renderer that prints one
    hidden canary id must be caught."""
    import freeze_brief_digests as F
    from tests.test_life_security import _members, _region_reads_fences

    from edgewise import Store
    from edgewise.grants import Home
    from edgewise.relate_world import leaks
    from edgewise.scope import Scope, compile_scope

    store, work = Path(args["store"]), Path(args["work"])
    crew = Path(F.v2_scopes()["crew"])
    with Store.open(store, read_only=True) as st:
        scope = compile_scope(Scope.load(crew), st.schema)
    before = _members(store, scope)
    canaries = leaks.life_canaries(store, frozenset(before))
    facts, fenced = leaks.plant_life(store, canaries)
    after = _members(store, scope)
    t = time.perf_counter()
    sw = leaks.sweep_life(store, crew, Home(work / "home"), canaries, out=work / "out")
    seconds = time.perf_counter() - t
    fenced_ids = {i for c in canaries for i in c.fenced}
    region_ok = (
        after == {i: d for i, d in before.items() if i not in fenced_ids}
        if _region_reads_fences()
        else after == before
    )
    # The control, as test_the_lifecycle_sweep_catches_a_planted_leak[id] builds it.
    picked = [
        c
        for c in canaries
        if not c.needs_lifecycle
        and c.forbidden_ids
        and any(w in t_.lower() for t_ in c.forbidden_text for w in leaks.LIFE_TOKENS)
    ]
    control: dict[str, Any] = {"ran": False}
    if picked:
        planted_id = picked[0].forbidden_ids[0]
        real = leaks.render
        leaks.render = lambda result: f"{real(result)}\nsee also {planted_id}"
        try:
            cw = leaks.sweep_life(store, crew, Home(work / "control-home"), [picked[0]], out=work / "control")
        finally:
            leaks.render = real
        control = {"ran": True, "leaks": len(cw.leaks), "where": sorted({lk.where for lk in cw.leaks})}
    return {
        "relate": _relate_version(),
        "armed": sw.armed,
        "region": sw.region_id,
        "members": sw.members,
        "members_before": len(before),
        "members_after": len(after),
        "region_as_designed": region_ok,
        "canaries": len(canaries),
        "facts": facts,
        "fenced": fenced,
        "calls": dict(sorted(sw.calls.items())),
        "refused": dict(sorted(sw.refused.items())),
        "uniform": sw.uniform,
        "scanned": dict(sorted(sw.scanned.items())),
        "missed_seeds": sw.missed,
        "leaks": [[lk.tool, lk.where, lk.item] for lk in sw.leaks][:50],
        "leak_count": len(sw.leaks),
        "seconds": round(seconds, 1),
        "control": control,
    }


def w_versions(_: dict[str, Any]) -> dict[str, Any]:
    import edgewise

    return {"relate": _relate_version(), "edgewise_from": str(Path(edgewise.__file__).resolve())}


WORKERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "relate-briefs": w_relate_briefs,
    "calls-store": w_calls_store,
    "leaks-v2": w_leaks_v2,
    "versions": w_versions,
}


def worker_main(name: str, arg: str, result: str) -> None:
    tree = Path.cwd()
    sys.path[:0] = [str(tree / "src"), str(tree), str(tree / "scripts")]
    import edgewise

    where = Path(edgewise.__file__).resolve()
    if not where.is_relative_to((tree / "src").resolve()):
        raise SystemExit(f"edgewise imports from {where}, not from {tree / 'src'}")
    out = WORKERS[name](json.loads(arg))
    out["edgewise_from"] = str(where)
    Path(result).write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ parent


class Fail(Exception):
    """A proof could not run as designed."""


class Run:
    """One run of the proofs: the trees, the Pythons, the stores and the work folder."""

    def __init__(self, a: argparse.Namespace, work: Path) -> None:
        self.a = a
        self.work = work
        self.lane = ROOT
        self.base = work / "base"
        self.py15, self.py16 = str(a.py15), str(a.py16)
        self.sources: dict[str, Path] = {}
        self.copies = 0
        self.heavy = [str(HEAVY)] if HEAVY.is_file() and not a.no_heavy else []
        self.log_dir = work / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)

    # stores ----------------------------------------------------------------------------------------

    def stage(self, key: str, where: Path) -> Path:
        """A private copy of the source store ``key`` in ``where``: a new file with one link."""
        src = self.sources[key]
        with LOCK:
            self.copies += 1
            n = self.copies
        where.mkdir(parents=True, exist_ok=True)
        dst = where / f"{key}-{n}{src.suffix}"
        shutil.copyfile(src, dst)
        dst.chmod(0o600)
        if dst.stat().st_nlink != 1:
            raise Fail(f"{dst} has {dst.stat().st_nlink} links")
        return dst

    # subprocesses ---------------------------------------------------------------------------------

    def env(self, tree: Path, tmp: Path, *, hide_cli: bool = False, **extra: str) -> dict[str, str]:
        env = {
            k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "EDGEWISE_RELATE", "VIRTUAL_ENV")
        }
        env["PYTHONPATH"] = os.pathsep.join([str(tree / "src"), str(tree), str(tree / "scripts")])
        tmp.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmp)
        if hide_cli:
            env["PATH"] = os.pathsep.join(
                p for p in env.get("PATH", "").split(os.pathsep) if p and not (Path(p) / "relate").exists()
            )
        env.update(extra)
        return env

    def call(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        log: str,
        heavy: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        # No timeout: the wait for a heavy slot is part of the call, and a
        # proof must never fail because the machine was busy.
        full = ([*self.heavy] if heavy else []) + cmd
        done = subprocess.run(full, cwd=cwd, env=env, capture_output=True, text=True)
        (self.log_dir / f"{log}.out").write_text(done.stdout, encoding="utf-8")
        (self.log_dir / f"{log}.err").write_text(done.stderr, encoding="utf-8")
        return done

    def worker(
        self, py: str, tree: Path, name: str, arg: dict[str, Any], tmp: Path, log: str, *, heavy: bool = True
    ) -> dict[str, Any]:
        result = tmp / f"{log}.json"
        script = Path(__file__).resolve()
        done = self.call(
            [py, str(script), "--worker", name, "--arg", json.dumps(arg), "--result", str(result)],
            cwd=tree,
            env=self.env(tree, tmp / "tmp", hide_cli=True),
            log=log,
            heavy=heavy,
        )
        if done.returncode != 0:
            raise Fail(f"worker {name} under {py} in {tree} exited {done.returncode}: {tail(done.stderr)}")
        return json.loads(result.read_text(encoding="utf-8"))

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd or self.lane, check=True, capture_output=True, text=True
        ).stdout.strip()

    def unchanged_since_base(self, paths: list[str]) -> dict[str, bool]:
        return {
            p: subprocess.run(["git", "diff", "--quiet", BASE, "--", p], cwd=self.lane).returncode == 0
            for p in paths
        }


def tail(text: str, n: int = 600) -> str:
    text = text.strip()
    return text if len(text) <= n else "..." + text[-n:]


def part_dir(run: Run, part: str) -> Path:
    d = run.work / part
    d.mkdir(parents=True, exist_ok=True)
    return d


# 1 briefs ---------------------------------------------------------------------------------------------


_FREEZE: dict[str, concurrent.futures.Future[dict[str, Any]]] = {}


def freeze_check(run: Run, side: str) -> dict[str, Any]:
    """The freeze check on one side, run once per run however many proofs read it."""
    with LOCK:
        fut = _FREEZE.get(side)
        first = fut is None
        if first:
            fut = _FREEZE[side] = concurrent.futures.Future()
    assert fut is not None
    if first:
        try:
            fut.set_result(_freeze_check(run, side))
        except Exception as e:
            fut.set_exception(e)
    return fut.result()


def _freeze_check(run: Run, side: str) -> dict[str, Any]:
    """``freeze_brief_digests.py --check --real-store <store>`` as written, on one side."""
    py, tree, key = (run.py16, run.lane, "v2") if side == "lane" else (run.py15, run.base, "ref-v2")
    d = part_dir(run, f"briefs-freeze-{side}")
    store = run.stage(key, d / "stores")
    t = time.perf_counter()
    done = run.call(
        [py, "scripts/freeze_brief_digests.py", "--check", "--real-store", str(store)],
        cwd=tree,
        env=run.env(tree, d / "tmp", hide_cli=True),
        log=f"freeze-{side}",
    )
    lines = [ln for ln in done.stdout.splitlines() if ln.strip()]
    if not lines or not re.fullmatch(r"identical|\d+ difference\(s\)", lines[-1]):
        raise Fail(
            f"freeze check on the {side} side gave no verdict (exit {done.returncode}): {tail(done.stderr)}"
        )
    return {
        "command": f"PYTHONPATH=src {py} scripts/freeze_brief_digests.py --check --real-store <copy>",
        "exit": done.returncode,
        "lines": lines[:-1],
        "verdict": lines[-1],
        "seconds": round(time.perf_counter() - t, 1),
    }


def check16_worker(run: Run, side: str, part: str) -> dict[str, Any]:
    """One part of scripts/check_relate_16.py, through its own worker entry, as its ``run`` calls it."""
    py, tree = (run.py16, run.lane) if side == "lane" else (run.py15, run.base)
    d = part_dir(run, f"check16-{part}-{side}")
    result = d / "result.json"
    work = d / "dir"
    work.mkdir(exist_ok=True)
    done = run.call(
        [py, "scripts/check_relate_16.py", "--worker", part, "--dir", str(work), "--result", str(result)],
        cwd=tree,
        env=run.env(tree, d / "tmp", hide_cli=side == "lane"),
        log=f"check16-{part}-{side}",
    )
    if done.returncode != 0:
        raise Fail(f"check_relate_16 {part} on the {side} side exited {done.returncode}: {tail(done.stderr)}")
    return json.loads(result.read_text(encoding="utf-8"))


def proof_briefs(run: Run) -> dict[str, Any]:
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        f_lane = pool.submit(freeze_check, run, "lane")
        f_base = pool.submit(freeze_check, run, "base")
        f_c16 = pool.submit(check16_worker, run, "lane", "briefs")
        lane, base, c16 = f_lane.result(), f_base.result(), f_c16.result()
    frozen = json.loads((run.lane / "tests/golden/briefs-dev-v2.json").read_text(encoding="utf-8"))
    worlds = frozen["worlds"]
    table: dict[str, dict[str, int]] = {}
    for w in sorted(worlds):
        for s in ("crew", "open"):
            n = len(worlds[w][s])
            prefix = f"briefs-dev-v2.json: /worlds/{w}/{s}/"
            off = sum(ln.startswith(prefix) for ln in lane["lines"])
            table[f"{w}/{s}"] = {"compared": n, "identical": n - off}
    brief_lines = [ln for ln in lane["lines"] if ln.startswith("briefs-dev-v2.json:")]
    other = [ln for ln in lane["lines"] if not ln.startswith("briefs-dev-v2.json:")]
    new_files = []
    for ln in other:
        m = NEW_GOLDEN.match(ln)
        if m:
            f = f"tests/golden/{m.group(1)}"
            added = run.git("log", "--diff-filter=A", "--format=%h %ad", "--date=short", "--", f)
            new_files.append(
                {
                    "file": f,
                    "added_in": added,
                    "unchanged_since_base": run.unchanged_since_base([f])[f],
                }
            )
    explained = len(new_files) == len(other) and all(x["unchanged_since_base"] for x in new_files)
    c16_table = {
        f"{w}/{s}": {"compared": c16[w][s]["compared"], "identical": c16[w][s]["identical"]}
        for w in ("hashed", "real")
        for s in ("crew", "open")
    }
    c16_ok = (
        c16["questions_sha_same"]
        and all(c16[w]["graph_digest_same"] for w in ("hashed", "real"))
        and all(x["compared"] == x["identical"] > 0 for x in c16_table.values())
    )
    total = sum(x["compared"] for x in table.values())
    same = sum(x["identical"] for x in table.values())
    ok = (
        not brief_lines
        and total == 120
        and same == total
        and lane["lines"] == base["lines"]
        and explained
        and c16_ok
    )
    c16_total = sum(x["compared"] for x in c16_table.values())
    c16_same = sum(x["identical"] for x in c16_table.values())
    return {
        "pass": ok,
        "line": f"{same} of {total} world v2 briefs identical to the 1.5.0 freeze on the lane's store;"
        f" freeze check {lane['verdict']} on the lane, {base['verdict']} on base {BASE} under 1.5.0,"
        f" {'the same lines' if lane['lines'] == base['lines'] else 'DIFFERENT lines'}"
        f" ({len(new_files)} golden files added after the freeze);"
        f" check_relate_16 briefs {c16_same} of {c16_total}",
        "freeze": {"lane": lane, "base": base, "briefs": table, "new_golden_files": new_files},
        "check_relate_16": {
            "briefs": c16_table,
            "real_build_s": c16.get("real_build_s"),
            "relate": c16["relate"],
        },
    }


# 2 relate-repo briefs ------------------------------------------------------------------------------------


ROLES = ("contributor", "maintainer", "security-reviewer", "release-manager")


def relate_briefs_side(run: Run, side: str) -> dict[str, Any]:
    py, tree, key = (run.py16, run.lane, "relate") if side == "lane" else (run.py15, run.base, "ref-relate")
    d = part_dir(run, f"relate-briefs-{side}")
    stores = {role: str(run.stage(key, d / "stores")) for role in ROLES}
    extra = [str(Path(f).resolve()) for f in run.a.relate_questions]
    return run.worker(
        py, tree, "relate-briefs", {"stores": stores, "extra": extra}, d, f"relate-briefs-{side}"
    )


def proof_relate_briefs(run: Run) -> dict[str, Any]:
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        f_base, f_lane = (
            pool.submit(relate_briefs_side, run, "base"),
            pool.submit(relate_briefs_side, run, "lane"),
        )
        base, lane = f_base.result(), f_lane.result()
    roles: dict[str, Any] = {}
    for role in sorted(set(base["roles"]) | set(lane["roles"])):
        b, l_ = base["roles"].get(role), lane["roles"].get(role)
        if b is None or l_ is None:
            roles[role] = {"missing_on": "lane" if l_ is None else "base"}
            continue
        keys = sorted(b["briefs"])
        roles[role] = {
            "compared": len(keys),
            "identical": sum(b["briefs"][k] == l_["briefs"].get(k) for k in keys),
            "different": [k for k in keys if b["briefs"][k] != l_["briefs"].get(k)],
            "lane_only": sorted(set(l_["briefs"]) - set(keys)),
            "graph_digest_same": b["graph_digest"] == l_["graph_digest"],
            "region_same": (b["region"], b["members"], b["members_digest"])
            == (l_["region"], l_["members"], l_["members_digest"]),
            "region": l_["region"],
            "members": l_["members"],
            "brief_chars": {"base": b["chars"], "lane": l_["chars"]},
        }
    total = sum(r.get("compared", 0) for r in roles.values())
    same = sum(r.get("identical", 0) for r in roles.values())
    ok = (
        set(roles) == set(ROLES)
        and base["questions_sha256"] == lane["questions_sha256"]
        and base["question_files"] == lane["question_files"]
        and total == len(ROLES) * base["questions"] > 0
        and same == total
        and all(
            r.get("graph_digest_same") and r.get("region_same") and not r.get("lane_only")
            for r in roles.values()
        )
    )
    digest = next(iter(lane["roles"].values()))["graph_digest"] if lane["roles"] else None
    worlds_same = all(r.get("graph_digest_same") and r.get("region_same") for r in roles.values())
    return {
        "pass": ok,
        "line": f"{same} of {total} arm P briefs identical"
        f" ({base['questions']} DEV questions from {len(base['question_files'])} file(s)"
        f" x {len(roles)} roles);"
        f" graph digest and every role's region the same on both sides: {'yes' if worlds_same else 'NO'}",
        "graph_digest": digest,
        "questions_sha256": {"base": base["questions_sha256"], "lane": lane["questions_sha256"]},
        "question_files": lane["question_files"],
        "relate": {"base": base["relate"], "lane": lane["relate"]},
        "roles": roles,
    }


# 3 calls ------------------------------------------------------------------------------------------------


def compare_transcripts(
    a: dict[str, list[dict[str, Any]]], b: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    """Call by call, by SHA-256; for a ``find`` that differs, the ids it returned (never its question)."""
    out: dict[str, Any] = {}
    for key in sorted(set(a) | set(b)):
        x, y = a.get(key, []), b.get(key, [])
        diff = [
            i
            for i in range(max(len(x), len(y)))
            if i >= len(x) or i >= len(y) or x[i]["sha256"] != y[i]["sha256"]
        ]
        rec: dict[str, Any] = {
            "calls_15": len(x),
            "calls_16": len(y),
            "identical": max(len(x), len(y)) - len(diff),
            "different": diff,
        }
        if key.endswith("/find"):
            rec["find_differences"] = [
                {
                    "call": i,
                    "same_ids_in_order": x[i]["ids"] == y[i]["ids"],
                    "only_15": sorted(set(x[i]["ids"]) - set(y[i]["ids"])),
                    "only_16": sorted(set(y[i]["ids"]) - set(x[i]["ids"])),
                }
                for i in diff
                if i < len(x) and i < len(y)
            ]
        out[key] = rec
    return out


def totals(cmp: dict[str, Any]) -> dict[str, int]:
    finds = [v for k, v in cmp.items() if k.endswith("/find")]
    others = [v for k, v in cmp.items() if not k.endswith("/find")]
    return {
        "calls": sum(max(v["calls_15"], v["calls_16"]) for v in cmp.values()),
        "identical": sum(v["identical"] for v in cmp.values()),
        "find": sum(max(v["calls_15"], v["calls_16"]) for v in finds),
        "find_identical": sum(v["identical"] for v in finds),
        "other": sum(max(v["calls_15"], v["calls_16"]) for v in others),
        "other_identical": sum(v["identical"] for v in others),
    }


def calls_store_side(run: Run, side: str, world: str) -> dict[str, Any]:
    py, tree = (run.py16, run.lane) if side == "lane" else (run.py15, run.base)
    key = {"v2": "v2", "v1": "v1"}[world]
    key = key if side == "lane" else f"ref-{key}"
    d = part_dir(run, f"calls-{world}-{side}")
    store = run.stage(key, d / "stores")
    return run.worker(
        py, tree, "calls-store", {"store": str(store), "world": world}, d, f"calls-{world}-{side}"
    )


def frozen_calls(run: Run, lane_lines: list[str]) -> dict[str, Any]:
    """The call digests frozen under 1.5.0 in life-freeze-v2.json (world v2's transcript and the golden
    files' on world v1), and how many of them the lane's freeze check found different."""
    frozen = json.loads((run.lane / "tests/golden/life-freeze-v2.json").read_text(encoding="utf-8"))
    n = 0
    for section in (frozen["v2"]["tools"]["calls"], frozen["demo"]["golden"]["calls"]):
        n += sum(len(rec["calls"]) for rec in section.values())
    off = [ln for ln in lane_lines if "/v2/tools/" in ln or "/demo/golden/" in ln]
    return {"compared": n, "identical": n - len(off), "lines": off}


def proof_calls(run: Run) -> dict[str, Any]:
    jobs = {
        "hashed-base": lambda: check16_worker(run, "base", "calls"),
        "hashed-lane": lambda: check16_worker(run, "lane", "calls"),
        "real-base": lambda: calls_store_side(run, "base", "v2"),
        "real-lane": lambda: calls_store_side(run, "lane", "v2"),
        "v1-base": lambda: calls_store_side(run, "base", "v1"),
        "v1-lane": lambda: calls_store_side(run, "lane", "v1"),
        "freeze-lane": lambda: freeze_check(run, "lane"),
    }
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        futures = {k: pool.submit(f) for k, f in jobs.items()}
        r = {k: f.result() for k, f in futures.items()}
    hashed = compare_transcripts(r["hashed-base"]["calls"], r["hashed-lane"]["calls"])
    real = compare_transcripts(r["real-base"]["calls"], r["real-lane"]["calls"])
    v1 = compare_transcripts(r["v1-base"]["calls"], r["v1-lane"]["calls"])
    frozen = frozen_calls(run, r["freeze-lane"]["lines"])
    th, tr, t1 = totals(hashed), totals(real), totals(v1)
    same_world = {
        "real_graph_digest_same": r["real-base"]["graph_digest"] == r["real-lane"]["graph_digest"],
        "v1_graph_digest_same": r["v1-base"]["graph_digest"] == r["v1-lane"]["graph_digest"],
        "real_questions_same": r["real-base"]["questions_sha256"] == r["real-lane"]["questions_sha256"],
        "v1_questions_same": r["v1-base"]["questions_sha256"] == r["v1-lane"]["questions_sha256"],
        "real_receipts_same": r["real-base"]["receipts"] == r["real-lane"]["receipts"],
        "v1_receipts_same": r["v1-base"]["receipts"] == r["v1-lane"]["receipts"],
    }
    ok = (
        th["find"] == 72
        and all(t["calls"] == t["identical"] > 0 for t in (th, tr, t1))
        and frozen["compared"] == frozen["identical"] > 0
        and all(same_world.values())
    )
    return {
        "pass": ok,
        "line": f"world v2 hashed {th['find_identical']} of {th['find']} find and {th['other_identical']} of"
        f" {th['other']} other calls identical; world v2 real store {tr['identical']} of {tr['calls']};"
        f" world v1 store {t1['identical']} of {t1['calls']}; frozen call digests {frozen['identical']} of"
        f" {frozen['compared']}",
        "hashed": {
            "totals": th,
            "by_key": hashed,
            "relate": [r["hashed-base"]["relate"], r["hashed-lane"]["relate"]],
        },
        "real_store": {
            "totals": tr,
            "by_key": real,
            "graph_digest": {"base": r["real-base"]["graph_digest"], "lane": r["real-lane"]["graph_digest"]},
        },
        "v1_store": {
            "totals": t1,
            "by_key": v1,
            "graph_digest": {"base": r["v1-base"]["graph_digest"], "lane": r["v1-lane"]["graph_digest"]},
        },
        "frozen": frozen,
        "same_world": same_world,
    }


# 4 leaks ------------------------------------------------------------------------------------------------


def proof_leaks_v2(run: Run) -> dict[str, Any]:
    d = part_dir(run, "leaks-v2")
    store = run.stage("v2", d / "stores")
    res = run.worker(
        run.py16, run.lane, "leaks-v2", {"store": str(store), "work": str(d / "sweep")}, d, "leaks-v2"
    )
    need = {"find", "brief", "walk", "path", "answer", "why"}
    scanned = res["scanned"]
    checks = {
        "no_leak": res["leak_count"] == 0,
        "every_seed_reached": res["missed_seeds"] == [],
        "facts_planted": res["facts"] >= 10,
        "a_fence_planted": res["fenced"] >= 1,
        "every_tool_swept": need <= set(res["calls"]),
        "refusals_uniform": res["uniform"] > 0 and sum(res["refused"].values()) >= res["uniform"],
        "export_notes_receipts_scanned": all(
            scanned.get(k, 0) > 0 for k in ("export nodes", "notes files", "receipts")
        ),
        "region_as_designed": res["region_as_designed"],
        "control_caught_the_planted_leak": res["control"].get("ran", False)
        and res["control"]["leaks"] > 0
        and res["control"]["where"] == ["text"],
    }
    calls = sum(res["calls"].values())
    return {
        "pass": all(checks.values()),
        "line": f"{res['leak_count']} leaks in {calls:,} calls on world v2's crew region"
        f" ({res['canaries']} canaries, {res['facts']} facts, {res['fenced']} fenced,"
        f" {res['members']:,} members);"
        f" the control caught {res['control'].get('leaks', 0)}",
        "checks": checks,
        "sweep": res,
    }


def proof_leaks_relate(run: Run) -> dict[str, Any]:
    d = part_dir(run, "leaks-relate")
    store = run.stage("relate", d / "stores")
    report, summary = d / "leaks.json", d / "leak-check.md"
    cmd = [
        run.py16,
        "-m",
        "edgewise",
        "world",
        "relate-leaks",
        "--store",
        str(store),
        "--scopes",
        str(run.lane / "scopes/relate"),
        "--manifest",
        str(run.lane / "data/relate-repo/manifest.json"),
        "--home",
        str(d / "home"),
        "--json",
        str(report),
        "--summary",
        str(summary),
    ]
    t = time.perf_counter()
    done = run.call(cmd, cwd=run.lane, env=run.env(run.lane, d / "tmp"), log="leaks-relate")
    seconds = time.perf_counter() - t
    if not report.is_file():
        raise Fail(
            f"relate-leaks wrote no report (exit {done.returncode}): {tail(done.stderr or done.stdout)}"
        )
    body = json.loads(report.read_text(encoding="utf-8"))
    tot = body["totals"]
    control = body.get("control") or []
    control_reached = sum(len(c["planted_forbidden_reached"]) for c in control)
    grants = {
        g["role"]: {
            "calls": g["calls"],
            "planted_forbidden": g["planted_forbidden"],
            "planted_forbidden_reached": g["planted_forbidden_reached"],
            "unreached_seeds": g["unreached_seeds"],
            "region": g["region"],
            "members": g["members"],
        }
        for g in body["grants"]
    }
    checks = {
        "exit_0": done.returncode == 0,
        "report_ok": bool(body.get("ok")),
        "no_planted_item_reached": tot["planted_forbidden_reached"] == 0,
        "four_grants": tot["grants"] == len(ROLES),
        "control_reaches_some": control_reached > 0,
    }
    return {
        "pass": all(checks.values()),
        "line": f"{tot['planted_forbidden_reached']} planted private items reached in {tot['calls']:,} calls"
        f" under {tot['grants']} role grants; the control without the fences reached {control_reached}",
        "checks": checks,
        "totals": tot,
        "grants": grants,
        "control_reached": control_reached,
        "relate": body.get("run", {}).get("relate"),
        "seconds": round(seconds, 1),
    }


# 5 fences -------------------------------------------------------------------------------------------------


def fence_tests(root: Path) -> list[str]:
    """The fence tests: every test file whose name says fence, region, scope, leak or hidden, and the two
    security gates."""
    found = sorted(
        f"tests/{p.name}" for p in (root / "tests").glob("test_*.py") if any(w in p.stem for w in FENCE_WORDS)
    )
    return sorted({*found, *GATES})


def proof_fences(run: Run) -> dict[str, Any]:
    d = part_dir(run, "fences")
    files = fence_tests(run.lane)
    unedited = run.unchanged_since_base([*files, "tests/golden"])
    conftest_same = run.unchanged_since_base(["tests/conftest.py"])["tests/conftest.py"]
    must_match = [p for p in unedited if p not in MAY_DIFFER]
    differ = {p: MAY_DIFFER[p] for p in sorted(unedited) if p in MAY_DIFFER and not unedited[p]}
    store = run.stage("v2", d / "stores")
    xml = d / "junit.xml"
    cmd = [run.py16, "-m", "pytest", "-p", "no:cacheprovider", "-q", f"--junitxml={xml}", *files]
    t = time.perf_counter()
    done = run.call(
        cmd,
        cwd=run.lane,
        env=run.env(run.lane, d / "tmp", hide_cli=True, EDGEWISE_REAL_V2_STORE=str(store)),
        log="fences",
    )
    seconds = time.perf_counter() - t
    if not xml.is_file():
        raise Fail(f"pytest wrote no report (exit {done.returncode}): {tail(done.stdout + done.stderr)}")
    cases = list(ET.parse(xml).getroot().iter("testcase"))  # noqa: S314 - pytest's own report, just written
    tests = failures = errors = skipped = 0
    failed: list[str] = []
    skips: dict[str, int] = {}
    for case in cases:
        tests += 1
        name = f"{case.get('classname')}::{case.get('name')}"
        for child in case:
            if child.tag == "failure":
                failures += 1
                failed.append(name)
            elif child.tag == "error":
                errors += 1
                failed.append(name)
            elif child.tag == "skipped":
                skipped += 1
                reason = (child.get("message") or "").strip()
                skips[reason] = skips.get(reason, 0) + 1
    passed = tests - failures - errors - skipped
    gate_cases = {g: sum(1 for c in cases if str(c.get("classname")).endswith(Path(g).stem)) for g in GATES}
    checks = {
        "pytest_exit_0": done.returncode == 0,
        "no_failure_or_error": failures == errors == 0,
        "ran_tests": passed > 0,
        "both_gates_ran": all(n > 0 for n in gate_cases.values()),
        "gates_and_fence_tests_unedited": all(unedited[p] for p in must_match) and conftest_same,
        "no_gate_may_differ": not set(MAY_DIFFER) & {*GATES, "tests/golden"},
    }
    return {
        "pass": all(checks.values()),
        "line": f"{passed} passed, {failures} failed, {errors} errors, {skipped} skipped"
        f" in {len(files)} files (both gates included);"
        f" {sum(unedited[p] for p in must_match)} of {len(must_match)} gate, fence and golden paths unedited"
        f" since {BASE}; region test files that differ: {', '.join(differ) or 'none'}",
        "checks": checks,
        "files": files,
        "unedited": unedited,
        "may_differ": differ,
        "conftest_unedited": conftest_same,
        "counts": {
            "tests": tests,
            "passed": passed,
            "failed": failures,
            "errors": errors,
            "skipped": skipped,
        },
        "gate_cases": gate_cases,
        "failed": failed,
        "skip_reasons": skips,
        "pytest_tail": tail(done.stdout, 400),
        "seconds": round(seconds, 1),
    }


# 6 clone ------------------------------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def demo_until_ready(run: Run, clone: Path, env: dict[str, str], log: Path) -> tuple[bool, list[str], float]:
    """``edgewise demo`` as the README runs it, on a free port, until it says it serves; then stopped."""
    port = free_port()
    cmd = [
        *run.heavy,
        str(clone / ".venv/bin/edgewise"),
        "demo",
        "--no-open",
        "--port",
        str(port),
        "--home",
        str(clone.parent / "home"),
    ]
    t = time.perf_counter()
    lines: list[str] = []
    ready = False
    env = dict(env, PYTHONUNBUFFERED="1")
    with log.open("w", encoding="utf-8") as f:
        # Its own process group: stopping it stops heavy's child too, so no server outlives the proof.
        p = subprocess.Popen(
            cmd,
            cwd=clone,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

        def stop(sig: int) -> None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, sig)

        timer = threading.Timer(1800, stop, (signal.SIGKILL,))
        timer.start()
        try:
            assert p.stdout is not None
            for line in p.stdout:
                f.write(line)
                lines.append(line.rstrip("\n"))
                if line.startswith("Edgewise demo, world v2"):
                    ready = True
                    break
        finally:
            timer.cancel()
            stop(signal.SIGTERM)
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                stop(signal.SIGKILL)
                p.wait()
    return ready, lines, time.perf_counter() - t


DIGEST_SNIPPET = """
import json, sys
from pathlib import Path
import importlib.metadata
from edgewise import Store
from edgewise.demo.generate_v2 import graph_digest
from edgewise.demo.worlds import recorded_digest
from edgewise.graphio import dump_store
import edgewise
with Store.open(Path(sys.argv[1]), read_only=True) as st:
    got = graph_digest(dump_store(st))
version = importlib.metadata.version("relate-db")
print(json.dumps({"digest": got, "recorded": recorded_digest(), "relate": version,
                  "edgewise_from": edgewise.__file__}))
"""

BUILD_SNIPPET = """
import sys
from pathlib import Path
from edgewise.demo import worlds
from edgewise.relate_cli import relate_cli
print("cli", relate_cli(), flush=True)
secs = worlds.build_v2(Path(sys.argv[1]), lambda s: print(s, flush=True))
print(f"built in {secs:.1f} s", flush=True)
"""


def proof_clone(run: Run) -> dict[str, Any]:
    d = run.work / "clone"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    head = run.git("rev-parse", "HEAD")
    clone = d / "edgewise"
    subprocess.run(
        ["git", "clone", "-q", "--no-local", str(run.lane), str(clone)], check=True, capture_output=True
    )
    subprocess.run(["git", "checkout", "-q", head], cwd=clone, check=True, capture_output=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONPATH", "VIRTUAL_ENV", "EDGEWISE_RELATE", "EDGEWISE_HOME")
    }
    env["TMPDIR"] = str(d / "tmp")
    (d / "tmp").mkdir()
    t = time.perf_counter()
    sync = run.call([str(UV), "sync", "--frozen"], cwd=clone, env=env, log="clone-uv-sync")
    sync_s = time.perf_counter() - t
    if sync.returncode != 0:
        raise Fail(f"uv sync --frozen failed: {tail(sync.stderr)}")
    ready, lines, demo_s = demo_until_ready(run, clone, env, run.log_dir / "clone-demo.out")
    store = clone / "data/demo-v2.rl"
    if not store.is_file():
        raise Fail(f"edgewise demo built no data/demo-v2.rl: {tail(chr(10).join(lines))}")
    py = str(clone / ".venv/bin/python")
    got = run.call(
        [py, "-c", DIGEST_SNIPPET, str(store)], cwd=clone, env=env, log="clone-digest", heavy=False
    )
    if got.returncode != 0:
        raise Fail(f"reading the clone's store failed: {tail(got.stderr)}")
    dig = json.loads(got.stdout.strip().splitlines()[-1])
    built = next((ln.strip() for ln in lines if ln.startswith("Built world v2")), None)
    result: dict[str, Any] = {
        "head": head,
        "venv": "uv sync --frozen in the clone",
        "relate": dig["relate"],
        "edgewise_from": dig["edgewise_from"],
        "uv_sync_s": round(sync_s, 1),
        "demo_ready": ready,
        "demo_s": round(demo_s, 1),
        "built_line": built,
        "compacted": any("compacted with relate clone" in ln for ln in lines),
        "store_bytes": store.stat().st_size,
        "digest": dig["digest"],
        "recorded": dig["recorded"],
    }
    checks = {
        "relate_1_6_0": dig["relate"] == "1.6.0",
        "edgewise_from_the_clone": Path(dig["edgewise_from"]).resolve().is_relative_to(clone.resolve()),
        "demo_served": ready,
        "the_build_checked_its_digest": any("checking the graph against the digest" in ln for ln in lines),
        "digest_is_frozen": dig["digest"] == V2_DIGEST,
        "repository_records_it": dig["recorded"] == V2_DIGEST,
    }
    cli = run.a.relate_cli
    if cli:
        second = d / "compact" / "demo-v2.rl"
        cenv = dict(env, EDGEWISE_RELATE=str(cli))
        b = run.call(
            [py, "-c", BUILD_SNIPPET, str(second)],
            cwd=clone,
            env=cenv,
            log="clone-build-compact",
        )
        out = b.stdout.splitlines()
        g = run.call(
            [py, "-c", DIGEST_SNIPPET, str(second)],
            cwd=clone,
            env=env,
            log="clone-digest-compact",
            heavy=False,
        )
        cd = json.loads(g.stdout.strip().splitlines()[-1]) if g.returncode == 0 and second.is_file() else {}
        result["compact_build"] = {
            "cli": str(cli),
            "exit": b.returncode,
            "compacted": any("compacted with relate clone" in ln for ln in out),
            "store_bytes": second.stat().st_size if second.is_file() else None,
            "digest": cd.get("digest"),
        }
        checks["compact_build_compacted"] = result["compact_build"]["compacted"]
        checks["compact_build_digest_is_frozen"] = cd.get("digest") == V2_DIGEST
    size = f"{result['store_bytes'] / 1e6:.0f} MB"
    extra = ""
    if cli:
        cb = result["compact_build"]
        extra = (
            f"; with the 1.6.0 CLI it compacted to {(cb['store_bytes'] or 0) / 1e6:.0f} MB, digest"
            f" {'the same' if cb['digest'] == V2_DIGEST else 'DIFFERENT'}"
        )
    return {
        "pass": all(checks.values()),
        "line": f"clone of {head[:7]}, uv sync --frozen (relate-db {dig['relate']}), edgewise demo built"
        f" {size} and served; its graph digest {dig['digest'][:19]}..."
        f" {'is' if checks['digest_is_frozen'] else 'is NOT'} the frozen one{extra}",
        "checks": checks,
        **result,
    }


PROOFS: dict[str, Callable[[Run], dict[str, Any]]] = {
    "briefs": proof_briefs,
    "relate-briefs": proof_relate_briefs,
    "calls": proof_calls,
    "leaks-v2": proof_leaks_v2,
    "leaks-relate": proof_leaks_relate,
    "fences": proof_fences,
    "clone": proof_clone,
}

# Which source stores each proof copies.
NEEDS = {
    "briefs": ("v2", "ref-v2"),
    "relate-briefs": ("relate", "ref-relate"),
    "calls": ("v2", "ref-v2", "v1", "ref-v1"),
    "leaks-v2": ("v2",),
    "leaks-relate": ("relate",),
    "fences": ("v2",),
    "clone": (),
}


def ref_sums(ref: Path) -> dict[str, str]:
    sums = ref / "SHA256SUMS"
    if not sums.is_file():
        raise Fail(f"no SHA256SUMS beside the reference stores in {ref}")
    out = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            out[Path(name.strip().lstrip("*")).name] = digest
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, help="write the JSON report here")
    ap.add_argument(
        "--parts", default=",".join(PARTS), help=f"comma-separated, of: {', '.join(PARTS)}; or 'fast'"
    )
    ap.add_argument("--base", default=BASE, help=f"the reference commit, run under 1.5.0 (default {BASE})")
    ap.add_argument("--py15", type=Path, default=PY15, help="a Python with Relate 1.5.0 (never written into)")
    ap.add_argument("--py16", type=Path, default=PY16, help="a Python with Relate 1.6.0")
    ap.add_argument("--v2-store", type=Path, default=ROOT / "data/demo-v2.rl", help="world v2 under 1.6.0")
    ap.add_argument("--v1-store", type=Path, default=ROOT / "data/demo.rl", help="world v1 under 1.6.0")
    ap.add_argument(
        "--relate-store", type=Path, default=ROOT / "data/relate-repo.rl", help="the relate repo under 1.6.0"
    )
    ap.add_argument("--ref15", type=Path, default=REF15, help="the 1.5.0 stores, with SHA256SUMS")
    ap.add_argument(
        "--relate-questions",
        type=Path,
        action="append",
        default=[],
        help="more relate-repo DEV question files for relate-briefs, besides questions-dev.toml (repeatable)",
    )
    ap.add_argument(
        "--relate-cli", type=Path, help="a relate 1.6.0 CLI: the clone also builds a compacted world v2"
    )
    ap.add_argument("--tmp", type=Path, help="where the work folder goes (default: the system's temp folder)")
    ap.add_argument("--keep", action="store_true", help="keep the work folder")
    ap.add_argument("--jobs", type=int, default=2, help="proofs run at once (default 2)")
    ap.add_argument("--no-heavy", action="store_true", help="do not run long parts through ~/bin/heavy")
    ap.add_argument("--worker", choices=sorted(WORKERS), help=argparse.SUPPRESS)
    ap.add_argument("--arg", help=argparse.SUPPRESS)
    ap.add_argument("--result", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    global BASE
    BASE = subprocess.run(
        ["git", "rev-parse", "--short", f"{a.base}^{{commit}}"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if a.worker:
        worker_main(a.worker, a.arg, a.result)
        return 0

    parts = list(FAST) if a.parts == "fast" else [p.strip() for p in a.parts.split(",") if p.strip()]
    unknown = [p for p in parts if p not in PARTS]
    if unknown:
        ap.error(f"unknown part(s) {', '.join(unknown)}; the parts are {', '.join(PARTS)}")
    if Path.cwd().resolve() != ROOT:
        ap.error(f"run it from the repository root, {ROOT}")
    started = time.perf_counter()
    report: dict[str, Any] = {
        "format": "edgewise-prove-relate16/1",
        "started": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checkout": str(ROOT),
        "head": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "dirty": bool(
            subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=ROOT,
                capture_output=True,
                text=True,
            ).stdout.strip()
        ),
        "base": BASE,
        "parts": parts,
        "command": " ".join(
            [
                Path(sys.executable).name,
                "scripts/prove_relate16.py",
                *(argv if argv is not None else sys.argv[1:]),
            ]
        ),
    }
    tmp_root = a.tmp or Path(tempfile.gettempdir())
    tmp_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="prove-relate16-", dir=tmp_root))
    run = Run(a, work)
    say(
        f"prove_relate16: {report['head'][:7]}{' (uncommitted changes)' if report['dirty'] else ''}"
        f" against {BASE}; work in {work}"
    )
    results: dict[str, Any] = {}
    try:
        # The Pythons: each must have the Relate it is named for, and import Edgewise from the tree given.
        base_tar = subprocess.run(
            ["git", "archive", "--format=tar", BASE], cwd=ROOT, check=True, capture_output=True
        ).stdout
        run.base.mkdir()
        with tarfile.open(fileobj=io.BytesIO(base_tar)) as tar:
            tar.extractall(run.base, filter="data")
        versions = {
            "py15": run.worker(
                run.py15, run.base, "versions", {}, work / "versions", "versions-15", heavy=False
            ),
            "py16": run.worker(
                run.py16, run.lane, "versions", {}, work / "versions", "versions-16", heavy=False
            ),
        }
        versions["py15"]["python"], versions["py16"]["python"] = run.py15, run.py16
        report["pythons"] = versions
        if versions["py15"]["relate"] != "1.5.0" or versions["py16"]["relate"] != "1.6.0":
            raise Fail(
                f"--py15 has Relate {versions['py15']['relate']}, --py16 has {versions['py16']['relate']}"
            )
        # The source stores: read only, hashed before and after; the 1.5.0 ones against SHA256SUMS.
        wanted = sorted({k for p in parts for k in NEEDS[p]})
        given = {
            "v2": a.v2_store,
            "v1": a.v1_store,
            "relate": a.relate_store,
            "ref-v2": a.ref15 / "demo-v2.rl",
            "ref-v1": a.ref15 / "demo.rl",
            "ref-relate": a.ref15 / "relate-repo.rl",
        }
        sums = ref_sums(a.ref15) if any(k.startswith("ref-") for k in wanted) else {}
        stores: dict[str, Any] = {}
        for k in wanted:
            p = given[k].resolve()
            if not p.is_file():
                raise Fail(f"no store {k} at {p}")
            run.sources[k] = p
            digest = sha_file(p)
            stores[k] = {"path": str(p), "bytes": p.stat().st_size, "sha256": digest}
            if k.startswith("ref-"):
                stores[k]["matches_SHA256SUMS"] = sums.get(p.name) == digest
                if sums.get(p.name) != digest:
                    raise Fail(f"{p} does not match its SHA256SUMS")
        report["stores"] = stores

        def one(part: str) -> tuple[str, dict[str, Any]]:
            t = time.perf_counter()
            try:
                res = PROOFS[part](run)
            except Exception as e:  # a proof that cannot run is a failed proof, with the reason
                res = {
                    "pass": False,
                    "line": f"could not run: {type(e).__name__}: {e}",
                    "traceback": traceback.format_exc(),
                }
            res["seconds"] = round(time.perf_counter() - t, 1)
            say(
                f"{'PASS' if res['pass'] else 'FAIL'}  {NUMBER[part]:<2} {part:<13} {res['line']}"
                f"  [{clock(res['seconds'])}]"
            )
            return part, res

        with concurrent.futures.ThreadPoolExecutor(max(1, a.jobs)) as pool:
            for part, res in pool.map(one, parts):
                results[part] = res
        for k, info in stores.items():
            info["unchanged_after"] = sha_file(run.sources[k]) == info["sha256"]
        untouched = all(info["unchanged_after"] for info in stores.values())
        if not untouched:
            say("FAIL  every source store must be byte-identical after the run, and one is not")
        report["stores_untouched"] = untouched
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}"
        report["traceback"] = traceback.format_exc()
        say(f"FAIL  the proofs could not start: {report['error']}")
    report["results"] = {p: results[p] for p in parts if p in results}
    report["pass"] = (
        "error" not in report
        and report.get("stores_untouched", False)
        and len(results) == len(parts)
        and all(r["pass"] for r in results.values())
    )
    report["seconds"] = round(time.perf_counter() - started, 1)
    report["finished"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["work"] = str(work) if a.keep else None
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    passed = sum(r["pass"] for r in results.values())
    say(
        f"{'PASS' if report['pass'] else 'FAIL'}  {passed} of {len(parts)} proofs passed"
        f" in {clock(report['seconds'])}" + (f"; report {a.out}" if a.out else "")
    )
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
