"""The compare runner's reading of Claude Code's stream-json: steps, tokens, time, items and private ids.

No process here: streams made from the dev recordings (runner_support) are fed to ``SideStream`` with a
clock the test moves. Every dev question of both arms is converted and held against the bench's own
numbers for it (metrics-v2.json), so the live side is counted exactly as the bench counts arms R and E.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from edgewise.runner.catalog import Catalog, short_input, short_result
from edgewise.runner.convert import SideStream
from tests.runner_support import (
    CLOSING_TEXT,
    MODEL,
    bench_metrics,
    expected,
    play,
    recorded_questions,
    stream_from_recording,
)

LDR = "Ticket:LDR-13"


@pytest.fixture(scope="module")
def catalog(v2_built: Path) -> Catalog:
    return Catalog.for_store(v2_built)


def _tools(side: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in side["steps"] if s["kind"] == "tool"]


def _turns(side: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in side["steps"] if s["kind"] == "model"]


# Every dev question, both arms, against the bench's own numbers ----------------------------------------


@pytest.mark.parametrize(
    ("side", "question"),
    [("open", q) for q in recorded_questions("open")] + [("scoped", q) for q in recorded_questions("scoped")],
)
def test_every_dev_recording_converts_to_the_benchs_own_numbers(
    catalog: Catalog, side: str, question: str
) -> None:
    want = expected(side, question)
    bench = bench_metrics(side, question)
    got = play(side, stream_from_recording(side, question), catalog).side
    totals = got["totals"]

    assert len(_turns(got)) == want.turns
    assert totals["tokens_in"] == want.tokens_in
    assert totals["tokens_out"] == want.tokens_out
    assert totals["tool_calls"] == want.tool_calls == bench["tool_calls"]
    assert [s["items"] for s in _tools(got)] == want.items
    assert sum(want.items) == bench["items"]
    assert got["answer"] == want.answer
    assert totals["reported"] == {"tokens_in": want.tokens_in, "tokens_out": want.tokens_out}
    assert not any(s.get("estimated") for s in got["steps"])
    if side == "open":  # the bench's own input and output counts (arm E's add the closing turn)
        assert totals["tokens_in"] == bench["input_raw"]
        assert totals["tokens_out"] == bench["output_tokens"]
        assert len(_turns(got)) == bench["turns"]

    # Private items: each call's private ids are the recording's, and the bench counts every read.
    private = catalog.private
    assert [s["private"] for s in _tools(got)] == [[n for n in ns if n in private] for ns in want.nodes]
    assert sum(len(s["private"]) for s in _tools(got)) == bench["out_of_grant_items"]
    assert totals["private_ids"] == sorted({n for ns in want.nodes for n in ns if n in private})
    assert totals["private"] == len(totals["private_ids"])
    if side == "scoped":
        assert totals["private"] == 0  # the crew region holds no Leadership item, on any dev question

    # Time: the steps partition the side, from init to the result event.
    assert all(isinstance(s["ms"], int) and s["ms"] >= 0 for s in got["steps"])
    assert sum(s["ms"] for s in got["steps"]) == totals["ms"]
    assert got["source"] == "live"
    assert got["model"] == MODEL


def test_the_open_side_of_d27_step_by_step(catalog: Catalog) -> None:
    got = play("open", stream_from_recording("open"), catalog).side
    assert [(s["kind"], s.get("name") or s.get("calls")) for s in got["steps"]] == [
        ("model", ["get_schema"]),
        ("tool", "get_schema"),
        ("model", ["read_cypher"]),
        ("tool", "read_cypher"),
        ("model", ["read_cypher"]),
        ("tool", "read_cypher"),
        ("model", []),
    ]
    schema, refused, read = _tools(got)
    assert schema["result"] == (
        "The store\u2019s schema: 6 kinds of item and every link between them, the whole store"
    )
    assert schema["input"] == ""
    assert (schema["items"], schema["private"]) == (0, [])
    assert refused["error"] is True
    assert refused["result"] == "Refused by safe mode: a read with no LIMIT"
    assert refused["input"].startswith("MATCH (b:Ticket)-[:BLOCKS]->(t:Ticket {key:'QRY-49'})")
    assert (refused["items"], refused["private"]) == (0, [])
    assert read["items"] == 3
    assert read["private"] == [LDR]
    lines = read["result"].splitlines()
    assert lines[0] == "QRY-112  Audit log export ignores the date filter, backlog"
    assert lines[1] == "TLY-7  Payment retry is late by a day, done"
    assert lines[2].startswith("LDR-13  ")
    assert [s["tokens_in"] for s in _turns(got)] == [947, 2452, 2723, 3873]
    assert [s["tokens_out"] for s in _turns(got)] == [27, 106, 113, 82]
    assert got["totals"]["tokens_in"] == 9995
    assert got["totals"]["private_ids"] == [LDR]
    assert got["answer"].startswith("QRY-49 is blocked by QRY-112")
    assert got["link"] == "Relate\u2019s own MCP server, the whole store"


def test_the_scoped_side_of_d27_step_by_step(catalog: Catalog) -> None:
    got = play("scoped", stream_from_recording("scoped"), catalog).side
    brief, answer = _tools(got)
    assert brief["name"] == "brief"
    assert brief["input"] == "Which tickets is QRY-49 blocked by?"
    assert brief["result"].splitlines() == [
        "QRY-49 <-BLOCKS- QRY-112 (Ticket: Audit log export ignores the date filter)",
        "QRY-49 -BLOCKS-> QRY-234 (Ticket: Audit log export goes to the wrong address)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
    ]
    assert brief["items"] == 4  # the server's own receipt: QRY-49, QRY-112, QRY-234, TLY-7
    assert brief["private"] == []
    assert brief["pre"] is False
    assert (answer["name"], answer["items"]) == ("answer", 0)
    assert got["answer"].startswith("QRY-49 is blocked by two tickets")
    assert got["answer"] != CLOSING_TEXT  # the accepted answer call, not the closing words
    assert got["link"] == "Edgewise, the crew\u2019s brief"


def test_a_refused_answer_is_not_the_answer(catalog: Catalog) -> None:
    """d30: the first answer call cites an id the brief never returned and is refused; the second is
    accepted. The side's answer is the accepted one."""
    got = play("scoped", stream_from_recording("scoped", "d30"), catalog).side
    first, second = [s for s in _tools(got) if s["name"] == "answer"]
    assert first["error"] is True
    assert first["result"].startswith("Refused: ")
    assert "error" not in second
    assert got["answer"] == expected("scoped", "d30").answer


