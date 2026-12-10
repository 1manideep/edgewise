"""What changes for Edgewise between Relate 1.5.0 and Relate 1.6.0: the checks behind the README's
"Tested on 1.6.0" line.

Each part runs in a fresh process of the Python that has the Relate version it needs, and the parent
compares what they report. Nothing here changes Edgewise's code or any store outside a temporary folder.

* open: a store written by 1.5.0, opened by 1.6.0 read-only and read-write, then by 1.5.0 again.
* preview: the ``hybrid-search`` preview and ``SEARCH ... COMBINE``, which Edgewise's walker can use.
* vectors: a vector index's top 10 against the exact top 10, on seeded random vectors, with the index
  declared as Edgewise declares it today and with ``vector.quantization.enabled: false``.
* briefs: arm P's attached brief for each DEV question, crew region and open scope, against the digests
  frozen under 1.5.0 (tests/golden/briefs-dev-v2.json): world v2 with hashed vectors, and world v2 with
  real embeddings built under 1.6.0.
* calls: the golden transcript on world v2 (find, walk, path, answer and why, crew and open), call by call
  between the two versions. Outputs are compared by SHA-256; for a ``find`` that differs, the ids it
  returned are kept (never the question).
* hidden: within one version, facts about 200 items the crew region hides change no crew call (the check
  of ``test_g10_facts_about_hidden_items_change_nothing_on_world_v2``, run against the same version
  instead of the 1.5.0 freeze).

Run from the repository root:

    PYTHONPATH=src ~/bin/heavy python scripts/check_relate_16.py \\
        --out bench/results/relate-1.6-upgrade-2026-12-09
"""

# ruff: noqa: S311, S603  (seeded test data; subprocesses of the two given Pythons)

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PY15 = "/home/mani/work/edgewise/.venv/bin/python"
PY16 = "/home/mani/work/lanes/DATA-venv16/bin/python"
PARTS = ("open", "preview", "vectors", "briefs", "calls", "hidden")
ID_LINE = re.compile(r"^([A-Za-z]+:[^ |]+) \|")


