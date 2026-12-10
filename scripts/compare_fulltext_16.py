"""Relate 1.6.0's full-text SEARCH against Edgewise's postings and Relate 1.5.0's SEARCH.

Three measurements, each run in a subprocess of the right Python (one environment per Relate version):

1. Ranks. ``find`` runs on world v2 for each of the 30 DEV questions under the crew and the open scope,
   and every keyword arm it sends the region index is recorded (label, property, terms, limit). Each arm is
   then answered three ways, row by row (id, order, score as an exact float, or the error class and
   message): (a) Edgewise's postings (``RegionIndex.keyword``, the production path, under Relate 1.5.0, the
   version ``pyproject.toml`` pins), (b) Relate 1.6.0's FULLTEXT SEARCH on the region index, (c) Relate
   1.5.0's the same way. (b) and (c) use the index ``tests/test_find_scale.py`` calls the reference: the
   region index before postings (commit f386032), whose text the test file carries and this script reads
   from it, checked against the test's digest. The postings are also run under 1.6.0, as a fourth column.
2. Analyzer edge cases. The same documents and queries in Relate 1.5.0 and 1.6.0: ``toLower`` on every
   code point to U+323AF; the characters ``test_find_scale.py`` sweeps (every 61st assigned character to
   plane 2, every 61st of plane 3, of the unassigned and of the private-use characters, and its context
   characters), each between the words of every context the test uses, as documents; each character as a
   query word, alone and between two Latin letters; the test's text pieces as documents and queries;
   phrases (a quoted word the analyzer cuts into several tokens) over seeded documents, each 1.6.0 row
   checked against a written-down phrase reading (``_phrase_model``); and the limits and odd terms
   ``RegionIndex.keyword`` hands to Relate's parser.
3. Time. Keyword searches on a region index, three engines (Relate 1.5.0 FULLTEXT, Relate 1.6.0
   FULLTEXT, Edgewise's postings), the same terms and limit, on world v2's crew region (the DEV arms) and
   on a synthetic region built from the text pieces of ``test_find_scale.py``. Each round runs every engine
   in a fresh process, in an order that rotates per round; the build, the first search on each index and
   the repeated searches are timed apart.

Question text never reaches the output: questions are named by their index in the DEV file, and terms by
a digest.

    python scripts/compare_fulltext_16.py --out bench/results/relate-1.6-fulltext-2026-12-09
"""

from __future__ import annotations

# ruff: noqa: S102, S108, S311, S603 - the pinned reference text, the given store paths, a seeded region,
# this script and the given Pythons
import argparse
import ast
import contextlib
import hashlib
import json
import math
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PY15 = "/home/mani/work/edgewise/.venv/bin/python"
PY16 = "/home/mani/work/lanes/DATA-venv16/bin/python"
STORE15 = "/home/mani/work/lanes/DATA/data/demo-v2.rl"
STORE16 = "/tmp/data-d4/demo-v2-16.rl"
SCOPES = ("crew", "open")
TEST_FILE = ROOT / "tests" / "test_find_scale.py"
SWEEP_STEP = 61  # test_find_scale.py's default step
CHUNK = 1500  # characters to a region, as the test's sweeps
PROBE_K = 100_000_000
ABSENT = "zzzqqq"


# ------------------------------------------------------------------------------------------ shared helpers


def _test_constants() -> dict[str, Any]:
    """Literal constants of ``tests/test_find_scale.py`` (read, not imported: importing it needs pytest's
    fixtures and the embedding model)."""
    tree = ast.parse(TEST_FILE.read_text(encoding="utf-8"))
    out: dict[str, Any] = {}
    wanted = {
        "_REFERENCE_TEXT",
        "REFERENCE_SHA256",
        "PIECES",
        "SEPARATORS",
        "CONTEXT_CHARS",
        "CONTEXTS",
        "SIDE_WORDS",
    }
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id in wanted and node.value is not None:
                    value = node.value
                    if isinstance(value, ast.Subscript):  # r'''...'''[1:]
                        out[target.id] = ast.literal_eval(value.value)[1:]
                    else:
                        out[target.id] = ast.literal_eval(value)
    missing = wanted - set(out)
    if missing:
        raise RuntimeError(f"not found in {TEST_FILE.name}: {sorted(missing)}")
    if hashlib.sha256(out["_REFERENCE_TEXT"].encode()).hexdigest() != out["REFERENCE_SHA256"]:
        raise RuntimeError("the reference index text does not match the test's digest")
    return out


def _old_region_index() -> Any:
    """``OldRegionIndex`` exactly as ``test_find_scale.py`` builds it from its pinned text."""
    import relate

    from edgewise.query import QueryError
    from edgewise.region_index import Mask
    from edgewise.schema import IDENT
    from edgewise.scope import CompiledScope
    from edgewise.store import BATCH, fulltext_index_ddl, vector_index_ddl

    names: dict[str, Any] = {
        "Any": Any,
        "Callable": None,
        "Iterable": None,
        "Mapping": Mapping,
        "relate": relate,
        "QueryError": QueryError,
        "IDENT": IDENT,
        "CompiledScope": CompiledScope,
        "BATCH": BATCH,
        "fulltext_index_ddl": fulltext_index_ddl,
        "vector_index_ddl": vector_index_ddl,
        "HYBRID_SEARCH": None,  # named by the pinned text; every reference here has preview=False
        "Mask": Mask,
        "Rows": Any,
    }
    text = _test_constants()["_REFERENCE_TEXT"]
    exec(compile("from __future__ import annotations\n" + text, "reference_region_index", "exec"), names)
    return names["RegionIndex"]


def _outcome(call: Callable[[], Any]) -> Any:
    """Rows as [id, score hex] pairs, or {"error": class, "message": text}, so outcomes compare exactly."""
    import relate

    try:
        return [[str(r["id"]), float(r["score"]).hex()] for r in call()]
    except (relate.ProgrammingError, relate.DataError) as exc:
        return {"error": type(exc).__name__, "message": str(exc)}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _copy_store(src: str, folder: Path) -> Path:
    dst = folder / Path(src).name
    if Path(src).is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copyfile(src, dst)  # a fresh file: never a hard link to the original
    return dst


def _search(label: str, prop: str) -> str:
    """``query.fulltext_search``'s statement for one arm (the same text; the scope check aside)."""
    from edgewise.schema import fulltext_index

    return (
        f"MATCH (n:{label}) SEARCH n IN (FULLTEXT INDEX {fulltext_index(label, prop)} FOR $q LIMIT $k) "
        "SCORE AS score RETURN n._id AS id, score"
    )


