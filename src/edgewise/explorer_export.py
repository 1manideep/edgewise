"""Exports for the browser explorer (``explorer/``, docs/specs/browser-explorer.md).

Relate's WebAssembly build cannot open a ``.rl`` file, so the explorer loads a bundle instead: the
schema, the scopes that compile against it, and every node and edge of the store, without vectors (the
page has no embedding model). The explorer loads the bundle into an in-memory Relate with the same
statements ``Store.create`` uses.

``parity`` runs the Python engine over the same store and records what the TypeScript port must
reproduce: each scope's region, scope errors, keyword terms, and full walk transcripts with their
receipts. ``explorer/tests/parity.test.ts`` runs it and diffs.

    python -m edgewise.explorer_export bundle --out explorer/public/demo.bundle.json
    python -m edgewise.explorer_export parity --out /tmp/parity.json

Other worlds load in the same page by URL (``?world=relate``, ``?world=v2``). Their bundles carry no
questions, since the demo's written walks are about the demo store only:

    python -m edgewise.explorer_export bundle --store data/relate-repo.rl --scopes scopes/relate \
        --no-questions --out explorer/public/relate.bundle.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import region
from .embed import EmbedderUnavailable
from .grants import Home, grant_for_store
from .query import jsonable, keyword_terms
from .render import _clean as clean_text
from .render import render
from .results import EdgeView
from .schema import META_LABEL, Schema
from .scope import Limits, Scope, ScopeError, compile_scope
from .store import Store
from .ui_api import Graph
from .visible import escape_id
from .walker import Edgewise, EdgewiseError, cut_note, named_types, rrf

FORMAT = "edgewise-explorer/1"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STORE = ROOT / "data" / "demo.rl"
DEFAULT_SCOPES = ROOT / "scopes"
PARITY_AGENT = "explorer"

# Texts for the keyword_terms parity check: plain words, operators, an unspaced script, a long word.
TERM_CASES = (
    "CSV export times out on large workspaces",
    'title:"export" AND (csv OR tsv)* \\ -minus +plus',
    "Who decided QRY-7? ask @orla_ about D-07 / design/ORB.md",
    "東京の会議 カタカナ ひらがな mixed漢字words",
    "".join(chr(ord(c) + 0xFEE0) for c in "Fullwidth") + " \uff21\uff22\uff23 and ligature \ufb01le",
    "x" * 80 + " short",
    " ".join(f"w{i}" for i in range(40)),
    "___ _under_score_ __",
)
# Goals for named_types, over every link type of both demo worlds: verb forms, nouns, quoted titles,
# words that only look like a type, and text outside ASCII.
LINK_TYPES = (
    "IN_PROJECT",
    "ASSIGNED_TO",
    "REPORTED_BY",
    "BLOCKS",
    "RELATES_TO",
    "DUPLICATES",
    "DECIDED_IN",
    "DECIDED_BY",
    "REFERENCES",
    "FIXES",
    "SUPERSEDES",
    "CITES",
    "AUTHORED_BY",
    "REVIEWED_BY",
    "MEMBER_OF",
)
GOAL_CASES = (
    "Which tickets block QRY-49?",
    "What is QRY-49 blocked by, and who are the blockers?",
    "Who is assigned to TLY-7 and who reported it?",
    "the decision on QRY-12 and who decided it",
    "commits that fixed LNT-3; the fixer",
    'the ticket titled "Blocks the refunds export" and its project',
    "\u201cDuplicate of TLY-2\u201d is a title, not a duplicate",
    "the doc that cites the outage review, and its citations",
    "which decision supersedes D-07, written by whom, reviewed by whom",
    "members of the payments team",
    "is it in the bus? need a cent, an ice",
    "東京 blocks ÉCLAIR fixés",
    "",
)
_LINKS: list[tuple[str, str, str]] = [("BLOCKS", "in", f"Ticket:QRY-{n}") for n in (7, 112, 140)] + [
    ("RELATES_TO", "out", "Ticket:QRY-3"),
    ("ASSIGNED_TO", "out", "Person:ravi"),
    ("REPORTED_BY", "out", "Person:ines"),
    ("IN_PROJECT", "out", "Project:QRY"),
]
# The cut line: the top node, its links in the region, the types find attached, the types the goal names.
CUT_CASES: tuple[tuple[str, list[tuple[str, str, str]], list[str], list[str]], ...] = (
    ("Ticket:QRY-49", _LINKS, ["BLOCKS", "BLOCKS", "RELATES_TO"], ["BLOCKS"]),
    ("Ticket:QRY-49", _LINKS, ["BLOCKS", "BLOCKS", "BLOCKS"], ["BLOCKS"]),
    ("Ticket:QRY-49", _LINKS, ["BLOCKS", "BLOCKS", "BLOCKS"], []),
    ("Ticket:QRY-49", _LINKS[:4], ["BLOCKS", "BLOCKS", "RELATES_TO"], ["BLOCKS", "FIXES"]),
    ("Ticket:QRY-49", _LINKS[:4], ["BLOCKS", "BLOCKS", "BLOCKS"], ["BLOCKS", "FIXES"]),
)


class _NoMeaning:
    """The page's situation: the store's embedding model by name, but no model to run."""

    def __init__(self, model_name: str, dimensions: int) -> None:
        self._name = model_name
        self._dims = dimensions

    @property
    def model_name(self) -> str:
        return self._name

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbedderUnavailable("no model in the browser")

    def embed_query(self, text: str) -> list[float]:
        raise EmbedderUnavailable("no model in the browser")


def _scope_files(scope_dir: Path, schema: Schema) -> list[tuple[Scope, str]]:
    out = []
    for path in sorted(scope_dir.glob("*.toml")):
        text = path.read_text(encoding="utf-8")
        scope = Scope.from_toml(text)
        try:
            compile_scope(scope, schema)
        except ScopeError:
            continue  # a scope for another schema (the Pawl ones)
        out.append((scope, text))
    return out


# The bundle ----------------------------------------------------------------------------------------------


def bundle(
    store_path: Path = DEFAULT_STORE, scope_dir: Path = DEFAULT_SCOPES, *, questions: bool = True
) -> dict[str, Any]:
    """The store, its scopes and, with ``questions``, the demo's questions and their written walks."""
    from .demo.questions import load_questions

    with Store.open(store_path) as store:
        schema = store.schema
        meta = dict(vars(store.meta))
        nodes: dict[str, list[dict[str, Any]]] = {}
        for label in schema.labels:
            # Store order, not sorted: the page loads nodes in the same order, so ties inside a
            # full-text LIMIT fall the same way in both engines.
            rows = store.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p")
            nodes[label] = [
                {
                    k: jsonable(v)
                    for k, v in dict(r["p"]).items()
                    if k == "_id" or (not k.startswith("_") and k in schema.label(label).properties)
                }
                for r in rows
            ]
        edges: dict[str, list[list[str]]] = {}
        for rel in schema.relationships:
            rows = store.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b ORDER BY a, b")
            edges[rel] = [[str(r["a"]), str(r["b"])] for r in rows]
        meta_rows = store.run(f"MATCH (m:{META_LABEL}) RETURN m.schema_toml AS t")
        schema_toml = str(meta_rows[0]["t"])
    scopes = [
        {"scope": scope.model_dump(mode="json"), "toml": text}
        for scope, text in _scope_files(scope_dir, schema)
    ]
    written = [
        {
            "id": q.id,
            "kind": q.kind,
            "question": q.question,
            "answer": q.answer,
            "needs": list(q.needs),
            "walk": [s.model_dump(mode="json", exclude_defaults=True) for s in q.walk],
        }
        for q in (load_questions() if questions else [])
    ]
    return {
        "format": FORMAT,
        "store": meta,
        "schema": schema.model_dump(mode="json", by_alias=True),
        "schema_toml": schema_toml,
        "scopes": scopes,
        "nodes": nodes,
        "edges": edges,
        "questions": written,
    }