def sha(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def err(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


# ----------------------------------------------------------------------------------- the workers


def w_open_make(d: Path) -> dict[str, Any]:
    import relate

    for name in ("ro.rl", "rw.rl"):
        db = relate.connect(str(d / name))
        db.execute("UNWIND range(1, 100) AS i CREATE (:Doc {i: i, t: 'text ' + toString(i)})")
        db.close()
    return {"relate": relate.__version__, "made": 2, "ro_sha": sha((d / "ro.rl").read_bytes())}


def w_open_read(d: Path) -> dict[str, Any]:
    import relate

    out: dict[str, Any] = {"relate": relate.__version__}
    for name, ro in (("ro.rl", True), ("rw.rl", False)):
        try:
            db = relate.connect(str(d / name), read_only=ro)
            out[name] = {
                "opened": True,
                "nodes": db.execute("MATCH (n:Doc) RETURN count(n) AS c").fetchall()[0]["c"],
            }
            db.close()
        except Exception as e:
            out[name] = {"opened": False, "error": err(e)}
    out["ro_sha"] = sha((d / "ro.rl").read_bytes())
    return out


def w_open_back(d: Path) -> dict[str, Any]:
    import relate

    out: dict[str, Any] = {"relate": relate.__version__}
    for name in ("ro.rl", "rw.rl"):
        try:
            db = relate.connect(str(d / name), read_only=True)
            out[name] = {
                "opened": True,
                "nodes": db.execute("MATCH (n:Doc) RETURN count(n) AS c").fetchall()[0]["c"],
            }
            db.close()
        except Exception as e:
            out[name] = {"opened": False, "error": err(e)}
    return out


def w_preview(_: Path) -> dict[str, Any]:
    import relate

    out: dict[str, Any] = {"relate": relate.__version__}
    try:
        db = relate.connect(":memory:", preview="hybrid-search")
        out["preview_open"] = {"opened": True}
    except Exception as e:
        out["preview_open"] = {"opened": False, "error": err(e)}
        db = relate.connect(":memory:")
    db.execute(
        "UNWIND range(0, 5) AS i CREATE (n:Doc {i: i, t: 'word ' + toString(i)}) "
        "SET n.v = vector([toFloat(i), 1.0, 0.5], 3, FLOAT32)"
    )
    db.execute(
        "CREATE FULLTEXT INDEX ft FOR (n:Doc) ON EACH [n.t] "
        "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}"
    )
    db.execute(
        "CREATE VECTOR INDEX vi FOR (n:Doc) ON n.v OPTIONS {indexConfig: {`vector.dimensions`: 3, "
        "`vector.similarity_function`: 'cosine'}}"
    )
    stmt = (
        "MATCH (n:Doc) SEARCH n IN (COMBINE (VECTOR INDEX vi FOR $v LIMIT 3, "
        "FULLTEXT INDEX ft FOR $q LIMIT 3) "
        "USING WRRF WITH CONSTANT 60) SCORE AS score RETURN n.i AS i, score ORDER BY score DESC, i"
    )
    try:
        rows = db.execute(stmt, {"v": [1.0, 1.0, 0.5], "q": "word"}).fetchall()
        out["combine"] = {"ran": True, "rows": len(rows)}
    except Exception as e:
        out["combine"] = {"ran": False, "error": err(e)}
    db.close()
    return out


def recall(quantization_off: bool) -> dict[str, Any]:
    import relate

    n, dims, queries, k = 3000, 64, 40, 10
    rng = random.Random(7)
    db = relate.connect(":memory:")
    vecs = [[rng.gauss(0, 1) for _ in range(dims)] for _ in range(n)]
    for s in range(0, n, 500):
        db.execute(
            f"UNWIND $rows AS r CREATE (n:Doc {{i: r.i}}) SET n.v = vector(r.v, {dims}, FLOAT32)",
            {"rows": [{"i": i, "v": vecs[i]} for i in range(s, min(n, s + 500))]},
        )
    extra = ", `vector.quantization.enabled`: false" if quantization_off else ""
    db.execute(
        f"CREATE VECTOR INDEX vi FOR (n:Doc) ON n.v OPTIONS {{indexConfig: {{`vector.dimensions`: {dims}, "
        f"`vector.similarity_function`: 'cosine'{extra}}}}}"
    )

    def cos(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True)) / math.sqrt(
            sum(x * x for x in a) * sum(y * y for y in b)
        )

    same = hits = 0
    for _ in range(queries):
        v = [rng.gauss(0, 1) for _ in range(dims)]
        got = [
            r["i"]
            for r in db.execute(
                f"MATCH (n:Doc) SEARCH n IN (VECTOR INDEX vi FOR vector($v, {dims}, FLOAT32) LIMIT {k}) "
                "SCORE AS s RETURN n.i AS i, s ORDER BY s DESC, i",
                {"v": v},
            ).fetchall()
        ]
        exact = [i for _, i in sorted((-cos(v, vecs[i]), i) for i in range(n))[:k]]
        same += got == exact
        hits += len(set(got) & set(exact))
    db.close()
    return {
        "vectors": n,
        "dims": dims,
        "queries": queries,
        "k": k,
        "identical_lists": same,
        "recall": hits / (queries * k),
    }


def w_vectors(_: Path) -> dict[str, Any]:
    import relate

    return {"relate": relate.__version__, "as_declared": recall(False), "quantization_off": recall(True)}


def _frozen_briefs() -> dict[str, Any]:
    return json.loads((ROOT / "tests" / "golden" / "briefs-dev-v2.json").read_text(encoding="utf-8"))


def _compare_briefs(want: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"graph_digest_same": want["graph_digest"] == got["graph_digest"]}
    for scope in ("crew", "open"):
        keys = sorted(want[scope])
        out[scope] = {
            "compared": len(keys),
            "identical": sum(want[scope][k] == got[scope].get(k) for k in keys),
            "different": [k for k in keys if want[scope][k] != got[scope].get(k)],
        }
    return out


def w_briefs(d: Path) -> dict[str, Any]:
    import freeze_brief_digests as F
    import relate

    from edgewise.demo import worlds

    frozen = _frozen_briefs()
    qsha, questions = F.dev_questions()
    out: dict[str, Any] = {
        "relate": relate.__version__,
        "questions_sha_same": qsha == frozen["questions"]["sha256"],
    }
    hashed = F.build_v2(d / "hashed.rl")
    out["hashed"] = _compare_briefs(frozen["worlds"]["hashed"], F.world_briefs(hashed, questions))
    t = time.perf_counter()
    real = d / "real.rl"
    worlds.build_v2(real, lambda m: None)
    out["real_build_s"] = round(time.perf_counter() - t, 1)
    out["real"] = _compare_briefs(frozen["worlds"]["real"], F.world_briefs(real, questions))
    return out


def _transcripts(store: Path, questions: list[str]) -> dict[str, list[str]]:
    import freeze_brief_digests as F
    from tests.test_golden import transcript

    from edgewise import Edgewise, Home, Store, grant_for_store

    with Store.open(store, read_only=True) as st:
        ids = [
            str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id ORDER BY id")
        ]
    out: dict[str, list[str]] = {}
    for name, scope in sorted(F.v2_scopes().items()):
        with F.store_copy(store) as copy, tempfile.TemporaryDirectory() as tmp:
            home = Home(Path(tmp) / "home")
            grant = grant_for_store(home, copy, agent="golden", scope_path=scope, ttl_seconds=600)
            with Edgewise.open(copy, grant=grant, home=home) as ew:
                calls = transcript(ew, ids, questions)
        for tool, texts in calls.items():
            out[f"{name}/{tool}"] = texts
    return out


def w_calls(d: Path) -> dict[str, Any]:
    import freeze_brief_digests as F
    import relate

    store = F.build_v2(d / "hashed.rl")
    calls = _transcripts(store, F.dev_questions()[1])
    return {
        "relate": relate.__version__,
        "calls": {
            key: [
                {
                    "sha256": sha(text),
                    "sha256_without_left": sha(
                        "\n".join(ln for ln in text.splitlines() if not ln.startswith("Left: "))
                    ),
                    "ids": [m.group(1) for m in map(ID_LINE.match, text.splitlines()) if m],
                }
                for text in texts
            ]
            for key, texts in sorted(calls.items())
        },
    }


def w_hidden(d: Path) -> dict[str, Any]:
    import freeze_brief_digests as F
    import relate
    from tests.test_life_security import _about_hidden, _members, _plant

    from edgewise import Store
    from edgewise.scope import Scope, compile_scope

    built = F.build_v2(d / "built.rl")
    base, planted = d / "base.rl", d / "planted.rl"
    shutil.copyfile(built, base)
    shutil.copyfile(built, planted)
    _, questions = F.dev_questions()
    with Store.open(planted, read_only=True) as st:
        scope = compile_scope(Scope.load(F.v2_scopes()["crew"]), st.schema)
        props = {
            str(r["id"]): (label, dict(r["p"]))
            for label in sorted(st.schema.labels)
            for r in st.run(f"MATCH (n:{label}) RETURN n._id AS id, n {{.*}} AS p")
        }
    members = sorted(_members(planted, scope))
    rng = random.Random(7)
    hidden = rng.sample(sorted(set(props) - set(members)), 200)
    _plant(planted, "g10-v2", _about_hidden(props, hidden, members, rng))
    a, b = F.v2_call_digests(base, questions), F.v2_call_digests(planted, questions)
    keys = sorted(k for k in a["calls"] if k.startswith("crew/"))
    n = sum(len(a["calls"][k]["calls"]) for k in keys)
    same = sum(
        x == y for k in keys for x, y in zip(a["calls"][k]["calls"], b["calls"][k]["calls"], strict=True)
    )
    return {
        "relate": relate.__version__,
        "hidden_items": len(hidden),
        "crew_calls": n,
        "identical": same,
        "receipts_same": a["receipts"]["crew"] == b["receipts"]["crew"],
    }


WORKERS = {
    "open-make": w_open_make,
    "open-read": w_open_read,
    "open-back": w_open_back,
    "preview": w_preview,
    "vectors": w_vectors,
    "briefs": w_briefs,
    "calls": w_calls,
    "hidden": w_hidden,
}


# ----------------------------------------------------------------------------------- the parent


def no_cli_path() -> str:
    """PATH without a ``relate`` command: world v2's build compacts with the CLI only when it reports the
    version Edgewise pins, and the installed CLI is 1.5.0, so the 1.6.0 build runs without it."""
    keep = [
        p for p in os.environ.get("PATH", "").split(os.pathsep) if p and not (Path(p) / "relate").exists()
    ]
    return os.pathsep.join(keep)


def run(py: str, part: str, d: Path, *, hide_cli: bool = False) -> dict[str, Any]:
    result = d / f"{part}.json"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(ROOT), str(ROOT / "scripts")]))
    if hide_cli:
        env["PATH"] = no_cli_path()
    t = time.perf_counter()
    subprocess.run(
        [py, str(Path(__file__).resolve()), "--worker", part, "--dir", str(d), "--result", str(result)],
        cwd=ROOT,
        env=env,
        check=True,
    )
    out = json.loads(result.read_text(encoding="utf-8"))
    print(f"{part} under Relate {out.get('relate')}: {time.perf_counter() - t:.0f} s", flush=True)
    return out