def _create(db: Any, label: str, members: Sequence[tuple[str, dict[str, Any]]]) -> None:
    from edgewise.store import BATCH

    for start in range(0, len(members), BATCH):
        chunk = members[start : start + BATCH]
        db.execute(
            f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
            {
                "rows": [
                    {"id": i, "props": {k: v for k, v in props.items() if v is not None}}
                    for i, props in chunk
                ]
            },
        )


# ------------------------------------------------------------------------------------------- 1. the ranks


def ranks_worker(args: argparse.Namespace) -> None:
    """Record every keyword arm ``find`` sends on the 30 DEV questions, under both scopes, and answer each
    by the postings (a fresh production ``RegionIndex``) and by the reference index, in this Relate."""
    os.environ["EDGEWISE_INDEX_DIR"] = "off"  # every arm built here, none mapped from a saved file
    import relate

    from edgewise import Edgewise, Home, grant_for_store, region_index
    from edgewise.bench.v2 import load_questions
    from edgewise.region_index import RegionIndex

    old_index = _old_region_index()
    _, questions = load_questions(ROOT / "bench" / "v2" / "questions-dev.toml")
    if len(questions) != 30:
        raise RuntimeError("expected 30 DEV questions")
    work = Path(args.work)
    store = _copy_store(args.store, work)
    home = Home(work / "home")

    calls: list[tuple[Any, str, str, list[str], int, int]] = []
    current = {"q": -1}
    original = RegionIndex.keyword

    def recording(self: Any, label: str, prop: str, terms: Sequence[str], k: int) -> Any:
        calls.append((self, label, prop, list(terms), k, current["q"]))
        return original(self, label, prop, terms, k)

    RegionIndex.keyword = recording  # type: ignore[method-assign]
    out: dict[str, Any] = {"relate": relate.__version__, "scopes": {}}
    region_rows: dict[str, Any] = {}
    try:
        for name in SCOPES:
            calls.clear()
            grant = grant_for_store(
                home,
                store,
                agent=f"fulltext16-{name}",
                scope_path=ROOT / "bench" / "v2" / f"scope-{name}.toml",
                ttl_seconds=3600,
            )
            with Edgewise.open(store, grant=grant, home=home) as ew:
                for qi, q in enumerate(questions):
                    current["q"] = qi
                    for fusion in ("auto", "python"):
                        ew.fusion = fusion
                        ew.find(q.question, session=ew.start(client="fulltext16"))
                # every arm once, in the order first sent
                arms: dict[tuple[Any, ...], dict[str, Any]] = {}
                indexes: dict[int, Any] = {}
                for idx, label, prop, terms, k, qi in calls:
                    view = idx._lineage.view if idx._lineage is not None else "plain"
                    key = (view, label, prop, tuple(terms), k)
                    indexes[id(idx)] = idx
                    arm = arms.setdefault(
                        key,
                        {
                            "index": id(idx),
                            "view": view,
                            "label": label,
                            "prop": prop,
                            "terms": terms,
                            "k": k,
                        },
                    )
                    arm.setdefault("questions", set()).add(qi)
                    if arm["index"] != id(idx):
                        raise RuntimeError("one arm searched on two index objects of one view")
                mine: dict[int, tuple[Any, Any]] = {}
                for key_id, idx in indexes.items():
                    fresh = RegionIndex(
                        idx._scope,
                        idx._rows,
                        analyzer=idx._analyzer,
                        dimensions=idx._dimensions,
                        text="postings",
                        mask=idx._mask,
                    )
                    ref = old_index(
                        idx._scope,
                        idx._rows,
                        analyzer=idx._analyzer,
                        dimensions=idx._dimensions,
                        preview=False,
                        mask=idx._mask,
                    )
                    mine[key_id] = (fresh, ref)
                rows_out = []
                for arm in arms.values():
                    fresh, ref = mine[arm["index"]]
                    label, prop, terms, k = arm["label"], arm["prop"], arm["terms"], arm["k"]
                    cypher = _search(label, prop)
                    params = {"q": " ".join(f'"{t}"' for t in terms), "k": k}
                    t0 = time.perf_counter()
                    postings = _outcome(lambda: original(fresh, label, prop, terms, k))  # noqa: B023
                    t1 = time.perf_counter()
                    reference = _outcome(lambda: ref.run([label], cypher, params))  # noqa: B023
                    t2 = time.perf_counter()
                    rows_out.append(
                        {
                            "view": arm["view"],
                            "label": label,
                            "prop": prop,
                            "k": k,
                            "terms": len(terms),
                            "terms_sha256": _digest(terms),
                            "questions": sorted(arm["questions"]),
                            "postings": postings,
                            "fulltext": reference,
                            "ms": [(t1 - t0) * 1000, (t2 - t1) * 1000],
                        }
                    )
                fallbacks = []
                for fresh, ref in mine.values():
                    fallbacks.extend(fresh.fallbacks)
                    fallbacks.extend(fresh.drain_fallbacks())
                    fresh.close()
                    ref.close()
                used = {
                    "own_text": sorted({bool(i._own_text) for i in indexes.values()}),
                    "text": sorted({i.text for i in indexes.values()}),
                }
                # the region's rows (searched properties only): their digest, so the two versions' stores
                # are seen to give the same rows, and the crew's for the timing workers
                scope_rows: dict[str, Any] = {}
                plain = [i for i in indexes.values() if i._mask is None]
                if plain:
                    idx = plain[0]
                    for label in sorted({a["label"] for a in arms.values()}):
                        props = idx._scope.search_props(label)
                        members = idx._members(label)
                        scope_rows[label] = [[i, {p: row.get(p) for p in props}] for i, row in members]
                if name == "crew":
                    region_rows = scope_rows
                arms_for_time = [
                    {"label": a["label"], "prop": a["prop"], "terms": a["terms"], "k": a["k"]}
                    for a in arms.values()
                    if a["view"] == "plain"
                ]
            out["scopes"][name] = {
                "region_sha256": _digest(scope_rows),
                "region_members": {label: len(v) for label, v in scope_rows.items()},
                "arms": rows_out,
                "calls": len(calls),
                "fallbacks": fallbacks,
                "find_index": used,
                "_time_arms": arms_for_time if name == "crew" else None,
            }
    finally:
        RegionIndex.keyword = original  # type: ignore[method-assign]
    if args.rows:
        Path(args.rows).write_text(
            json.dumps(
                {"rows": region_rows, "arms": out["scopes"]["crew"]["_time_arms"]}, ensure_ascii=False
            ),
            encoding="utf-8",
        )
    for name in SCOPES:
        out["scopes"][name].pop("_time_arms")
    out["chars"] = {
        "classes": len(region_index._CHARS._cls),
        "uncertain": sorted(f"U+{ord(c):04X}" for c in region_index._CHARS._uncertain),
    }
    Path(args.result).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _rows_of(outcome: Any) -> int:
    return len(outcome) if isinstance(outcome, list) else 0


