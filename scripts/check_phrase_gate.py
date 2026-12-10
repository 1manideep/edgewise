"""Check Edgewise's phrase gate under Relate 1.6.0 against Relate 1.5.0 itself.

Relate 1.5.0 refused a quoted word its analyzer reads as several tokens (``relate.ProgrammingError``,
"a literal term the analyzer reads as several is a phrase, which is not supported"). Relate 1.6.0 searches
such a word as a phrase. ``phrase_gate``, called by ``query.keyword_query``, keeps 1.5.0's refusal. This
script sends the same full-text queries two ways and compares every outcome, rows or error, class and
message included:

* Relate 1.5.0, raw: each term quoted, joined by spaces, searched on a small full-text index. It runs in a
  subprocess of the 1.5.0 Python and imports nothing of Edgewise.
* Relate 1.6.0 behind the gate: ``query.keyword_query`` (with ``region_index`` imported, so the english
  model is registered, as in production), then the same search on the same index.

The queries, per analyzer (``english``, the default, and ``standard``, where the gate always asks Relate):

* ``pieces``: each text piece of ``tests/test_find_scale.py``, alone and as its query words, and each
  query word alone;
* ``contexts``: the test's context characters and context words, alone;
* ``sweep``: the characters the test sweeps (``scripts/compare_fulltext_16.py``: every 61st assigned
  character to plane 2, every 61st of plane 3, of the unassigned and of the private-use characters, and
  the test's own characters), each alone and between two Latin letters (``ab?cd``);
* ``odd``: the odd term lists of ``compare_fulltext_16.py``, and more of the same kind;
* ``phrases``: the seeded phrase queries of ``compare_fulltext_16.py``;
* ``dev``: the query words of each of world v2's 30 DEV questions (``bench/v2/questions-dev.toml``), the
  whole list and each word alone.

``limits`` checks the order of errors: each limit of ``compare_fulltext_16.py``'s odd limits with a good
word, a word of several tokens and an empty word, through ``RegionIndex.keyword`` (``text="relate"``)
against the raw statement under 1.5.0. Relate refuses a bad limit before it reads a word, and so must the
index.

Question text never reaches the output: a DEV query is named by its question's index and a digest.

    PYTHONPATH=src ~/bin/heavy <Relate 1.6.0 python> scripts/check_phrase_gate.py \\
        --out bench/results/relate-1.6-phrase-gate-2026-12-10
"""

from __future__ import annotations

# ruff: noqa: S603 - the given Pythons, running this very script
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PY15 = "/home/mani/work/edgewise/.venv/bin/python"
ANALYZERS = ("english", "standard")
LIMIT = 10
SEED = 20261209  # compare_fulltext_16.py's seed, so the phrase queries are its own
# Words of the phrase probe and the parser cases, and a few more texts, as the index's documents.
DOCS = ("ab cd", "ab", "ab:cd", "ab^2", "cd ab", "a b", "the cat", "export runs", "中文", "アb", "istanbul")
MORE_ODD: tuple[list[str], ...] = (
    ["a b"],
    ["the cat"],
    ["it's"],
    ["don't"],
    ["1.5"],
    ["ab.cd"],
    ["U.S.A"],
    ["ab", "中文"],
    ["中文", "ab:cd"],
    ["ab:cd", "中文"],
    ["ab", "", "中文"],
    ["中文", ""],
    ["中文", 'a"'],
    ['"'],
    ["ab\\"],
    ["ab\\:cd"],
    ["a\\b c"],
    ["!", "?"],
    ["ab!cd"],
    ["ab*cd"],
    ["ab+cd"],
    ["ab-cd"],
    ["ab?cd"],
    ["ab~cd"],
    ["ab\\cd"],
    ["ab\tcd"],
    ["ab\ncd"],
    ["\u00a0ab"],
    ["ab\u200dcd"],
    ["x\u0301y"],
    ["e\u0301"],
    ["\u0307"],
    ["the"],
    ["the", "a"],
    ["AND"],
    ["OR"],
    ["NOT"],
    ["ab AND cd"],
    ["ab", "OR", "cd"],
)
LIMIT_WORDS: tuple[list[str], ...] = (["ab"], ["ab:cd"], ["中文"], [""], ["中文", ""])