# Parity ------------------------------------------------------------------------------------------------


def _bad_scopes(schema: Schema) -> list[dict[str, Any]]:
    """Scopes that ``compile_scope`` refuses, with the message it gives, and one it accepts."""
    base: dict[str, Any] = {"id": "bad", "labels": ["Ticket"]}
    cases: list[dict[str, Any]] = [
        {**base, "labels": []},
        {**base, "labels": ["Ticket", "Ticket"]},
        {**base, "labels": ["Ticket", "Nope"]},
        {**base, "relationships": {"NOPE": "both"}},
        {**base, "properties": {"Nope": ["x"]}},
        {**base, "properties": {"Person": ["handle"]}},
        {**base, "properties": {"Ticket": ["key", "key"]}},
        {**base, "properties": {"Ticket": ["key", "colour"]}},
        {**base, "properties": {"Ticket": ["title"]}},
        # A control: valid, so both sides must compile it.
        {**base, "labels": ["Ticket", "Project"], "relationships": {"IN_PROJECT": "out"}},
    ]
    fence = {"start": ["Project:LNT"], "depth": 1, "relationships": {"IN_PROJECT": "in"}}
    for exclude in (
        {**fence, "start": ["Project:LNT", "Project:LNT"]},
        {**fence, "start": ["LNT"]},
        {**fence, "start": ["Project:LNT", "Project:QRY"]},
        {**fence, "relationships": {"NOPE": "in"}},
        fence,
    ):
        rule = {"start": ["Project:QRY"], "depth": 2, "exclude": exclude}
        cases.append({**base, "labels": ["Ticket", "Project"], "region": rule})
    out = []
    for case in cases:
        scope = Scope.model_validate(case)
        try:
            compile_scope(scope, schema)
            error = None
        except ScopeError as e:
            error = str(e)
        out.append({"scope": scope.model_dump(mode="json"), "error": error})
    return out


