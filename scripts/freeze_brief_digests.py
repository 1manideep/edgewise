"""Freeze what Edgewise hands an agent today, as digests, so later changes can prove they changed nothing.

The lifecycle spec (section 14) promises that with no lifecycle facts, no rules, no pins, lenses or
shortcuts and path memory off, every brief, every tool result, every tool list, every store digest and
every exported folder is byte-identical to the frozen commit. This script computes the evidence once, at
that commit, and ``tests/test_life_regression.py`` recomputes it on every run. The briefs were frozen
again, on purpose, at ``BRIEFS_AT``, when what a brief says changed; each record names both commits:

- ``tests/golden/briefs-dev-v2.json``: SHA-256 of arm P's full attached text (the question, then the
  brief block, exactly as the bench attaches it) for each DEV question, keyed by its index in
  ``bench/v2/questions-dev.toml``, on world v2 seed 7 under the crew region; the same under the open
  scope; both on the hashed-vector world the test suite builds and, when given, on the real store the
  counted bench ran on.
- ``tests/golden/life-freeze-v2.json``: the graph digest of world v2 seed 7 (from the generator and read
  back from the store), every region id and members digest, the notes folder ``content_sha256``, each v2
  export's content digest, the published tool lists and instruction texts, a digest of every call the
  golden-file tests make (find, walk, path, answer, why) and of every existing golden file, and briefs on
  the demo world under each golden scope.

No question text is printed or stored: only indexes, counts and digests.

    PYTHONPATH=src python scripts/freeze_brief_digests.py [--real-store data/demo-v2.rl] [--check]

``--check`` recomputes and compares with the committed files instead of writing them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # the golden-file transcript lives in tests/, which is a package
    sys.path.insert(0, str(ROOT))

GOLDEN = ROOT / "tests" / "golden"
BRIEFS_FILE = GOLDEN / "briefs-dev-v2.json"
FREEZE_FILE = GOLDEN / "life-freeze-v2.json"
BRIEFS_FORMAT = "edgewise-briefs-dev/1"
FREEZE_FORMAT = "edgewise-life-freeze/1"
FROZEN_AT = "a3d0bb5"
# The brief digests (the DEV briefs, and the demo world's briefs under each golden scope) were frozen again
# here, on purpose: from this commit a brief reads a question the way it asks (a passive type such as
# BLOCKED_BY turns round), reads a name or title words where no key is written, trims to the relation
# asked, and ends a ticket's gist with its status. Everything else in both records is as at FROZEN_AT.
BRIEFS_AT = "bab2424"
DEV_QUESTIONS = Path("bench/v2/questions-dev.toml")
SEED = 7
V2_STORE_ID = "life-freeze-v2-seed-7"  # fixed, so nothing frozen depends on a random store id
DEMO_STORE_ID = "demo-seed-7"  # as tests/test_golden.py builds the demo world


def sha256(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _schemas() -> tuple[Any, Any]:
    from tests.conftest import test_schema, v2_schema

    return v2_schema(), test_schema()


# Worlds -----------------------------------------------------------------------------------------------


def build_v2(path: Path) -> Path:
    """World v2 at seed 7, scale 1, with hashed vectors: the store the test suite builds (conftest's
    ``v2_built``), under a fixed store id."""
    from tests.conftest import DIMS

    from edgewise import HashEmbedder
    from edgewise.demo.generate_v2 import build_world
    from edgewise.graphio import write_store

    v2, _ = _schemas()
    write_store(build_world(SEED).workspace, path, v2, HashEmbedder(DIMS), store_id=V2_STORE_ID)
    return path


def build_demo(path: Path) -> tuple[Path, list[str], list[str]]:
    """The demo world exactly as ``tests/test_golden.py`` builds it: the store, every node id, and the
    golden questions (taken from the world's own text)."""
    from tests.conftest import DIMS
    from tests.test_fusion import ONE_PROJECT, _queries

    from edgewise import HashEmbedder, Store
    from edgewise.demo.generate import build_workspace
    from edgewise.graphio import write_store

    _, demo = _schemas()
    ws = build_workspace(SEED)
    write_store(ws, path, demo, HashEmbedder(DIMS), store_id=DEMO_STORE_ID)
    path.with_name("one-project.toml").write_text(ONE_PROJECT)
    with Store.open(path) as st:
        ids = [
            str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id ORDER BY id")
        ]
    return path, ids, _queries(ws, demo, 2, 11)


def demo_scope_path(store: Path, name: str) -> Path:
    from tests.conftest import SCOPES, STORE_SCOPES

    return SCOPES / f"{name}.toml" if name in STORE_SCOPES else store.with_name(f"{name}.toml")


def demo_scope_names() -> tuple[str, ...]:
    from tests.test_golden import SCOPE_NAMES

    return tuple(SCOPE_NAMES)


@contextmanager
def store_copy(src: Path) -> Iterator[Path]:
    """A private copy of a store: issuing a grant writes its region into the store it is issued on."""
    with tempfile.TemporaryDirectory(prefix="ew-freeze-") as tmp:
        dst = Path(tmp) / src.name
        shutil.copyfile(src, dst)
        yield dst


# DEV questions, by index only -------------------------------------------------------------------------


def dev_questions(root: Path = ROOT) -> tuple[str, list[str]]:
    """The file's SHA-256 and the DEV questions in file order. The texts stay in memory."""
    from edgewise.bench.v2 import load_questions

    file = root / DEV_QUESTIONS
    _, qs = load_questions(file)
    return sha256(file.read_bytes()), [q.question for q in qs]


# Briefs -------------------------------------------------------------------------------------------------


def crew_brief_digests(store: Path, questions: list[str], root: Path = ROOT) -> dict[str, str]:
    """Arm P exactly as the bench builds it (arm E's grant, region and boundary check): SHA-256 of the
    full attached text per question index."""
    from edgewise.bench.arm_attached import PreBriefedArm
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE

    arm = PreBriefedArm(store, crew_scope=root / CREW_SCOPE)
    try:
        return {str(i): sha256(arm.prepare(q)[0]) for i, q in enumerate(questions)}
    finally:
        arm.close()


def open_brief_digests(store: Path, questions: list[str], root: Path = ROOT) -> dict[str, str]:
    """The same attached text under the open scope (arm B's grant with the brief profile): the brief
    engine with nothing hidden."""
    from edgewise import prebrief
    from edgewise.bench.arm_attached import attach
    from edgewise.bench.arm_edgewise_v2 import OPEN_SCOPE, make_edgewise_arm

    arm = make_edgewise_arm("B", store=store, open_scope=root / OPEN_SCOPE, profile="brief")
    try:
        out = {}
        for i, q in enumerate(questions):
            text = arm.brief_once(q).text
            out[str(i)] = sha256(attach(q, [prebrief.block(text)]))
        return out
    finally:
        arm.close()


def demo_brief_digests(store: Path, texts: list[str]) -> dict[str, Any]:
    """``brief`` on the demo world under every golden scope, for every golden question, and the shape
    of the receipts it leaves."""
    from edgewise import Edgewise, EdgewiseError, Home, grant_for_store, prebrief
    from edgewise.render import render

    out: dict[str, dict[str, str]] = {}
    receipts: dict[str, Any] = {}
    for name in demo_scope_names():
        with store_copy(store) as copy, tempfile.TemporaryDirectory(prefix="ew-freeze-home-") as tmp:
            home = Home(Path(tmp))
            grant = grant_for_store(
                home,
                copy,
                agent="freeze",
                scope_path=demo_scope_path(store, name),
                ttl_seconds=600,
                brief=True,
            )
            digests = {}
            with Edgewise.open(copy, grant=grant, home=home) as ew:
                for i, text in enumerate(texts):
                    try:
                        shown = render(prebrief.brief_once(ew, text))
                    except EdgewiseError as e:
                        shown = f"Error executing tool brief: {e}"
                    digests[str(i)] = sha256(shown)
            out[name] = digests
            receipts[name] = receipt_shapes(home.root)
    return {"briefs": out, "receipts": receipts}


# Store, regions, notes, exports -------------------------------------------------------------------------


def graph_digests(store: Path) -> dict[str, str]:
    """World v2's graph digest from the generator, and read back from the store (they must agree)."""
    from edgewise import Store
    from edgewise.demo.generate_v2 import build_world, graph_digest, world_json
    from edgewise.graphio import dump_store

    with Store.open(store, read_only=True) as st:
        dumped = graph_digest(dump_store(st))
    return {"generator": graph_digest(world_json(build_world(SEED))), "store": dumped}


def region_digests(store: Path, scopes: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """Each scope's region as ``region.compute`` gives it: id, member count, members digest, and a digest
    of every member's depth."""
    from edgewise import Store, compile_scope, region
    from edgewise.scope import Scope

    out = {}
    with Store.open(store, read_only=True) as st:
        for name, path in sorted(scopes.items()):
            compiled = compile_scope(Scope.load(path), st.schema)
            found = region.compute(st, compiled)
            out[name] = {
                "region": compiled.region_id,
                "rule_digest": compiled.rule_digest,
                "members": len(found),
                "members_digest": region.members_digest(found),
                "depths_digest": sha256(canonical(sorted(found.items()))),
            }
    return out


def notes_digest(store: Path, root: Path = ROOT) -> dict[str, Any]:
    """The crew region as a notes folder (arm N's folder): its fingerprint record."""
    from edgewise import Store, compile_scope, region
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
    from edgewise.notes_folder import export_notes
    from edgewise.scope import Scope

    with store_copy(store) as copy, tempfile.TemporaryDirectory(prefix="ew-freeze-notes-") as tmp:
        with Store.open(copy, read_only=False) as st:
            compiled = compile_scope(Scope.load(root / CREW_SCOPE), st.schema)
            region.write(st, compiled, region.compute(st, compiled))
        return export_notes(copy, root / CREW_SCOPE, Path(tmp) / "notes").record()


def store_content_digest(path: Path) -> dict[str, Any]:
    """A store file's content, as digests. The file's bytes carry its creation time, so the frozen form
    is everything else: the meta (but ``created_at``), the schema digest, the graph in canonical form,
    every vector of every node, and every stored region with its members and depths."""
    from edgewise import Store, region
    from edgewise.demo.generate_v2 import graph_digest
    from edgewise.graphio import dump_store
    from edgewise.query import REGION_LABEL
    from edgewise.schema import vector_property

    with Store.open(path, read_only=True) as st:
        meta = {k: v for k, v in vars(st.meta).items() if k not in ("created_at", "store_id")}
        vectors = []
        for label, spec in st.schema.labels.items():
            names = [vector_property(None), *(vector_property(p) for p in spec.embed)]
            listed = ", ".join(f"n.{v}" for v in names)
            rows = st.run(f"MATCH (n:{label}) RETURN n._id AS id, [{listed}] AS v ORDER BY id")
            for r in rows:
                for name, v in zip(names, r["v"], strict=True):
                    if v is not None:
                        vectors.append([str(r["id"]), name, [float(x) for x in v.values]])
        regions = []
        for r in st.run(f"MATCH (g:{REGION_LABEL}) RETURN g {{.*}} AS p ORDER BY g.id"):
            props = {k: v for k, v in dict(r["p"]).items() if not k.startswith("_")}
            props = {k: (list(v) if isinstance(v, tuple) else v) for k, v in props.items()}
            depths = region.members(st, str(props["id"]))
            regions.append([props, sorted(depths.items())])
        return {
            "meta": sha256(canonical(meta)),
            "graph": graph_digest(dump_store(st)),
            "vectors": sha256(canonical(vectors)),
            "regions": sha256(canonical(regions)),
        }


def export_digests(store: Path, scopes: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """Each scope's ``edgewise export --grant`` file, as its content digest and counts."""
    from edgewise import Home, grant_for_store
    from edgewise.export import export_region

    out = {}
    for name, scope_path in sorted(scopes.items()):
        with store_copy(store) as copy, tempfile.TemporaryDirectory(prefix="ew-freeze-export-") as tmp:
            home = Home(Path(tmp) / "home")
            grant = grant_for_store(home, copy, agent="freeze", scope_path=scope_path, ttl_seconds=600)
            done = export_region(copy, grant, home, Path(tmp) / f"{name}.rl")
            out[name] = {
                "region": done.region.id,
                "nodes": dict(sorted(done.nodes.items())),
                "links": dict(sorted(done.links.items())),
                "hidden": {k: list(v) for k, v in sorted(done.hidden.items())},
                "content": store_content_digest(done.path),
            }
    return out


# Tool surface and golden transcripts --------------------------------------------------------------------


def tool_surface_digests() -> dict[str, dict[str, str]]:
    """Every published tool list and instruction text, per profile."""
    from edgewise.bench.arms import edgewise_tool_specs
    from edgewise.mcp_server import PROFILES, instructions_for

    out = {}
    for profile in PROFILES:
        specs = [[t.name, t.description, t.input_schema] for t in edgewise_tool_specs(profile)]
        out[profile] = {
            "tools": sha256(canonical(specs)),
            "names": ",".join(s[0] for s in specs),
            "instructions": sha256(instructions_for(profile)),
        }
    return out


def receipt_shapes(home_root: Path) -> dict[str, list[str]]:
    """Per tool, every key a RESULT receipt's body carried in ``home_root``'s audit log: the shape of what
    receipts record (section 14: receipts carry no ``life`` key), never the values."""
    shapes: dict[str, set[str]] = {}
    log = home_root / "audit.jsonl"
    for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
        entry = json.loads(line)
        if entry.get("decision") != "RESULT":
            continue
        body = json.loads(entry["args_digest"])
        shapes.setdefault(str(entry["tool_name"]), set()).update(body)
    return {tool: sorted(keys) for tool, keys in sorted(shapes.items())}


def call_digests(
    store: Path, scope_path: Path, ids: list[str], texts: list[str], *, title: str | None
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """The golden-file test's transcript (``tests/test_golden.transcript``) on ``store`` under
    ``scope_path``: per tool, one digest per call of what an agent reads and, when ``title`` names the
    golden scope, one for the whole golden file text. Also the receipts' shapes."""
    from tests.test_golden import TOOLS, transcript

    from edgewise import Edgewise, Home, grant_for_store

    with store_copy(store) as copy, tempfile.TemporaryDirectory(prefix="ew-freeze-calls-") as tmp:
        home = Home(Path(tmp) / "home")
        grant = grant_for_store(home, copy, agent="golden", scope_path=scope_path, ttl_seconds=600)
        with Edgewise.open(copy, grant=grant, home=home) as ew:
            calls = transcript(ew, ids, texts)
        shapes = receipt_shapes(home.root)
    out: dict[str, dict[str, Any]] = {}
    for tool in TOOLS:
        record: dict[str, Any] = {"calls": [sha256(c) for c in calls[tool]]}
        if title is not None:
            record["file"] = sha256(
                f"# What an agent reads from {tool} under {title}, on the demo world.\n\n"
                + "\n".join(calls[tool])
            )
        out[tool] = record
    return out, shapes


def golden_call_digests(store: Path, ids: list[str], texts: list[str]) -> dict[str, Any]:
    """Every call the golden-file test makes on the demo world, per scope and tool."""
    calls: dict[str, Any] = {}
    receipts: dict[str, Any] = {}
    for name in demo_scope_names():
        found, receipts[name] = call_digests(store, demo_scope_path(store, name), ids, texts, title=name)
        calls |= {f"{name}/{tool}": record for tool, record in found.items()}
    return {"calls": calls, "receipts": receipts}


def v2_call_digests(store: Path, questions: list[str]) -> dict[str, Any]:
    """The same transcript on world v2, with the DEV questions as its questions, under the crew region and
    the open scope: find, walk, path, answer and why on the bench's own world."""
    from edgewise import Store

    with Store.open(store, read_only=True) as st:
        ids = [
            str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id ORDER BY id")
        ]
    calls: dict[str, Any] = {}
    receipts: dict[str, Any] = {}
    for name, scope_path in sorted(v2_scopes().items()):
        found, receipts[name] = call_digests(store, scope_path, ids, questions, title=None)
        calls |= {f"{name}/{tool}": record for tool, record in found.items()}
    return {"calls": calls, "receipts": receipts}


def golden_file_digests(root: Path = ROOT) -> dict[str, str]:
    """SHA-256 of every file under tests/golden at freeze time, except the files this script writes."""
    golden = root / "tests" / "golden"
    own = {BRIEFS_FILE.name, FREEZE_FILE.name}
    return {
        p.relative_to(golden).as_posix(): sha256(p.read_bytes())
        for p in sorted(golden.rglob("*"))
        if p.is_file() and p.relative_to(golden).as_posix() not in own
    }


# Putting it together ------------------------------------------------------------------------------------


def v2_scopes(root: Path = ROOT) -> dict[str, Path]:
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE, OPEN_SCOPE

    return {"crew": root / CREW_SCOPE, "open": root / OPEN_SCOPE}


def world_briefs(store: Path, questions: list[str]) -> dict[str, Any]:
    with store_copy(store) as copy:
        crew = crew_brief_digests(copy, questions)
    with store_copy(store) as copy:
        opened = open_brief_digests(copy, questions)
    return {"graph_digest": graph_digests(store)["store"], "crew": crew, "open": opened}


def freeze_briefs(real_store: Path | None, log: Callable[[str], None]) -> dict[str, Any]:
    qsha, questions = dev_questions()
    worlds: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="ew-freeze-v2-") as tmp:
        t = time.perf_counter()
        store = build_v2(Path(tmp) / "demo-v2.rl")
        worlds["hashed"] = world_briefs(store, questions)
        log(f"hashed world: {len(questions)} questions, {time.perf_counter() - t:.1f} s")
    if real_store is not None:
        t = time.perf_counter()
        worlds["real"] = world_briefs(real_store, questions)
        log(f"real store: {len(questions)} questions, {time.perf_counter() - t:.1f} s")
    return {
        "format": BRIEFS_FORMAT,
        "frozen_at": FROZEN_AT,
        "briefs_at": BRIEFS_AT,
        "what": "SHA-256 of arm P's full attached text per DEV question index (crew), and of the same "
        "attached form under the open scope; world v2 seed 7",
        "questions": {"path": DEV_QUESTIONS.as_posix(), "sha256": qsha, "count": len(questions)},
        "worlds": worlds,
    }


def freeze_rest(log: Callable[[str], None]) -> dict[str, Any]:
    out: dict[str, Any] = {"format": FREEZE_FORMAT, "frozen_at": FROZEN_AT, "briefs_at": BRIEFS_AT}
    with tempfile.TemporaryDirectory(prefix="ew-freeze-rest-") as tmp:
        t = time.perf_counter()
        store = build_v2(Path(tmp) / "demo-v2.rl")
        out["v2"] = {
            "graph_digest": graph_digests(store),
            "regions": region_digests(store, v2_scopes()),
            "notes": notes_digest(store),
            "exports": export_digests(store, v2_scopes()),
            "tools": v2_call_digests(store, dev_questions()[1]),
        }
        log(f"v2 store, regions, notes, exports: {time.perf_counter() - t:.1f} s")
        t = time.perf_counter()
        (Path(tmp) / "demo").mkdir()
        demo, ids, texts = build_demo(Path(tmp) / "demo" / "demo.rl")
        scopes = {name: demo_scope_path(demo, name) for name in demo_scope_names()}
        out["demo"] = {
            "regions": region_digests(demo, scopes),
            "exports": export_digests(demo, scopes),
            "golden": golden_call_digests(demo, ids, texts),
            "briefs": demo_brief_digests(demo, texts),
            "questions": len(texts),
        }
        log(f"demo world goldens, briefs, exports: {time.perf_counter() - t:.1f} s")
    out["tool_surface"] = tool_surface_digests()
    out["golden_files"] = golden_file_digests()
    return out


def _diff(name: str, want: Any, got: Any, path: str = "") -> list[str]:
    """Where two frozen records differ, as key paths (never values beyond digests and counts)."""
    if isinstance(want, dict) and isinstance(got, dict):
        out = []
        for k in sorted(set(want) | set(got), key=str):
            if k not in got:
                out.append(f"{name}: {path}/{k} missing now")
            elif k not in want:
                out.append(f"{name}: {path}/{k} new")
            else:
                out += _diff(name, want[k], got[k], f"{path}/{k}")
        return out
    return [] if want == got else [f"{name}: {path} differs"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--real-store", type=Path, help="the counted bench's store (data/demo-v2.rl), for real briefs"
    )
    ap.add_argument("--check", action="store_true", help="compare with the committed files; write nothing")
    args = ap.parse_args(argv)

    def log(msg: str) -> None:
        print(msg, file=sys.stderr)

    real = args.real_store.resolve() if args.real_store else None
    briefs = freeze_briefs(real, log)
    rest = freeze_rest(log)
    if args.check:
        problems = []
        problems += _diff(BRIEFS_FILE.name, json.loads(BRIEFS_FILE.read_text()), briefs)
        problems += _diff(FREEZE_FILE.name, json.loads(FREEZE_FILE.read_text()), rest)
        for p in problems:
            print(p)
        print("identical" if not problems else f"{len(problems)} difference(s)")
        return 1 if problems else 0
    BRIEFS_FILE.write_text(json.dumps(briefs, indent=1, sort_keys=True) + "\n")
    FREEZE_FILE.write_text(json.dumps(rest, indent=1, sort_keys=True) + "\n")
    n = sum(len(w["crew"]) + len(w["open"]) for w in briefs["worlds"].values())
    print(f"wrote {BRIEFS_FILE.relative_to(ROOT)} ({n} brief digests) and {FREEZE_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