def _compare16() -> Any:
    """``scripts/compare_fulltext_16.py`` as a module, for its sweep, odd inputs and phrase queries."""
    spec = importlib.util.spec_from_file_location(
        "compare_fulltext_16", ROOT / "scripts" / "compare_fulltext_16.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


# ---------------------------------------------------------------------------------------- the queries


def build_cases() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every query, as {group, name, terms}, each term list once per group, and what was read to make them."""
    from edgewise import query
    from edgewise.bench.v2 import load_questions

    c16 = _compare16()
    c = c16._test_constants()
    groups: dict[str, list[tuple[str, list[str]]]] = {
        g: [] for g in ("pieces", "contexts", "sweep", "odd", "phrases", "dev")
    }
    for i, piece in enumerate(c["PIECES"]):
        if piece.strip():
            groups["pieces"].append((f"piece {i}", [piece]))
        words = query.keyword_terms(piece)
        if words:
            groups["pieces"].append((f"piece {i} words", words))
        groups["pieces"] += [(f"piece {i} word {j}", [w]) for j, w in enumerate(words)]
    for i, ch in enumerate(c["CONTEXT_CHARS"]):
        if ch.strip():
            groups["contexts"].append((f"context char {i}", [ch]))
    context_words = sorted({w for pair in c["CONTEXTS"] for w in pair} | set(c["SIDE_WORDS"]))
    groups["contexts"] += [(f"context word {i}", [w]) for i, w in enumerate(context_words) if w.strip()]
    chars = c16._sweep_chars(c)
    for ch in chars:
        groups["sweep"].append((f"U+{ord(ch):04X} alone", [ch]))
        groups["sweep"].append((f"U+{ord(ch):04X} between", [f"ab{ch}cd"]))
    odd = [*c16.ODD_TERMS, *MORE_ODD]
    groups["odd"] = [(f"odd {i}", list(t)) for i, t in enumerate(odd)]
    _, phrase_queries = c16._phrase_probe(SEED)
    groups["phrases"] = [(f"phrase {i}", list(q)) for i, q in enumerate(phrase_queries)]
    _, questions = load_questions(ROOT / "bench" / "v2" / "questions-dev.toml")
    dev_words = 0
    for i, q in enumerate(questions):
        words = query.keyword_terms(q.question)
        dev_words += len(words)
        if words:
            groups["dev"].append((f"dev {i} words {_digest(words)[:12]}", words))
        groups["dev"] += [(f"dev {i} word {j} {_digest(w)[:12]}", [w]) for j, w in enumerate(words)]
    cases: list[dict[str, Any]] = []
    for group, items in groups.items():
        seen: set[tuple[str, ...]] = set()
        for name, terms in items:
            if tuple(terms) not in seen:
                seen.add(tuple(terms))
                cases.append({"group": group, "name": name, "terms": terms})
    read = {
        "pieces": len(c["PIECES"]),
        "context_chars": len(c["CONTEXT_CHARS"]),
        "context_words": len([w for w in context_words if w.strip()]),
        "swept_characters": len(chars),
        "odd_term_lists": len(odd),
        "phrase_queries": len(phrase_queries),
        "dev_questions": len(questions),
        "dev_query_words": dev_words,
    }
    return cases, read


# ------------------------------------------------------------------------------------- both versions


def _db(analyzer: str, docs: Sequence[str]) -> Any:
    import relate

    db = relate.connect(":memory:")
    db.execute(
        "UNWIND range(0, size($t) - 1) AS i CREATE (n:P {i: 'd' + toString(i), t: $t[i]})", {"t": list(docs)}
    )
    db.execute(
        "CREATE FULLTEXT INDEX t FOR (n:P) ON EACH [n.t] "
        f"OPTIONS {{indexConfig: {{`fulltext.analyzer`: '{analyzer}'}}}}"
    )
    return db


def _run(db: Any, q: str, k: Any) -> Any:
    """Rows as [id, score hex], or {"error": class, "message": text}."""
    import relate

    try:
        rows = db.execute(
            "MATCH (n:P) SEARCH n IN (FULLTEXT INDEX t FOR $q LIMIT $k) SCORE AS s RETURN n.i AS i, s",
            {"q": q, "k": k},
        ).fetchall()
    except (relate.ProgrammingError, relate.DataError, relate.OperationalError) as exc:
        return {"error": type(exc).__name__, "message": str(exc)}
    return [[str(r["i"]), float(r["s"]).hex()] for r in rows]


def _raw(terms: Sequence[str]) -> str:
    return " ".join(f'"{t}"' for t in terms)


def _docs(cases: Sequence[dict[str, Any]]) -> list[str]:
    """The index's documents: the fixed texts, then each single-word query of the pieces and contexts
    groups, so their words find something. Relate 1.5.0 reads every document again on each query, so the
    sweep's words stay out: there the outcome that matters is the refusal."""
    out = list(DOCS)
    for case in cases:
        if case["group"] in ("pieces", "contexts") and len(case["terms"]) == 1:
            out.append(case["terms"][0])
    return out


def worker15(args: argparse.Namespace) -> None:
    """Relate 1.5.0, raw: no Edgewise code."""
    import relate

    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    out: dict[str, Any] = {"relate": relate.__version__, "cases": {}, "limits": {}}
    for analyzer in job["analyzers"]:
        db = _db(analyzer, job["docs"])
        try:
            out["cases"][analyzer] = [_run(db, _raw(terms), job["limit"]) for terms in job["terms"]]
            out["limits"][analyzer] = [
                [_run(db, _raw(terms), k) for terms in job["limit_words"]] for k in job["limits"]
            ]
        finally:
            db.close()
    Path(args.result).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def _gated16(cases: Sequence[dict[str, Any]], docs: Sequence[str]) -> dict[str, Any]:
    """Relate 1.6.0 behind the gate: ``query.keyword_query``, then the search."""
    import relate

    from edgewise import phrase_gate, query, region_index

    out: dict[str, Any] = {"relate": relate.__version__, "cases": {}, "model_checks": {}}
    # The english model vouches only for characters already learned, as after a postings build; learn
    # every character of the queries first, so the model decides wherever it can and the probe elsewhere.
    region_index._CHARS.certify({c for case in cases for t in case["terms"] for c in t.lower()})
    for analyzer in ANALYZERS:
        db = _db(analyzer, docs)
        rows = []
        try:
            for case in cases:
                try:
                    q = query.keyword_query(case["terms"], analyzer)
                except relate.ProgrammingError as exc:
                    rows.append({"error": type(exc).__name__, "message": str(exc)})
                    continue
                rows.append(_run(db, q, LIMIT))
        finally:
            db.close()
        out["cases"][analyzer] = rows
    # Where the english model vouched for a quoted word, the probe must give the same count.
    words = sorted({w for case in cases for w in (phrase_gate.literals(_raw(case["terms"])) or [])})
    vouched = [w for w in words if region_index._literal_tokens(w) is not None]
    disagree = [w for w in vouched if region_index._literal_tokens(w) != phrase_gate._probe("english", w)]
    out["model_checks"] = {
        "quoted_words": len(words),
        "model_vouched": len(vouched),
        "probe_disagreements": len(disagree),
    }
    return out


def _limits16(docs: Sequence[str], limits: Sequence[Any]) -> dict[str, Any]:
    """The odd limits through ``RegionIndex.keyword`` on Relate's own text, which must fail as the raw
    statement does, limit errors first."""
    import relate

    from edgewise import Schema, compile_scope
    from edgewise.region_index import RegionIndex
    from edgewise.scope import Scope

    schema = Schema.load(ROOT / "edgewise.schema.toml")
    scope = compile_scope(Scope.load(ROOT / "scopes" / "open.toml"), schema)
    members = [{"id": f"Ticket:{i:05d}", "props": {"title": t}} for i, t in enumerate(docs)]
    out: dict[str, Any] = {}
    for analyzer in ANALYZERS:
        index = RegionIndex(
            scope,
            lambda label: members if label == "Ticket" else [],
            analyzer=analyzer,
            dimensions=8,  # no vector is read: keyword arms only
            text="relate",
        )
        try:
            grid = []
            for k in limits:
                row = []
                for terms in LIMIT_WORDS:
                    try:
                        got: Any = [
                            [str(r["id"]), float(r["score"]).hex()]
                            for r in index.keyword("Ticket", "title", list(terms), k)
                        ]
                    except (relate.ProgrammingError, relate.DataError, relate.OperationalError) as exc:
                        got = {"error": type(exc).__name__, "message": str(exc)}
                    row.append(got)
                grid.append(row)
            out[analyzer] = grid
        finally:
            index.close()
    return out


def _errors_only(grid: Any) -> Any:
    """Limit outcomes compared by error alone: the index holds the documents under other ids."""
    return [[o if isinstance(o, dict) else "rows" for o in row] for row in grid]


# ------------------------------------------------------------------------------------------- the report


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
        "shared": "yes: other jobs ran on the machine during the run",
        "relate": {"1.5.0": PY15, "1.6.0": sys.executable},
        "commit": sh("git", "-C", str(ROOT), "rev-parse", "HEAD"),
        "tree_clean": sh("git", "-C", str(ROOT), "status", "--porcelain", "--", "src", "scripts") == "",
    }


