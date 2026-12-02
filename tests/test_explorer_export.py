"""The browser explorer's data: the committed bundle is current, holds only what the page may show,
and the parity export records what the page must reproduce. The page side of the parity check lives
in explorer/tests and runs under Node."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from edgewise import Store, region
from edgewise.explorer_export import (
    DEFAULT_STORE,
    FENCED_SCOPE,
    FORMAT,
    ROOT,
    TIGHT_SCOPE,
    _bad_scopes,
    _clean,
    _python_cases,
    _region_errors,
    bundle,
    dumps,
    main,
)
from edgewise.scope import Scope, compile_scope

COMMITTED = ROOT / "explorer" / "public" / "demo.bundle.json"


@pytest.fixture(scope="module")
def fresh() -> dict[str, object]:
    return bundle()


def test_the_committed_bundle_is_a_fresh_export(fresh: dict[str, object]) -> None:
    assert COMMITTED.read_text(encoding="utf-8") == dumps(fresh), (
        "explorer/public/demo.bundle.json is stale: run "
        "python -m edgewise.explorer_export bundle --out explorer/public/demo.bundle.json"
    )


def test_the_bundle_holds_the_whole_demo_store_and_nothing_else(fresh: dict[str, object]) -> None:
    nodes = fresh["nodes"]
    edges = fresh["edges"]
    assert isinstance(nodes, dict)
    assert isinstance(edges, dict)
    with Store.open(DEFAULT_STORE) as store:
        schema = store.schema
        assert fresh["format"] == FORMAT
        assert fresh["store"] == dict(vars(store.meta))
        for label, rows in nodes.items():
            allowed = set(schema.label(label).properties) | {"_id"}
            assert rows, label
            for row in rows:
                # Only schema properties: no embeddings, no internal fields.
                assert set(row) <= allowed, (label, sorted(set(row) - allowed))
                assert row["_id"].startswith(f"{label}:")
        counted = store.run("MATCH (n) WHERE NOT n:EdgewiseMeta AND NOT n:EwRegion RETURN count(n) AS n")[0][
            "n"
        ]
        assert sum(len(rows) for rows in nodes.values()) == counted == 285
        assert sum(len(pairs) for pairs in edges.values()) == 612


def test_every_shipped_scope_compiles_and_matches_its_file(fresh: dict[str, object]) -> None:
    scopes = fresh["scopes"]
    assert isinstance(scopes, list)
    ids = [s["scope"]["id"] for s in scopes]
    assert ids == ["no-people", "open", "project-only"]
    with Store.open(DEFAULT_STORE) as store:
        for entry in scopes:
            scope = Scope.model_validate(entry["scope"])
            compile_scope(scope, store.schema)
            assert (ROOT / "scopes" / f"{scope.id}.toml").read_text(encoding="utf-8") == entry["toml"]


def test_bad_scopes_cover_every_compile_error() -> None:
    with Store.open(DEFAULT_STORE) as store:
        cases = _bad_scopes(store.schema)
    bad = [c["error"] for c in cases if c["error"] is not None]
    assert len(set(bad)) == len(bad), "each case should hit a different message"
    # Two valid controls, one without an exclude and one with: both sides must compile them.
    controls = [c["scope"]["region"] for c in cases if c["error"] is None]
    assert len(controls) == 2
    assert controls[0] is None
    assert controls[1]["exclude"] is not None
    assert sum(1 for c in cases if c["error"] and c["scope"]["region"]) == 4  # the exclude's errors


def test_the_tight_scope_is_smaller_than_the_defaults() -> None:
    scope = Scope.model_validate(tomllib.loads(TIGHT_SCOPE))
    assert scope.limits.max_items_per_call < 5
    assert (
        scope.limits.max_chars_per_session
        < Scope.model_validate({"id": "x", "labels": ["Ticket"]}).limits.max_chars_per_session
    )


def test_the_fenced_scope_keeps_out_what_its_exclude_reaches() -> None:
    fenced = Scope.from_toml(FENCED_SCOPE)
    with Store.open(DEFAULT_STORE) as store:
        scope = compile_scope(fenced, store.schema)
        members = region.compute(store, scope)
        avoid = region.excluded(store, scope)
        errors = [e["error"] for e in _region_errors(store, fenced)]
    # QRY and TLY reach all 285 nodes without the exclude; LNT's 97 stay out.
    assert (len(members), len(avoid)) == (188, 97)
    assert not set(members) & avoid
    assert errors == [
        "The excluded start node Project:NOPE is not in this store.",
        "The start node Ticket:LNT-1 is inside what the rule excludes.",
    ]


def test_python_cases_are_what_python_says() -> None:
    cases = _python_cases()
    assert [0.03125, 0.0312] in cases["round4"]  # half to even, not half up
    assert [1.0, "1.0"] in cases["float_json"]
    assert ["\ufeffa\ufeff", "\ufeffa\ufeff", "\ufeffa\ufeff", ["\ufeffa\ufeff"]] in cases["whitespace"]
    json.dumps(cases)  # plain JSON all the way down


def test_clean_masks_random_ids_wherever_they_appear() -> None:
    value = {"session_id": "abc", "answer_id": "def", "nested": [["abc", "x"]], "note": "session abc ended"}
    assert _clean(value, "abc", "def") == {
        "session_id": "<session>",
        "answer_id": "<answer>",
        "nested": [["<session>", "x"]],
        "note": "session <session> ended",
    }


def test_a_parity_transcript_records_the_text_an_agent_reads(tmp_path: Path) -> None:
    from edgewise.demo.questions import load_questions
    from edgewise.explorer_export import _NoMeaning, _receipts, _transcript
    from edgewise.grants import Home, grant_for_store
    from edgewise.walker import Edgewise

    q = load_questions()[0]
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, DEFAULT_STORE, agent="explorer", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=60
    )
    with Store.open(DEFAULT_STORE) as store:
        embedder = _NoMeaning(store.meta.embedding_model, int(store.meta.embedding_dimensions))
    with Edgewise.open(DEFAULT_STORE, grant=grant, home=home, embedder=embedder) as ew:
        steps, sid, answer_id = _transcript(ew, q)
    assert sid is not None
    assert answer_id is not None
    assert steps[0]["op"] == {"op": "start", "question": q.question}
    ops = [step["op"]["op"] for step in steps]
    assert {"find", "walk", "path", "answer", "why"} <= set(ops)
    for step in steps[1:]:
        assert ("text" in step) != ("error" in step), step
        shown = json.dumps(step)
        assert sid not in shown
        assert answer_id not in shown
    first = next(step for step in steps if "text" in step)
    assert first["text"].startswith("session <session>. Budget: ")  # the first result states the budget
    # A bare key the session never returned is refused; the answer cites its first id by bare key.
    bare, answered = (step for step in steps if step["op"]["op"] == "answer")
    assert bare["op"]["cites"] == ["orla"]
    assert bare["error"] == "You can only cite ids returned in this session; 'orla' was not."
    assert ":" not in answered["op"]["cites"][0]
    assert answered["text"].startswith("session <session> ended: ")
    assert all(":" in i for i in answered["result"]["cites"])
    assert steps[-2]["error"] == "Unknown session '<session>'. Leave session out to start a new question."
    assert steps[-1]["error"] == f"Unknown answer id {'0' * 16!r}."
    receipts = _receipts(home, sid, answer_id)
    assert any(r["body"].get("answer_id") == "<answer>" for r in receipts)


def test_the_command_writes_the_bundle(tmp_path: Path, fresh: dict[str, object]) -> None:
    out = tmp_path / "b.json"
    assert main(["bundle", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(dumps(fresh))