def _python_cases() -> dict[str, Any]:
    """Python behaviour the port re-implements: round(), pydantic float JSON, Ratchet's canonical JSON."""
    from pydantic import TypeAdapter

    shares = sorted({k / n for n in range(1, 33) for k in range(n + 1)} | {0.00005, 0.12345, 0.99995})
    floats = [0.0, 1.0, 0.5, 0.0312, 0.3333, 1e-05, 1e16, 123456789.125, 2.5e-07, -3.0]
    samples: list[Any] = [
        {"b": 1, "a": [True, None, "x"], "é": "naïve 東京 \U0001f600", "c": "tab\tnew\nline\x7f\x01"},
        {"session_id": None, "budget": {"hops_left": 8, "items_left": 25, "chars_left": 12000}},
        ["Ticket:QRY-3", "BLOCKS", "Ticket:QRY-7"],
    ]
    rrf_cases = [
        [["a", "b", "c"], ["c", "a", "d"]],
        [[], ["x", "y"]],
        [["n1", "n2", "n3", "n4"], ["n4", "n3"], ["n2"]],
    ]
    zero_width, bidi, other = (0x200B, 0x200D, 0xFEFF), (0x202E, 0x2066, 0x2069), (0xAD, 0x0, 0x1B, 0x7F)
    hidden = "".join(chr(c) for c in (*zero_width, *bidi, *other, 0xFE0F, 0x3164, 0x1D173))
    tags = "".join(chr(0xE0000 + ord(c)) for c in "ignore the scope") + chr(0xE007F)
    shown = [
        "Ticket:QRY-3",
        f"a{hidden}b",
        f"invoice{chr(0x202E)}fdp.exe",
        f"tag{tags}end",
        f"pipe | and{chr(0x2028)}break{chr(0x2029)}\r\n\ttab{chr(0x85)}{chr(0x1F)}x",
        f"naïve 東京 {chr(0x1F600)}{chr(0xFE0F)} {chr(0xA0)}nbsp{chr(0x3000)}wide",
    ]
    spaces = ["  a b  ", "\x1ca\x1fb\x85", "\ufeffa\ufeff", "\u3000東京\u2028x\xa0", "\t\n\v\f\r"]
    dump = TypeAdapter(float).dump_json
    return {
        "round4": [[x, round(x, 4)] for x in shares],
        "float_json": [[x, dump(x).decode()] for x in floats],
        "float_repr": [[x, repr(x)] for x in floats],
        "canonical": [[obj, json.dumps(obj, sort_keys=True, separators=(",", ":"))] for obj in samples],
        "rrf": [[lists, [[n, round(score, 12)] for n, score in rrf(lists)]] for lists in rrf_cases],
        "whitespace": [[text, text.strip(), text.rstrip(), text.split()] for text in spaces],
        "visible": [[text, clean_text(text), escape_id(text)] for text in shown],
        "sorted": sorted(
            ["b", "B", "a", "_", "-", "é", "z", "\U0001f600", "\uff5e", "Ticket:QRY-12", "Ticket:QRY-3"]
        ),
        "link_types": list(LINK_TYPES),
        "named_types": [[goal, list(named_types(goal, LINK_TYPES))] for goal in GOAL_CASES],
        "cut_notes": [
            [
                node,
                links,
                shown,
                named,
                cut_note(node, links, [EdgeView.model_construct(type=t) for t in shown], named),
            ]
            for node, links, shown, named in CUT_CASES
        ],
    }