def _outcome_kind(o: Any) -> str:
    return "refused" if isinstance(o, dict) else "accepted"


def compare(cases: Sequence[dict[str, Any]], r15: dict[str, Any], r16: dict[str, Any]) -> dict[str, Any]:
    from edgewise import phrase_gate

    out: dict[str, Any] = {"by_analyzer": {}, "differences": []}
    for analyzer in ANALYZERS:
        groups: dict[str, Counter[str]] = {}
        for case, a, b in zip(cases, r15["cases"][analyzer], r16["cases"][analyzer], strict=True):
            g = groups.setdefault(case["group"], Counter())
            g["queries"] += 1
            g[f"1.5.0 {_outcome_kind(a)}"] += 1
            g[f"gated 1.6.0 {_outcome_kind(b)}"] += 1
            is_phrase = isinstance(a, dict) and "reads as several" in a["message"]
            g["1.5.0 refused as a phrase"] += is_phrase
            g["gate refused as a phrase"] += isinstance(b, dict) and b["message"].endswith(
                phrase_gate.PHRASE.split("{}")[1]
            )
            if a == b:
                g["identical"] += 1
                if isinstance(a, list):
                    g["rows identical"] += len(a)
            else:
                g["different"] += 1
                out["differences"].append(
                    {
                        "analyzer": analyzer,
                        "group": case["group"],
                        "name": case["name"],
                        "1.5.0": a,
                        "1.6.0": b,
                    }
                )
        out["by_analyzer"][analyzer] = {g: dict(sorted(c.items())) for g, c in groups.items()}
    return out