def _diff(a: Any, b: Any) -> dict[str, Any]:
    """What differs between two outcomes, without terms: errors, then the first differing row."""
    if isinstance(a, dict) or isinstance(b, dict):
        return {
            "kind": "error",
            "left": a if isinstance(a, dict) else f"{len(a)} rows",
            "right": b if isinstance(b, dict) else f"{len(b)} rows",
        }
    for i, (x, y) in enumerate(zip(a, b, strict=False)):
        if x != y:
            return {"kind": "row", "at": i, "left": x, "right": y, "rows": [len(a), len(b)]}
    return {"kind": "length", "rows": [len(a), len(b)]}


def compare_ranks(r15: dict[str, Any], r16: dict[str, Any]) -> dict[str, Any]:
    """The four columns per arm: (a) postings under 1.5.0, (b) FULLTEXT 1.6.0, (c) FULLTEXT 1.5.0 and
    (d) postings under 1.6.0, matched by arm (view, label, property, terms digest, limit)."""
    pairs = {"a_b": ("a", "b"), "a_c": ("a", "c"), "b_c": ("b", "c"), "d_b": ("d", "b"), "a_d": ("a", "d")}
    out: dict[str, Any] = {"by_scope": {}, "differences": []}
    total: Counter[str] = Counter()
    for name in SCOPES:
        s15, s16 = r15["scopes"][name], r16["scopes"][name]

        def keyed(scope: dict[str, Any]) -> dict[tuple[Any, ...], dict[str, Any]]:
            return {(a["view"], a["label"], a["prop"], a["terms_sha256"], a["k"]): a for a in scope["arms"]}

        k15, k16 = keyed(s15), keyed(s16)
        if set(k15) != set(k16):
            raise RuntimeError(f"{name}: find sent different arms under the two versions")
        counts: Counter[str] = Counter()
        for key, a15 in k15.items():
            a16 = k16[key]
            cols = {"a": a15["postings"], "b": a16["fulltext"], "c": a15["fulltext"], "d": a16["postings"]}
            counts["searches"] += 1
            counts["errors_a"] += isinstance(cols["a"], dict)
            for col, outcome in cols.items():
                counts[f"rows_{col}"] += _rows_of(outcome)
            for pair, (x, y) in pairs.items():
                same = _same(cols[x], cols[y])
                counts[f"identical_{pair}"] += same
                if isinstance(cols[x], list) and isinstance(cols[y], list):
                    counts[f"row_pairs_{pair}"] += max(len(cols[x]), len(cols[y]))
                    counts[f"rows_identical_{pair}"] += sum(
                        1 for u, v in zip(cols[x], cols[y], strict=False) if u == v
                    )
                if not same:
                    out["differences"].append(
                        {
                            "scope": name,
                            "pair": pair,
                            "view": key[0],
                            "label": key[1],
                            "prop": key[2],
                            "k": key[4],
                            "questions": a15["questions"],
                            **_diff(cols[x], cols[y]),
                        }
                    )
        out["by_scope"][name] = dict(counts)
        out["by_scope"][name]["find_index"] = {"1.5.0": s15["find_index"], "1.6.0": s16["find_index"]}
        out["by_scope"][name]["fallbacks"] = {"1.5.0": s15["fallbacks"], "1.6.0": s16["fallbacks"]}
        out["by_scope"][name]["questions"] = len({q for a in s15["arms"] for q in a["questions"]})
        total.update({k: v for k, v in counts.items() if isinstance(v, int)})
    out["total"] = dict(total)
    out["chars_probe"] = {"1.5.0": r15["chars"], "1.6.0": r16["chars"]}
    out["regions"] = {
        name: {
            "members": r15["scopes"][name]["region_members"],
            "rows_sha256": {
                v: r["scopes"][name]["region_sha256"] for v, r in (("1.5.0", r15), ("1.6.0", r16))
            },
        }
        for name in SCOPES
    }
    return out


# ---------------------------------------------------------------------------------- 2. the analyzer edges


def _sweep_chars(c: dict[str, Any]) -> list[str]:
    """The characters test_find_scale.py sweeps at its default step, its context characters, and the
    characters of its text pieces."""
    assigned = [
        chr(i) for i in range(0xA0, 0x30000) if unicodedata.category(chr(i)) not in ("Cs", "Cn", "Co")
    ]
    plane3 = [
        chr(i) for i in range(0x30000, 0x323B0) if unicodedata.category(chr(i)) not in ("Cs", "Cn", "Co")
    ]
    unassigned = [chr(i) for i in range(0xA0, 0x323B0) if unicodedata.category(chr(i)) == "Cn"]
    private = [chr(i) for i in range(0xE000, 0xF900)]
    pieces = {ch for p in c["PIECES"] for ch in p}
    singles = {ch for ch in c["CONTEXT_CHARS"] if len(ch) == 1}
    chosen = (
        set(assigned[::SWEEP_STEP])
        | set(plane3[::SWEEP_STEP])
        | set(unassigned[::SWEEP_STEP])
        | set(private[::SWEEP_STEP])
        | singles
        | pieces
    )
    return sorted(ch for ch in chosen if ch.strip())


def _lengths(db: Any) -> dict[str, int]:
    """Every document's length in tokens, read from BM25 scores of the word ``common`` (each document holds
    it once), calibrated on a document ``common`` (1 token) and checked on ``common zq qz`` (3)."""
    rows = {str(r["i"]): float(r["s"]) for r in _query(db, '"common"', PROBE_K)}
    n = len(rows)
    idf = math.log(1 + 0.5 / (n + 0.5))
    k1, b = 1.2, 0.75
    r1 = ((idf / rows["k1"] - 1) / k1 - (1 - b)) / b
    avg = 1 / r1

    def length(score: float) -> int:
        return round((((idf / score - 1) / k1 - (1 - b)) / b) * avg)

    out = {i: length(s) for i, s in rows.items()}
    if out["k3"] != 3:
        raise RuntimeError("the length probe did not calibrate")
    return out