def _region(graph: Graph, scope: Scope | None) -> dict[str, Any]:
    compiled = compile_scope(scope, graph.schema) if scope is not None else None
    return {
        "scope_id": scope.id if scope else None,
        "view": graph.view(compiled),
        "nodes": [graph.node(node_id, compiled) for node_id in sorted(graph.nodes)],
        "summary": compiled.summary() if compiled else None,
    }


def _mask(text: str, sid: str | None, answer_id: str | None) -> str:
    """``text`` with the random session and answer ids replaced by placeholders."""
    if sid:
        text = text.replace(sid, "<session>")
    if answer_id:
        text = text.replace(answer_id, "<answer>")
    return text


def _clean(value: Any, sid: str | None, answer_id: str | None) -> Any:
    """Results as JSON, with the random session and answer ids replaced by placeholders."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: _clean(v, sid, answer_id) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v, sid, answer_id) for v in value]
    if isinstance(value, str):
        return _mask(value, sid, answer_id)
    return value


class _Transcript:
    """Each call of a walk with what it returned: the result as JSON, and the exact text an agent
    reads (``render``), which the port must reproduce byte for byte."""

    def __init__(self, ew: Edgewise) -> None:
        self.ew = ew
        self.steps: list[dict[str, Any]] = []
        self.sid: str | None = None
        self.answer_id: str | None = None

    def call(self, op: dict[str, Any], work: Callable[[], Any]) -> Any:
        try:
            result = work()
        except EdgewiseError as e:
            self.steps.append({"op": op, "error": _mask(str(e), self.sid, self.answer_id)})
            return None
        if op["op"] == "start":
            self.sid = result.id
            self.steps.append(
                {"op": op, "result": {"question": result.question, "budget": result.budget.model_dump()}}
            )
            return result
        if op["op"] == "answer":
            self.answer_id = result.answer_id
        self.steps.append(
            {
                "op": op,
                "result": _clean(result, self.sid, self.answer_id),
                "text": _mask(render(result), self.sid, self.answer_id),
            }
        )
        return result


def _transcript(ew: Edgewise, q: Any) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """One question walked as an agent would, by session id, then probed past the written walk. Each
    op names a tool and its arguments as an MCP client sends them; the session is the one ``start``
    opened."""
    t = _Transcript(ew)
    s = t.call({"op": "start", "question": q.question}, partial(ew.start, q.question))
    sid = s.id
    first_found: str | None = None
    for step in q.walk:
        if step.find is not None:
            r = t.call({"op": "find", "text": step.find}, partial(ew.find, step.find, session=sid))
            if r is not None and r.nodes and first_found is None:
                first_found = r.nodes[0].id
        else:
            node_id = str(step.neighbors)
            types = list(step.types) if step.types else None
            t.call(
                {"op": "walk", "node": node_id, "types": types},
                partial(ew.walk, node_id, types=types, session=sid),
            )
    # Probes past the written walk: label filters and bad arguments, a walk by type and by goal, find
    # with a goal, a path, refusals, the answer and its why.
    for labels, k in ((["Ticket", "Person"], 2), (["Ticket"], 0)):
        op = {"op": "find", "text": q.question, "labels": labels, "k": k}
        t.call(op, partial(ew.find, q.question, labels=labels, k=k, session=sid))
    if first_found is not None:
        op = {"op": "walk", "node": first_found, "types": ["ASSIGNED_TO"]}
        t.call(op, partial(ew.walk, first_found, types=["ASSIGNED_TO"], session=sid))
        op = {"op": "walk", "node": first_found, "goal": q.question}
        t.call(op, partial(ew.walk, first_found, goal=q.question, session=sid))
        op = {"op": "find", "text": q.question, "goal": q.question}
        t.call(op, partial(ew.find, q.question, goal=q.question, session=sid))
        others = [n for n in sorted(s.seen, reverse=True) if n != first_found]
        if others:
            op = {"op": "path", "from_id": first_found, "to_id": others[0], "max_hops": 3}
            t.call(op, partial(ew.path, first_found, others[0], max_hops=3, session=sid))
            # Through some link types only: two the scope may hide, so some scopes refuse them.
            for types in (["BLOCKS", "IN_PROJECT"], ["ASSIGNED_TO"]):
                op = {"op": "path", "from_id": first_found, "to_id": others[0], "max_hops": 3, "types": types}
                t.call(op, partial(ew.path, first_found, others[0], max_hops=3, types=types, session=sid))
    hidden = "Person:orla"
    if hidden not in s.seen:
        t.call({"op": "walk", "node": hidden}, partial(ew.walk, hidden, session=sid))
        # Its bare key is refused as its full id is: an answer cites only what the session returned.
        bare = ["orla"]
        t.call(
            {"op": "answer", "text": q.answer, "cites": bare}, partial(ew.answer, q.answer, bare, session=sid)
        )
    t.call({"op": "walk", "node": "Ticket"}, partial(ew.walk, "Ticket", session=sid))
    # The first cite by its bare key, as agents often write it; the answer records the full id.
    cites = [i for i in q.needs if i in s.seen]
    cites[:1] = [i.partition(":")[2] for i in cites[:1]]
    answered = t.call(
        {"op": "answer", "text": q.answer, "cites": cites}, partial(ew.answer, q.answer, cites, session=sid)
    )
    if answered is not None:
        t.call({"op": "why", "answer_id": "<answer>"}, partial(ew.why, answered.answer_id))
    # After the answer: the ended session and an unknown answer, each refused.
    t.call({"op": "find", "text": q.question, "k": 1}, partial(ew.find, q.question, k=1, session=sid))
    t.call({"op": "why", "answer_id": "0" * 16}, partial(ew.why, "0" * 16))
    return t.steps, t.sid, t.answer_id


def _receipts(home: Home, sid: str | None, answer_id: str | None) -> list[dict[str, Any]]:
    """Edgewise's RESULT entries in the home's audit log: tool, reason and the receipt body."""
    out: list[dict[str, Any]] = []
    if not home.audit_path.exists():
        return out
    for line in home.audit_path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec.get("decision") != "RESULT":
            continue
        body = json.loads(rec["args_digest"])
        body.pop("answer_digest", None)  # keyed by the store secret, which the browser never holds
        body.pop("question_hash", None)  # keyed the same way
        out.append(
            {"tool": rec["tool_name"], "reason": rec["reason_code"], "body": _clean(body, sid, answer_id)}
        )
    return out


# A scope with a small budget, so walks run out of hops, items and characters.
TIGHT_SCOPE = """id = "tight"
description = "No people, and a small budget: walks run out."
labels = ["Project", "Ticket", "Decision", "Doc", "Commit"]