def run(args: argparse.Namespace) -> None:
    import relate

    started = time.time()
    machine = _machine()
    cases, read = build_cases()
    docs = _docs(cases)
    limits = list(_compare16().ODD_LIMITS)
    with tempfile.TemporaryDirectory(prefix="phrase-gate-") as tmp:
        job, res = Path(tmp) / "job.json", Path(tmp) / "result.json"
        job.write_text(
            json.dumps(
                {
                    "analyzers": ANALYZERS,
                    "docs": docs,
                    "terms": [c["terms"] for c in cases],
                    "limit": LIMIT,
                    "limits": limits,
                    "limit_words": LIMIT_WORDS,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        t15 = time.time()
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        subprocess.run(
            [
                args.python15,
                "-I",
                str(Path(__file__).resolve()),
                "worker15",
                "--job",
                str(job),
                "--result",
                str(res),
            ],
            check=True,
            env=env,
        )
        r15 = json.loads(res.read_text(encoding="utf-8"))
        t15 = time.time() - t15
    t16 = time.time()
    r16 = _gated16(cases, docs)
    t16 = time.time() - t16
    lim16 = _limits16(docs, limits)
    result = compare(cases, r15, r16)
    limit_diffs = [
        {"analyzer": a, "limit": repr(limits[i]), "terms": LIMIT_WORDS[j], "1.5.0": x, "1.6.0": y}
        for a in ANALYZERS
        for i, (row15, row16) in enumerate(
            zip(_errors_only(r15["limits"][a]), _errors_only(lim16[a]), strict=True)
        )
        for j, (x, y) in enumerate(zip(row15, row16, strict=True))
        if x != y
    ]
    totals: Counter[str] = Counter()
    for groups in result["by_analyzer"].values():
        for counts in groups.values():
            totals.update(counts)
    report = {
        "relate": {"reference": r15["relate"], "gated": r16["relate"], "this_process": relate.__version__},
        "analyzers": list(ANALYZERS),
        "limit": LIMIT,
        "documents": len(docs),
        "read": read,
        "queries_per_analyzer": len(cases),
        "totals": dict(sorted(totals.items())),
        "by_analyzer": result["by_analyzer"],
        "differences": len(result["differences"]),
        "difference_list": result["differences"][:50],
        "limits": {
            "limits": [repr(k) for k in limits],
            "term_lists": [list(t) for t in LIMIT_WORDS],
            "checked": len(limits) * len(LIMIT_WORDS) * len(ANALYZERS),
            "differences": len(limit_diffs),
            "difference_list": limit_diffs,
            "outcomes_1.6.0": lim16,
        },
        "model_checks": r16["model_checks"],
        "seconds": {
            "1.5.0_subprocess": round(t15, 1),
            "gated_1.6.0": round(t16, 1),
            "all": round(time.time() - started, 1),
        },
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "machine.json").write_text(json.dumps(machine, indent=1) + "\n", encoding="utf-8")
    print(
        f"{len(cases)} queries per analyzer, {len(ANALYZERS)} analyzers: "
        f"{report['differences']} differences; "
        f"limits: {len(limit_diffs)} differences; model against probe: "
        f"{r16['model_checks']['probe_disagreements']} disagreements; wrote {out_dir / 'results.json'}"
    )
    if report["differences"] or limit_diffs or r16["model_checks"]["probe_disagreements"]:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd")
    w = sub.add_parser("worker15")
    w.add_argument("--job", required=True)
    w.add_argument("--result", required=True)
    w.set_defaults(func=worker15)
    parser.add_argument(
        "--out", default=str(ROOT / "bench" / "results" / "relate-1.6-phrase-gate-2026-12-10")
    )
    parser.add_argument("--python15", default=PY15)
    parser.set_defaults(func=run)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