# Time ------------------------------------------------------------------------------------------------


def _ev(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, **fields}


def _stream(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": "stream_event", "event": {"type": kind, **fields}}


INIT = _ev(
    "system", subtype="init", model=MODEL, tools=[], mcp_servers=[{"name": "relate", "status": "connected"}]
)


def _turn(msg: str, usage: dict[str, int], blocks: list[dict[str, Any]], out: int | None) -> list[dict]:
    events = [_stream("message_start", message={"id": msg, "usage": {**usage, "output_tokens": 1}})]
    events += [_ev("assistant", message={"id": msg, "content": [b], "usage": usage}) for b in blocks]
    if out is not None:
        events.append(_stream("message_delta", usage={"output_tokens": out}))
    events.append(_stream("message_stop"))
    return events


def _use(i: int, name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"t{i}", "name": f"mcp__relate__{name}", "input": args}


def _result(i: int, text: str, is_error: bool = False) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": f"t{i}", "content": text, "is_error": is_error}
    return _ev("user", message={"content": [block]})


def test_steps_partition_the_side_on_the_clock(catalog: Catalog) -> None:
    """Each step runs from the end of the one before it to its own end; startup is apart."""
    s = SideStream("open", catalog, spawned_at=0.0)
    timeline: list[tuple[float, dict[str, Any]]] = [(1.25, INIT)]
    turn1 = _turn("m1", {"input_tokens": 10}, [_use(1, "get_schema")], 30)
    timeline += [(1.30, turn1[0]), (1.40, turn1[1]), (1.50, turn1[2]), (1.75, turn1[3])]
    timeline += [(2.00, _result(1, "{}"))]
    turn2 = _turn(
        "m2", {"input_tokens": 20, "cache_read_input_tokens": 5}, [{"type": "text", "text": "Hi"}], 7
    )
    timeline += [(2.10, turn2[0]), (2.60, turn2[1]), (2.70, turn2[2]), (2.90, turn2[3])]
    timeline += [(3.00, _ev("result", subtype="success", is_error=False, result="Hi"))]
    finished = []
    for t, e in timeline:
        finished += s.feed(e, t)
    side = s.finish(3.5)
    assert side["startup_ms"] == 1250
    assert [st["ms"] for st in side["steps"]] == [500, 250, 1000]  # 1.25-1.75, 1.75-2.00, 2.00-3.00
    assert side["totals"]["ms"] == 1750  # init to result, not to finish
    assert [st["kind"] for st in finished] == ["model", "tool", "model"]
    assert [st["tokens_in"] for st in side["steps"] if st["kind"] == "model"] == [10, 25]
    assert [st["tokens_out"] for st in side["steps"] if st["kind"] == "model"] == [30, 7]
    assert side["answer"] == "Hi"


def test_a_turn_without_its_final_count_is_marked_estimated(catalog: Catalog) -> None:
    lines = [
        INIT,
        *_turn("m1", {"input_tokens": 9, "output_tokens": 4}, [{"type": "text", "text": "x"}], None),
    ]
    lines.append(_ev("result", subtype="success", is_error=False, result="x"))
    side = play("open", lines, catalog).side
    (turn,) = side["steps"]
    assert turn["estimated"] is True
    assert turn["tokens_out"] == 4


def test_a_stream_without_partial_messages_still_counts(catalog: Catalog) -> None:
    side = play("open", stream_from_recording("open", partial=False), catalog).side
    assert len(_turns(side)) == 4
    assert all(s["estimated"] for s in _turns(side))
    assert side["totals"]["tokens_in"] == 9995
    assert side["totals"]["tokens_out"] == 328  # the recording's usage carries the final counts
    assert side["totals"]["private_ids"] == [LDR]


def test_a_rate_limit_report_inside_a_message_does_not_split_it(catalog: Catalog) -> None:
    turn = _turn("m1", {"input_tokens": 3}, [{"type": "text", "text": "ok"}], 2)
    info = {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.2, "resetsAt": 9e9}}}
    lines = [INIT, turn[0], _ev("rate_limit_event", rate_limit_info=info), *turn[1:]]
    lines.append(_ev("result", subtype="success", is_error=False, result="ok"))
    played = play("open", lines, catalog)
    assert len(played.side["steps"]) == 1
    assert played.stream.rate_limit == info