def compare_calls(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in sorted(a["calls"]):
        x, y = a["calls"][key], b["calls"].get(key, [])
        diff = [i for i, (p, q) in enumerate(zip(x, y, strict=False)) if p["sha256"] != q["sha256"]]
        rec: dict[str, Any] = {
            "calls_15": len(x),
            "calls_16": len(y),
            "identical": len(x) - len(diff),
            "different": diff,
            "left_line_only": sum(x[i]["sha256_without_left"] == y[i]["sha256_without_left"] for i in diff),
        }
        if key.endswith("/find"):
            rec["find_differences"] = [
                {
                    "call": i,
                    "same_ids_in_order": x[i]["ids"] == y[i]["ids"],
                    "same_id_set": set(x[i]["ids"]) == set(y[i]["ids"]),
                    "only_15": sorted(set(x[i]["ids"]) - set(y[i]["ids"])),
                    "only_16": sorted(set(y[i]["ids"]) - set(x[i]["ids"])),
                }
                for i in diff
            ]
        out[key] = rec
    return out


def machine() -> dict[str, Any]:
    cpu = next(
        (
            ln.split(":", 1)[1].strip()
            for ln in Path("/proc/cpuinfo").read_text().splitlines()
            if ln.startswith("model name")
        ),
        platform.processor(),
    )
    return {
        "platform": platform.platform(),
        "chip": cpu,
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
    }


def summary(r: dict[str, Any], leaks: dict[str, Any] | None = None) -> str:
    o, p15, p16 = r["open"], r["preview"]["1.5.0"], r["preview"]["1.6.0"]
    v15, v16 = r["vectors"]["1.5.0"], r["vectors"]["1.6.0"]
    b, c = r["briefs"]["1.6.0"], r["calls"]
    h15, h16 = r["hidden"]["1.5.0"], r["hidden"]["1.6.0"]
    pairs = [(w, s) for w in ("hashed", "real") for s in ("crew", "open")]
    briefs_n = sum(b[w][s]["compared"] for w, s in pairs)
    briefs_same = sum(b[w][s]["identical"] for w, s in pairs)
    calls_n = sum(x["calls_15"] for x in c.values())
    calls_same = sum(x["identical"] for x in c.values())
    finds = [(k, d) for k, x in c.items() for d in x.get("find_differences", [])]
    others = sum(len(x["different"]) for k, x in c.items() if not k.endswith("/find"))
    left_only = sum(x.get("left_line_only", 0) for k, x in c.items() if not k.endswith("/find"))
    moved16 = h16["crew_calls"] - h16["identical"]
    moved15 = h15["crew_calls"] - h15["identical"]
    ro_same = o["read16"]["ro_sha"] == o["make15"]["ro_sha"]
    back = o["back15"]["rw.rl"]
    folder = "../relate-1.6-{}-2026-12-09/summary.md"

    def yes(flag: bool) -> str:
        return "yes" if flag else "no"

    def vec(v: dict[str, Any]) -> str:
        return (
            f"{v['identical_lists']} of {v['queries']} top-{v['k']} lists exact, "
            f"recall@{v['k']} {v['recall']:.3f}"
        )

    def opened(p: dict[str, Any]) -> str:
        return (
            "opens with it"
            if p["preview_open"]["opened"]
            else f"refuses it (`` {p['preview_open']['error']} ``)"
        )

    def combine(p: dict[str, Any]) -> str:
        return "runs" if p["combine"]["ran"] else f"is refused (`` {p['combine']['error']} ``)"

    leak_lines = []
    if leaks is not None:
        reached = sum(len(c["planted_forbidden_reached"]) for c in leaks["control"])
        leak_lines = [
            "- Leak sweep on Relate's own repository under 1.6.0, on the same store as the 1.5.0 record"
            " ([data/relate-repo/leak-check.md](../../../data/relate-repo/leak-check.md)):"
            f" {leaks['totals']['calls']:,} tool calls under {leaks['totals']['grants']} role grants"
            f" reached {leaks['totals']['planted_forbidden_reached']} of the planted private items outside"
            " each grant."
            f" With the fences taken out, the same sweep reached {reached}, so the check still catches a leak"
            " ([the record](leak-check-relate-1.6.0.md)).",
        ]
    lines = [
        "# Relate 1.6.0 against 1.5.0, for Edgewise",
        "",
        f"Measured on {r['date']}. Every number below is in `results.json` beside this file.",
        f"Full-text ranks are in [relate-1.6-fulltext-2026-12-09]({folder.format('fulltext')}),",
        f"shortest paths in [relate-1.6-shortest-2026-12-09]({folder.format('shortest')}).",
        "",
        "## In short",
        "",
        f"- Briefs: {briefs_same} of {briefs_n} briefs on world v2 under Relate 1.6.0 are byte-identical to"
        " the digests frozen under 1.5.0. That is the 30 DEV questions, crew region and open scope, on"
        " world v2 with hashed vectors and with real embeddings.",
        f"- Tool calls: {calls_same} of {calls_n} calls of the golden transcript on world v2 are"
        f" byte-identical between the two versions. {len(finds)} `find` calls differ. Of the {others}"
        f" other calls that differ, {left_only} differ only in the line that says what the session has left.",
        "- Vector search, with the index declared as Edgewise declares it:"
        f" 1.5.0 gave {vec(v15['as_declared'])};"
        f" 1.6.0 gave {vec(v16['as_declared'])}.",
        "- With `vector.quantization.enabled: false` on the index,"
        f" 1.6.0 gave {vec(v16['quantization_off'])},"
        f" and 1.5.0 gave {vec(v15['quantization_off'])}.",
        f"- The `hybrid-search` preview: 1.5.0 {opened(p15)}; 1.6.0 {opened(p16)}.",
        f"- `SEARCH ... COMBINE`: on 1.5.0 with the preview it {combine(p15)}; on 1.6.0 it {combine(p16)}.",
        *leak_lines,
        "- A store written by 1.5.0: 1.6.0 opened it read-only"
        + (" and left its bytes unchanged" if ro_same else ", and its bytes changed")
        + ", and opened it read-write. After the read-write open, 1.5.0 "
        + ("still opened it." if back["opened"] else f"refused it: `{back['error']}`."),
        f"- Hidden items: facts about {h16['hidden_items']} items the crew region hides changed {moved16} of"
        f" {h16['crew_calls']} crew calls under 1.6.0, compared with 1.6.0 without them ({moved15} of"
        f" {h15['crew_calls']} under 1.5.0)."
        + (
            " So the hidden-facts test of tests/test_life_security.py fails under 1.6.0 only because it"
            " compares with calls frozen under 1.5.0, not because hidden items reach a result."
            if moved16 == 0
            else ""
        ),
        "",
        "## Briefs under 1.6.0",
        "",
        "| World | Scope | Briefs | Identical to 1.5.0 |",
        "|---|---|---|---|",
    ]
    lines += [f"| {w} | {s} | {b[w][s]['compared']} | {b[w][s]['identical']} |" for w, s in pairs]
    lines += [
        "",
        f"Graph digest identical to 1.5.0's: hashed {yes(b['hashed']['graph_digest_same'])},"
        f" real {yes(b['real']['graph_digest_same'])}. The real store was built under 1.6.0 by"
        f" `edgewise.demo.worlds.build_v2` in {b['real_build_s']} s, without compaction: the build compacts"
        " only with a `relate` command of the version Edgewise pins, and the one installed is 1.5.0.",
        "",
        "## The golden transcript, call by call",
        "",
        "| Calls | 1.5.0 | 1.6.0 | Identical | Different (call index) |",
        "|---|---|---|---|---|",
    ]
    for k, x in c.items():
        diff = ", ".join(map(str, x["different"])) or "none"
        lines.append(f"| {k} | {x['calls_15']} | {x['calls_16']} | {x['identical']} | {diff} |")
    lines += ["", "Each `find` that differs, by the ids it returned:", ""]
    for k, d in finds:
        lines.append(
            f"- {k} call {d['call']}: the same ids in the same order: {yes(d['same_ids_in_order'])}."
            f" Only under 1.5.0: {', '.join(d['only_15']) or 'none'}."
            f" Only under 1.6.0: {', '.join(d['only_16']) or 'none'}."
        )
    lines += [
        "",
        "Keyword ranks did not change on these questions (720 of 720 keyword searches identical, in the",
        "full-text folder), so these `find` differences come from the vector side, as the vector result",
        "above would lead one to expect. The hashed world's vectors are not real embeddings.",
        "",
        "## Why Edgewise still pins 1.5.0",
        "",
        "- A store whose `relate.yaml` names the `hybrid-search` preview does not open under 1.6.0, and the",
        "  walker's `combine` path and its tests need `COMBINE`.",
        "  Stores Edgewise builds today name no preview.",
        "- Vector search is approximate by default in 1.6.0. One index option,",
        "  `vector.quantization.enabled: false`, makes it exact on both versions.",
        "  Edgewise does not set it yet.",
        "- A quoted word that the analyzer cuts into several tokens is a phrase in 1.6.0, where 1.5.0 and",
        "  Edgewise's postings refuse it (4 tests of `tests/test_find_scale.py`; see the full-text folder).",
        "- A read-write open moves a store to a format 1.5.0 cannot read.",
        "",
        "## Machine and command",
        "",
        f"- Machine: {r['machine']['chip']}, {r['machine']['cpus']} CPUs, Python {r['machine']['python']},"
        " shared with other jobs. No times are reported here.",
        "- Relate 1.5.0 and 1.6.0, in two virtual environments that differ only in `relate-db`.",
        "",
        "From the root of the checkout:",
        "",
        "```",
        r["command"],
        "```",
        "",
    ]
    return "\n".join(lines)


def leak_record(out: Path) -> dict[str, Any] | None:
    """The relate-repo leak sweep under 1.6.0, when its record sits beside the results (it runs apart: about
    20 minutes; see leak-check-command.txt)."""
    f = out / "leak-check-relate-1.6.0.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="bench/results/relate-1.6-upgrade-2026-12-09")
    ap.add_argument("--py15", default=PY15, help="a Python with Relate 1.5.0")
    ap.add_argument("--py16", default=PY16, help="a Python with Relate 1.6.0")
    ap.add_argument("--summary-only", action="store_true", help="rewrite summary.md from results.json")
    ap.add_argument("--worker", choices=sorted(WORKERS), help=argparse.SUPPRESS)
    ap.add_argument("--dir", help=argparse.SUPPRESS)
    ap.add_argument("--result", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.worker:
        sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "scripts")]
        res = WORKERS[a.worker](Path(a.dir))
        Path(a.result).write_text(json.dumps(res, indent=1, sort_keys=True), encoding="utf-8")
        return
    out = ROOT / a.out
    if a.summary_only:
        res = json.loads((out / "results.json").read_text(encoding="utf-8"))
        (out / "summary.md").write_text(summary(res, leak_record(out)), encoding="utf-8")
        return
    r: dict[str, Any] = {
        "date": time.strftime("%Y-%m-%d", time.gmtime()),
        "command": "PYTHONPATH=src ~/bin/heavy python scripts/check_relate_16.py --out " + a.out,
        "machine": machine(),
    }
    with tempfile.TemporaryDirectory(prefix="relate16-") as tmp:
        d = Path(tmp)
        (d / "open").mkdir()
        r["open"] = {
            "make15": run(a.py15, "open-make", d / "open"),
            "read16": run(a.py16, "open-read", d / "open"),
            "back15": run(a.py15, "open-back", d / "open"),
        }
        for part in ("preview", "vectors", "calls", "hidden"):
            r[part] = {}
            for py in (a.py15, a.py16):
                (d / part).mkdir(exist_ok=True)
                sub = Path(tempfile.mkdtemp(dir=d / part))
                res = run(py, part, sub, hide_cli=py == a.py16)
                r[part][res["relate"]] = res
        (d / "briefs").mkdir()
        r["briefs"] = {"1.6.0": run(a.py16, "briefs", d / "briefs", hide_cli=True)}
    r["calls"] = compare_calls(r["calls"]["1.5.0"], r["calls"]["1.6.0"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(r, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (out / "machine.json").write_text(json.dumps(r["machine"], indent=1) + "\n", encoding="utf-8")
    (out / "command.txt").write_text(r["command"] + "\n", encoding="utf-8")
    (out / "summary.md").write_text(summary(r, leak_record(out)), encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