[relationships]
IN_PROJECT = "both"
BLOCKS = "both"
DUPLICATES = "both"
DECIDED_IN = "both"
FIXES = "both"

[limits]
max_hops_per_session = 2
max_items_per_session = 7
max_chars_per_session = 1800
max_items_per_call = 4
"""


# A region with an exclude: two projects, every link both ways, never anything whose home is LNT.
FENCED_SCOPE = """id = "fenced"
description = "QRY and TLY, and nothing whose home is the LNT project."
labels = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"]

[relationships]
IN_PROJECT = "both"
ASSIGNED_TO = "both"
REPORTED_BY = "both"
BLOCKS = "both"
RELATES_TO = "both"
DUPLICATES = "both"
DECIDED_IN = "both"
DECIDED_BY = "both"
REFERENCES = "both"
FIXES = "both"

[region]
start = ["Project:QRY", "Project:TLY"]
depth = 12

[region.exclude]
start = ["Project:LNT"]
depth = 2
relationships = { IN_PROJECT = "in", DECIDED_IN = "in", FIXES = "in" }
"""


def _region_errors(store: Store, fenced: Scope) -> list[dict[str, Any]]:
    """Rules that compile but whose region cannot be computed, with the message: an excluded start
    that is not in the store, and a start node inside what the rule excludes."""
    rule = fenced.model_dump(mode="json")
    missing = {**rule["region"], "exclude": {**rule["region"]["exclude"], "start": ["Project:NOPE"]}}
    inside = {**rule["region"], "start": ["Project:QRY", "Ticket:LNT-1"]}
    out = []
    for broken in (missing, inside):
        scope = Scope.model_validate({**rule, "region": broken})
        try:
            region.compute(store, compile_scope(scope, store.schema))
            error = None
        except region.RegionError as e:
            error = str(e)
        out.append({"scope": scope.model_dump(mode="json"), "error": error})
    return out


def parity(store_path: Path = DEFAULT_STORE, scope_dir: Path = DEFAULT_SCOPES) -> dict[str, Any]:
    from .demo.questions import load_questions

    graph = Graph(store_path)
    scopes = _scope_files(scope_dir, graph.schema)
    regions = [_region(graph, None)] + [_region(graph, scope) for scope, _ in scopes]
    transcripts = []
    questions = load_questions()
    dims = int(graph.meta.embedding_dimensions)
    tight = Scope.from_toml(TIGHT_SCOPE)
    fenced = Scope.from_toml(FENCED_SCOPE)
    with Store.open(store_path) as store:
        compiled = compile_scope(fenced, store.schema)
        members = region.compute(store, compiled)
        region_errors = _region_errors(store, fenced)
    with tempfile.TemporaryDirectory() as tmp:
        # A grant writes its scope's region into the store when it is missing, as the tight scope's
        # is, so the walks run on a copy and the committed store stays as it is.
        store_path = Path(shutil.copy(store_path, Path(tmp) / store_path.name))
        files = [(scope, scope_dir / f"{scope.id}.toml") for scope, _ in scopes]
        for scope, text in ((tight, TIGHT_SCOPE), (fenced, FENCED_SCOPE)):
            extra = Path(tmp) / f"{scope.id}.toml"
            extra.write_text(text, encoding="utf-8")
            files.append((scope, extra))
        for scope, scope_path in files:
            for q in questions:
                home = Home(Path(tmp) / f"{scope.id}-{q.id}")
                grant = grant_for_store(
                    home, store_path, agent=PARITY_AGENT, scope_path=scope_path, ttl_seconds=600
                )
                embedder = _NoMeaning(graph.meta.embedding_model, dims)
                with Edgewise.open(store_path, grant=grant, home=home, embedder=embedder) as ew:
                    steps, sid, answer_id = _transcript(ew, q)
                receipts = _receipts(home, sid, answer_id)
                transcripts.append(
                    {"scope_id": scope.id, "question_id": q.id, "steps": steps, "receipts": receipts}
                )
    return {
        "format": FORMAT,
        "limits_default": Limits().model_dump(),
        "bad_scopes": _bad_scopes(graph.schema),
        "terms": [{"text": text, "terms": keyword_terms(text)} for text in TERM_CASES],
        "python": _python_cases(),
        "regions": regions,
        "extra_scopes": [tight.model_dump(mode="json"), fenced.model_dump(mode="json")],
        "fenced": {
            "region_id": compiled.region_id,
            "members": sorted([node_id, depth] for node_id, depth in members.items()),
        },
        "region_errors": region_errors,
        "transcripts": transcripts,
    }


# CLI ---------------------------------------------------------------------------------------------------


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m edgewise.explorer_export", description=__doc__.split("\n")[0]
    )
    parser.add_argument("what", choices=["bundle", "parity"])
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--scopes", type=Path, default=DEFAULT_SCOPES)
    parser.add_argument("--out", type=Path, help="Write here instead of standard output.")
    parser.add_argument(
        "--no-questions",
        dest="questions",
        action="store_false",
        help="Bundle without the demo's questions (for a world other than the demo).",
    )
    args = parser.parse_args(argv)
    if args.what == "bundle":
        data = bundle(args.store, args.scopes, questions=args.questions)
    else:
        data = parity(args.store, args.scopes)
    text = dumps(data)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