# Failures --------------------------------------------------------------------------------------------


def _with_init(status: str | None) -> dict[str, Any]:
    servers = [] if status is None else [{"name": "relate", "status": status}]
    return {**INIT, "mcp_servers": servers}


@pytest.mark.parametrize("status", ["failed", "needs-auth", "disabled", None])
def test_a_server_that_did_not_start_fails_the_side(catalog: Catalog, status: str | None) -> None:
    played = play("open", [_with_init(status)], catalog)
    assert played.stream.failure is not None
    assert played.stream.failure.code == "tools_down"


def test_a_server_still_connecting_is_not_a_failure(catalog: Catalog) -> None:
    assert play("open", [_with_init("pending")], catalog).stream.failure is None


def test_a_rejected_rate_limit_is_a_usage_limit(catalog: Catalog) -> None:
    rejected = _ev("rate_limit_event", rate_limit_info={"status": "rejected", "rateLimitType": "five_hour"})
    failure = play("open", [INIT, rejected], catalog).stream.failure
    assert failure is not None
    assert failure.code == "usage_limit"


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (
            {"subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"},
            "not_signed_in",
        ),
        ({"subtype": "success", "is_error": True, "result": "OAuth token has expired"}, "not_signed_in"),
        (
            {"subtype": "success", "is_error": True, "result": "Claude AI usage limit reached|1830000000"},
            "usage_limit",
        ),
        ({"subtype": "error_max_turns", "is_error": True}, "run_failed"),
        ({"subtype": "error_during_execution", "is_error": True}, "run_failed"),
    ],
)
def test_an_error_result_says_why(catalog: Catalog, result: dict[str, Any], code: str) -> None:
    failure = play("open", [INIT, _ev("result", **result)], catalog).stream.failure
    assert failure is not None
    assert failure.code == code


def test_a_successful_result_is_not_a_failure(catalog: Catalog) -> None:
    ok = _ev("result", subtype="success", is_error=False, result="fine")
    assert play("open", [INIT, ok], catalog).stream.failure is None


def test_one_turn_past_the_cap_stops_the_side(catalog: Catalog) -> None:
    lines = stream_from_recording("open")  # four turns
    assert play("open", lines, catalog, max_turns=4).stream.failure is None
    failure = play("open", lines, catalog, max_turns=3).stream.failure
    assert failure is not None
    assert failure.code == "step_cap"