def _index_of(docs: Sequence[tuple[str, Any]], *, calibrate: bool = True) -> Any:
    """An in-memory Relate holding ``docs`` (id, value) in order as ``(:P {i, t})`` under one ``english``
    full-text index, with the two length-calibration documents last when ``calibrate``."""
    import relate

    db = relate.connect(":memory:")
    rows = [list(d) for d in docs]
    if calibrate:
        rows += [["k1", "common"], ["k3", "common zq qz"]]
    for start in range(0, len(rows), 5000):
        db.execute(
            "UNWIND $rows AS r CREATE (n:P) SET n.i = r[0], n.t = r[1]", {"rows": rows[start : start + 5000]}
        )
    db.execute(
        "CREATE FULLTEXT INDEX t FOR (n:P) ON EACH [n.t] "
        "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}"
    )
    return db


def _query(db: Any, q: str, k: Any) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in db.execute(
            "MATCH (n:P) SEARCH n IN (FULLTEXT INDEX t FOR $q LIMIT $k) SCORE AS s RETURN n.i AS i, s",
            {"q": q, "k": k},
        ).fetchall()
    ]


def _rows_or_error(db: Any, q: str, k: Any = PROBE_K) -> Any:
    """Rows as [id, score hex], or {"error": class, "message": text}."""
    import relate

    try:
        return [[str(r["i"]), float(r["s"]).hex()] for r in _query(db, q, k)]
    except (relate.ProgrammingError, relate.DataError) as exc:
        return {"error": type(exc).__name__, "message": str(exc)}


def _raw_query(terms: Sequence[str]) -> str:
    """The query ``query.keyword_query`` builds, without its phrase gate: Relate's own reading is measured."""
    return " ".join(f'"{t}"' for t in terms)


def _hits(db: Any, word: str) -> Any:
    """The ids a quoted word finds, sorted, or the error."""
    got = _rows_or_error(db, f'"{word}"')
    return sorted(i for i, _ in got) if isinstance(got, list) else got


def _brief(outcome: Any, own: str) -> Any:
    """A query outcome in short: the error, or how many documents it found, whether ``own`` is among them,
    and a digest of the ids."""
    if isinstance(outcome, dict):
        return outcome
    return {"hits": len(outcome), "own": own in outcome, "sha256": _digest(outcome)[:16]}


# Phrases. Relate 1.6.0 reads a quoted word that the analyzer cuts into several tokens as a phrase; these
# documents and queries pin how it matches and scores one. Plain ASCII words, so the tokens are known.
PHRASE_WORDS = ("ab", "cd", "ef", "xy", "the", "a")  # two stopwords among them
PHRASE_SEPARATORS = (" ", " ", " ", "-", ", ", ".")


def _phrase_probe(seed: int) -> tuple[list[tuple[str, Any]], list[list[str]]]:
    """Documents (texts and lists of texts) and queries (lists of quoted words, each word one or several
    tokens joined by ``-``) over ``PHRASE_WORDS``, from a seeded generator."""
    rng = random.Random(seed)

    def text() -> str:
        words = rng.choices(PHRASE_WORDS, k=rng.randint(0, 8))
        return "".join(w + rng.choice(PHRASE_SEPARATORS) for w in words).strip(" -,.")

    docs: list[tuple[str, Any]] = []
    for i in range(300):
        value: Any = [text() for _ in range(rng.randint(1, 3))] if i % 5 == 0 else text()
        docs.append((f"d{i:03d}", value))
    plain = [w for w in PHRASE_WORDS if w not in ("the", "a")]
    queries: list[list[str]] = [[w] for w in plain]
    for x in PHRASE_WORDS:
        for y in PHRASE_WORDS:
            queries.append([f"{x}-{y}"])
    for _ in range(60):
        n = rng.randint(3, 4)
        queries.append(["-".join(rng.choices(PHRASE_WORDS, k=n))])
    for _ in range(40):
        queries.append([f"{rng.choice(plain)}-{rng.choice(PHRASE_WORDS)}", rng.choice(plain)])
    queries.append(["ab cd"])  # a space inside the quotes: the same phrase as ab-cd
    return docs, queries


# Terms and limits ``RegionIndex.keyword`` accepts from a caller, which Relate's parser may refuse.
ODD_TERMS = (
    [""],
    ['a"b'],
    ["a\\b"],
    ["ab*"],
    ["*"],
    ["ab:cd"],
    ["("],
    ["ab~"],
    ["ab^2"],
    ["-"],
    ["ab", ""],
    ["AND"],
    ["ab OR cd"],
)
ODD_LIMITS = (0, -1, 2**31 - 1, 2**31, 2**63, 1.5, "3", None)


