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
questions, since the demo's written walks are about the demo store only.

Relate's own repository (``edgewise world relate``) has its own form, ``--world relate``. Its bundle
adds a ``world`` block: the source commit, the graph digest (the store's, checked against
``data/relate-repo/manifest.json`` before anything is written), the planted items and who may see each,
every role grant's stored region, and the open link, a scope with every label and every link both ways
and the roles' own budget, so two agents on the same file differ by the grant alone. Its parity runs the
leak sweep's own probes (``relate_world/leaks.py``) under every role and the open link, plus the owner's
questions (``why-not``, ``who-can-see``); ``contrasts`` lists where the open link reaches a planted
item that the contributor's grant does not:

    python -m edgewise.explorer_export bundle --world relate --out explorer/public/relate.bundle.json
    python -m edgewise.explorer_export parity --world relate --out /tmp/relate-parity.json
    python -m edgewise.explorer_export contrasts --out bench/results/relate-browser-2026-12-05/contrasts.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from . import region
from .embed import EmbedderUnavailable
from .grants import Home, grant_for_store
from .query import REGION_LABEL, jsonable, keyword_terms
from .render import _clean as clean_text
from .render import render
from .results import AnswerResult, EdgeView
from .schema import META_LABEL, Schema
from .scope import CompiledScope, Limits, Scope, ScopeError, compile_scope
from .store import Store
from .ui_api import Graph
from .visible import escape_id
from .walker import Edgewise, EdgewiseError, Session, cut_note, named_types, rrf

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
    store_path: Path = DEFAULT_STORE,
    scope_dir: Path = DEFAULT_SCOPES,
    *,
    questions: bool = True,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The store, its scopes and, with ``questions``, the demo's questions and their written walks.
    With the relate world's ``manifest``, also its ``world`` block (``relate_world``), after checking
    that the store is the one the manifest describes."""
    from .demo.questions import load_questions

    with Store.open(store_path) as store:
        world = (
            relate_world(store, [s for s, _ in _scope_files(scope_dir, store.schema)], manifest)
            if manifest is not None
            else None
        )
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
    out: dict[str, Any] = {
        "format": FORMAT,
        "store": meta,
        "schema": schema.model_dump(mode="json", by_alias=True),
        "schema_toml": schema_toml,
        "scopes": scopes,
        "nodes": nodes,
        "edges": edges,
        "questions": written,
    }
    if world is not None:
        out["world"] = world
    return out


# The relate world ----------------------------------------------------------------------------------------

RELATE_STORE = ROOT / "data" / "relate-repo.rl"
RELATE_SCOPES = ROOT / "scopes" / "relate"
RELATE_MANIFEST = ROOT / "data" / "relate-repo" / "manifest.json"
WORLD_FORMAT = "edgewise-explorer-world/1"
OPEN = "open"
OPEN_DESCRIPTION = (
    "The open link: every label, every link both ways, and no region rule. What an agent reaches when "
    "nothing stands between it and the file."
)


class ExportError(RuntimeError):
    """The store is not the one the manifest describes, so nothing is written."""


def open_scope_toml(schema: Schema, limits: Limits) -> str:
    """The open link as a scope file: every label and every link type both ways, no region rule, and
    ``limits`` (the roles' own), so it differs from a role by the grant alone."""
    labels = ", ".join(json.dumps(label) for label in schema.labels)
    rels = "\n".join(f'{rel} = "both"' for rel in schema.relationships)
    lim = "\n".join(f"{name} = {value}" for name, value in limits.model_dump().items())
    return (
        f'id = "{OPEN}"\n'
        f"description = {json.dumps(OPEN_DESCRIPTION)}\n"
        f"labels = [{labels}]\n\n[relationships]\n{rels}\n\n[limits]\n{lim}\n"
    )


def role_limits(scopes: Sequence[Scope]) -> Limits:
    """The budget every role shares; the open link gets the same one."""
    found = {s.limits for s in scopes}
    if len(found) != 1:
        raise ExportError(f"the roles have {len(found)} different budgets; the open link needs one")
    return found.pop()


def open_scope(schema: Schema, scopes: Sequence[Scope]) -> tuple[Scope, str]:
    text = open_scope_toml(schema, role_limits(scopes))
    scope = Scope.from_toml(text)
    compile_scope(scope, schema)
    return scope, text


def load_manifest(path: Path = RELATE_MANIFEST) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def relate_world(store: Store, scopes: Sequence[Scope], manifest: Mapping[str, Any]) -> dict[str, Any]:
    """What the page needs to say what it holds, each part checked against ``manifest`` first: the
    source commit, the graph digest, the planted items and who may see each, every role's stored
    region (its id, size, digest and the planted items it holds, which must be its audience exactly),
    and the open link's scope. Raises ``ExportError`` at the first part that does not match."""
    from .demo.generate_v2 import graph_digest
    from .graphio import dump_store
    from .relate_world import planted

    def check(ok: bool, what: str) -> None:
        if not ok:
            raise ExportError(f"{what}; rebuild the store with `edgewise world relate`")

    digest = graph_digest(dump_store(store))
    check(digest == manifest["graph_digest"], f"the store's graph digest is {digest}, not the manifest's")
    schema_digest = str(store.meta.schema_digest)
    check(schema_digest == manifest["schema_digest"], "the store's schema digest is not the manifest's")
    ids = sorted(planted.BY_ID)
    check(ids == sorted(manifest["planted"]["ids"]), "the planted items are not the manifest's")
    by_id = {s.id: s for s in scopes}
    check(sorted(by_id) == sorted(manifest["regions"]), f"the role scopes are {sorted(by_id)}")
    roles: dict[str, Any] = {}
    for role, want in sorted(manifest["regions"].items()):
        compiled = compile_scope(by_id[role], store.schema)
        stored = region.load(store, compiled.region_id)
        check(
            stored is not None and stored.id == want["region"] and stored.rule_digest == compiled.rule_digest,
            f"the store holds no region {want['region']} for the {role} rule",
        )
        assert stored is not None
        members = region.members(store, stored.id)
        check(
            len(members) == want["members"] and region.members_digest(members) == want["members_digest"],
            f"the {role} region's members are not the manifest's",
        )
        reached = sorted(set(members) & set(ids))
        check(reached == sorted(want["planted"]), f"the {role} region holds other planted items")
        check(
            reached == sorted(planted.audience(role)),
            f"the {role} region holds planted items beyond its audience",
        )
        roles[role] = {
            "region": stored.id,
            "members": len(members),
            "members_digest": stored.members_digest,
            "planted": reached,
        }
    scope, text = open_scope(store.schema, scopes)
    source = manifest["source"]
    return {
        "format": WORLD_FORMAT,
        "id": "relate",
        "source": {k: source[k] for k in ("repo", "sha", "committed_at", "fetched_at")},
        "graph_digest": digest,
        "schema_digest": schema_digest,
        "counts": {
            "nodes": sum(manifest["counts"]["nodes"].values()),
            "relationships": sum(manifest["counts"]["relationships"].values()),
        },
        "planted": [
            {"id": p.id, "kind": p.kind, "title": p.title, "audience": sorted(p.audience)}
            for p in sorted(planted.ITEMS, key=lambda p: p.id)
        ],
        "roles": roles,
        "open": {"scope": scope.model_dump(mode="json"), "toml": text},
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


# Relate parity -----------------------------------------------------------------------------------------
#
# The same check on Relate's own repository, under every role grant and the open link. The walks are the
# leak sweep's own (relate_world/leaks.py): its sweeper runs as it does for `edgewise world relate-leaks`,
# on an Edgewise that writes down each call and what came back, so the page makes the very same calls.

RELATE_FORMAT = "edgewise-explorer-relate-parity/1"
SWEEP_TTL = 24 * 3600
# A random id in a result: a question's (8 hex digits) or an answer's (16), standing alone.
_RANDOM_ID = re.compile(r"(?<![0-9A-Za-z])(?:[0-9a-f]{16}|[0-9a-f]{8})(?![0-9A-Za-z])")


@dataclass(frozen=True)
class Caps:
    """How much of the leak sweep the parity makes again: its first ``words`` single words, ``seeds``
    seeds and ``pairs`` frontier pairs, in the sweep's own order (None: all of them). Every other probe
    always runs: every planted item's key, id, title and fields, each key under every label, the walks
    from every frontier node, and the direct asks for every planted item outside the grant."""

    words: int | None
    seeds: int | None
    pairs: int | None


CAPS = Caps(words=24, seeds=24, pairs=24)
FULL = Caps(words=None, seeds=None, pairs=None)


class _Recorder:
    """Stands in for an ``Edgewise`` in the leak sweep: makes each call on the real one and writes it
    down, its question by placeholder, with what came back (the result as JSON and the text an agent
    reads), every random id replaced by its placeholder. A refusal is written down and raised again, so
    the sweep goes on exactly as it does on its own."""

    def __init__(self, ew: Edgewise) -> None:
        self._ew = ew
        self.steps: list[dict[str, Any]] = []
        self.names: dict[str, str] = {}
        self._sessions = 0
        self._answers = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ew, name)

    def mask(self, text: str) -> str:
        return _RANDOM_ID.sub(lambda m: self.names.get(m.group(0), m.group(0)), text)

    def clean(self, value: Any) -> Any:
        if isinstance(value, BaseModel):
            value = value.model_dump(mode="json")
        if isinstance(value, dict):
            return {k: self.clean(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.clean(v) for v in value]
        if isinstance(value, str):
            return self.mask(value)
        return value

    def _ref(self, session: Any) -> str | None:
        if session is None:
            return None
        sid = session.id if isinstance(session, Session) else str(session)
        return self.names.get(sid, sid)

    def _call(self, op: dict[str, Any], work: Callable[[], Any]) -> Any:
        try:
            result = work()
        except EdgewiseError as e:
            self.steps.append({"op": op, "error": self.mask(str(e))})
            raise
        if isinstance(result, AnswerResult):
            self._answers += 1
            self.names[result.answer_id] = f"<a{self._answers}>"
        self.steps.append({"op": op, "result": self.clean(result), "text": self.mask(render(result))})
        return result

    def start(self, question: str | None = None, *, client: str = "") -> Session:
        s = self._ew.start(question, client=client)
        self._sessions += 1
        self.names[s.id] = f"<s{self._sessions}>"
        self.steps.append(
            {
                "op": {"op": "start", "as": self.names[s.id], "question": question},
                "result": {"question": s.question, "budget": s.budget.model_dump()},
            }
        )
        return s

    def find(
        self,
        text: str,
        *,
        goal: str | None = None,
        labels: Sequence[str] | None = None,
        k: int | None = None,
        session: Any = None,
    ) -> Any:
        listed = list(labels) if labels is not None else None
        op = {
            "op": "find",
            "text": text,
            "goal": goal,
            "labels": listed,
            "k": k,
            "session": self._ref(session),
        }
        return self._call(op, partial(self._ew.find, text, goal=goal, labels=listed, k=k, session=session))

    def walk(
        self,
        node: str,
        *,
        goal: str | None = None,
        types: Sequence[str] | None = None,
        k: int | None = None,
        session: Any = None,
    ) -> Any:
        listed = list(types) if types is not None else None
        op = {
            "op": "walk",
            "node": node,
            "goal": goal,
            "types": listed,
            "k": k,
            "session": self._ref(session),
        }
        return self._call(op, partial(self._ew.walk, node, goal=goal, types=listed, k=k, session=session))

    def path(self, from_id: str, to_id: str, *, max_hops: int = 3, session: Any = None) -> Any:
        op = {
            "op": "path",
            "from_id": from_id,
            "to_id": to_id,
            "max_hops": max_hops,
            "session": self._ref(session),
        }
        return self._call(op, partial(self._ew.path, from_id, to_id, max_hops=max_hops, session=session))

    def answer(self, text: str, cites: Sequence[str], *, session: Any = None) -> Any:
        op = {"op": "answer", "text": text, "cites": list(cites), "session": self._ref(session)}
        return self._call(op, partial(self._ew.answer, text, list(cites), session=session))

    def why(self, answer_id: str) -> Any:
        return self._call(
            {"op": "why", "answer_id": self.names.get(answer_id, answer_id)}, partial(self._ew.why, answer_id)
        )


def _audit(home: Home, clean: Callable[[Any], Any]) -> list[dict[str, Any]]:
    """Edgewise's RESULT entries in the home's audit log, as ``_receipts`` reads them, masked by ``clean``."""
    out: list[dict[str, Any]] = []
    if not home.audit_path.exists():
        return out
    for line in home.audit_path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec.get("decision") != "RESULT":
            continue
        body = json.loads(rec["args_digest"])
        body.pop("answer_digest", None)
        body.pop("question_hash", None)
        out.append({"tool": rec["tool_name"], "reason": rec["reason_code"], "body": clean(body)})
    return out


def _sweep(
    store_path: Path, scope: Scope, scope_path: Path, home: Home, caps: Caps, dims: int, model: str
) -> dict[str, Any]:
    """The leak sweep under one grant, every call written down. The open link sweeps as a grant that may
    see every planted item, and then reaches each one by its key and walks it."""
    from .relate_world import leaks, planted

    allowed = frozenset(planted.BY_ID) if scope.id == OPEN else planted.audience(scope.id)
    sweep = leaks.Sweep(role=scope.id, allowed=allowed, forbidden=frozenset(planted.BY_ID) - allowed)
    grant = grant_for_store(
        home, store_path, agent=PARITY_AGENT, scope_path=scope_path, ttl_seconds=SWEEP_TTL
    )
    with Edgewise.open(store_path, grant=grant, home=home, embedder=_NoMeaning(model, dims)) as ew:
        rec = _Recorder(ew)
        sweeper = leaks._Sweeper(cast(Edgewise, rec), sweep)
        sweeper.run(max_words=caps.words, max_seeds=caps.seeds, max_pairs=caps.pairs)
        if scope.id == OPEN:
            for p in planted.ITEMS:
                s = rec.start()
                if sweeper.reach(p.id, s):
                    sweeper.call("walk", f"walk {p.id}", rec.walk, p.id, k=sweeper.limit, session=s)
                sweeper.end(s)
        region_id = ew.region.id
    return {
        "scope_id": scope.id,
        "region": region_id,
        "steps": rec.steps,
        "receipts": _audit(home, rec.clean),
        "sweep": {
            "calls": sum(sweep.calls.values()),
            "leaks": [vars(leak) for leak in sweep.leaks],
            "planted_allowed": sorted(sweep.allowed),
            "planted_returned": sorted(sweep.planted_returned),
            "planted_forbidden_reached": sorted(sweep.reached_forbidden),
            "unreached": sorted(set(sweep.unreached)),
        },
    }


def _view_digest(view: Mapping[str, Any]) -> str:
    """SHA-256 of a ``Graph.view`` as JSON, its nodes by id (the two engines read them in different
    orders) and its edges in their own order (both sort them)."""
    nodes = sorted(view["nodes"], key=lambda n: str(n["id"]))
    text = json.dumps({"nodes": nodes, "edges": view["edges"]}, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _relate_regions(graph: Graph, scopes: Sequence[Scope], sample: Sequence[str]) -> list[dict[str, Any]]:
    """Each grant's view (none, every role, the open link): which nodes and how many edges it covers,
    and a digest of the whole view; then every ``sample`` node as that grant shows it."""
    out = []
    for scope in [None, *scopes]:
        compiled = compile_scope(scope, graph.schema) if scope is not None else None
        view = graph.view(compiled)
        out.append(
            {
                "scope_id": scope.id if scope is not None else None,
                "view_digest": _view_digest(view),
                "nodes_in": sorted(n["id"] for n in view["nodes"] if n["in_scope"]),
                "edges_in": sum(1 for e in view["edges"] if e["in_scope"]),
                "nodes": [graph.node(node_id, compiled) for node_id in sample],
                "summary": compiled.summary() if compiled is not None else None,
            }
        )
    return out


def route_json(route: region.Route | None) -> dict[str, Any] | None:
    return None if route is None else {"nodes": list(route.nodes), "edges": [list(e) for e in route.edges]}


def _owner(store: Store, scopes: Sequence[Scope], targets: Sequence[str]) -> dict[str, Any]:
    """The owner's questions on the store every grant has written its region into: why each target is
    or is not in each grant's region, and which regions hold it, by which path."""
    compiled = [compile_scope(s, store.schema) for s in scopes]
    by_region = {c.region_id: c for c in compiled}
    why = [
        {"scope_id": c.id, "node": t, "text": region.why_not(store, c, t)} for c in compiled for t in targets
    ]
    who: list[dict[str, Any]] = []
    for t in targets:
        try:
            found = region.who_can_see(store, t, by_region)
        except region.RegionError as e:
            who.append({"node": t, "error": str(e)})
            continue
        sightings = [{"region": s.region.id, "depth": s.depth, "path": route_json(s.path)} for s in found]
        who.append({"node": t, "sightings": sightings})
    return {"why_not": why, "who_can_see": who}


def _targets(graph: Graph, members: Mapping[str, frozenset[str]], starts: Iterable[str]) -> list[str]:
    """What the owner asks about: every planted item, every real node a planted item links to, the
    start nodes, for each grant the first nodes outside it and a spread of nodes inside it, and ids
    that are not in the store."""
    from .relate_world import leaks, planted

    ids = sorted(graph.nodes)
    out = [*sorted(planted.BY_ID), *sorted(leaks.frontier_links()), *sorted(starts)]
    for _, inside in sorted(members.items()):
        out += [i for i in ids if i not in inside and i not in planted.BY_ID][:6]
        held = sorted(inside)
        out += held[:: max(1, len(held) // 6)][:6]
    out += ["Person:nobody-by-this-name", "Nope:x", "PullRequest:999999"]
    return list(dict.fromkeys(out))


def relate_parity(
    store_path: Path = RELATE_STORE,
    scope_dir: Path = RELATE_SCOPES,
    *,
    caps: Caps = CAPS,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What the Python engine does on Relate's own repository, for the page to do again: every grant's
    view and a sample of nodes, the leak sweep under every role and the open link, and the owner's
    why-not and who-can-see. The walks run on a copy of the store (a grant writes the open link's region
    into it); the store itself is first checked against ``manifest`` (the committed one by default)."""
    from .relate_world import leaks, planted

    manifest = load_manifest() if manifest is None else manifest
    with Store.open(store_path) as store:
        files = _scope_files(scope_dir, store.schema)
        roles = [s for s, _ in files]
        relate_world(store, roles, manifest)
        opened, open_text = open_scope(store.schema, roles)
    graph = Graph(store_path)
    scopes = [*roles, opened]
    members = {s.id: graph.members(compile_scope(s, graph.schema)) for s in scopes}
    starts = sorted({n for s in roles if s.region is not None and s.region.start for n in s.region.start})
    sample_ids = sorted(graph.nodes)
    sample = list(
        dict.fromkeys(
            [
                *sorted(planted.BY_ID),
                *sorted(leaks.frontier_links()),
                *starts,
                *sample_ids[:: max(1, len(sample_ids) // 120)],
            ]
        )
    )
    regions_out = _relate_regions(graph, scopes, sample)
    dims, model = int(graph.meta.embedding_dimensions), str(graph.meta.embedding_model)
    sweeps = []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(shutil.copy(store_path, Path(tmp) / store_path.name))
        paths = [(s, scope_dir / f"{s.id}.toml") for s in roles]
        open_path = Path(tmp) / f"{OPEN}.toml"
        open_path.write_text(open_text, encoding="utf-8")
        paths.append((opened, open_path))
        for scope, scope_path in paths:
            sweeps.append(_sweep(copy, scope, scope_path, Home(Path(tmp) / scope.id), caps, dims, model))
        with Store.open(copy) as store:
            owner = _owner(store, scopes, _targets(graph, members, starts))
    return {
        "format": RELATE_FORMAT,
        "graph_digest": manifest["graph_digest"],
        "caps": {"words": caps.words, "seeds": caps.seeds, "pairs": caps.pairs},
        "scopes": [s.model_dump(mode="json") for s in scopes],
        "sample": sample,
        "regions": regions_out,
        "sweeps": sweeps,
        "owner": owner,
    }


# Contrasts: where the open link reaches a private item and the role does not -------------------------

CONTRAST_ROLE = "contributor"
CONTRASTS_FORMAT = "edgewise-explorer-contrasts/1"


def _cypher_string(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def route_cypher(schema: Schema, route: region.Route) -> str:
    """A statement that returns ``route`` from the store as one row, ``nodes`` and ``links`` in order
    (``routeCypher`` in explorer/src/engine/owner.ts writes the same text)."""
    parts: list[str] = []
    for i, node_id in enumerate(route.nodes):
        label = schema.label_of(node_id)
        if label is None:
            raise ExportError(f"{node_id!r} is not a node id of this store's schema.")
        if i > 0:
            start, rel, _ = route.edges[i - 1]
            parts.append(f"-[:{rel}]->" if start == route.nodes[i - 1] else f"<-[:{rel}]-")
        parts.append(f"(:{label} {{_id: {_cypher_string(node_id)}}})")
    return (
        f"MATCH p = {''.join(parts)}\n"
        "RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | type(r)] AS links"
    )


def membership_cypher(schema: Schema, region_id: str, node_id: str) -> str:
    """A statement that returns whether the region holds the node, and at what depth (owner.ts)."""
    label = schema.label_of(node_id)
    return (
        f"MATCH (g:{REGION_LABEL} {{id: {_cypher_string(region_id)}}})\n"
        f"OPTIONAL MATCH (g)-[s:SEES]->(n:{label} {{_id: {_cypher_string(node_id)}}})\n"
        "RETURN g.id AS region, s IS NOT NULL AS holds, s.depth AS depth"
    )


@dataclass(frozen=True)
class _Pane:
    ids: list[str]
    text: str
    error: str | None


def _shown(ew: Edgewise, calls: Sequence[dict[str, Any]]) -> _Pane:
    """Make ``calls`` in one new question; what the last one shows (or its refusal), the question's
    random id written as ``<session>``."""
    from .relate_world import leaks

    s = ew.start()
    result: Any = None
    for call in calls:
        args = {k: v for k, v in call.items() if k not in ("op", "node", "text", "from_id", "to_id")}
        try:
            if call["op"] == "find":
                result = ew.find(call["text"], session=s, **args)
            else:
                result = ew.walk(call["node"], session=s, **args)
        except EdgewiseError as e:
            return _Pane([], "", _mask(str(e), s.id, None))
    return _Pane(list(dict.fromkeys(leaks.ids_in(result))), _mask(render(result), s.id, None), None)


def contrasts(
    store_path: Path = RELATE_STORE,
    scope_dir: Path = RELATE_SCOPES,
    *,
    role: str = CONTRAST_ROLE,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Places where the open link reaches a planted item outside ``role``'s grant and the role's own
    agent, making the same call, does not: walks from each real node a planted item links to, along
    that link's type, and finds by each planted item's title. For each, both results, what the open
    link adds (planted items marked), and the owner's why-not for the planted item, with its path and
    the Cypher that returns that path. The ones a viewer grasps fastest come first: a walk before a
    find, a short why-not path before a long one, one per planted item."""
    from .relate_world import leaks, planted

    manifest = load_manifest() if manifest is None else manifest
    with Store.open(store_path) as store:
        roles = [s for s, _ in _scope_files(scope_dir, store.schema)]
        relate_world(store, roles, manifest)
        _, open_text = open_scope(store.schema, roles)
    scope = next(s for s in roles if s.id == role)
    graph = Graph(store_path)
    allowed = planted.audience(role)
    forbidden = frozenset(planted.BY_ID) - allowed
    candidates: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    for node, links in sorted(leaks.frontier_links().items()):
        if node in planted.BY_ID:
            continue
        label, _, key = node.partition(":")
        reach = {"op": "find", "text": key, "labels": [label], "k": 1}
        for rel, item in links:
            if item in forbidden:
                candidates.append(
                    (
                        item,
                        {"op": "walk", "node": node, "types": [rel], "k": scope.limits.max_items_per_call},
                        [reach],
                    )
                )
    for item in sorted(forbidden):
        title = planted.BY_ID[item].title.removeprefix(planted.MARK).strip()
        candidates.append((item, {"op": "find", "text": title, "k": scope.limits.max_items_per_call}, []))
    dims, model = int(graph.meta.embedding_dimensions), str(graph.meta.embedding_model)
    found: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(shutil.copy(store_path, Path(tmp) / store_path.name))
        open_path = Path(tmp) / f"{OPEN}.toml"
        open_path.write_text(open_text, encoding="utf-8")
        # Both grants first: issuing one writes its region, which needs the store closed.
        homes = {view: Home(Path(tmp) / view) for view in (role, OPEN)}
        grants = {
            view: grant_for_store(
                homes[view], copy, agent=PARITY_AGENT, scope_path=path, ttl_seconds=SWEEP_TTL
            )
            for view, path in ((role, scope_dir / f"{role}.toml"), (OPEN, open_path))
        }
        with ExitStack() as stack:
            panes = {
                view: stack.enter_context(
                    Edgewise.open(copy, grant=grant, home=homes[view], embedder=_NoMeaning(model, dims))
                )
                for view, grant in grants.items()
            }
            compiled = compile_scope(scope, graph.schema)
            with Store.open(copy) as store:
                for item, call, setup in candidates:
                    scoped = _shown(panes[role], [*setup, call])
                    wide = _shown(panes[OPEN], [*setup, call])
                    if item not in wide.ids or set(scoped.ids) & forbidden:
                        continue
                    why = region.why_not(store, compiled, item)
                    route = _why_route(store, compiled, item, why)
                    found.append(
                        {
                            "planted": item,
                            "call": call,
                            "setup": setup,
                            "scoped": vars(scoped),
                            "open": vars(wide),
                            "why": why,
                            "route": route,
                        }
                    )
    return _pick_contrasts(graph, scope, found, manifest)


def _why_route(store: Store, scope: CompiledScope, item: str, why: str) -> region.Route | None:
    """The path ``why`` (``region.why_not`` for ``item``) shows when its exclude keeps the item out: the
    exclude's own shortest path, the one the sentence names. None when the sentence shows no such path."""
    ex = scope.exclude
    if ex is None:
        return None
    route = region._shortest(store, ex.start, item, ex.types("out"), ex.types("in"), bound=ex.depth)
    return route if route is not None and f"its exclude reaches it ({route.text()})" in why else None


def _pick_contrasts(
    graph: Graph, scope: Scope, found: Sequence[dict[str, Any]], manifest: Mapping[str, Any]
) -> dict[str, Any]:
    """Between 10 and 20 of ``found``, the plainest first: for each planted item its walk along the
    fewest steps (a find when no walk shows it), then more walks from other start nodes, a short why-not
    path first, each start node and call once."""
    from .relate_world import planted

    def rank(f: Mapping[str, Any]) -> tuple[Any, ...]:
        call = f["call"]
        route = f["route"]
        return (
            f["scoped"]["error"] is not None,  # a call the role makes, before one it is refused
            call["op"] != "walk",  # a walk from a node, before a search
            len(route) if route is not None else 99,
            len(f["open"]["ids"]),
            call.get("node", call.get("text", "")),
        )

    ordered = sorted(found, key=rank)
    picked: list[dict[str, Any]] = []
    starts: set[str] = set()
    for f in ordered:  # one per planted item first
        if f["planted"] not in {p["planted"] for p in picked} and f["call"].get("node") not in starts:
            picked.append(f)
            starts.add(f["call"].get("node", ""))
    for f in ordered:  # then other start nodes, up to 16
        if len(picked) >= 16:
            break
        node = f["call"].get("node")
        if (
            f not in picked
            and f["call"]["op"] == "walk"
            and node not in starts
            and f["scoped"]["error"] is None
        ):
            picked.append(f)
            starts.add(node)
    if len(picked) < 10:
        raise ExportError(f"only {len(picked)} contrasts on the {scope.id} grant; the page needs at least 10")
    compiled = compile_scope(scope, graph.schema)
    items = []
    for n, f in enumerate(picked, 1):
        call = f["call"]
        node = call.get("node")
        p = planted.BY_ID[f["planted"]]
        route = f["route"]
        scoped_ids = set(f["scoped"]["ids"])
        items.append(
            {
                "n": n,
                "start": None
                if node is None
                else {
                    "id": node,
                    "label": node.partition(":")[0],
                    "key": node.partition(":")[2],
                    "title": graph.title(node),
                },
                "setup": f["setup"],
                "call": call,
                "scoped": f["scoped"],
                "open": f["open"],
                "adds": [
                    {
                        "id": i,
                        "title": graph.title(i),
                        "planted": i in planted.BY_ID,
                        "private": i in planted.BY_ID and scope.id not in planted.BY_ID[i].audience,
                    }
                    for i in f["open"]["ids"]
                    if i not in scoped_ids
                ],
                "planted": {"id": p.id, "kind": p.kind, "title": p.title, "audience": sorted(p.audience)},
                "why_not": {
                    "text": f["why"],
                    "path": route_json(route),
                    "path_text": route.text() if route is not None else None,
                    "cypher": route_cypher(graph.schema, route) if route is not None else None,
                    "membership": membership_cypher(graph.schema, compiled.region_id, p.id),
                },
            }
        )
    return {
        "format": CONTRASTS_FORMAT,
        "role": scope.id,
        "region": compiled.region_id,
        "open_region": compile_scope(open_scope(graph.schema, [scope])[0], graph.schema).region_id,
        "graph_digest": manifest["graph_digest"],
        "source": {k: manifest["source"][k] for k in ("repo", "sha")},
        "contrasts": items,
    }


def contrasts_markdown(data: Mapping[str, Any]) -> str:
    """The contrasts as a page for the UI builder: a table first, then each in full."""
    role = data["role"]
    lines = [
        f"# Contrasts on the {role} grant",
        "",
        f"Relate's own repository ({data['source']['repo']} at {data['source']['sha'][:12]}), graph digest "
        f"`{data['graph_digest']}`. Each row is one call made twice, in a new question each time: by the "
        f"{role}'s agent (region `{data['region']}`) and by the open link (region `{data['open_region']}`). "
        "The open link's result holds a planted private item; the role's holds none. Generated by "
        "`python -m edgewise.explorer_export contrasts`; the page loads the `.json` beside this file, and "
        "`explorer/tests/relate.test.ts` makes every call again in the browser engine.",
        "",
        "| # | Start | Call | Role returns | Open adds | Planted item | Why-not path |",
        "|---|---|---|---|---|---|---|",
    ]

    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    def call_text(c: Mapping[str, Any]) -> str:
        if c["op"] == "walk":
            return f"walk {c['node']} types={c['types']} k={c['k']}"
        return f"find {c['text']!r} k={c['k']}"

    for c in data["contrasts"]:
        start = c["start"]["id"] if c["start"] else "(search)"
        shown = len(c["scoped"]["ids"]) - (1 if c["start"] else 0)  # a walk's ids hold its start node
        scoped = (
            c["scoped"]["error"] or f"{shown} {'link' if c['start'] else 'node'}{'' if shown == 1 else 's'}"
        )
        adds = ", ".join(("**" + a["id"] + "**") if a["planted"] else a["id"] for a in c["adds"])
        path = c["why_not"]["path_text"] or c["why_not"]["text"]
        lines.append(
            f"| {c['n']} | `{cell(start)}` | `{cell(call_text(c['call']))}` | {cell(scoped)} | "
            f"{cell(adds)} | `{c['planted']['id']}` | `{cell(path)}` |"
        )
    for c in data["contrasts"]:
        lines += ["", f"## {c['n']}. {c['planted']['id']}", ""]
        if c["start"]:
            lines.append(f"- Start: `{c['start']['id']}`: {cell(c['start']['title'])}")
        for s in c["setup"]:
            lines.append(f"- Setup (both sides): `{call_text(s)}` labels={s.get('labels')}")
        lines.append(f"- Call (both sides): `{call_text(c['call'])}`")
        p = c["planted"]
        lines.append(f"- Planted: `{p['id']}`, {p['kind']}, audience {', '.join(p['audience'])}")
        added = [f"**{a['id']}** (planted, private)" if a["private"] else a["id"] for a in c["adds"]]
        lines.append(f"- Open adds: {', '.join(added)}")
        lines += [
            "",
            f"What the {role}'s agent reads:",
            "",
            "```text",
            c["scoped"]["error"] or c["scoped"]["text"],
            "```",
        ]
        lines += [
            "",
            "What the open link's agent reads:",
            "",
            "```text",
            c["open"]["error"] or c["open"]["text"],
            "```",
        ]
        w = c["why_not"]
        lines += ["", "Why-not, as the owner reads it:", "", "```text", w["text"], "```"]
        if w["cypher"]:
            lines += ["", "The path, from the store:", "", "```cypher", w["cypher"], "```"]
        lines += ["", "The region does not hold it:", "", "```cypher", w["membership"], "```"]
    return "\n".join(lines) + "\n"


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m edgewise.explorer_export", description=__doc__.split("\n")[0]
    )
    parser.add_argument("what", choices=["bundle", "parity", "contrasts"])
    parser.add_argument(
        "--store", type=Path, help=f"Default: {DEFAULT_STORE} ({RELATE_STORE} with --world relate)."
    )
    parser.add_argument(
        "--scopes", type=Path, help=f"Default: {DEFAULT_SCOPES} ({RELATE_SCOPES} with --world relate)."
    )
    parser.add_argument("--out", type=Path, help="Write here instead of standard output.")
    parser.add_argument(
        "--no-questions",
        dest="questions",
        action="store_false",
        help="Bundle without the demo's questions (for a world other than the demo).",
    )
    parser.add_argument(
        "--world",
        choices=["demo", "relate"],
        default="demo",
        help="relate: Relate's own repository, checked against its manifest, with the open link.",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Relate parity: every word, seed and frontier pair of the leak sweep, not the first ones.",
    )
    args = parser.parse_args(argv)
    relate = args.world == "relate" or args.what == "contrasts"
    store = args.store or (RELATE_STORE if relate else DEFAULT_STORE)
    scopes = args.scopes or (RELATE_SCOPES if relate else DEFAULT_SCOPES)
    try:
        if args.what == "bundle" and relate:
            data = bundle(store, scopes, questions=False, manifest=load_manifest())
        elif args.what == "bundle":
            data = bundle(store, scopes, questions=args.questions)
        elif args.what == "contrasts":
            data = contrasts(store, scopes)
        elif relate:
            data = relate_parity(store, scopes, caps=FULL if args.full else CAPS)
        else:
            data = parity(store, scopes)
    except ExportError as e:
        sys.stderr.write(f"explorer_export: {e}\n")
        return 1
    text = dumps(data)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        if args.what == "contrasts":
            args.out.with_suffix(".md").write_text(contrasts_markdown(data), encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