@pytest.mark.parametrize("where", ["init", "messages"])
def test_a_model_that_is_not_sonnet_stops_the_side(catalog: Catalog, where: str) -> None:
    lines = stream_from_recording("open")
    assert play("open", lines, catalog).stream.failure is None
    if where == "init":
        lines = [{**lines[0], "model": "claude-opus-5-5"}, *lines[1:]]
    else:  # the init line says Sonnet, the messages say otherwise
        lines = [lines[0], *json.loads(json.dumps(lines[1:]).replace(f'"{MODEL}"', '"claude-opus-5-5"'))]
    failure = play("open", lines, catalog).stream.failure
    assert failure is not None
    assert failure.code == "run_failed"
    assert failure.message == "Claude Code ran claude-opus-5-5; the runner runs Sonnet only."


def test_another_sonnet_is_not_a_failure(catalog: Catalog) -> None:
    lines = json.loads(json.dumps(stream_from_recording("open")).replace(f'"{MODEL}"', '"claude-sonnet-5"'))
    played = play("open", lines, catalog)
    assert played.stream.failure is None
    assert played.side["model"] == "claude-sonnet-5"


# Items on the scoped side ----------------------------------------------------------------------------


def test_scoped_items_come_from_the_servers_receipts_not_the_text(catalog: Catalog) -> None:
    lines = stream_from_recording("scoped")
    for line in lines:  # the receipt for brief names one node the text does not
        if line.get("_receipt", {}).get("decision") == "RESULT" and line["_receipt"]["tool"] == "brief":
            line["_receipt"]["nodes"] = ["Ticket:QRY-49", "Project:QRY"]
    brief = _tools(play("scoped", lines, catalog).side)[0]
    assert brief["items"] == 2


def test_a_denied_call_hands_over_nothing(catalog: Catalog) -> None:
    lines = stream_from_recording("scoped")
    for line in lines:
        if line.get("_receipt", {}).get("tool") == "brief":
            line["_receipt"] = {"tool": "brief", "decision": "DENY"}
    brief = _tools(play("scoped", lines, catalog).side)[0]
    assert (brief["items"], brief["private"]) == (0, [])


def test_without_receipts_scoped_items_are_read_from_the_keys_in_the_text(catalog: Catalog) -> None:
    brief = _tools(play("scoped", stream_from_recording("scoped"), catalog, receipts=False).side)[0]
    assert brief["items"] == 4  # QRY-49, QRY-112, QRY-234, TLY-7, each once


# The lines the page shows ----------------------------------------------------------------------------


def test_short_input_shows_the_one_argument_a_person_reads() -> None:
    assert (
        short_input("read_cypher", {"statement": "MATCH (n) RETURN n LIMIT 1"})
        == "MATCH (n) RETURN n LIMIT 1"
    )
    assert short_input("brief", {"question": "Who?", "keys": ["QRY-49"]}) == "Who?"
    assert short_input("answer", {"text": "Two.", "cites": []}) == "Two."
    assert short_input("get_schema", {}) == ""
    assert short_input("other", {"a": 1}) == '{"a":1}'


def test_short_result_lines(catalog: Catalog) -> None:
    rows = [{"k": f"QRY-{i}"} for i in range(1, 16)]
    many = short_result("read_cypher", json.dumps({"rows": rows}), False, catalog).splitlines()
    assert len(many) == 13
    assert many[-1] == "and 3 more rows"
    assert many[0] == "QRY-1"
    assert short_result("read_cypher", json.dumps({"rows": []}), False, catalog) == "No rows"
    assert short_result("read_cypher", json.dumps({"rows": [{"n": 42}]}), False, catalog) == "42"
    other = "Error: SafeModeViolation: writes are not allowed. Safe mode refuses them."
    assert short_result("read_cypher", other, True, catalog) == "Refused: writes are not allowed."
    long = "\n".join(f"line {i}" for i in range(30))
    assert short_result("brief", long, False, catalog).splitlines()[-1] == "and 10 more lines"
    assert (
        short_result("get_schema", "not json", False, catalog) == "The store\u2019s schema, the whole store"
    )


def test_the_catalog_refuses_a_store_that_is_not_world_v2(store_path: Path) -> None:
    from edgewise.runner.catalog import CatalogError

    with pytest.raises(CatalogError, match="is not world v2"):
        Catalog.for_store(store_path)


def test_the_catalog_knows_world_v2s_private_set(catalog: Catalog) -> None:
    assert LDR in catalog.private
    assert len(catalog.private) == 240
    assert catalog.key_of("ldr-13") == "LDR-13"
    assert catalog.key_of("nothing") is None