def edges_worker(args: argparse.Namespace) -> None:
    """The same documents and queries in this Relate: lowercasing, documents cut, query words read,
    phrases, and the parser's refusals."""
    import relate

    from edgewise import query

    c = _test_constants()
    out: dict[str, Any] = {"relate": relate.__version__}
    db = relate.connect(":memory:")
    try:
        cps = [i for i in range(0x323B0) if not 0xD800 <= i <= 0xDFFF]
        lowered: dict[str, str] = {}
        for start in range(0, len(cps), 20000):
            chunk = [chr(i) for i in cps[start : start + 20000]]
            rows = db.execute(
                "UNWIND range(0, size($t) - 1) AS i RETURN i, toLower($t[i]) AS l ORDER BY i", {"t": chunk}
            ).fetchall()
            for r in rows:
                lowered[f"{ord(chunk[int(r['i'])]):X}"] = str(r["l"])
        out["lower"] = lowered
    finally:
        db.close()

    # every swept character between the words of every context, as documents
    chars = _sweep_chars(c)
    pairs = [*c["CONTEXTS"], *((w, "ab") for w in c["SIDE_WORDS"] if w.strip()), ("", "ab"), ("ab", "")]
    words = sorted({w for pair in pairs for w in pair if re.fullmatch(r"\w+", w)})
    docs_out: dict[str, Any] = {}
    queries_out: dict[str, Any] = {}
    for start in range(0, len(chars), CHUNK):
        chunk = chars[start : start + CHUNK]
        docs: list[tuple[str, Any]] = []
        for ch in chunk:
            for j, (x, y) in enumerate(pairs):
                docs.append((f"{ord(ch):X}.{j}", f"common {x}{ch}{y}"))
            docs.append((f"{ord(ch):X}.d", f"common ab{ch}{ch}cd"))
        db = _index_of(docs)
        try:
            docs_out[f"lengths.{start}"] = _lengths(db)
            for w in words:
                docs_out[f"hits.{start}.{w}"] = _hits(db, w)
        finally:
            db.close()
        # each character as a query word, alone and between two Latin letters, against documents of the
        # same two forms
        db = _index_of(
            [(f"{ord(ch):X}.a", f"common {ch}") for ch in chunk]
            + [(f"{ord(ch):X}.b", f"common ab{ch}cd") for ch in chunk]
        )
        try:
            for ch in chunk:
                cp = f"{ord(ch):X}"
                queries_out[cp] = [
                    _brief(_hits(db, ch), f"{cp}.a"),
                    _brief(_hits(db, f"ab{ch}cd"), f"{cp}.b"),
                ]
        finally:
            db.close()
    out["chars"] = [f"{ord(ch):X}" for ch in chars]
    out["pairs"] = len(pairs)
    out["docs"] = docs_out
    out["queries"] = queries_out

    # the test's text pieces, each a document and each of its words a query
    pieces = c["PIECES"]
    db = _index_of([(f"p{i}", f"common {p}") for i, p in enumerate(pieces)])
    try:
        piece_words = sorted(
            {w for p in pieces for w in query.keyword_terms(p)} | {p for p in pieces if p.isalnum()}
        )
        out["pieces"] = {
            "lengths": _lengths(db),
            "words": {w: _rows_or_error(db, f'"{w}"') for w in piece_words},
        }
    finally:
        db.close()

    # phrases
    pdocs, pqueries = _phrase_probe(args.seed)
    db = _index_of(pdocs, calibrate=False)
    try:
        out["phrases"] = {
            "docs": pdocs,
            "queries": pqueries,
            "rows": [_rows_or_error(db, _raw_query(q)) for q in pqueries],
        }
    finally:
        db.close()

    # the parser's refusals: odd terms at a good limit, odd limits on a good term
    db = _index_of([("o1", "ab cd"), ("o2", "ab")], calibrate=False)
    try:
        out["parser"] = {
            "terms": [_rows_or_error(db, _raw_query(t), 10) for t in ODD_TERMS],
            "limits": [_rows_or_error(db, '"ab"', k) for k in ODD_LIMITS],
        }
    finally:
        db.close()
    Path(args.result).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def _name(cp: str) -> str:
    ch = chr(int(cp, 16))
    return f"U+{cp.zfill(4)} {unicodedata.name(ch, '(no name)')} [{unicodedata.category(ch)}]"


def _phrase_model(docs: Sequence[tuple[str, Any]], terms: Sequence[str]) -> list[list[str]]:
    """What a phrase reading predicts for ``terms`` over ``docs`` (ASCII words only). Each quoted word is
    cut at every character that is not a letter or digit and lowercased; a stopword is dropped but keeps
    its place. A word of one token is a term: its count in the value is its frequency. A word of several
    is a phrase: it is found where its tokens stand at their places, counted from its first token that is
    not a stopword, within one text of the value (a list's texts do not join), and its frequency is the
    number of places. A found word adds ``(sum of its tokens' idf, left to right) * f / (f + norm)``, with
    ``norm = 1.2 * (0.25 + 0.75 * dl / avg)`` and each ``idf`` from the documents that hold the token
    anywhere; a document's score is that sum over the query's words, in order, from 0.0. Rows best first,
    ties by creation order."""
    stop = {"a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "if", "in", "into", "is", "it",
            "no", "not", "of", "on", "or", "such", "that", "the", "their", "then", "there", "these", "they",
            "this", "to", "was", "will", "with"}  # fmt: skip

    def cut(text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", text.lower())

    items = [[cut(t) for t in (v if isinstance(v, list) else [v])] for _, v in docs]
    lengths = [sum(1 for it in d for t in it if t not in stop) for d in items]
    held = [{t for it in d for t in it if t not in stop} for d in items]
    n_docs = sum(1 for n in lengths if n)
    avg = sum(lengths) / n_docs
    scores = [0.0] * len(docs)
    found = [False] * len(docs)
    for word in terms:
        toks = cut(word)
        want = [(o, t) for o, t in enumerate(toks) if t not in stop]
        if not want:
            continue
        want = [(o - want[0][0], t) for o, t in want]  # places from the first token kept
        idf = {}
        for _, t in want:
            n = sum(1 for h in held if t in h)
            idf[t] = math.log(1 + (n_docs - n + 0.5) / (n + 0.5))
        for d, its in enumerate(items):
            if len(want) == 1:
                f = sum(it.count(want[0][1]) for it in its)
            else:
                f = sum(
                    1
                    for it in its
                    for p in range(len(it))
                    if all(p + o < len(it) and it[p + o] == t for o, t in want)
                )
            if f == 0:
                continue
            found[d] = True
            norm = 1.2 * (1 - 0.75 + 0.75 * lengths[d] / avg)
            weight = 0.0
            for _, t in want:
                weight += idf[t]
            scores[d] += weight * f / (f + norm)
    order = sorted((d for d in range(len(docs)) if found[d]), key=lambda d: (-scores[d], d))
    return [[docs[d][0], scores[d].hex()] for d in order]


def compare_edges(e15: dict[str, Any], e16: dict[str, Any]) -> dict[str, Any]:
    """Every difference between the two versions' outcomes, and the phrase reading checked on 1.6.0."""
    out: dict[str, Any] = {}
    lower = [cp for cp in e15["lower"] if e15["lower"][cp] != e16["lower"][cp]]
    out["lower"] = {
        "code_points": len(e15["lower"]),
        "different": len(lower),
        "examples": [
            {
                "char": _name(cp),
                "1.5.0": [f"U+{ord(x):04X}" for x in e15["lower"][cp]],
                "1.6.0": [f"U+{ord(x):04X}" for x in e16["lower"][cp]],
            }
            for cp in lower[:40]
        ],
    }
    if e15["chars"] != e16["chars"]:
        raise RuntimeError("the two versions swept different characters")
    out["chars_swept"] = len(e15["chars"])
    out["contexts_per_char"] = e15["pairs"] + 1

    # documents: a length that differs, or a context word found in other documents
    by_char: dict[str, set[str]] = defaultdict(set)
    docs_compared = 0
    words_compared = 0
    for key, v15 in e15["docs"].items():
        v16 = e16["docs"][key]
        if key.startswith("lengths."):
            for doc, n15 in v15.items():
                if doc in ("k1", "k3"):
                    continue
                docs_compared += 1
                if v16.get(doc) != n15:
                    by_char[doc.split(".")[0]].add(
                        f"length {n15} -> {v16.get(doc)}, context {doc.split('.')[1]}"
                    )
            continue
        words_compared += 1
        word = key.split(".", 2)[2]
        if isinstance(v15, dict) or isinstance(v16, dict):
            if v15 != v16:
                by_char[f"word {word}"].add("the query word's outcome differs")
            continue
        for doc in set(v15) ^ set(v16):
            side = "1.5.0 only" if doc in v15 else "1.6.0 only"
            by_char[doc.split(".")[0]].add(f"word {word} found in {side}, context {doc.split('.')[1]}")
    out["documents"] = {
        "documents_compared": docs_compared,
        "word_searches_compared": words_compared,
        "different": len(by_char),
        "by_char": {
            (k if k.startswith("word ") else _name(k)): sorted(v)[:12] for k, v in sorted(by_char.items())
        },
    }

    # each character as a query word
    kinds: Counter[str] = Counter()
    examples: dict[str, list[str]] = defaultdict(list)
    for cp, pair15 in e15["queries"].items():
        pair16 = e16["queries"][cp]
        for form, a, b in zip(("alone", "between ab and cd"), pair15, pair16, strict=True):
            if a == b:
                kinds[f"{form}: same"] += 1
                continue
            if isinstance(a, dict) and "error" in a and isinstance(b, dict) and "error" not in b:
                own = "finds its own document" if b["own"] else "finds nothing of its own"
                kind = f"{form}: 1.5.0 {a['error']}, 1.6.0 answers ({own})"
            elif isinstance(a, dict) and "error" in a and isinstance(b, dict) and "error" in b:
                kind = f"{form}: both refuse, other message"
            else:
                kind = f"{form}: other"
            kinds[kind] += 1
            if len(examples[kind]) < 8:
                examples[kind].append(_name(cp))
    out["queries"] = {
        "chars": len(e15["queries"]),
        "outcomes": dict(sorted(kinds.items())),
        "examples": dict(examples),
        "messages_1.5.0": sorted(
            {
                re.sub(r"'.*'", "'<term>'", a["message"])
                for p in e15["queries"].values()
                for a in p
                if "error" in a
            }
        ),
    }

    # the test's text pieces
    p15, p16 = e15["pieces"], e16["pieces"]
    lengths = {
        d: [p15["lengths"][d], p16["lengths"].get(d)]
        for d in p15["lengths"]
        if p15["lengths"][d] != p16["lengths"].get(d)
    }
    pieces_words: list[dict[str, Any]] = []
    for w in sorted(p15["words"]):
        a, b = p15["words"][w], p16["words"].get(w)
        if a != b:
            pieces_words.append(
                {
                    "word": " ".join(f"U+{ord(x):04X}" for x in w),
                    "1.5.0": a,
                    "1.6.0": b,
                }
            )
    out["pieces"] = {
        "documents": len(p15["lengths"]) - 2,
        "words": len(p15["words"]),
        "lengths_different": lengths,
        "words_different": pieces_words,
    }

    # phrases: 1.5.0 against 1.6.0, and 1.6.0 against the phrase reading
    ph15, ph16 = e15["phrases"], e16["phrases"]
    docs = [tuple(d) for d in ph16["docs"]]
    counts: Counter[str] = Counter()
    misses: list[dict[str, Any]] = []
    for q, a, b in zip(ph16["queries"], ph15["rows"], ph16["rows"], strict=True):
        several = any(len([t for t in re.findall(r"[a-z0-9]+", w) if t not in ("the", "a")]) > 1 for w in q)
        counts["queries"] += 1
        counts["phrase queries" if several else "term queries"] += 1
        counts[("phrase" if several else "term") + (": same in both" if a == b else ": differ")] += 1
        if isinstance(a, dict):
            counts[f"1.5.0 {a['error']}"] += 1
        if isinstance(b, dict):
            counts[f"1.6.0 {b['error']}"] += 1
            continue
        model = _phrase_model(docs, q)
        counts["1.6.0 rows"] += len(b)
        if model == b:
            counts["1.6.0 matches the phrase reading"] += 1
            counts["1.6.0 rows matching the phrase reading"] += len(b)
        elif len(misses) < 10:
            misses.append({"query": q, "1.6.0": b[:5], "reading": model[:5]})
    out["phrases"] = {
        "documents": len(docs),
        "counts": dict(counts),
        "misses": misses,
        "example_1.5.0_error": next((r["message"] for r in ph15["rows"] if isinstance(r, dict)), None),
    }

    # the parser
    parser: list[dict[str, Any]] = []
    for kind, inputs in (("terms", ODD_TERMS), ("limits", ODD_LIMITS)):
        for given, a, b in zip(inputs, e15["parser"][kind], e16["parser"][kind], strict=True):
            parser.append({"input": f"{kind} {given!r}", "same": a == b, "1.5.0": a, "1.6.0": b})
    out["parser"] = parser
    return out


# ------------------------------------------------------------------------------------------------ 3. time


def synthetic_rows(n: int, seed: int) -> list[list[Any]]:
    """``n`` members of one label, each title a text drawn as test_find_scale.py's ``texts`` strategy
    draws one (up to 12 pieces, each followed by one of its separators), from a seeded generator."""
    c = _test_constants()
    rng = random.Random(seed)
    pieces, seps = c["PIECES"], c["SEPARATORS"]
    rows = []
    for i in range(n):
        words = rng.choices(pieces, k=rng.randint(0, 12))
        s = rng.choices(seps, k=12)
        rows.append([f"Doc:{i:06d}", {"title": "".join(w + x for w, x in zip(words, s, strict=False))}])
    return rows


SYNTHETIC_QUERIES = (
    ["connect"],  # one common word
    ["run", "export", "queue"],  # three common words
    [ABSENT],  # a word no member holds
    ["café", ABSENT],  # one common and one absent
    ["generous", "csv", "worker", "national", "sky"],  # five words
)


def _region(args: argparse.Namespace) -> tuple[dict[str, list[list[Any]]], list[dict[str, Any]]]:
    if args.region == "crew":
        data = json.loads(Path(args.rows).read_text(encoding="utf-8"))
        return data["rows"], data["arms"]
    rows = synthetic_rows(args.members, args.seed)
    arms = [{"label": "Doc", "prop": "title", "terms": t, "k": args.k} for t in SYNTHETIC_QUERIES]
    return {"Doc": rows}, arms


def time_worker(args: argparse.Namespace) -> None:
    """One engine on one region in this process: build, the first search on each index, then every arm
    ``--repeat`` times. Wall-clock milliseconds from ``time.perf_counter``."""
    import relate

    from edgewise.region_index import Postings, _plain, query_stems
    from edgewise.store import fulltext_index_ddl

    rows, arms = _region(args)
    order = sorted({(a["label"], a["prop"]) for a in arms})
    out: dict[str, Any] = {"relate": relate.__version__, "engine": args.engine, "region": args.region}
    out["members"] = {label: len(v) for label, v in rows.items()}
    first: list[float] = []
    repeat: list[float] = []
    digests: list[str] = []
    if args.engine == "fulltext":
        db = relate.connect(":memory:")
        try:
            t0 = time.perf_counter()
            for label in sorted(rows):
                _create(db, label, [(i, p) for i, p in rows[label]])
            t1 = time.perf_counter()
            for label, prop in order:
                db.execute(fulltext_index_ddl(label, prop, "english"))
            t2 = time.perf_counter()
            out["load_ms"], out["index_ms"] = (t1 - t0) * 1000, (t2 - t1) * 1000

            def run(arm: dict[str, Any]) -> list[Any]:
                params = {"q": " ".join(f'"{t}"' for t in arm["terms"]), "k": arm["k"]}
                try:
                    return [
                        [r["id"], float(r["score"]).hex()]
                        for r in db.execute(_search(arm["label"], arm["prop"]), params).fetchall()
                    ]
                except relate.ProgrammingError as exc:
                    return [type(exc).__name__]

            for label, prop in order:
                arm = next(a for a in arms if (a["label"], a["prop"]) == (label, prop))
                t = time.perf_counter()
                run(arm)
                first.append((time.perf_counter() - t) * 1000)
            for _ in range(args.repeat):
                for arm in arms:
                    t = time.perf_counter()
                    got = run(arm)
                    repeat.append((time.perf_counter() - t) * 1000)
                    digests.append(_digest(got))
        finally:
            db.close()
    else:
        built: dict[tuple[str, str], Any] = {}
        t0 = time.perf_counter()
        for label, prop in order:
            members = rows[label]
            arm = Postings.attempt([i for i, _ in members], [p.get(prop) for _, p in members])
            if not isinstance(arm, Postings):
                raise RuntimeError(f"{label}.{prop}: the postings fell back ({arm})")
            built[(label, prop)] = arm
        out["load_ms"], out["index_ms"] = 0.0, (time.perf_counter() - t0) * 1000

        def run(arm: dict[str, Any]) -> list[Any]:
            terms, k = arm["terms"], arm["k"]
            if not _plain(terms, k):
                raise RuntimeError("an arm that is not plain")
            try:
                stems = query_stems(terms)
            except relate.ProgrammingError as exc:
                return [type(exc).__name__]
            if stems is None:
                raise RuntimeError("a query the postings cannot read")
            return [[r["id"], r["score"].hex()] for r in built[(arm["label"], arm["prop"])].search(stems, k)]

        for label, prop in order:
            arm = next(a for a in arms if (a["label"], a["prop"]) == (label, prop))
            t = time.perf_counter()
            run(arm)
            first.append((time.perf_counter() - t) * 1000)
        for _ in range(args.repeat):
            for arm in arms:
                t = time.perf_counter()
                got = run(arm)
                repeat.append((time.perf_counter() - t) * 1000)
                digests.append(_digest(got))
    out["first_ms"] = first
    out["repeat_ms"] = repeat
    out["answers_sha256"] = _digest(digests[: len(arms)])
    out["indexes"] = len(order)
    out["arms"] = len(arms)
    Path(args.result).write_text(json.dumps(out), encoding="utf-8")


def _p95(values: Sequence[float]) -> float:
    """The nearest-rank 95th percentile."""
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _stats(values: Sequence[float]) -> dict[str, Any]:
    return {"median": statistics.median(values), "p95": _p95(values), "n": len(values)}


def summarize_time(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Per region and engine, over every round: the build (``load``: the nodes created, ``index``: the
    full-text indexes or the postings built), the first search on each index, the repeated searches,
    and, for the synthetic region, the repeated searches of each query apart. Medians and nearest-rank
    95th percentiles, in milliseconds."""
    out: dict[str, Any] = {}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        groups[(r["region"], r["label"])].append(r)
    for (region, label), rs in sorted(groups.items()):
        first = [x for r in rs for x in r["first_ms"]]
        repeat = [x for r in rs for x in r["repeat_ms"]]
        entry: dict[str, Any] = {
            "rounds": len(rs),
            "members": rs[0]["members"],
            "indexes": rs[0]["indexes"],
            "arms": rs[0]["arms"],
            "load_ms": _stats([r["load_ms"] for r in rs]),
            "index_ms": _stats([r["index_ms"] for r in rs]),
            "build_ms": _stats([r["load_ms"] + r["index_ms"] for r in rs]),
            "build_and_first_ms": _stats([r["load_ms"] + r["index_ms"] + sum(r["first_ms"]) for r in rs]),
            "first_ms": _stats(first),
            "repeat_ms": _stats(repeat),
            "answers_sha256": sorted({r["answers_sha256"] for r in rs}),
        }
        if region == "synthetic":
            n = rs[0]["arms"]
            entry["repeat_by_query_ms"] = [
                _stats([x for r in rs for j, x in enumerate(r["repeat_ms"]) if j % n == i]) for i in range(n)
            ]
        out[f"{region}/{label}"] = entry
    return out


# ---------------------------------------------------------------------------------------- orchestration


ENGINES = (
    ("fulltext-1.5.0", PY15, "fulltext"),
    ("fulltext-1.6.0", PY16, "fulltext"),
    ("postings", PY15, "postings"),
)


def _child(python: str, *argv: str) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    subprocess.run([python, str(Path(__file__).resolve()), *argv], cwd=ROOT, env=env, check=True)


def _machine() -> dict[str, Any]:
    def sh(*cmd: str) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()
        except OSError:
            return ""

    cpu = ""
    with contextlib.suppress(OSError):
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    mem = ""
    with contextlib.suppress(OSError):
        mem = Path("/proc/meminfo").read_text().splitlines()[0].split(":", 1)[1].strip()
    return {
        "cpu": cpu,
        "cpus": os.cpu_count(),
        "memory": mem,
        "os": platform.platform(),
        "python": platform.python_version(),
        "load_average_at_start": os.getloadavg(),
        "shared": "yes: other jobs ran on the machine during the runs",
        "relate": {"1.5.0": PY15, "1.6.0": PY16},
        "commit": sh("git", "-C", str(ROOT), "rev-parse", "HEAD"),
    }


@contextlib.contextmanager
def _workdir() -> Iterator[Path]:
    folder = Path(tempfile.mkdtemp(prefix="fulltext16-"))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main_run(args: argparse.Namespace) -> None:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    # a run of some parts keeps the other parts of an earlier results.json; each part records its own
    # machine state, parameters and times
    path = out_dir / "results.json"
    results: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    params = {k: v for k, v in vars(args).items() if k not in ("func", "cmd")}
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    machine = _machine()
    with _workdir() as work:
        rows_file = work / "crew-rows.json"
        if "ranks" in args.parts:
            got = {}
            for version, python, store in (
                ("1.5.0", args.py15, args.store15),
                ("1.6.0", args.py16, args.store16),
            ):
                w = work / f"ranks-{version}"
                w.mkdir()
                res = work / f"ranks-{version}.json"
                extra = ["--rows", str(rows_file)] if version == "1.5.0" else []
                print(f"ranks under Relate {version}", flush=True)
                _child(
                    python, "ranks-worker", "--store", store, "--work", str(w), "--result", str(res), *extra
                )
                got[version] = json.loads(res.read_text(encoding="utf-8"))
            results["ranks"] = compare_ranks(got["1.5.0"], got["1.6.0"])
        if "edges" in args.parts:
            got = {}
            for version, python in (("1.5.0", args.py15), ("1.6.0", args.py16)):
                res = work / f"edges-{version}.json"
                print(f"edge cases under Relate {version}", flush=True)
                _child(python, "edges-worker", "--result", str(res), "--seed", str(args.seed))
                got[version] = json.loads(res.read_text(encoding="utf-8"))
            results["edges"] = compare_edges(got["1.5.0"], got["1.6.0"])
        if "time" in args.parts:
            if not rows_file.exists():
                w = work / "ranks-rows"
                w.mkdir()
                _child(
                    args.py15,
                    "ranks-worker",
                    "--store",
                    args.store15,
                    "--work",
                    str(w),
                    "--result",
                    str(work / "r.json"),
                    "--rows",
                    str(rows_file),
                )
            runs = []
            engines = [(n, args.py15 if p == PY15 else args.py16, e) for n, p, e in ENGINES]
            for rnd in range(args.rounds):
                for region in ("crew", "synthetic"):
                    shift = rnd % len(engines)
                    for name, python, engine in engines[shift:] + engines[:shift]:
                        res = work / f"time-{rnd}-{region}-{name}.json"
                        print(f"time round {rnd + 1}/{args.rounds} {region} {name}", flush=True)
                        _child(
                            python,
                            "time-worker",
                            "--engine",
                            engine,
                            "--region",
                            region,
                            "--rows",
                            str(rows_file),
                            "--members",
                            str(args.members),
                            "--seed",
                            str(args.seed),
                            "--k",
                            str(args.k),
                            "--repeat",
                            str(args.repeat if region == "crew" else args.repeat_synthetic),
                            "--result",
                            str(res),
                        )
                        r = json.loads(res.read_text(encoding="utf-8"))
                        r.update({"round": rnd, "label": name})
                        runs.append(r)
            results["time"] = {"runs": runs, "summary": summarize_time(runs)}
    finished = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for part in args.parts:
        results[part]["run"] = {
            "started": started,
            "finished": finished,
            "parameters": params,
            "machine": machine,
        }
    results = {k: results[k] for k in ("ranks", "edges", "time") if k in results}
    path.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "machine.json").write_text(json.dumps(machine, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out_dir / 'results.json'}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd")
    w = sub.add_parser("ranks-worker")
    w.add_argument("--store", required=True)
    w.add_argument("--work", required=True)
    w.add_argument("--result", required=True)
    w.add_argument("--rows")
    w.set_defaults(func=ranks_worker)
    e = sub.add_parser("edges-worker")
    e.add_argument("--result", required=True)
    e.add_argument("--seed", type=int, required=True)
    e.set_defaults(func=edges_worker)
    t = sub.add_parser("time-worker")
    t.add_argument("--engine", choices=("fulltext", "postings"), required=True)
    t.add_argument("--region", choices=("crew", "synthetic"), required=True)
    t.add_argument("--rows", required=True)
    t.add_argument("--members", type=int, required=True)
    t.add_argument("--seed", type=int, required=True)
    t.add_argument("--k", type=int, required=True)
    t.add_argument("--repeat", type=int, required=True)
    t.add_argument("--result", required=True)
    t.set_defaults(func=time_worker)

    parser.add_argument("--out", help="the folder results.json and machine.json are written to")
    parser.add_argument(
        "--parts", nargs="+", default=["ranks", "edges", "time"], choices=("ranks", "edges", "time")
    )
    parser.add_argument("--py15", default=PY15, help="a Python with Relate 1.5.0")
    parser.add_argument("--py16", default=PY16, help="a Python with Relate 1.6.0")
    parser.add_argument(
        "--store15", default=STORE15, help="world v2 built under 1.5.0 (copied, never opened)"
    )
    parser.add_argument(
        "--store16", default=STORE16, help="world v2 built under 1.6.0 (copied, never opened)"
    )
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--repeat", type=int, default=3, help="repeats of every crew DEV arm per round")
    parser.add_argument(
        "--repeat-synthetic", type=int, default=5, help="repeats of each synthetic query per round"
    )
    parser.add_argument("--members", type=int, default=100_000, help="members of the synthetic region")
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--k", type=int, default=100, help="the limit of the synthetic queries")
    args = parser.parse_args()
    if args.cmd:
        args.func(args)
    elif args.out:
        main_run(args)
    else:
        parser.error("--out is required")


if __name__ == "__main__":
    main()
